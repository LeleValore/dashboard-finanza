#!/usr/bin/env python3
"""
Aziende di qualità: per circa 600 aziende di tutti i settori (S&P 500, Euro Stoxx 50 e
FTSE MIB, elenco in universe.csv) controlla se fanno utili trimestre dopo trimestre e
quanto costano rispetto alle altre del loro settore.

Per ogni azienda:
- trimestri in utile di fila: quanti degli ultimi trimestri pubblicati (Yahoo ne dà di
  solito 5) hanno chiuso con utile netto positivo, partendo dal più recente;
- crescita dell'utile: ultimo trimestre contro lo stesso trimestre dell'anno prima;
- sorprese positive di fila: trimestri consecutivi con utile per azione sopra le stime;
- valutazione: rapporto prezzo/utili (P/E) confrontato con le aziende dello stesso
  settore; il terzo più caro è «costosa», quello in mezzo «media», il più economico
  «bassa». Chi è in perdita non ha un P/E e resta «non valutabile»;
- trend: prezzo sopra o sotto la media a 200 giorni, e rendimento a 6 mesi;
- link al grafico su TradingView.

Livello di qualità:
- «alta»: utile positivo in almeno QUALITY_STREAK trimestri di fila, utile in crescita
  sull'anno e utile per azione sopra le stime degli analisti negli ultimi QUALITY_STREAK
  trimestri di fila (le «sorprese positive» che TradingView mostra nella scheda utili);
- «buona»: utile positivo di fila e in crescita sull'anno, senza la serie di sorprese;
- «no»: tutto il resto. Tra le grandi aziende quasi tutte fanno utili, per questo
  l'utile positivo da solo non basta a distinguere.
Attenzione:
questo filtro non si può verificare sul passato con dati gratuiti (servirebbero i
bilanci storici come erano noti allora), quindi le idee che ne nascono sono «da
studiare» e vengono misurate dopo, come tutte le altre (ideas.py).

I bilanci cambiano solo ogni tre mesi: si riscaricano quando hanno più di
REFRESH_DAYS giorni (fundamentals.json), al massimo MAX_REFRESH aziende per volta, perché
Yahoo blocca chi fa troppe richieste insieme. I prezzi ogni giorno, a gruppi.

Uso:
    python3 quality.py        # aggiorna e mostra le aziende di qualità per gruppo
"""

from __future__ import annotations

import csv
import datetime
import json
import math
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import yfinance as yf

BASE_DIR = Path(__file__).parent
DATA_DIR = Path(os.environ.get("DATA_DIR") or BASE_DIR)
UNIVERSE_FILE = BASE_DIR / "universe.csv"
QUALITY_DIR = DATA_DIR / "quality"
FUNDAMENTALS_FILE = QUALITY_DIR / "fundamentals.json"

QUALITY_STREAK = 4
REFRESH_DAYS = 7
MAX_REFRESH = 150
MAX_WORKERS = 4
PRICE_CHUNK = 50
PRICE_PAUSE = 2.0
RETRY_PAUSE = 30.0
GROWTH_CAP = 1.0
TREND_DAYS = 200
MOMENTUM_DAYS = 126
MIN_SECTOR = 6
VALUATION_GROUPS = ("bassa", "media", "costosa")
MISSING_GROUP = "non valutabile"

SECTORS_IT = {
    "Technology": "Tecnologia", "Healthcare": "Salute", "Financial Services": "Finanza",
    "Consumer Cyclical": "Consumi ciclici", "Consumer Defensive": "Consumi di base", "Industrials": "Industria",
    "Energy": "Energia", "Utilities": "Servizi pubblici", "Real Estate": "Immobiliare",
    "Basic Materials": "Materie prime", "Communication Services": "Comunicazioni",
}

