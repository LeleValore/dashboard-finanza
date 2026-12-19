#!/usr/bin/env python3
"""
Assistente all'investimento: le idee da guardare, mandate nel gruppo Telegram e
mostrate nella pagina «Dove investire». Non gestisce soldi e non inserisce ordini:
segnala, spiega e propone un piano; la decisione resta sempre di chi legge.

Le idee vengono solo dalle regole del piano che hanno superato le verifiche del
progetto (fasi 2-4):
- azioni (medio termine): una volta al mese, come nel backtest, le GROWTH_PICKS aziende
  più forti della classifica di crescita (punteggio su ricavi, utili, margini e
  momentum, sopra la media a 200 giorni), tenendo quelle già scelte finché restano tra
  le prime GROWTH_KEEP; le nuove arrivano come idee, quelle tolte come uscite;
- BTC (breve termine): passa sopra o sotto la media a 200 giorni, controllato una
  volta a settimana come nel backtest;
- aziende di qualità (da studiare, non verificate sul passato): una volta al mese le
  migliori QUALITY_PICKS tra quelle con utili positivi e in crescita, sopra le stime per
  4 trimestri di fila, sopra la media a 200 giorni e con valutazione bassa o media nel
  loro settore (quality.py); vengono misurate come le altre;
- piano del mese (lungo termine): come dividere una cifra tra ETF, azioni e BTC, con
  la parte azionaria ridotta dal regime di mercato; con cifre piccole si usano meno
  strumenti, perché le commissioni pesano.

Ogni segnalazione viene registrata in ideas/log.csv con il prezzo del giorno, e dopo
1 e 3 mesi si misura com'è andata contro il suo confronto (scorecard()). È l'unico modo
onesto di sapere se le segnalazioni aiutano: le regole hanno un vantaggio piccolo nei
backtest e nessuna prevede il prezzo con certezza.

Uso:
    python3 ideas.py        # mostra le idee di oggi e la scorecard, senza inviarle
"""

from __future__ import annotations

import csv
import datetime
import html
import json
import os
from pathlib import Path

import pandas as pd

import journal
import market_history
import quality
import risk_rules

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)
IDEAS_DIR = DATA_DIR / "ideas"
LOG_FILE = IDEAS_DIR / "log.csv"
STATE_FILE = IDEAS_DIR / "state.json"
GROWTH_DIR = DATA_DIR / "growth"
LOG_FIELDS = ["id", "date", "kind", "action", "ticker", "name", "price", "benchmark", "benchmark_price"]

GROWTH_PICKS = 5
GROWTH_KEEP = 10
TREND_DAYS = 200
BTC = "BTC-USD"
STOCK_BENCHMARK = "QQQ"
EXAMPLE_CAPITALS = (2_000, 20_000)
PLAN_AMOUNTS = (500, 5_000, 50_000)
REGIME_SCALE = {"risk-on": 1.0, "neutrale": 0.75, "risk-off": 0.5}
SCORE_DAYS = {"1 mese": 21, "3 mesi": 63}
QUALITY_PICKS = {"bassa": 3, "media": 2}

PROFILE = risk_rules.PROFILE
ALLOCATION = PROFILE["allocation"]
COMMISSION = PROFILE["costs"]["commission_eur"]
# sotto questo importo la commissione supera l'1% dell'ordine: meglio non frazionare
MIN_ORDER = COMMISSION / 0.01
CORE = {"VWCE.DE": ("Azionario globale (VWCE)", 0.60), "EUNH.DE": ("Titoli di Stato euro (EUNH)", 0.25),
        "4GLD.DE": ("Oro (Xetra-Gold)", 0.15)}
CORE_EQUITY = "VWCE.DE"
GROWTH_FALLBACK = ("SXRV.DE", "Nasdaq 100 (SXRV)")


# ----------------------------------------------------------------------
# dati
# ----------------------------------------------------------------------

def _close(ticker: str) -> pd.Series | None:
    path = market_history.PRICES_DIR / market_history._ticker_filename(ticker)
    if not path.exists():
        return None
    close = pd.read_csv(path, index_col="Date", parse_dates=True)["Close"].dropna()
    return close if len(close) else None


