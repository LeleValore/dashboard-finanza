#!/usr/bin/env python3
"""
Laboratorio dei modelli: mette alla prova i modelli candidati contro quelli in uso, con
le stesse regole, gli stessi costi e solo dati già noti al momento di ogni decisione.

Perché questi candidati. Le verifiche delle fasi 2 e 3 hanno mostrato che la
direzione dei prezzi non si prevede (logit, gradient boosting e Timestral non battono
le regole semplici), mentre l'ampiezza dei movimenti e i periodi di tensione sì
(GARCH batte la volatilità storica, il regime riduce i cali). Quindi i candidati
decidono quanto rischio prendere, non se il prezzo salirà:

1. HMM: stati nascosti del mercato stimati da rendimenti e volatilità dell'S&P 500
   (hmm.py), al posto del regime a sette segnali.
2. Target di volatilità con GARCH: esposizione azionaria inversa alla volatilità
   prevista, al posto di quella degli ultimi 60 giorni.
3. Insieme: media delle esposizioni di regime, HMM, media a 200 giorni e GARCH.
4. Momentum corretto per il rischio nella rotazione a medio termine: rendimento a 6
   mesi diviso per la volatilità, al posto del solo rendimento.

Regola decisa prima di vedere i risultati: un candidato sostituisce il modello in uso
solo se (a) ha lo Sharpe più alto in almeno 2 dei 3 periodi 2005-2011, 2012-2018,
2019-oggi, (b) il calo massimo non è peggiore di oltre 2 punti e (c) il rendimento
annuo al netto di costi e tasse non è più basso di oltre 0,5 punti.

Uso:
    python3 model_lab.py          # salva model_lab/results.csv e model_lab/verdict.json
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

import backtest
import hmm
import regime
import strategies
import volatility

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)
LAB_DIR = DATA_DIR / "model_lab"
RESULTS_FILE = LAB_DIR / "results.csv"
VERDICT_FILE = LAB_DIR / "verdict.json"

PERIODS = [("2005-2011", "2005-01-01", "2011-12-31"), ("2012-2018", "2012-01-01", "2018-12-31"),
           ("2019-oggi", "2019-01-01", None)]
BTC_PERIODS = [("2017-2020", "2017-01-01", "2020-12-31"), ("2021-oggi", "2021-01-01", None)]
BTC_FIRST_TEST_YEAR = 2017
MIN_PERIODS_WON = 2
MAX_DRAWDOWN_WORSE = 0.02
MAX_RETURN_LOSS = 0.005

FIRST_TEST_YEAR = 2005
HMM_STATES = 3
HMM_VOL_DAYS = 10
HMM_SCALE = {2: [1.0, 0.5], 3: [1.0, 0.75, 0.5]}
GARCH_DAYS = 21
ENSEMBLE_STEP = 0.25
RISK_MOMENTUM_DAYS = 126


# ----------------------------------------------------------------------
# esposizioni azionarie del nucleo, decise a fine mese
# ----------------------------------------------------------------------

def _spy() -> pd.Series:
    return backtest.load_prices(["SPY"])["SPY"].dropna()


def hmm_features(close: pd.Series, with_volatility: bool) -> pd.DataFrame:
    """Rendimento giornaliero in % e, se richiesto, log della volatilità degli ultimi giorni."""
    r = np.log(close).diff() * 100
    frame = pd.DataFrame({"rendimento": r})
    if with_volatility:
        frame["volatilita"] = np.log((r ** 2).rolling(HMM_VOL_DAYS).mean() + 1e-4)
    return frame.dropna()


def hmm_probabilities(features: pd.DataFrame, states: int,
                      first_year: int = FIRST_TEST_YEAR) -> tuple[pd.DataFrame, hmm.HMMParams]:
    """Probabilità degli stati giorno per giorno, fuori campione: ogni anno si stimano i
    parametri sui dati fino al 31 dicembre precedente e si filtra l'anno nuovo."""
    x = features.to_numpy()
    params, parts = None, []
    for year in range(first_year, features.index[-1].year + 1):
        train = features.index < pd.Timestamp(f"{year}-01-01")
        params = hmm.fit(x[train], k=states, initial=params)
        alpha, _ = hmm.forward_filter(x, params)
        in_year = features.index.year == year
        parts.append(pd.DataFrame(alpha[in_year], index=features.index[in_year]))
    return pd.concat(parts), params


