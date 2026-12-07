#!/usr/bin/env python3
"""
Valutazione del giorno: un JSON strutturato con un rating per ogni strumento seguito
(strong sell, sell, neutral, buy, strong buy, oppure null se mancano dati) e un
commento scritto da Claude che legge solo quel JSON.

Ogni strumento ha due giudizi separati.

Rating (direzione secondo le regole del piano), somma di tre segnali -1, 0 o +1:
- trend: prezzo sopra (+1) o sotto (-1) la media a 200 giorni;
- momentum: rendimento a 6 mesi nel terzo migliore (+1) o peggiore (-1) della sua
  classe (indici, ETF, azioni, materie prime, crypto);
- banche: media delle view esplicite dei PDF delle banche sulla sua asset class,
  +1 da 0,5 in su, -1 da -0,5 in giù; null se nessuna banca ne parla.
Strong buy con trend e momentum entrambi +1 e banche non contrarie; strong sell con
entrambi -1 e banche non favorevoli; altrimenti buy, neutral o sell dal segno della
somma. Null senza trend o momentum. Con il movimento atteso «agitato» lo strong buy
scende a buy.

Rischio (quanto esporsi, non dove va il prezzo): regime di mercato e livello del
movimento atteso. Il regime non entra nel rating perché la fase 2 ha mostrato che
misura la tensione, non la direzione: dopo un risk-off il mese successivo è debole ma i
tre mesi successivi in media non sono peggiori.

Onestà sul rating: verify() lo rifà ogni fine mese dal 2008 (senza banche, che esistono
solo da agosto 2026 e restano contesto) e misura cosa è successo 1 e 3 mesi dopo ogni
livello. Il JSON porta questi numeri all'LLM, che deve usarli per dire quanto pesa.

Uso:
    python3 market_view.py              # JSON e commento di oggi in market_view/
    python3 market_view.py --verifica   # rifà la verifica storica del rating
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

import market_history
import regime
import volatility

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)
VIEW_DIR = DATA_DIR / "market_view"
VERIFICATION_FILE = VIEW_DIR / "verification.json"

SCHEMA_VERSION = 1
COMMENTARY_MODEL = "claude-opus-5-5"
COMMENTARY_MAX_TOKENS = 16000
TREND_DAYS = 200
MOMENTUM_DAYS = 126
VERIFY_START = "2008-01-01"
VERIFY_MAX_AGE_DAYS = 31
BANK_THRESHOLD = 0.5
RATINGS = ["strong sell", "sell", "neutral", "buy", "strong buy"]

# asset class delle view delle banche (bank_views.ASSET_LABELS) per ogni strumento
BANK_ASSET = {
    "SPY": "us_equities", "^GSPC": "us_equities", "QQQ": "us_equities", "^IXIC": "us_equities",
    "^DJI": "us_equities", "SXRV.DE": "us_equities", "VWCE.DE": "global_equities",
    "EFA": "europe_equities", "^STOXX50E": "europe_equities", "^GDAXI": "europe_equities",
    "FTSEMIB.MI": "europe_equities", "^N225": "japan_equities", "EEM": "em_equities",
    "EUNH.DE": "government_bonds", "IEF": "government_bonds", "TLT": "government_bonds",
    "GLD": "gold", "4GLD.DE": "gold", "GC=F": "gold", "CL=F": "oil", "HG=F": "industrial_metals",
    "BTC-USD": "crypto", "ETH-USD": "crypto", "XRP-USD": "crypto", "SOL-USD": "crypto",
    "BNB-USD": "crypto", "ADA-USD": "crypto",
}
# rifugi: il regime di mercato non li penalizza
SAFE_HAVENS = {"EUNH.DE", "IEF", "TLT", "GLD", "4GLD.DE", "GC=F"}
REGIME_RISK = {"risk-on": "normale", "neutrale": "in aumento", "risk-off": "alto"}
HORIZONS = {"1_mese": 21, "3_mesi": 63}

COMMENTARY_SYSTEM = """Sei l'analista del tutor di trading di un investitore italiano principiante. Ricevi un JSON con la fotografia del mercato di oggi, preparata dal suo sistema: regime di mercato, seconda opinione di un modello a stati nascosti, rating di ogni strumento con i segnali che lo compongono, view delle banche dai loro PDF, eventi in arrivo, portafoglio virtuale e la verifica storica del rating.