def above_trend(ticker: str) -> bool | None:
    close = _close(ticker)
    if close is None or len(close) < TREND_DAYS:
        return None
    return bool(close.iloc[-1] > close.rolling(TREND_DAYS).mean().iloc[-1])


def _growth_snapshots() -> tuple[list[dict], list[dict]]:
    """Classifica di crescita di oggi e del giorno precedente (archivio growth/)."""
    files = sorted(GROWTH_DIR.glob("????-??-??.csv"))

    def read(path: Path) -> list[dict]:
        with path.open(newline="", encoding="utf-8") as handle:
            return list(csv.DictReader(handle))

    today = read(files[-1]) if files else []
    previous = read(files[-2]) if len(files) > 1 else []
    return today, previous


def _picks(rows: list[dict], limit: int) -> list[dict]:
    return [r for r in rows if str(r.get("strong_growth")) == "True"][:limit]


def _load_state() -> dict:
    return json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}


def _save_state(state: dict) -> None:
    IDEAS_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def _log(idea: dict) -> None:
    IDEAS_DIR.mkdir(parents=True, exist_ok=True)
    new_file = not LOG_FILE.exists()
    with LOG_FILE.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=LOG_FIELDS)
        if new_file:
            writer.writeheader()
        writer.writerow({k: idea.get(k) for k in LOG_FIELDS})


def logged_tickers() -> set[str]:
    """Titoli segnalati e loro confronti: servono i prezzi storici per misurare le idee."""
    if not LOG_FILE.exists():
        return set()
    with LOG_FILE.open(newline="", encoding="utf-8") as handle:
        return {t for row in csv.DictReader(handle) for t in (row["ticker"], row["benchmark"]) if t}


def logged_ids() -> set[str]:
    if not LOG_FILE.exists():
        return set()
    with LOG_FILE.open(newline="", encoding="utf-8") as handle:
        return {row["id"] for row in csv.DictReader(handle)}


# ----------------------------------------------------------------------
# piano per una cifra
# ----------------------------------------------------------------------

def allocation(amount: float, regime_name: str | None, growth: list[dict], btc_above: bool | None) -> list[dict]:
    """Come dividere amount euro secondo il piano 70/20/10. Con cifre piccole si
    raggruppa: le azioni diventano un ETF sul Nasdaq 100, si tolgono le parti sotto
    MIN_ORDER (la commissione supererebbe l'1%) e quello che avanza va sull'azionario
    globale. La parte tolta dal regime o da BTC sotto la media resta in liquidità."""
    scale = REGIME_SCALE.get(regime_name or "risk-on", 1.0)
    lines: list[dict] = []
    core_amount = amount * ALLOCATION["lungo"]
    for ticker, (name, weight) in CORE.items():
        value = core_amount * weight * (scale if ticker == CORE_EQUITY else 1.0)
        lines.append({"ticker": ticker, "name": name, "amount": value, "part": "lungo"})
    if scale < 1:
        lines.append({"ticker": "LIQUIDITA", "name": "Liquidità (conto deposito o BOT): regime di mercato teso",
                      "amount": core_amount * CORE[CORE_EQUITY][1] * (1 - scale), "part": "lungo"})
    growth_amount = amount * ALLOCATION["medio"]
    picks = growth[:GROWTH_PICKS]
    if picks and growth_amount / len(picks) >= MIN_ORDER:
        for row in picks:
            lines.append({"ticker": row["ticker"], "name": row["name"], "amount": growth_amount / len(picks),
                          "part": "medio"})
    else:
        lines.append({"ticker": GROWTH_FALLBACK[0], "name": GROWTH_FALLBACK[1], "amount": growth_amount, "part": "medio"})
    crypto_amount = amount * ALLOCATION["breve"]
    if btc_above:
        lines.append({"ticker": BTC, "name": "Bitcoin", "amount": crypto_amount, "part": "breve"})
    else:
        lines.append({"ticker": "LIQUIDITA_BTC", "name": "Liquidità: Bitcoin sotto la media a 200 giorni",
                      "amount": crypto_amount, "part": "breve"})
    # parti troppo piccole: si spostano sull'azionario globale (o sulla liquidità se è lei)
    kept, moved = [], 0.0
    for line in lines:
        is_cash = line["ticker"].startswith("LIQUIDITA")
        if not is_cash and line["ticker"] != CORE_EQUITY and line["amount"] < MIN_ORDER:
            moved += line["amount"]
        else:
            kept.append(line)
    if moved:
        target = next((l for l in kept if l["ticker"] == CORE_EQUITY), None)
        if target is None:
            kept.append({"ticker": CORE_EQUITY, "name": CORE[CORE_EQUITY][0], "amount": 0.0, "part": "lungo"})
            target = kept[-1]
        target["amount"] += moved
    for line in kept:
        line["amount"] = round(line["amount"], 2)
        line["orders_cost"] = 0.0 if line["ticker"].startswith("LIQUIDITA") else COMMISSION
    return [l for l in kept if l["amount"] > 0]