# borsa di TradingView per il suffisso Yahoo del ticker
TRADINGVIEW_EXCHANGES = {
    "MI": "MIL", "DE": "XETR", "PA": "EURONEXT", "AS": "EURONEXT", "BR": "EURONEXT", "LS": "EURONEXT",
    "MC": "BME", "HE": "OMXHEX", "SW": "SIX", "L": "LSE", "T": "TSE", "VI": "VIE", "IR": "EURONEXT",
}


# ----------------------------------------------------------------------
# elenco, link e dati
# ----------------------------------------------------------------------

def load_universe() -> dict[str, dict]:
    with UNIVERSE_FILE.open(newline="", encoding="utf-8") as handle:
        return {row["ticker"]: row for row in csv.DictReader(handle)}


def tradingview_url(ticker: str) -> str:
    """Link al grafico su TradingView, con la borsa giusta per i titoli europei."""
    if ticker.endswith("-USD"):
        return f"https://www.tradingview.com/chart/?symbol=BITSTAMP:{ticker.replace('-', '')}"
    if "." in ticker:
        symbol, suffix = ticker.rsplit(".", 1)
        exchange = TRADINGVIEW_EXCHANGES.get(suffix)
        if exchange:
            return f"https://www.tradingview.com/chart/?symbol={exchange}:{symbol.replace('-', '_')}"
    return f"https://www.tradingview.com/chart/?symbol={ticker.replace('-', '.')}"


def _clean(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) or math.isinf(number) else number


def beat_streak(surprises: list[float | None]) -> int:
    """Trimestri di fila, dal più recente, con utile per azione sopra le stime."""
    streak = 0
    for value in surprises:
        if value is None or value <= 0:
            break
        streak += 1
    return streak


def quality_level(streak: int, growth: float | None, beats: int) -> str:
    if streak < QUALITY_STREAK or growth is None or growth <= 0:
        return "no"
    return "alta" if beats >= QUALITY_STREAK else "buona"


def earnings_metrics(net_income: list[float | None]) -> dict:
    """net_income dal trimestre più recente al più vecchio. Trimestri in utile di fila e
    crescita dell'ultimo trimestre sullo stesso dell'anno prima."""
    values = [v for v in net_income if v is not None]
    streak = 0
    for value in values:
        if value <= 0:
            break
        streak += 1
    growth = None
    if len(values) >= 5 and values[4] > 0:
        growth = values[0] / values[4] - 1
    return {"quarters": len(values), "streak": streak, "yoy_growth": growth,
            "last_income": values[0] if values else None}


def _fetch_one(ticker: str) -> dict | None:
    try:
        stock = yf.Ticker(ticker)
        statement = stock.quarterly_income_stmt
        income = []
        if statement is not None and not statement.empty and "Net Income" in statement.index:
            row = statement.loc["Net Income"].sort_index(ascending=False)
            income = [_clean(v) for v in row.values]
        surprises = []
        try:
            history = stock.get_earnings_history()
            if history is not None and not history.empty and "surprisePercent" in history:
                surprises = [_clean(v) for v in history.sort_index(ascending=False)["surprisePercent"].values]
        except Exception:
            pass  # senza le stime l'azienda può essere al massimo di qualità «buona»
        info = stock.info or {}
        return {
            "fetched": datetime.date.today().isoformat(),
            "net_income": income,
            "surprises": surprises,
            "pe": _clean(info.get("trailingPE")),
            "forward_pe": _clean(info.get("forwardPE")),
            "sector": info.get("sector"),
            "market_cap": _clean(info.get("marketCap")),
            "currency": info.get("currency"),
            "long_name": info.get("shortName"),
        }
    except Exception as exc:
        print(f"⚠️  bilanci non disponibili per {ticker} ({type(exc).__name__})")
        return None


