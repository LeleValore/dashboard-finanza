#!/usr/bin/env python3
"""
Timestral come sfidante dei modelli di segnale (punto 3.5). Gira nel suo ambiente
(Python 3.11 con il pacchetto timestral, vedi sotto) e scrive solo le previsioni:
il confronto con le regole semplici lo fa signal_models.py, con gli stessi costi.

Per ogni occasione del dataset (strumento e venerdì) Timestral riceve le ultime
CONTEXT_DAYS chiusure fino a quel venerdì e prevede i giorni successivi con 21
quantili. Dal quantile dell'ultimo giorno di ogni orizzonte si stima il guadagno
atteso in R, tagliando a -1 R e +2 R come fanno stop e obiettivo: è l'equivalente
del guadagno atteso che i modelli della fase 3 ricavano dalle loro probabilità.

Attenzione: Timestral è stato preaddestrato su moltissime serie pubbliche, forse anche
su questi prezzi fino al 2026. Un buon risultato potrebbe essere gonfiato dall'aver
già visto il passato.

Installazione e uso (dal Terminale, nella cartella del progetto):
    /opt/homebrew/bin/python3.11 -m venv ~/.venvs/timestral
    ~/.venvs/timestral/bin/pip install "git+https://github.com/mistralai/timestral.git" pandas
    DATA_DIR=~/dashboard-finanza-data ~/.venvs/timestral/bin/python timestral_eval.py
"""

from __future__ import annotations

import argparse
import os
import re
import time
from pathlib import Path

import numpy as np
import pandas as pd

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)
DATASET_FILE = DATA_DIR / "signals" / "dataset.csv"
OUTPUT_FILE = DATA_DIR / "signals" / "predictions_timestral.csv"
PRICES_DIR = DATA_DIR / "prices"

FIRST_TEST_YEAR = 2012
CONTEXT_DAYS = 1024
BATCH = 128
STOP_R, TARGET_R = -1.0, 2.0
CRYPTO_SUFFIX = "-USD"
HORIZONS = {"breve": (5, 7), "medio": (21, 30)}  # come signals_dataset.HORIZONS


def _closes(ticker: str) -> pd.Series:
    name = re.sub(r"[^A-Za-z0-9.-]+", "_", ticker).strip("_") + ".csv"  # come market_history
    frame = pd.read_csv(PRICES_DIR / name, index_col="Date", parse_dates=True)
    close = frame["Close"]
    return close[close > 0].dropna()


def expected_r(quantiles: np.ndarray, levels: np.ndarray, last: float, risk: float) -> float:
    """Guadagno atteso in R dai quantili del prezzo finale, tagliato tra stop e obiettivo.
    Ogni quantile pesa quanto la fascia di probabilità che rappresenta."""
    edges = np.concatenate([[0.0], (levels[1:] + levels[:-1]) / 2, [1.0]])
    weights = np.diff(edges)
    r = np.clip((quantiles / last - 1) / risk, STOP_R, TARGET_R)
    return float((weights * r).sum())


def predict(model_name: str, limit: int | None = None) -> pd.DataFrame:
    from timestral import TimestralForecaster

    data = pd.read_csv(DATASET_FILE, parse_dates=["date"])
    data = data[data["date"].dt.year >= FIRST_TEST_YEAR].dropna(subset=["risk_breve", "risk_medio"])
    if limit:
        data = data.sample(limit, random_state=0).sort_values("date")
    forecaster = TimestralForecaster.from_pretrained(model_name)
    longest = max(max(h) for h in HORIZONS.values())
    rows, started = [], time.time()
    for ticker, group in data.groupby("ticker"):
        close = _closes(ticker)
        crypto = ticker.endswith(CRYPTO_SUFFIX)
        for start in range(0, len(group), BATCH):
            batch = group.iloc[start:start + BATCH]
            contexts, lasts = [], []
            for date in batch["date"]:
                past = close.loc[:date].to_numpy()[-CONTEXT_DAYS:]
                padded = np.full(CONTEXT_DAYS, np.nan)
                padded[-len(past):] = past
                contexts.append(padded)
                lasts.append(past[-1])
            forecast = forecaster.forecast(np.stack(contexts), prediction_length=longest)
            quantiles = np.asarray(forecast.quantiles)[:, 0]  # (serie, orizzonte, quantili)
            levels = np.asarray(forecast.quantile_levels, dtype=float)
            for i, (_, row) in enumerate(batch.iterrows()):
                out = {"date": row["date"], "ticker": ticker}
                for horizon, (stock_days, crypto_days) in HORIZONS.items():
                    days = crypto_days if crypto else stock_days
                    out[f"er_timestral_{horizon}"] = expected_r(quantiles[i, days - 1], levels, lasts[i],
                                                                row[f"risk_{horizon}"])
                rows.append(out)
        print(f"{ticker}: {len(rows)} previsioni, {time.time() - started:.0f}s")
    return pd.DataFrame(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Previsioni di Timestral per il confronto della fase 3.")
    parser.add_argument("--modello", default="mistralai/Timestral-28M",
                        help="mistralai/Timestral-5M, -28M, -123M o -209M")
    parser.add_argument("--prova", type=int, help="usa solo questo numero di occasioni, per misurare i tempi")
    args = parser.parse_args()
    predictions = predict(args.modello, args.prova)
    predictions.to_csv(OUTPUT_FILE, index=False)
    print(f"Salvate {len(predictions)} previsioni in {OUTPUT_FILE}. Ora: python3 signal_models.py")


if __name__ == "__main__":
    main()
