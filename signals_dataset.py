#!/usr/bin/env python3
"""
Dataset per i modelli di segnale (punti 3.1 e 3.2): una riga per strumento e per
venerdì, con variabili calcolate solo con i dati disponibili alla chiusura di quel
giorno e l'esito dell'operazione che sarebbe partita all'apertura successiva.

Etichetta a tripla barriera, per due orizzonti (breve: 1 settimana, medio: 1 mese):
- stop a 1 movimento atteso sotto l'ingresso, obiettivo a 2 sopra (rapporto 2, come
  min_reward_risk del profilo); il movimento atteso è la volatilità EWMA di quel giorno;
- +1 se tocca prima l'obiettivo, -1 se tocca prima lo stop, 0 se arriva alla scadenza;
- se nello stesso giorno tocca entrambi conta lo stop, e se apre sotto lo stop si esce
  all'apertura: meglio sottostimare che sovrastimare.

Le view delle banche e i bilanci non sono inclusi: il loro storico parte da novembre
2026 ed è troppo corto per addestrare un modello.

Uso:
    python3 signals_dataset.py      # costruisce signals/dataset.csv
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd

import growth_screener
import market_history
import regime

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)
SIGNALS_DIR = DATA_DIR / "signals"
DATASET_FILE = SIGNALS_DIR / "dataset.csv"

ETFS = ["SPY", "EFA", "EEM", "QQQ", "GLD", "VWCE.DE", "EUNH.DE", "4GLD.DE", "HYG", "LQD", "TLT", "IEF", "URA"]
CRYPTO = ["BTC-USD", "ETH-USD", "XRP-USD", "SOL-USD", "BNB-USD", "ADA-USD"]
HORIZONS = {"breve": (5, 7), "medio": (21, 30)}  # giorni di scambio: (azioni ed ETF, crypto)
STOP_MOVES = 1.0
TARGET_MOVES = 2.0
EWMA_LAMBDA = 0.94
MIN_ROWS = 300

FEATURES = [
    "mom_5", "mom_21", "mom_63", "mom_126", "mom_252_21", "ma50_dist", "ma200_dist", "vol", "vol_ratio",
    "drawdown_252", "rsi_14", "volume_ratio", "rank_mom_21", "rank_mom_126",
    "regime_share", "vix", "vix_curve", "spy_mom_63", "spy_ma200_dist", "is_crypto", "is_stock",
]


def universe() -> dict[str, str]:
    """{ticker: classe} degli strumenti acquistabili da un privato."""
    classes = {t: "etf" for t in ETFS}
    classes.update({t: "crypto" for t in CRYPTO})
    classes.update({t: "stock" for t in growth_screener.tracked_companies().values()})
    return classes


def _ohlc(ticker: str) -> pd.DataFrame | None:
    path = market_history.PRICES_DIR / market_history._ticker_filename(ticker)
    if not path.exists():
        return None
    frame = pd.read_csv(path, index_col="Date", parse_dates=True)
    frame = frame[frame["Close"] > 0].dropna(subset=["Close"])
    # dati sporchi dei primi anni: senza massimo e minimo affidabili si usa la chiusura
    for column in ["Open", "High", "Low"]:
        frame[column] = frame[column].where(frame[column] > 0, frame["Close"])
    frame["High"] = frame[["High", "Open", "Close"]].max(axis=1)
    frame["Low"] = frame[["Low", "Open", "Close"]].min(axis=1)
    return frame


def _rsi(close: pd.Series, days: int = 14) -> pd.Series:
    change = close.diff()
    gain = change.clip(lower=0).ewm(alpha=1 / days, adjust=False).mean()
    loss = (-change.clip(upper=0)).ewm(alpha=1 / days, adjust=False).mean()
    return 100 - 100 / (1 + gain / loss.replace(0, np.nan))


def ticker_features(frame: pd.DataFrame) -> pd.DataFrame:
    close = frame["Close"]
    log_close = np.log(close)
    returns = log_close.diff()
    vol = np.sqrt((returns ** 2).ewm(alpha=1 - EWMA_LAMBDA, adjust=False).mean())
    volume = frame["Volume"].replace(0, np.nan) if "Volume" in frame else pd.Series(np.nan, index=frame.index)
    return pd.DataFrame({
        "mom_5": log_close.diff(5),
        "mom_21": log_close.diff(21),
        "mom_63": log_close.diff(63),
        "mom_126": log_close.diff(126),
        "mom_252_21": log_close.shift(21) - log_close.shift(252),
        "ma50_dist": log_close - np.log(close.rolling(50).mean()),
        "ma200_dist": log_close - np.log(close.rolling(200).mean()),
        "vol": vol,
        "vol_ratio": vol / returns.rolling(252).std(),
        "drawdown_252": close / close.rolling(252).max() - 1,
        "rsi_14": _rsi(close),
        "volume_ratio": np.log(volume.rolling(20).mean() / volume.rolling(120).mean()),
    }, index=frame.index)


def market_features() -> pd.DataFrame:
    """Variabili di mercato sul calendario dell'S&P 500, uguali per tutti gli strumenti."""
    frame = regime.signals()
    share = frame.sum(axis=1, min_count=1) / frame.notna().sum(axis=1).replace(0, np.nan)
    spy = regime._close("SPY", adjusted=True)
    vix = regime._close("^VIX").reindex(spy.index, method="ffill", limit=5)
    vix3m = regime._close("^VIX3M").reindex(spy.index, method="ffill", limit=5)
    return pd.DataFrame({
        "regime_share": share,
        "vix": vix,
        "vix_curve": vix / vix3m,
        "spy_mom_63": np.log(spy).diff(63),
        "spy_ma200_dist": np.log(spy) - np.log(spy.rolling(200).mean()),
    })