def update_fundamentals(tickers: list[str]) -> dict[str, dict]:
    """Riscarica i bilanci più vecchi di REFRESH_DAYS giorni; se Yahoo non risponde si
    tengono quelli già salvati (meglio un dato di qualche giorno che nessun dato)."""
    cache = json.loads(FUNDAMENTALS_FILE.read_text(encoding="utf-8")) if FUNDAMENTALS_FILE.exists() else {}
    cutoff = (datetime.date.today() - datetime.timedelta(days=REFRESH_DAYS)).isoformat()
    stale = sorted((t for t in tickers if cache.get(t, {}).get("fetched", "") < cutoff),
                   key=lambda t: cache.get(t, {}).get("fetched", ""))[:MAX_REFRESH]
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        for ticker, data in zip(stale, executor.map(_fetch_one, stale)):
            if data and (data["net_income"] or data["pe"] is not None):
                cache[ticker] = data
    QUALITY_DIR.mkdir(parents=True, exist_ok=True)
    FUNDAMENTALS_FILE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return cache


def _download_closes(tickers: list[str]) -> pd.DataFrame:
    frame = yf.download(tickers, period="14mo", interval="1d", auto_adjust=True, progress=False,
                        group_by="column", threads=False)
    if frame is None or frame.empty:
        return pd.DataFrame()
    closes = frame["Close"]
    return closes.to_frame(tickers[0]) if isinstance(closes, pd.Series) else closes


def price_signals(tickers: list[str]) -> dict[str, dict]:
    """Trend e rendimento a 6 mesi, scaricando a gruppi di PRICE_CHUNK con una pausa;
    chi manca viene riprovato una volta dopo RETRY_PAUSE secondi."""
    closes: dict[str, pd.Series] = {}

    def fetch(group: list[str]) -> None:
        for start in range(0, len(group), PRICE_CHUNK):
            chunk = group[start:start + PRICE_CHUNK]
            try:
                frame = _download_closes(chunk)
            except Exception as exc:
                print(f"⚠️  prezzi non scaricati per un gruppo ({type(exc).__name__})")
                frame = pd.DataFrame()
            for ticker in chunk:
                if ticker in frame and frame[ticker].notna().sum() > TREND_DAYS:
                    closes[ticker] = frame[ticker].dropna()
            time.sleep(PRICE_PAUSE)

    fetch(tickers)
    missing = [t for t in tickers if t not in closes]
    if missing:
        time.sleep(RETRY_PAUSE)
        fetch(missing)
    signals = {}
    for ticker, close in closes.items():
        signals[ticker] = {
            "price": float(close.iloc[-1]),
            "above_trend": bool(close.iloc[-1] > close.iloc[-TREND_DAYS:].mean()),
            "momentum_6m": float(close.iloc[-1] / close.iloc[-MOMENTUM_DAYS - 1] - 1),
        }
    return signals


# ----------------------------------------------------------------------
# tabella e gruppi
# ----------------------------------------------------------------------

def valuation_groups(rows: list[dict]) -> None:
    """Gruppo di valutazione per terzi del P/E nel settore (o in tutto l'elenco se il
    settore ha meno di MIN_SECTOR aziende con un P/E)."""
    valued = [r for r in rows if r["pe"] is not None and r["pe"] > 0]
    by_sector: dict[str, list[dict]] = {}
    for row in valued:
        by_sector.setdefault(row["sector"] or "", []).append(row)
    for row in rows:
        if row["pe"] is None or row["pe"] <= 0:
            row["valuation"] = MISSING_GROUP
            continue
        peers = by_sector.get(row["sector"] or "", [])
        if len(peers) < MIN_SECTOR:
            peers = valued
        share = sum(1 for p in peers if p["pe"] < row["pe"]) / len(peers)
        row["valuation"] = VALUATION_GROUPS[min(int(share * 3), 2)]
        row["sector_pe_rank"] = round(share, 3)


