#!/usr/bin/env python3
"""
Regime di mercato: risk-on, neutrale o risk-off. Sette segnali di allarme, ognuno con
una soglia fissata in anticipo e non ottimizzata sul passato; il regime dipende da
quanti sono accesi tra quelli con dati disponibili. Un nuovo regime vale solo dopo
CONFIRM_DAYS giorni di fila, altrimenti cambierebbe una ventina di volte l'anno.

Il regime non dice dove andrà la borsa: misura quanto è teso il mercato. La verifica
controlla che in risk-off le oscillazioni del mese successivo siano davvero più ampie
e i cali più frequenti.

Uso:
    python3 regime.py          # verifica dal 2008 e salva regime/evaluation.csv
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd

import market_history

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)
REGIME_DIR = DATA_DIR / "regime"
HISTORY_FILE = REGIME_DIR / "history.csv"
EVALUATION_FILE = REGIME_DIR / "evaluation.csv"

TREND_DAYS = 200
VIX_HIGH = 25
MOVE_HIGH = 120
DOLLAR_SPIKE = 0.04
DOLLAR_DAYS = 63
RISK_ON_MAX_SHARE = 0.2
RISK_OFF_MIN_SHARE = 0.5
CONFIRM_DAYS = 5
EVAL_START = "2008-01-01"
FORWARD_DAYS = 21
DRAWDOWN_DAYS = 63
REGIMES = ["risk-on", "neutrale", "risk-off"]

SIGNALS = {
    "trend": "S&P 500 sotto la media a 200 giorni",
    "vix": f"VIX sopra {VIX_HIGH}: paura alta",
    "curva_vix": "VIX sopra il VIX a 3 mesi: paura immediata più alta di quella futura",
    "credito": "Obbligazioni ad alto rendimento deboli rispetto ai Treasury (sotto la media a 200 giorni)",
    "tassi": f"Volatilità dei tassi (MOVE) sopra {MOVE_HIGH}",
    "dollaro": f"Dollaro salito più del {DOLLAR_SPIKE:.0%} in 3 mesi: fuga verso la sicurezza",
    "rame_oro": "Rame debole rispetto all'oro (sotto la media a 200 giorni): timori sulla crescita",
}


def _close(ticker: str, adjusted: bool = False) -> pd.Series:
    path = market_history.PRICES_DIR / market_history._ticker_filename(ticker)
    frame = pd.read_csv(path, index_col="Date", parse_dates=True)
    column = "Adj Close" if adjusted and "Adj Close" in frame else "Close"
    return frame[column].dropna()


def _below_trend(series: pd.Series) -> pd.Series:
    mean = series.rolling(TREND_DAYS).mean()
    return (series < mean).where(mean.notna())


def signals() -> pd.DataFrame:
    """Una colonna per segnale: 1 se in allarme, 0 se no, vuota se mancano i dati.
    Tutto sul calendario dell'S&P 500, con al massimo 5 giorni di dati riportati avanti."""
    spy = _close("SPY", adjusted=True)
    index = spy.index

    def aligned(ticker: str, adjusted: bool = False) -> pd.Series:
        return _close(ticker, adjusted).reindex(index, method="ffill", limit=5)

    vix, vix3m, move, dollar = aligned("^VIX"), aligned("^VIX3M"), aligned("^MOVE"), aligned("DX-Y.NYB")
    credit = aligned("HYG", adjusted=True) / aligned("IEF", adjusted=True)
    copper_gold = aligned("HG=F") / aligned("GC=F")
    dollar_change = dollar.pct_change(DOLLAR_DAYS)
    frame = pd.DataFrame({
        "trend": _below_trend(spy),
        "vix": (vix > VIX_HIGH).where(vix.notna()),
        "curva_vix": (vix > vix3m).where(vix.notna() & vix3m.notna()),
        "credito": _below_trend(credit),
        "tassi": (move > MOVE_HIGH).where(move.notna()),
        "dollaro": (dollar_change > DOLLAR_SPIKE).where(dollar_change.notna()),
        "rame_oro": _below_trend(copper_gold),
    }, index=index)
    return frame.astype(float)


def classify(frame: pd.DataFrame) -> pd.DataFrame:
    alarms = frame.sum(axis=1, min_count=1)
    available = frame.notna().sum(axis=1)
    share = alarms / available.replace(0, np.nan)
    regime = np.where(share <= RISK_ON_MAX_SHARE, "risk-on", np.where(share < RISK_OFF_MIN_SHARE, "neutrale", "risk-off"))
    result = pd.DataFrame({"alarms": alarms, "available": available, "raw": regime}, index=frame.index)
    result = result[available >= 3]
    result["regime"] = _confirmed(result["raw"])
    return result