def hmm_scale(index: pd.DatetimeIndex, states: int, with_volatility: bool) -> tuple[pd.Series, hmm.HMMParams]:
    probabilities, params = hmm_probabilities(hmm_features(_spy(), with_volatility), states)
    levels = np.array(HMM_SCALE[states])
    state = probabilities.to_numpy().argmax(axis=1)
    daily = pd.Series(levels[state], index=probabilities.index)
    dates = backtest.rebalance_dates(index, "ME")
    return daily.reindex(index).ffill().reindex(dates).dropna(), params


def garch_scale(index: pd.DatetimeIndex) -> pd.Series:
    """Esposizione = volatilità obiettivo / volatilità prevista dal GARCH per il mese
    dopo, al massimo 1. Parametri stimati una volta l'anno sui dati passati."""
    r2 = _spy().pct_change().dropna() ** 2
    parts = []
    for year in range(FIRST_TEST_YEAR, r2.index[-1].year + 1):
        train = r2.loc[:f"{year - 1}-12-31"]
        alpha, persistence, long_run = volatility.fit_garch(train)
        variance = volatility.garch_horizon(volatility.garch_filter(r2, alpha, persistence, long_run),
                                            persistence, long_run, GARCH_DAYS)
        parts.append(variance.loc[str(year)])
    variance = pd.concat(parts)
    equity_weight = sum(backtest.CORE_WEIGHTS[t] for t in backtest.EQUITIES)
    core_vol = np.sqrt(variance * 252) * equity_weight
    scale = (backtest.VOL_TARGET / core_vol).clip(upper=1.0)
    dates = backtest.rebalance_dates(index, "ME")
    return scale.reindex(index).ffill().reindex(dates).dropna()


def trend_scale(index: pd.DatetimeIndex) -> pd.Series:
    """1 sopra la media a 200 giorni, 0,5 sotto: stessa scala minima del regime."""
    close = _spy()
    above = (close > close.rolling(backtest.TREND_DAYS).mean()).astype(float)
    dates = backtest.rebalance_dates(index, "ME")
    return (0.5 + 0.5 * above).reindex(index).ffill().reindex(dates).dropna()


def ensemble_scale(scales: list[pd.Series]) -> pd.Series:
    frame = pd.concat(scales, axis=1).dropna()
    average = frame.mean(axis=1)
    return (average / ENSEMBLE_STEP).round() * ENSEMBLE_STEP


# ----------------------------------------------------------------------
# valutazione
# ----------------------------------------------------------------------

def _period_metrics(values: pd.Series, cash: pd.Series, periods: list = PERIODS) -> dict:
    row = {}
    for name, start, end in periods:
        part = values.loc[start:end] if end else values.loc[start:]
        if len(part) < 60:
            row[f"sharpe_{name}"] = np.nan
            continue
        daily = part.pct_change().dropna()
        excess = daily - cash.reindex(daily.index)
        row[f"sharpe_{name}"] = float(excess.mean() / daily.std() * 252 ** 0.5)
    return row


def evaluate(name: str, targets: pd.DataFrame, returns: pd.DataFrame, block: str) -> dict:
    targets = targets.loc[targets.index >= f"{FIRST_TEST_YEAR}-01-01"].dropna()
    values, turnover, _ = backtest.simulate(returns, targets, backtest.ETF_COST)
    _, _, final_net = backtest.simulate(returns, targets, backtest.ETF_COST, taxed=True)
    years = len(values) / backtest.periods_per_year(values.index)
    return {"blocco": block, "modello": name, **backtest.metrics(values, returns["CASH"], turnover),
            "rendimento_netto_tasse": final_net ** (1 / years) - 1, **_period_metrics(values, returns["CASH"])}