# ----------------------------------------------------------------------
# idee del giorno
# ----------------------------------------------------------------------

def _sizes(ticker: str, horizon: str) -> dict | None:
    plan = journal.suggestion(ticker, horizon)
    if plan is None:
        return None
    sizes = {capital: risk_rules.max_amount(capital, plan["price"], plan["stop"], horizon)
             for capital in EXAMPLE_CAPITALS}
    return {**plan, "sizes": sizes}


def stock_ideas(today_rows: list[dict], state: dict, month: str) -> list[dict]:
    """Una volta al mese, come la regola verificata nel backtest: si tengono le aziende
    della lista ancora tra le prime GROWTH_KEEP e si completa fino a GROWTH_PICKS con le
    migliori. Le nuove sono idee «da guardare», quelle tolte sono «uscite». Durante il
    mese niente segnali sulle azioni: entrate e uscite di pochi giorni sono rumore."""
    if state.get("growth_month") == month:
        return []
    candidates = _picks(today_rows, GROWTH_KEEP)
    if not candidates:
        # una classifica vuota è quasi sempre un guasto dei dati: si riprova domani
        return []
    previous = state.get("growth_list")
    keep_zone = {r["ticker"] for r in candidates}
    selected = [t for t in (previous or []) if t in keep_zone]
    for row in candidates:
        if len(selected) >= GROWTH_PICKS:
            break
        if row["ticker"] not in selected:
            selected.append(row["ticker"])
    state["growth_month"], state["growth_list"] = month, selected
    if previous is None:
        return []  # primo mese: la lista parte da qui, senza segnalare tutto come nuovo
    by_ticker = {r["ticker"]: r for r in today_rows}
    ranked = [r["ticker"] for r in candidates]
    ideas = []
    for ticker in selected:
        if ticker in previous:
            continue
        row = by_ticker[ticker]
        ideas.append({"kind": "azione", "action": "da guardare", "ticker": ticker, "name": row["name"],
                      "rank": ranked.index(ticker) + 1, "score": float(row["score"]),
                      "momentum": float(row["momentum_6m"]), "theme": row.get("theme", ""),
                      "currency": row.get("currency") or "", "benchmark": STOCK_BENCHMARK})
    for ticker in previous:
        if ticker in selected:
            continue
        row = by_ticker.get(ticker, {"name": ticker})
        reason = ("è scesa sotto la media a 200 giorni" if str(row.get("above_trend")) == "False"
                  else f"è uscita dalle prime {GROWTH_KEEP} della classifica")
        ideas.append({"kind": "azione", "action": "uscita", "ticker": ticker, "name": row["name"],
                      "reason": reason, "benchmark": STOCK_BENCHMARK})
    return ideas


def btc_idea(state: dict, week: str) -> list[dict]:
    """Una volta a settimana: BTC ha cambiato lato rispetto alla media a 200 giorni?"""
    if state.get("btc_week") == week:
        return []
    above = above_trend(BTC)
    previous = state.get("btc_above")
    state["btc_week"], state["btc_above"] = week, above
    if above is None or previous is None or above == previous:
        return []
    return [{"kind": "btc", "action": "da guardare" if above else "uscita", "ticker": BTC, "name": "Bitcoin",
             "currency": "USD", "benchmark": BTC}]