def build_table(universe: dict[str, dict], fundamentals: dict[str, dict], prices: dict[str, dict]) -> list[dict]:
    rows = []
    for ticker, base in universe.items():
        data = fundamentals.get(ticker)
        if not data:
            continue
        metrics = earnings_metrics(data["net_income"])
        beats = beat_streak(data.get("surprises") or [])
        level = quality_level(metrics["streak"], metrics["yoy_growth"], beats)
        signal = prices.get(ticker, {})
        rows.append({
            "ticker": ticker, "name": base["name"], "index": base["index"],
            "sector": SECTORS_IT.get(data.get("sector"), data.get("sector") or "Altro"),
            "currency": data.get("currency"), "market_cap": data.get("market_cap"),
            "pe": data.get("pe"), "forward_pe": data.get("forward_pe"),
            **metrics,
            "beats": beats, "quality_level": level, "quality": level != "no",
            "price": signal.get("price"), "above_trend": signal.get("above_trend"),
            "momentum_6m": signal.get("momentum_6m"),
            "tradingview": tradingview_url(ticker),
        })
    valuation_groups(rows)
    return rows


def update() -> list[dict]:
    """Aggiorna bilanci e prezzi e salva la tabella del giorno in quality/."""
    universe = load_universe()
    tickers = list(universe)
    fundamentals = update_fundamentals(tickers)
    try:
        prices = price_signals(tickers)
    except Exception as exc:
        print(f"⚠️  prezzi delle aziende non scaricati ({type(exc).__name__}: {exc})")
        prices = {}
    rows = build_table(universe, fundamentals, prices)
    if rows:
        QUALITY_DIR.mkdir(parents=True, exist_ok=True)
        path = QUALITY_DIR / f"{datetime.date.today().isoformat()}.csv"
        fields = list(rows[0])
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
    return rows


def latest() -> list[dict]:
    """La tabella più recente, con i numeri già convertiti."""
    files = sorted(QUALITY_DIR.glob("????-??-??.csv"))
    if not files:
        return []
    with files[-1].open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        for key in ("pe", "forward_pe", "yoy_growth", "price", "momentum_6m", "market_cap", "last_income"):
            row[key] = _clean(row.get(key))
        for key in ("quarters", "streak", "beats"):
            row[key] = int(row[key]) if row.get(key) not in (None, "") else 0
        row["quality"] = row.get("quality") == "True"
        row["above_trend"] = {"True": True, "False": False}.get(row.get("above_trend"))
    return rows


def candidates(rows: list[dict], group: str) -> list[dict]:
    """Aziende di qualità e in trend di un gruppo di valutazione, dalle più forti: prima
    il livello di qualità, poi le sorprese di fila, poi la crescita dell'utile (fino a
    +100%: oltre di solito è un anno prima quasi a zero) e il rendimento a 6 mesi."""
    chosen = [r for r in rows if r["quality"] and r["above_trend"] and r["valuation"] == group]
    return sorted(chosen, key=lambda r: (r["quality_level"] == "alta", r["beats"],
                                         min(r["yoy_growth"] or 0, GROWTH_CAP), r["momentum_6m"] or 0),
                  reverse=True)


def main() -> None:
    rows = update()
    levels = {level: sum(r["quality_level"] == level for r in rows) for level in ("alta", "buona", "no")}
    print(f"{len(rows)} aziende; qualità alta {levels['alta']}, buona {levels['buona']}, no {levels['no']}; "
          f"con prezzi {sum(r['price'] is not None for r in rows)}")
    for group in VALUATION_GROUPS:
        chosen = candidates(rows, group)
        print(f"\nValutazione {group}: {len(chosen)} di qualità e sopra la media a 200 giorni")
        for r in chosen[:8]:
            growth = "–" if r["yoy_growth"] is None else f"{r['yoy_growth']:+.0%}"
            print(f"  {r['ticker']:9} {r['name'][:30]:30} {r['sector'][:16]:16} P/E {r['pe']:.1f}  qualità {r['quality_level']}, "
                  f"{r['streak']} trim. in utile, {r['beats']} sopra le stime, utile sull'anno {growth}, 6 mesi {r['momentum_6m']:+.0%}")


if __name__ == "__main__":
    main()