Scrivi in italiano semplice una valutazione di cosa fare oggi sul mercato, con questi titoli:
## Quadro generale
## Lungo termine (70%)
## Medio termine (20%)
## Breve termine (10%)
## Da tenere d'occhio
## Cosa non fare

Regole:
- Usa solo i numeri e i fatti del JSON. Non inventare prezzi, notizie o view.
- Il rating riassume regole semplici, non prevede il prezzo. Dì quanto ha contato in passato usando la sezione "verifica" (rendimento medio del mese dopo per livello, quota di mesi positivi, differenza tra strong buy e strong sell) e non trasformarlo in una certezza.
- Le view delle banche sono contesto: non sono verificabili sul passato.
- Rispetta il piano già deciso: il lungo termine va avanti con il piano di accumulo mensile e la parte azionaria si riduce solo secondo il regime (100/75/50%); il medio termine ruota sulle aziende con il momentum migliore sopra la media a 200 giorni; il breve termine tiene BTC solo sopra la media a 200 giorni. Un rating non cambia queste regole: aiuta a capire dove si trova ogni strumento.
- Quando regime e seconda opinione non concordano, o un evento importante è vicino, dillo chiaramente.
- Non promettere guadagni. Gli ordini li inserisce sempre lui, a mano: tu suggerisci e spieghi.
- Spiega ogni termine tecnico la prima volta. Tra 350 e 550 parole."""


# ----------------------------------------------------------------------
# segnali
# ----------------------------------------------------------------------

def _close(ticker: str) -> pd.Series | None:
    path = market_history.PRICES_DIR / market_history._ticker_filename(ticker)
    if not path.exists():
        return None
    close = pd.read_csv(path, index_col="Date", parse_dates=True)["Close"].dropna()
    return close if len(close) else None


def rating_from_signals(signals: dict[str, int | None]) -> str:
    trend, momentum, bank = signals["trend"], signals["momentum"], signals.get("banche")
    if trend == 1 and momentum == 1 and (bank is None or bank >= 0):
        return "strong buy"
    if trend == -1 and momentum == -1 and (bank is None or bank <= 0):
        return "strong sell"
    score = sum(v for v in (trend, momentum, bank) if v is not None)
    return "buy" if score > 0 else "sell" if score < 0 else "neutral"


def bank_signal(asset: str | None, consensus: dict | None) -> tuple[int | None, dict | None]:
    if not asset or not consensus:
        return None, None
    entry = next((a for a in consensus.get("assets", []) if a["asset"] == asset), None)
    if entry is None:
        return None, None
    average = entry["average"]
    signal = 1 if average >= BANK_THRESHOLD else -1 if average <= -BANK_THRESHOLD else 0
    detail = {"asset_class": entry["label"], "media": round(average, 2),
              "banche": {bank: v["score"] for bank, v in entry["views"].items()}}
    return signal, detail


def combine(signals: dict[str, int | None], volatility_level: str | None) -> tuple[str | None, int | None, list[str]]:
    """Rating dai segnali disponibili; null senza trend o momentum."""
    if signals.get("trend") is None or signals.get("momentum") is None:
        return None, None, ["dati insufficienti per trend o momentum"]
    score = int(sum(v for v in signals.values() if v is not None))
    rating = rating_from_signals(signals)
    notes = []
    if rating == "strong buy" and volatility_level == "agitato":
        rating = "buy"
        notes.append("strong buy ridotto a buy: movimento atteso agitato")
    return rating, score, notes


def _reasons(signals: dict[str, int | None], trend_gap: float, momentum: float, bank: dict | None) -> list[str]:
    reasons = [f"{'sopra' if signals['trend'] > 0 else 'sotto'} la media a 200 giorni ({trend_gap:+.1%})",
               f"momentum a 6 mesi {momentum:+.1%}, "
               + {1: "terzo migliore della classe", 0: "a metà classe", -1: "terzo peggiore della classe"}[signals["momentum"]]]
    if bank is not None:
        reasons.append(f"banche su {bank['asset_class']}: media {bank['media']:+.2f}")
    return reasons


def instrument_rows(universe: dict[str, tuple[str, str]], regime_name: str | None, consensus: dict | None,
                    moves: dict[str, dict]) -> list[dict]:
    """universe: {ticker: (nome, classe)}. Una riga per strumento con segnali e rating."""
    data = {}
    for ticker, (name, kind) in universe.items():
        close = _close(ticker)
        if close is None or len(close) < TREND_DAYS + 1:
            data[ticker] = None
            continue
        average = close.rolling(TREND_DAYS).mean().iloc[-1]
        data[ticker] = {"price": float(close.iloc[-1]), "date": close.index[-1].date().isoformat(),
                        "trend_gap": float(close.iloc[-1] / average - 1),
                        "momentum": float(close.iloc[-1] / close.iloc[-MOMENTUM_DAYS - 1] - 1)}
    # terzi della classe per il momentum
    classes: dict[str, list[str]] = {}
    for ticker, (_, kind) in universe.items():
        if data[ticker] is not None:
            classes.setdefault(kind, []).append(ticker)
    momentum_signal = {}
    for tickers in classes.values():
        ranked = sorted(tickers, key=lambda t: data[t]["momentum"])
        third = len(ranked) / 3
        for i, ticker in enumerate(ranked):
            momentum_signal[ticker] = -1 if i < third - 1e-9 and len(ranked) >= 3 else (
                1 if i >= len(ranked) - third and len(ranked) >= 3 else 0)

    rows = []
    for ticker, (name, kind) in universe.items():
        row = {"ticker": ticker, "nome": name, "classe": kind}
        info = data[ticker]
        move = moves.get(ticker)
        level = move["level"] if move else None
        if info is None:
            rows.append({**row, "rating": None, "punteggio": None, "segnali": None,
                         "motivi": ["storico prezzi insufficiente"]})
            continue
        bank, bank_detail = bank_signal(BANK_ASSET.get(ticker), consensus)
        signals = {"trend": 1 if info["trend_gap"] > 0 else -1, "momentum": momentum_signal[ticker], "banche": bank}
        rating, score, notes = combine(signals, level)
        risk = {"regime": None if ticker in SAFE_HAVENS else regime_name,
                "livello": "rifugio" if ticker in SAFE_HAVENS else REGIME_RISK.get(regime_name),
                "volatilita": level}
        rows.append({
            **row, "prezzo": round(info["price"], 4), "data_prezzo": info["date"],
            "rating": rating, "punteggio": score, "segnali": signals, "rischio": risk,
            "distanza_media_200": round(info["trend_gap"], 4), "momentum_6_mesi": round(info["momentum"], 4),
            "movimento_atteso": ({"giorno": round(move["move_giorno"], 4), "mese": round(move["move_mese"], 4),
                                  "livello": level} if move else None),
            "view_banche": bank_detail,
            "motivi": _reasons(signals, info["trend_gap"], info["momentum"], bank_detail) + notes,
        })
    return rows


# ----------------------------------------------------------------------
# verifica storica del rating (senza banche: non hanno storia)
# ----------------------------------------------------------------------

def verify(universe: dict[str, tuple[str, str]]) -> dict:
    """Ogni fine mese dal 2008: rating di ogni strumento con trend e momentum, poi il
    rendimento 1 e 3 mesi dopo. Misura anche l'eccesso sulla media della classe quel
    mese, per togliere l'effetto del mercato che sale o scende, e se la differenza tra
    strong buy e strong sell regge mese per mese (t statistico)."""
    closes = {t: c for t in universe if (c := _close(t)) is not None}
    records = []
    for kind in sorted({k for _, k in universe.values()}):
        tickers = [t for t, (_, k) in universe.items() if k == kind and t in closes]
        if len(tickers) < 3:
            continue
        panel = pd.DataFrame({t: closes[t] for t in tickers}).sort_index().ffill(limit=5)
        average = panel.rolling(TREND_DAYS, min_periods=TREND_DAYS).mean()
        momentum = panel / panel.shift(MOMENTUM_DAYS) - 1
        forwards = {h: panel.shift(-days) / panel - 1 for h, days in HORIZONS.items()}
        month_ends = pd.Series(panel.index, index=panel.index).resample("ME").last().dropna()
        for date in month_ends.loc[VERIFY_START:]:
            mom = momentum.loc[date].dropna()
            valid = [t for t in mom.index if pd.notna(average.loc[date, t])
                     and pd.notna(forwards["1_mese"].loc[date, t])]
            if len(valid) < 3:
                continue
            ranked = mom[valid].sort_values()
            third = len(ranked) / 3
            for i, ticker in enumerate(ranked.index):
                signals = {"trend": 1 if panel.loc[date, ticker] > average.loc[date, ticker] else -1,
                           "momentum": -1 if i < third - 1e-9 else (1 if i >= len(ranked) - third else 0)}
                row = {"mese": date.strftime("%Y-%m"), "classe": kind, "rating": rating_from_signals(signals)}
                for horizon, forward in forwards.items():
                    value = forward.loc[date, ticker]
                    row[f"r_{horizon}"] = float(value) if pd.notna(value) else np.nan
                    row[f"x_{horizon}"] = float(value - forward.loc[date, valid].mean()) if pd.notna(value) else np.nan
                records.append(row)
    frame = pd.DataFrame(records)
    result = {"calcolata_il": datetime.date.today().isoformat(), "dal": VERIFY_START,
              "segnali_usati": ["trend", "momentum"], "casi": int(len(frame)), "orizzonti": {}}
    for horizon in HORIZONS:
        levels = []
        for rating in RATINGS:
            part = frame[frame["rating"] == rating].dropna(subset=[f"r_{horizon}"])
            if part.empty:
                continue
            levels.append({"rating": rating, "casi": int(len(part)),
                           "rendimento_medio": round(float(part[f"r_{horizon}"].mean()), 4),
                           "eccesso_medio_sulla_classe": round(float(part[f"x_{horizon}"].mean()), 4),
                           "quota_positivi": round(float((part[f"r_{horizon}"] > 0).mean()), 3)})
        monthly = frame.dropna(subset=[f"x_{horizon}"]).groupby("mese").apply(
            lambda g: g.loc[g["rating"] == "strong buy", f"x_{horizon}"].mean()
            - g.loc[g["rating"] == "strong sell", f"x_{horizon}"].mean(), include_groups=False).dropna()
        # a 3 mesi i periodi si sovrappongono: il t statistico si corregge dividendo per la radice di 3
        overlap = HORIZONS[horizon] / 21
        t_stat = float(monthly.mean() / monthly.std() * np.sqrt(len(monthly) / overlap)) if len(monthly) > 2 else None
        result["orizzonti"][horizon] = {
            "per_rating": levels,
            "strong_buy_meno_strong_sell": round(float(monthly.mean()), 4) if len(monthly) else None,
            "mesi_confrontati": int(len(monthly)),
            "t_statistico": round(t_stat, 2) if t_stat is not None else None,
        }
    result["nota"] = ("Rendimenti senza costi. Eccesso = rendimento meno la media della sua classe nello stesso mese. "
                      "Un t statistico sopra 2 indica una differenza difficilmente dovuta al caso; sotto 2 il rating "
                      "va preso come descrizione della situazione, non come previsione. Le view delle banche non "
                      "sono incluse: esistono solo da agosto 2026.")
    return result


def load_verification(universe: dict[str, tuple[str, str]]) -> dict:
    """La verifica è lenta da rifare: si tiene per un mese."""
    if VERIFICATION_FILE.exists():
        cached = json.loads(VERIFICATION_FILE.read_text(encoding="utf-8"))
        age = (datetime.date.today() - datetime.date.fromisoformat(cached["calcolata_il"])).days
        if age <= VERIFY_MAX_AGE_DAYS:
            return cached
    result = verify(universe)
    VIEW_DIR.mkdir(parents=True, exist_ok=True)
    VERIFICATION_FILE.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    return result


# ----------------------------------------------------------------------
# JSON del giorno e commento
# ----------------------------------------------------------------------

def build_snapshot(universe: dict[str, tuple[str, str]], regime_state: dict | None, consensus: dict | None,
                   volatility_rows: list[dict], paper_summary: dict | None = None, risk: dict | None = None,
                   macro: list[dict] | None = None, earnings: list[dict] | None = None) -> dict:
    moves = {row["ticker"]: row for row in volatility_rows}
    regime_name = regime_state["regime"] if regime_state else None
    rows = instrument_rows(universe, regime_name, consensus, moves)
    counts = {r: sum(1 for row in rows if row["rating"] == r) for r in RATINGS}
    counts["null"] = sum(1 for row in rows if row["rating"] is None)
    market = None
    if regime_state:
        market = {
            "regime": regime_name, "dal": regime_state["since"],
            "segnali_in_allarme": regime_state["alarms"], "segnali_disponibili": regime_state["available"],
            "segnali": [{"segnale": s["label"], "allarme": s["alarm"]} for s in regime_state["signals"]],
            "esposizione_azionaria_nucleo": {"risk-on": 1.0, "neutrale": 0.75, "risk-off": 0.5}[regime_name],
        }
        if regime_state.get("hmm"):
            hmm = regime_state["hmm"]
            market["seconda_opinione_hmm"] = {"stato": hmm["state"], "probabilita_fase_agitata": round(hmm["turbulent"], 3),
                                              "concorda": (hmm["state"] == "calmo") == (regime_name == "risk-on")}
    portfolio = None
    if paper_summary:
        portfolio = {
            "valore_eur": round(paper_summary["value"], 2), "confronto_eur": round(paper_summary["benchmark"], 2),
            "liquidita_eur": round(paper_summary["cash"], 2),
            "posizioni": [{"ticker": p["ticker"], "peso": round(p["weight"], 3)} for p in paper_summary["positions"]],
        }
        if risk:
            portfolio["giornata_brutta_eur"] = round(risk["bad_day_eur"], 2)
            portfolio["mese_brutto_eur"] = round(risk["bad_month_eur"], 2)
    return {
        "schema": SCHEMA_VERSION,
        "data": datetime.date.today().isoformat(),
        "mercato": market,
        "conteggio_rating": counts,
        "strumenti": rows,
        "banche": ({"banche": consensus.get("banks", []),
                    "asset_class": [{"asset_class": a["label"], "media": round(a["average"], 2),
                                     "numero_banche": len(a["views"])} for a in consensus.get("assets", [])],
                    "temi": [{"tema": t.get("theme_it"), "banca": t.get("bank")} for t in consensus.get("themes", [])][:8]}
                   if consensus else None),
        "eventi": {
            "macro": [{"quando": f"{e['when']:%d/%m %H:%M}", "paese": e["country"], "evento": e["title"]} for e in macro or []],
            "conti_trimestrali": [{"ticker": e["ticker"], "data": e["date"]} for e in earnings or []],
        },
        "portafoglio_virtuale": portfolio,
        "verifica": load_verification(universe),
        "regole_del_rating": {
            "segnali": "trend (media 200 giorni), momentum a 6 mesi nella classe, view delle banche; ognuno -1, 0 o +1",
            "soglie": "strong buy con trend e momentum +1 e banche non contrarie, strong sell con entrambi -1 e banche non favorevoli, altrimenti buy/neutral/sell dal segno della somma; null senza trend o momentum",
            "rischio": "campo separato: regime di mercato (non per titoli di Stato e oro) e livello del movimento atteso; dice quanto esporsi, non dove va il prezzo",
            "volatilita": "con movimento atteso agitato lo strong buy diventa buy",
        },
    }


def _text(response) -> str:
    return "\n".join(block.text for block in response.content if block.type == "text").strip()


def commentary(snapshot: dict) -> str | None:
    """Valutazione scritta da Claude sul JSON. None senza chiave o se la chiamata fallisce."""
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        return None
    try:
        import anthropic

        client = anthropic.Anthropic(api_key=api_key)
        with client.messages.stream(
            model=COMMENTARY_MODEL,
            max_tokens=COMMENTARY_MAX_TOKENS,
            thinking={"type": "adaptive"},
            output_config={"effort": "medium"},
            system=COMMENTARY_SYSTEM,
            messages=[{"role": "user", "content": "Ecco il JSON di oggi:\n\n" + json.dumps(snapshot, ensure_ascii=False)}],
        ) as stream:
            response = stream.get_final_message()
        return _text(response) or None
    except Exception as exc:
        print(f"⚠️  commento del mercato non disponibile ({type(exc).__name__}: {exc})")
        return None


def save(snapshot: dict, text: str | None) -> Path:
    VIEW_DIR.mkdir(parents=True, exist_ok=True)
    path = VIEW_DIR / f"{snapshot['data']}.json"
    path.write_text(json.dumps({**snapshot, "commento": text, "modello_commento": COMMENTARY_MODEL if text else None},
                               indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return path


def latest() -> dict | None:
    files = sorted(VIEW_DIR.glob("????-??-??.json"))
    return json.loads(files[-1].read_text(encoding="utf-8")) if files else None


def default_universe() -> dict[str, tuple[str, str]]:
    """Gli strumenti del report, per l'uso da terminale."""
    import generate_report
    import growth_screener

    universe = {}
    for group, kind in ((generate_report.INDICES, "indice"), (generate_report.PORTFOLIO_INSTRUMENTS, "etf"),
                        (generate_report.COMMODITIES, "materia prima"), (generate_report.DIGITAL_ASSETS, "crypto"),
                        (growth_screener.tracked_companies(), "azione")):
        for name, ticker in group.items():
            universe.setdefault(ticker, (name, kind))
    return universe


def main() -> None:
    parser = argparse.ArgumentParser(description="Rating degli strumenti e valutazione scritta del mercato.")
    parser.add_argument("--verifica", action="store_true", help="rifà solo la verifica storica del rating")
    args = parser.parse_args()
    universe = default_universe()
    if args.verifica:
        result = verify(universe)
        VIEW_DIR.mkdir(parents=True, exist_ok=True)
        VERIFICATION_FILE.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(result, indent=1, ensure_ascii=False))
        return
    import bank_views

    state = regime.current()
    try:
        import model_lab
        state["hmm"] = model_lab.hmm_today()
    except Exception as exc:
        print(f"⚠️  seconda opinione HMM non calcolata ({exc})")
    rows = [r for t in universe if (r := volatility.forecast_ticker(t))]
    snapshot = build_snapshot(universe, state, bank_views.build_consensus(), rows)
    text = commentary(snapshot)
    print(f"Salvato {save(snapshot, text)}")
    print(text or "(commento non disponibile: manca o non funziona ANTHROPIC_API_KEY)")


if __name__ == "__main__":
    main()