def quality_benchmark(ticker: str) -> str:
    if ticker.endswith(".MI"):
        return "FTSEMIB.MI"
    return "^STOXX50E" if "." in ticker else "SPY"


def quality_ideas(rows: list[dict], state: dict, month: str) -> list[dict]:
    """Una volta al mese: le aziende di qualità alta più forti a valutazione bassa e media,
    al massimo una per settore."""
    if state.get("quality_month") == month or not rows:
        return []
    found, sectors = [], set()
    for group, count in QUALITY_PICKS.items():
        picked = 0
        for row in [r for r in quality.candidates(rows, group) if r["quality_level"] == "alta"]:
            # al massimo un'azienda per settore: tre raffinerie sono una sola scommessa sul petrolio
            if picked >= count or row["sector"] in sectors:
                continue
            sectors.add(row["sector"])
            picked += 1
            found.append({"kind": "qualità", "action": "da guardare", "ticker": row["ticker"], "name": row["name"],
                          "sector": row["sector"], "valuation": group, "pe": row["pe"], "beats": row["beats"],
                          "streak": row["streak"], "yoy_growth": row["yoy_growth"], "momentum": row["momentum_6m"],
                          "currency": row.get("currency") or "", "benchmark": quality_benchmark(row["ticker"])})
    state["quality_month"] = month
    return found


def daily_ideas(today: datetime.date | None = None, record: bool = True) -> list[dict]:
    """Le idee nuove di oggi, con piano e importi. Con record le registra nel log."""
    today = today or datetime.date.today()
    state = _load_state()
    today_rows, _ = _growth_snapshots()
    month = today.strftime("%Y-%m")
    ideas = (stock_ideas(today_rows, state, month) + btc_idea(state, today.strftime("%G-W%V"))
             + quality_ideas(quality.latest(), state, month))
    known = logged_ids()
    result = []
    for idea in ideas:
        idea["id"] = f"{today.isoformat()}:{idea['kind']}:{idea['action']}:{idea['ticker']}"
        if idea["id"] in known:
            continue
        idea["date"] = today.isoformat()
        horizon = "breve" if idea["kind"] == "btc" else "medio"
        plan = _sizes(idea["ticker"], horizon) if idea["action"] == "da guardare" and idea["kind"] != "qualità" else None
        if plan:
            price = plan["price"]
        elif idea["kind"] == "qualità":
            row = next((r for r in quality.latest() if r["ticker"] == idea["ticker"]), {})
            price = row.get("price")
        else:
            close = _close(idea["ticker"])
            price = float(close.iloc[-1]) if close is not None else None
        bench = _close(idea["benchmark"])
        idea.update(plan=plan, horizon=horizon, price=price,
                    benchmark_price=float(bench.iloc[-1]) if bench is not None else None)
        if record and price is not None:
            _log(idea)
        result.append(idea)
    if record:
        _save_state(state)
        _save_day(today, result)
    return result


def _day_file(day: datetime.date) -> Path:
    return IDEAS_DIR / f"{day.isoformat()}.json"


def _save_day(day: datetime.date, new: list[dict]) -> None:
    """Le idee del giorno con piano e importi, per Telegram e per il report. Se si
    rilancia nello stesso giorno si aggiungono a quelle già salvate."""
    if not new:
        return
    path = _day_file(day)
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    IDEAS_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(saved + new, indent=1, ensure_ascii=False), encoding="utf-8")


def load_day(day: datetime.date | None = None) -> list[dict]:
    path = _day_file(day or datetime.date.today())
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def recent(days: int = 45) -> list[dict]:
    """Le idee degli ultimi giorni, dalla più recente."""
    cutoff = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    found = []
    for path in sorted(IDEAS_DIR.glob("????-??-??.json"), reverse=True):
        if path.stem < cutoff:
            break
        found += json.loads(path.read_text(encoding="utf-8"))
    return found


def current_picks() -> list[dict]:
    """Le aziende scelte dal piano questo mese, con i dati della classifica di oggi."""
    rows, _ = _growth_snapshots()
    chosen = _load_state().get("growth_list") or [r["ticker"] for r in _picks(rows, GROWTH_PICKS)]
    by_ticker = {r["ticker"]: r for r in rows}
    return [by_ticker[t] for t in chosen if t in by_ticker]


