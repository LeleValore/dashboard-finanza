#!/usr/bin/env python3
"""
Rischio da eventi (punto 2.6): dati macro ad alto impatto in arrivo e date dei conti
trimestrali delle aziende seguite.

Il giorno dei conti un titolo può aprire con un salto che supera lo stop. Le date
arrivano dal calendario di Yahoo Finance e si accumulano in events/earnings.csv, così
dopo ogni trimestre si sa anche quanto si è mosso il titolo intorno ai conti.
"""

from __future__ import annotations

import datetime
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

import market_history

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)
EARNINGS_FILE = DATA_DIR / "events" / "earnings.csv"
CALENDAR_DIR = DATA_DIR / "calendar"
MAX_WORKERS = 4
MACRO_COUNTRIES = {"USD", "EUR"}
MACRO_DAYS = 3
EARNINGS_DAYS = 21


def _earnings_date(ticker: str) -> datetime.date | None:
    try:
        dates = yf.Ticker(ticker).calendar.get("Earnings Date") or []
    except Exception:
        return None
    return min(dates) if dates else None


def update_earnings(tickers: list[str]) -> int:
    """Aggiorna le date dei conti. Ritorna per quante aziende c'è una data."""
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        found = dict(zip(tickers, executor.map(_earnings_date, tickers)))
    today = datetime.date.today().isoformat()
    rows = [{"ticker": t, "date": d.isoformat(), "first_seen": today} for t, d in found.items() if d]
    history = pd.read_csv(EARNINGS_FILE, dtype=str) if EARNINGS_FILE.exists() else pd.DataFrame(columns=["ticker", "date", "first_seen"])
    merged = pd.concat([history, pd.DataFrame(rows, columns=history.columns)])
    merged = merged.sort_values("first_seen").drop_duplicates(["ticker", "date"], keep="first")
    EARNINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    merged.sort_values(["ticker", "date"]).to_csv(EARNINGS_FILE, index=False)
    return len(rows)


def _earnings_history() -> pd.DataFrame:
    if not EARNINGS_FILE.exists():
        return pd.DataFrame(columns=["ticker", "date"])
    return pd.read_csv(EARNINGS_FILE, dtype=str)


def _reaction(ticker: str, date: str) -> float | None:
    """Movimento dalla chiusura prima dei conti a quella del giorno dopo: copre sia i conti
    pubblicati prima dell'apertura sia quelli dopo la chiusura."""
    path = market_history.PRICES_DIR / market_history._ticker_filename(ticker)
    if not path.exists():
        return None
    close = pd.read_csv(path, index_col="Date", parse_dates=True)["Close"].dropna()
    day = pd.Timestamp(date)
    before, after = close.loc[:day - pd.Timedelta(days=1)], close.loc[day + pd.Timedelta(days=1):]
    if before.empty or len(after) < 1:
        return None
    return float(after.iloc[0] / before.iloc[-1] - 1)


def upcoming_earnings(days: int = EARNINGS_DAYS, tickers: set[str] | None = None) -> list[dict]:
    """Conti nei prossimi days giorni, con la reazione all'ultima trimestrale se nota."""
    history = _earnings_history()
    today = datetime.date.today().isoformat()
    limit = (datetime.date.today() + datetime.timedelta(days=days)).isoformat()
    results = []
    for ticker, group in history.groupby("ticker"):
        if tickers is not None and ticker not in tickers:
            continue
        future = group[(group["date"] >= today) & (group["date"] <= limit)]
        if future.empty:
            continue
        past = group[group["date"] < today]
        last = _reaction(ticker, past["date"].max()) if not past.empty else None
        results.append({"ticker": ticker, "date": future["date"].min(), "last_reaction": last})
    return sorted(results, key=lambda row: row["date"])


def next_earnings(ticker: str) -> str | None:
    history = _earnings_history()
    future = history[(history["ticker"] == ticker) & (history["date"] >= datetime.date.today().isoformat())]
    return future["date"].min() if not future.empty else None


def upcoming_macro(days: int = MACRO_DAYS) -> list[dict]:
    """Dati macro ad alto impatto su dollaro ed euro nei prossimi days giorni, dal
    calendario salvato oggi."""
    files = sorted(CALENDAR_DIR.glob("*.json"))
    if not files:
        return []
    events = json.loads(files[-1].read_text(encoding="utf-8"))
    rome = ZoneInfo("Europe/Rome")
    now = datetime.datetime.now(rome)
    results = []
    for event in events:
        if event.get("impact") != "High" or event.get("country") not in MACRO_COUNTRIES:
            continue
        try:
            when = datetime.datetime.fromisoformat(event["date"]).astimezone(rome)
        except (KeyError, ValueError):
            continue
        if now <= when <= now + datetime.timedelta(days=days):
            results.append({"when": when, "country": event["country"], "title": event.get("title", "")})
    return sorted(results, key=lambda row: row["when"])