def verdict(rows: pd.DataFrame, block: str, champion: str) -> list[dict]:
    """Applica la regola decisa prima: chi batte il modello in uso e chi no."""
    data = rows[rows["blocco"] == block].set_index("modello")
    base = data.loc[champion]
    sharpe_columns = [c for c in data.columns if c.startswith("sharpe_")]
    results = []
    for name, row in data.iterrows():
        if name == champion:
            continue
        # contano solo i periodi in cui il blocco ha dati (il portafoglio con BTC parte nel 2014)
        available = [c for c in sharpe_columns if pd.notna(base[c]) and pd.notna(row[c])]
        won = int(sum(row[c] > base[c] for c in available))
        checks = {
            "periodi_vinti": f"{won}/{len(available)}",
            "sharpe_ok": won >= min(MIN_PERIODS_WON, len(available)),
            "calo_ok": bool(row["max_drawdown"] >= base["max_drawdown"] - MAX_DRAWDOWN_WORSE),
            "rendimento_ok": bool(row["rendimento_netto_tasse"] >= base["rendimento_netto_tasse"] - MAX_RETURN_LOSS),
        }
        checks["promosso"] = checks["sharpe_ok"] and checks["calo_ok"] and checks["rendimento_ok"]
        results.append({"blocco": block, "modello": name, "contro": champion, **checks})
    return results


def core_block(index: pd.DatetimeIndex) -> tuple[dict[str, pd.Series], hmm.HMMParams]:
    rules = backtest.regime_scale(index, on_change=False)
    hmm3, params = hmm_scale(index, HMM_STATES, with_volatility=True)
    hmm2, _ = hmm_scale(index, 2, with_volatility=False)
    garch = garch_scale(index)
    trend = trend_scale(index)
    return {
        "Regime a 7 segnali (in uso)": rules,
        "HMM 3 stati, rendimenti e volatilità": hmm3,
        "HMM 2 stati, solo rendimenti": hmm2,
        "Target di volatilità con GARCH": garch,
        "Media a 200 giorni": trend,
        "Insieme: regime + HMM + media 200 + GARCH": ensemble_scale([rules, hmm3, trend, garch]),
        "Insieme: regime + HMM": ensemble_scale([rules, hmm3]),
    }, params


def risk_adjusted_momentum(prices: pd.DataFrame) -> pd.DataFrame:
    momentum = prices / prices.shift(RISK_MOMENTUM_DAYS) - 1
    vol = prices.pct_change(fill_method=None).rolling(RISK_MOMENTUM_DAYS).std() * 252 ** 0.5
    return momentum / vol


def medium_block() -> list[dict]:
    stocks = list(strategies.growth_screener.tracked_companies().values())
    prices = strategies._prices(stocks, "SPY")
    returns = strategies._returns(prices)
    cost = strategies.per_trade_cost(strategies.CAPITAL * strategies.ALLOCATION["medio"] / strategies.STOCK_PICKS,
                                     strategies.COMMISSION, crypto=False)
    args = (prices, "ME", strategies.STOCK_PICKS, strategies.STOCK_MOMENTUM_DAYS, strategies.KEEP_RANK)
    candidates = {
        "Rotazione, momentum a 6 mesi (in uso)": strategies.rotation_targets(*args),
        "Rotazione, momentum corretto per il rischio": strategies.rotation_targets(
            *args, score=risk_adjusted_momentum(prices)),
    }
    rows = []
    for name, targets in candidates.items():
        targets = targets.loc[targets.index >= strategies.START]
        values, turnover, _ = backtest.simulate(returns, targets, cost)
        _, _, final_net = backtest.simulate(returns, targets, cost, taxed=True)
        years = len(values) / backtest.periods_per_year(values.index)
        rows.append({"blocco": "Medio termine", "modello": name, **backtest.metrics(values, returns["CASH"], turnover),
                     "rendimento_netto_tasse": final_net ** (1 / years) - 1,
                     **_period_metrics(values, returns["CASH"])})
    return rows


def btc_block() -> list[dict]:
    """Parte a breve: BTC sopra la media a 200 giorni (in uso) contro un HMM sul BTC.
    Esposizione 1 nello stato calmo, 0 in quello agitato; decisione ogni venerdì."""
    prices = backtest.aligned_prices(["BTC-USD"])
    returns = backtest.load_returns(prices)
    index = returns.index
    close = prices["BTC-USD"]
    weeks = backtest.rebalance_dates(index, "W-FRI")
    candidates = {"BTC sopra la media a 200 giorni (in uso)": backtest.trend_targets(close, index, "W-FRI")}
    for states, with_vol in ((2, False), (3, True)):
        probabilities, _ = hmm_probabilities(hmm_features(close, with_vol), states, BTC_FIRST_TEST_YEAR)
        levels = np.array([1.0, 0.0] if states == 2 else [1.0, 0.5, 0.0])
        daily = pd.Series(levels[probabilities.to_numpy().argmax(axis=1)], index=probabilities.index)
        label = "2 stati, solo rendimenti" if states == 2 else "3 stati, rendimenti e volatilità"
        candidates[f"HMM sul BTC, {label}"] = daily.reindex(index).ffill().reindex(weeks).dropna()
    rows = []
    for name, exposure in candidates.items():
        exposure = exposure.loc[f"{BTC_FIRST_TEST_YEAR}-01-01":]
        targets = backtest.single_asset_targets("BTC-USD", exposure)
        values, turnover, _ = backtest.simulate(returns, targets, backtest.CRYPTO_COST)
        _, _, final_net = backtest.simulate(returns, targets, backtest.CRYPTO_COST, taxed=True)
        years = len(values) / backtest.periods_per_year(values.index)
        rows.append({"blocco": "Breve (BTC)", "modello": name, **backtest.metrics(values, returns["CASH"], turnover),
                     "rendimento_netto_tasse": final_net ** (1 / years) - 1,
                     **_period_metrics(values, returns["CASH"], BTC_PERIODS)})
    return rows