# ----------------------------------------------------------------------
# com'è andata: le segnalazioni passate contro il loro confronto
# ----------------------------------------------------------------------

def scorecard() -> dict:
    """Per ogni segnalazione «da guardare» con abbastanza storia: rendimento dopo 1 e 3
    mesi di borsa e lo stesso periodo del confronto (Nasdaq 100 per le azioni; per BTC
    il confronto è restare in liquidità, cioè zero)."""
    if not LOG_FILE.exists():
        return {"ideas": 0, "horizons": {}}
    with LOG_FILE.open(newline="", encoding="utf-8") as handle:
        rows = [r for r in csv.DictReader(handle) if r["action"] == "da guardare"]
    closes: dict[str, pd.Series | None] = {}
    result = {"ideas": len(rows), "horizons": {}}
    for label, days in SCORE_DAYS.items():
        outcomes = []
        for row in rows:
            for ticker in {row["ticker"], row["benchmark"]}:
                if ticker not in closes:
                    closes[ticker] = _close(ticker)
            close, bench = closes[row["ticker"]], closes[row["benchmark"]]
            if close is None:
                continue
            after = close.loc[row["date"]:]
            if len(after) <= days:
                continue
            ret = float(after.iloc[days] / float(row["price"]) - 1)
            if row["benchmark"] == row["ticker"]:
                bench_ret = 0.0
            elif bench is not None and len(bench.loc[row["date"]:]) > days:
                bench_after = bench.loc[row["date"]:]
                bench_ret = float(bench_after.iloc[days] / float(row["benchmark_price"]) - 1)
            else:
                continue
            outcomes.append({"ticker": row["ticker"], "date": row["date"], "return": ret, "excess": ret - bench_ret})
        if outcomes:
            result["horizons"][label] = {
                "count": len(outcomes),
                "avg_return": sum(o["return"] for o in outcomes) / len(outcomes),
                "avg_excess": sum(o["excess"] for o in outcomes) / len(outcomes),
                "beat_share": sum(o["excess"] > 0 for o in outcomes) / len(outcomes),
                "positive_share": sum(o["return"] > 0 for o in outcomes) / len(outcomes),
            }
    return result


def scorecard_text(card: dict) -> str:
    if not card["horizons"]:
        return f"Segnalazioni registrate: {card['ideas']}. I primi risultati arrivano un mese dopo la prima."
    lines = [f"Segnalazioni registrate: {card['ideas']}."]
    for label, h in card["horizons"].items():
        lines.append(f"Dopo {label} ({h['count']} idee): in media {h['avg_return']:+.1%}, "
                     f"{h['avg_excess']:+.1%} rispetto al confronto; hanno battuto il confronto "
                     f"{h['beat_share']:.0%} delle volte.")
    return "\n".join(lines)


# ----------------------------------------------------------------------
# testi per Telegram
# ----------------------------------------------------------------------

def _eur(value: float) -> str:
    return f"{value:,.0f} €".replace(",", ".")