def _confirmed(raw: pd.Series) -> list[str]:
    """Il regime cambia solo quando il nuovo valore dura da CONFIRM_DAYS giorni."""
    values = raw.tolist()
    confirmed = [values[0]] if values else []
    for i in range(1, len(values)):
        window = values[max(0, i - CONFIRM_DAYS + 1):i + 1]
        stable = len(window) == CONFIRM_DAYS and len(set(window)) == 1
        confirmed.append(values[i] if stable else confirmed[-1])
    return confirmed


def current() -> dict | None:
    """Regime dell'ultimo giorno con i segnali che lo determinano. Lo salva anche
    in regime/history.csv, una riga per data."""
    frame = signals()
    regimes = classify(frame)
    if regimes.empty:
        return None
    date = regimes.index[-1]
    today = regimes.iloc[-1]
    row = frame.loc[date]
    previous = regimes["regime"].iloc[:-1]
    changed = previous[previous != today["regime"]]
    since = regimes.index[regimes.index > changed.index[-1]][0] if len(changed) else regimes.index[0]
    result = {
        "date": date.date().isoformat(),
        "regime": today["regime"],
        "raw": today["raw"],
        "alarms": int(today["alarms"]),
        "available": int(today["available"]),
        "since": since.date().isoformat(),
        "signals": [{"key": key, "label": label, "alarm": None if pd.isna(row[key]) else bool(row[key])}
                    for key, label in SIGNALS.items()],
    }
    _record(result)
    return result


def _record(result: dict) -> None:
    REGIME_DIR.mkdir(parents=True, exist_ok=True)
    history = pd.read_csv(HISTORY_FILE, dtype=str) if HISTORY_FILE.exists() else pd.DataFrame()
    row = {"date": result["date"], "regime": result["regime"], "alarms": result["alarms"],
           "available": result["available"],
           **{s["key"]: "" if s["alarm"] is None else int(s["alarm"]) for s in result["signals"]}}
    if not history.empty:
        history = history[history["date"] != result["date"]]
    pd.concat([history, pd.DataFrame([row])]).to_csv(HISTORY_FILE, index=False)


def evaluate() -> pd.DataFrame:
    """Cosa è successo all'S&P 500 nel mese dopo ogni giorno, divisi per regime."""
    regimes = classify(signals()).loc[EVAL_START:]
    spy = _close("SPY", adjusted=True)
    returns = spy.pct_change()
    forward_vol = returns.rolling(FORWARD_DAYS).std().shift(-FORWARD_DAYS) * 252 ** 0.5
    forward_return = spy.shift(-FORWARD_DAYS) / spy - 1
    future_min = spy[::-1].rolling(DRAWDOWN_DAYS, min_periods=1).min()[::-1].shift(-1)
    forward_drawdown = future_min / spy - 1
    data = regimes.join(pd.DataFrame({"vol": forward_vol, "ret": forward_return, "dd": forward_drawdown})).dropna()
    rows = []
    for regime in REGIMES:
        part = data[data["regime"] == regime]
        rows.append({
            "regime": regime,
            "quota_giorni": len(part) / len(data),
            "volatilita_mese_dopo": part["vol"].mean(),
            "rendimento_mese_dopo": part["ret"].mean(),
            "mesi_sotto_meno_5": (part["ret"] < -0.05).mean(),
            "calo_medio_3_mesi": part["dd"].mean(),
        })
    switches = (regimes["regime"] != regimes["regime"].shift()).sum() - 1
    years = (regimes.index[-1] - regimes.index[0]).days / 365.25
    result = pd.DataFrame(rows)
    result.attrs["cambi_per_anno"] = switches / years
    return result


def main() -> None:
    result = evaluate()
    REGIME_DIR.mkdir(parents=True, exist_ok=True)
    result.to_csv(EVALUATION_FILE, index=False)
    with pd.option_context("display.width", 200, "display.float_format", "{:.3f}".format):
        print(f"S&P 500 dal {EVAL_START}, nel mese successivo a ogni giorno:")
        print(result.to_string(index=False))
    print(f"Cambi di regime: {result.attrs['cambi_per_anno']:.1f} l'anno")


if __name__ == "__main__":
    main()