def triple_barrier(frame: pd.DataFrame, entry_rows: np.ndarray, vol: np.ndarray, days: int) -> pd.DataFrame:
    """Esito di un acquisto all'apertura della riga entry_rows. vol è il movimento
    giornaliero al momento della decisione."""
    opens, highs, lows, closes = (frame[c].to_numpy() for c in ["Open", "High", "Low", "Close"])
    rows = []
    for start, daily in zip(entry_rows, vol):
        end = start + days
        if end > len(frame) or not np.isfinite(daily) or daily <= 0:
            rows.append((np.nan, np.nan, np.nan, np.nan, np.nan))
            continue
        entry = opens[start]
        move = daily * np.sqrt(days)
        stop, target = entry * (1 - STOP_MOVES * move), entry * (1 + TARGET_MOVES * move)
        label, exit_price, exit_row = 0, closes[end - 1], end - 1
        for i in range(start, end):
            if lows[i] <= stop:
                label, exit_price, exit_row = -1, min(opens[i], stop) if i > start else stop, i
                break
            if highs[i] >= target:
                label, exit_price, exit_row = 1, max(opens[i], target) if i > start else target, i
                break
        ret = exit_price / entry - 1
        rows.append((label, ret, ret / (STOP_MOVES * move), exit_row, STOP_MOVES * move))
    return pd.DataFrame(rows, columns=["label", "ret", "r_multiple", "exit_row", "risk"])


def build_dataset() -> pd.DataFrame:
    market = market_features()
    pieces = []
    for ticker, kind in universe().items():
        frame = _ohlc(ticker)
        if frame is None or len(frame) < MIN_ROWS:
            continue
        features = ticker_features(frame)
        crypto = kind == "crypto"
        # decisione all'ultima chiusura di ogni settimana, ingresso all'apertura successiva
        fridays = pd.Series(frame.index, index=frame.index).resample("W-FRI").last().dropna()
        positions = frame.index.get_indexer(pd.DatetimeIndex(fridays.values))
        positions = positions[(positions >= 0) & (positions + 1 < len(frame))]
        sample = features.iloc[positions].copy()
        sample["ticker"], sample["asset_class"] = ticker, kind
        sample["is_crypto"], sample["is_stock"] = float(crypto), float(kind == "stock")
        for horizon, (stock_days, crypto_days) in HORIZONS.items():
            days = crypto_days if crypto else stock_days
            outcome = triple_barrier(frame, positions + 1, sample["vol"].to_numpy(), days)
            exit_rows = outcome["exit_row"].to_numpy()
            exit_dates = [frame.index[int(r)] if np.isfinite(r) else pd.NaT for r in exit_rows]
            sample[f"label_{horizon}"] = outcome["label"].to_numpy()
            sample[f"ret_{horizon}"] = outcome["ret"].to_numpy()
            sample[f"r_{horizon}"] = outcome["r_multiple"].to_numpy()
            sample[f"risk_{horizon}"] = outcome["risk"].to_numpy()
            sample[f"exit_{horizon}"] = exit_dates
        pieces.append(sample)
    data = pd.concat(pieces)
    data.index.name = "date"
    data = data.reset_index()
    # variabili di mercato al giorno della decisione o all'ultimo giorno di borsa USA precedente
    data = pd.merge_asof(data.sort_values("date"), market.rename_axis("date").reset_index(), on="date")
    for column in ["mom_21", "mom_126"]:
        data[f"rank_{column}"] = data.groupby("date")[column].rank(pct=True)
    return data.sort_values(["date", "ticker"]).reset_index(drop=True)


def load_dataset() -> pd.DataFrame:
    return pd.read_csv(DATASET_FILE, parse_dates=["date", "exit_breve", "exit_medio"])


def main() -> None:
    data = build_dataset()
    SIGNALS_DIR.mkdir(parents=True, exist_ok=True)
    data.to_csv(DATASET_FILE, index=False)
    print(f"{len(data)} righe, {data['ticker'].nunique()} strumenti, dal {data['date'].min().date()}")
    for horizon in HORIZONS:
        labels = data[f"label_{horizon}"].value_counts(normalize=True).sort_index()
        print(f"{horizon}: stop {labels.get(-1, 0):.1%}, scadenza {labels.get(0, 0):.1%}, "
              f"obiettivo {labels.get(1, 0):.1%}, R medio {data[f'r_{horizon}'].mean():+.3f}")


if __name__ == "__main__":
    main()
