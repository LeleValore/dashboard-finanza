#!/usr/bin/env python3
"""
Forex: studio di regole semplici sulle valute principali, in acquisto e in vendita.

Un privato europeo opera sulle valute quasi solo con i CFD, a leva, presso broker
specializzati, che molti broker per piccoli risparmiatori non offrono. Secondo l'ESMA il 74-89% dei conti retail
in CFD perde denaro, per questo qui si misura prima di tutto se esiste un vantaggio.

Costi come per un CFD:
- spread in pip per ogni coppia, pagato a ogni cambio di posizione;
- finanziamento notturno: FINANCING_MARKUP l'anno sul valore della posizione;
- tasse: 26% sul guadagno netto di ogni anno, con le perdite riportabili per 4 anni.

Limiti: Yahoo Finance non ha i tassi d'interesse di euro, yen e franco, quindi manca il
carry, cioè l'interesse incassato o pagato tenendo una valuta contro l'altra. Tutti i
risultati sono senza leva: con leva 10 guadagni e perdite si moltiplicano per 10.

Uso:
    python3 forex.py          # salva forex/results.csv
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd

import market_history
import tax_rules

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)
RESULTS_FILE = DATA_DIR / "forex" / "results.csv"

PAIRS = {
    "EUR/USD": "EURUSD=X", "GBP/USD": "GBPUSD=X", "USD/JPY": "JPY=X", "USD/CHF": "CHF=X",
    "AUD/USD": "AUDUSD=X", "USD/CAD": "CAD=X", "EUR/GBP": "EURGBP=X", "EUR/JPY": "EURJPY=X",
    "EUR/CHF": "EURCHF=X",
}
SPREAD_PIPS = {"EUR/USD": 1.0, "GBP/USD": 1.5, "USD/JPY": 1.2, "USD/CHF": 1.6, "AUD/USD": 1.2,
               "USD/CAD": 1.8, "EUR/GBP": 1.5, "EUR/JPY": 2.0, "EUR/CHF": 2.0}
FINANCING_MARKUP = 0.025
TREND_DAYS = 200
MOMENTUM_DAYS = 252
DAYS_PER_YEAR = 260
START = "2005-01-01"
LEVERAGE_EXAMPLE = 10


def load_pair(ticker: str) -> pd.Series:
    path = market_history.PRICES_DIR / market_history._ticker_filename(ticker)
    close = pd.read_csv(path, index_col="Date", parse_dates=True)["Close"]
    return market_history.remove_spikes(close[close > 0].dropna())


def spread_share(pair: str, price: pd.Series) -> pd.Series:
    """Spread in percentuale del prezzo: un pip vale 0,01 sulle coppie con lo yen."""
    pip = 0.01 if pair.endswith("JPY") else 0.0001
    return SPREAD_PIPS[pair] * pip / price


def positions(price: pd.Series, rule: str) -> pd.Series:
    """+1 in acquisto, -1 in vendita, decisi a fine settimana o a fine mese."""
    if rule == "trend":
        signal = np.sign(price - price.rolling(TREND_DAYS).mean())
        frequency = "W-FRI"
    else:
        signal = np.sign(price / price.shift(MOMENTUM_DAYS) - 1)
        frequency = "ME"
    decided = signal.resample(frequency).last()
    return decided.reindex(price.index, method="ffill")


def daily_returns(pair: str, price: pd.Series, position: pd.Series) -> pd.Series:
    """Rendimento giornaliero netto di spread e finanziamento: la posizione decisa a una
    chiusura vale dal giorno dopo."""
    position = position.fillna(0)
    held = position.shift(1).fillna(0)
    market = price.pct_change().fillna(0)
    switching = position.diff().abs().fillna(position.abs()) * spread_share(pair, price) / 2
    financing = held.abs() * FINANCING_MARKUP / DAYS_PER_YEAR
    return held * market - switching.shift(1).fillna(0) - financing


def after_tax(returns: pd.Series) -> pd.Series:
    """Valore dopo le tasse: a fine anno si paga il 26% sul guadagno, se c'è, al netto
    delle perdite degli anni precedenti."""
    ledger = tax_rules.TaxLedger()
    value, values = 1.0, []
    for year, part in returns.groupby(returns.index.year):
        start = value
        path = start * (1 + part).cumprod()
        value = float(path.iloc[-1])
        value -= ledger.realize("FX-CFD", value - start, year)
        values.append(path.where(path.index != path.index[-1], value))
    return pd.concat(values)


def metrics(name: str, returns: pd.Series) -> dict:
    returns = returns.loc[START:]
    gross = (1 + returns).cumprod()
    net = after_tax(returns)
    years = len(returns) / DAYS_PER_YEAR
    yearly = gross.resample("YE").last().pct_change().fillna(gross.resample("YE").last().iloc[0] - 1)
    recent = gross.loc["2018-01-01":]
    leveraged = (1 + LEVERAGE_EXAMPLE * returns).clip(lower=0).cumprod()
    return {
        "strategia": name,
        "rendimento_annuo": gross.iloc[-1] ** (1 / years) - 1,
        "rendimento_netto_tasse": net.iloc[-1] ** (1 / years) - 1,
        "volatilita": returns.std() * DAYS_PER_YEAR ** 0.5,
        "sharpe": returns.mean() / returns.std() * DAYS_PER_YEAR ** 0.5,
        "max_drawdown": (gross / gross.cummax() - 1).min(),
        "anni_positivi": (yearly > 0).mean(),
        "rendimento_dal_2018": (recent.iloc[-1] / recent.iloc[0]) ** (DAYS_PER_YEAR / len(recent)) - 1,
        f"max_drawdown_leva_{LEVERAGE_EXAMPLE}": (leveraged / leveraged.cummax() - 1).min(),
    }


def run_all() -> pd.DataFrame:
    rows, baskets = [], {"trend": [], "momentum": []}
    for pair, ticker in PAIRS.items():
        price = load_pair(ticker)
        for rule in baskets:
            returns = daily_returns(pair, price, positions(price, rule))
            baskets[rule].append(returns.rename(pair))
            rows.append({"coppia": pair, **metrics(f"{rule}", returns)})
    for rule, series in baskets.items():
        basket = pd.concat(series, axis=1).loc[START:]
        # pesi uguali tra le coppie disponibili ogni giorno, ribilanciati ogni giorno
        rows.append({"coppia": "paniere 9 coppie", **metrics(rule, basket.mean(axis=1, skipna=True))})
    return pd.DataFrame(rows)


def main() -> None:
    results = run_all()
    RESULTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    results.to_csv(RESULTS_FILE, index=False)
    with pd.option_context("display.width", 220, "display.max_columns", None, "display.float_format", "{:.3f}".format):
        print(results.to_string(index=False))


if __name__ == "__main__":
    main()