def run_all() -> tuple[pd.DataFrame, list[dict], hmm.HMMParams]:
    prices = backtest.aligned_prices(list(backtest.CORE_WEIGHTS))
    returns = backtest.load_returns(prices)
    scales, params = core_block(returns.index)
    rows = [evaluate(name, backtest.core_with_equity_scale(scale), returns, "Nucleo") for name, scale in scales.items()]

    portfolio_returns, _ = backtest.current_portfolio_targets()
    for name, scale in scales.items():
        _, targets = backtest.current_portfolio_targets(scale)
        rows.append(evaluate(name, targets, portfolio_returns, "Portafoglio 70/20/10"))
    rows += medium_block()
    rows += btc_block()
    results = pd.DataFrame(rows)
    verdicts = (verdict(results, "Nucleo", "Regime a 7 segnali (in uso)")
                + verdict(results, "Portafoglio 70/20/10", "Regime a 7 segnali (in uso)")
                + verdict(results, "Medio termine", "Rotazione, momentum a 6 mesi (in uso)")
                + verdict(results, "Breve (BTC)", "BTC sopra la media a 200 giorni (in uso)"))
    return results, verdicts, params


def hmm_today() -> dict:
    """Seconda opinione sul regime per il report: HMM a 2 stati sui rendimenti dell'S&P
    500, il candidato migliore della verifica. Parametri stimati sui dati fino al 31
    dicembre scorso, come nella verifica; probabilità di oggi dal filtro in avanti."""
    features = hmm_features(_spy(), with_volatility=False)
    year = features.index[-1].year
    params = hmm.fit(features.loc[:f"{year - 1}-12-31"].to_numpy(), k=2)
    alpha, _ = hmm.forward_filter(features.to_numpy(), params)
    turbulent = float(alpha[-1, 1])
    return {
        "date": features.index[-1].date().isoformat(),
        "turbulent": turbulent,
        "state": "agitato" if turbulent >= 0.5 else "calmo",
        "volatility": [float(v) for v in np.sqrt(params.variances[:, 0])],
        "duration": [float(d) for d in params.expected_duration],
    }


def main() -> None:
    results, verdicts, _ = run_all()
    LAB_DIR.mkdir(parents=True, exist_ok=True)
    results.to_csv(RESULTS_FILE, index=False)
    VERDICT_FILE.write_text(json.dumps({"date": pd.Timestamp.today().date().isoformat(), "verdicts": verdicts},
                                       indent=1, ensure_ascii=False), encoding="utf-8")
    columns = ["blocco", "modello", "rendimento_annuo", "rendimento_netto_tasse", "volatilita", "sharpe",
               "max_drawdown", "turnover_annuo", *[f"sharpe_{p[0]}" for p in PERIODS + BTC_PERIODS]]
    with pd.option_context("display.width", 260, "display.max_columns", None, "display.float_format", "{:.3f}".format):
        print(results[columns].to_string(index=False))
        print()
        print(pd.DataFrame(verdicts).to_string(index=False))
    today = hmm_today()
    print(f"\nHMM oggi ({today['date']}): mercato {today['state']}, probabilità di stato agitato {today['turbulent']:.0%}")
    for name, vol, days in zip(("calmo", "agitato"), today["volatility"], today["duration"]):
        print(f"  stato {name}: volatilità giornaliera {vol:.2f}%, durata media {days:.0f} giorni")


if __name__ == "__main__":
    main()
