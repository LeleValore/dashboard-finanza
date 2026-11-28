#!/usr/bin/env python3
"""
Storico giornaliero dei prezzi per tutti i ticker seguiti, uno CSV per ticker
sotto prices/. A ogni esecuzione riscarica l'intera serie disponibile (Yahoo
rivede dividendi e split), così i modelli di previsione partono da decenni di
dati invece che dai soli giorni in cui il report è stato generato. Se un ticker
non risponde il suo CSV precedente resta intatto.
"""

from __future__ import annotations

import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import yfinance as yf

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)
PRICES_DIR = DATA_DIR / "prices"

PRICE_COLUMNS = ["Open", "High", "Low", "Close", "Adj Close", "Volume"]
MAX_WORKERS = 8
FETCH_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 2
# Un giorno è un errore dei dati se si muove più di SPIKE_MOVES volte il movimento tipico
# e il giorno dopo torna quasi al punto di partenza (resta meno di SPIKE_KEEP del salto).
SPIKE_MOVES = 8
SPIKE_KEEP = 0.3


def _ticker_filename(ticker: str) -> str:
    return re.sub(r"[^A-Za-z0-9.-]+", "_", ticker).strip("_") + ".csv"


def remove_spikes(prices: pd.Series) -> pd.Series:
    """Toglie i picchi isolati di Yahoo Finance, come l'EUR/USD a +17% l'8 dicembre 2008
    e di nuovo a posto il giorno dopo. I salti veri restano: dopo un vero shock il
    prezzo non torna indietro il giorno successivo. Da usare solo sulle valute: su azioni
    e crypto un crollo seguito da un rimbalzo è normale (marzo 2020)."""
    returns = prices.pct_change()
    typical = returns.abs().rolling(60, min_periods=20).median().shift(1)
    back = prices.shift(-1) / prices.shift(1) - 1
    spikes = (returns.abs() > SPIKE_MOVES * typical) & (back.abs() < SPIKE_KEEP * returns.abs())
    return prices.mask(spikes).ffill()


def fetch_history(ticker: str, **kwargs):
    """Scarica lo storico riprovando: con più download in parallelo la cache di
    yfinance può rispondere "database is locked" o restituire una serie vuota."""
    for attempt in range(1, FETCH_ATTEMPTS + 1):
        try:
            hist = yf.Ticker(ticker).history(**kwargs)
            if not hist.empty or attempt == FETCH_ATTEMPTS:
                return hist
        except Exception:
            if attempt == FETCH_ATTEMPTS:
                raise
        time.sleep(RETRY_DELAY_SECONDS)


def _save_one_ticker(name: str, ticker: str) -> bool:
    try:
        hist = fetch_history(ticker, period="max", auto_adjust=False)
        if hist.empty:
            print(f"⚠️  {name} ({ticker}): storico vuoto, tengo il CSV precedente")
            return False
        hist = hist[[c for c in PRICE_COLUMNS if c in hist.columns]].dropna(subset=["Close"]).round(6)
        hist.index = hist.index.strftime("%Y-%m-%d")
        hist.index.name = "Date"
        hist.to_csv(PRICES_DIR / _ticker_filename(ticker))
        return True
    except Exception as exc:
        print(f"⚠️  {name} ({ticker}): storico non scaricato ({exc}), tengo il CSV precedente")
        return False


def update_price_history(mapping: dict[str, str]) -> int:
    """Aggiorna i CSV per {nome: ticker}. Ritorna quanti ticker sono andati a buon fine."""
    PRICES_DIR.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = [executor.submit(_save_one_ticker, name, ticker) for name, ticker in mapping.items()]
        return sum(1 for f in futures if f.result())