def idea_text(idea: dict, regime_name: str | None) -> str:
    name = f"<b>{html.escape(str(idea['name']))}</b> ({html.escape(idea['ticker'])})"
    if idea["action"] == "uscita":
        why = html.escape(idea.get("reason") or "è scesa sotto la media a 200 giorni")
        return (f"🚪 <b>Uscita</b>: {name} {why}.\n"
                "Per il piano non è più tra le idee da tenere: se ce l'hai, valuta di vendere o di alzare lo stop.\n"
                f'<a href="{quality.tradingview_url(idea["ticker"])}">Grafico su TradingView</a>\n'
                "Non è una certezza: decidi tu.")
    if idea["kind"] == "btc":
        why = "è tornato sopra la media a 200 giorni: la regola del piano torna a tenerlo (10% della parte a breve)."
    else:
        why = (f"alla revisione mensile è entrata tra le {GROWTH_PICKS} aziende scelte dal piano "
               f"({idea['rank']}ª in classifica, punteggio {idea['score']:.0f}/100, {idea['momentum']:+.0%} in 6 mesi, "
               f"tema {html.escape(str(idea['theme']))}), sopra la media a 200 giorni.")
    lines = [f"👀 <b>Da guardare</b>: {name}", f"Perché: {why}"]
    plan = idea.get("plan")
    if plan:
        currency = html.escape(idea.get("currency") or "")
        lines.append(f"Piano: prezzo {plan['price']:.2f} {currency}, stop {plan['stop']:.2f} ({-plan['distance']:.0%}), "
                     f"obiettivo {plan['target']:.2f} {currency}.".replace("  ", " ").replace(" ,", ","))
        if currency and currency != "EUR":
            lines.append(f"Prezzi in {currency}, sulla borsa principale del titolo: sul tuo broker potresti vederli in euro, "
                         "ma le percentuali sono le stesse.")
        sizes = ", ".join(f"con {_eur(c)} investiti in tutto al massimo {_eur(a)}" for c, a in plan["sizes"].items())
        lines.append(f"Quanto: {sizes} (a stop perderesti l'1% del totale).")
        if min(plan["sizes"].values()) < MIN_ORDER:
            lines.append(f"Con cifre piccole la commissione ({COMMISSION:.0f} € a ordine) pesa: sotto {_eur(MIN_ORDER)} "
                         "meglio un ETF sul Nasdaq 100.")
    if regime_name in ("neutrale", "risk-off"):
        lines.append(f"Mercato {regime_name}: importi più piccoli del solito, per esempio la metà.")
    lines.append(f'<a href="{quality.tradingview_url(idea["ticker"])}">Grafico su TradingView</a>')
    lines.append("Non è una certezza: è una regola con un vantaggio piccolo nei test. Decidi tu.")
    return "\n".join(lines)


def quality_text(found: list[dict]) -> str:
    """Un solo messaggio con le aziende di qualità del mese."""
    lines = ["🏢 <b>Aziende di qualità del mese</b>: utili positivi e in crescita, sopra le stime degli "
             "analisti per 4 trimestri di fila, sopra la media a 200 giorni, non care rispetto al loro settore."]
    for idea in found:
        growth = "–" if idea.get("yoy_growth") is None else (
            "oltre +100%" if idea["yoy_growth"] > 1 else f"{idea['yoy_growth']:+.0%}")
        lines.append(
            f"\n• <b>{html.escape(str(idea['name']))}</b> ({html.escape(idea['ticker'])}), {html.escape(str(idea['sector']))}: "
            f"valutazione {idea['valuation']} (P/E {idea['pe']:.0f}), utile sull'anno {growth}, "
            f"{idea['beats']} trimestri sopra le stime, {idea['momentum']:+.0%} in 6 mesi. "
            f'<a href="{quality.tradingview_url(idea["ticker"])}">Grafico</a>')
    lines.append("\nSono aziende da studiare, non segnali verificati: questo filtro non si può provare sul passato "
                 "con dati gratuiti, quindi ogni idea viene misurata nei prossimi mesi. Decidi tu.")
    return "\n".join(lines)


def monthly_plan_text(regime_name: str | None, growth: list[dict], btc_above: bool | None) -> str:
    lines = ["🗓️ <b>Piano del mese</b>: come dividere una cifra secondo il piano 70/20/10 "
             f"(regime {regime_name or 'non disponibile'})."]
    for amount in PLAN_AMOUNTS:
        parts = allocation(amount, regime_name, growth, btc_above)
        text = "; ".join(f"{html.escape(str(p['name']))} {_eur(p['amount'])}" for p in parts)
        lines.append(f"\n<b>{_eur(amount)}</b>: {text}.")
    lines.append("\nPer qualsiasi altra cifra: pagina «Dove investire» del report. Investi solo soldi che non ti "
                 "servono per almeno 5 anni, dopo un fondo per le emergenze.")
    return "\n".join(lines)


def main() -> None:
    import regime

    state = regime.current()
    regime_name = state["regime"] if state else None
    for idea in daily_ideas(record=False):
        print(idea_text(idea, regime_name), "\n")
    rows, _ = _growth_snapshots()
    print(monthly_plan_text(regime_name, _picks(rows, GROWTH_PICKS), above_trend(BTC)))
    print()
    print(scorecard_text(scorecard()))


if __name__ == "__main__":
    main()
