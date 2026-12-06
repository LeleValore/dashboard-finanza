#!/usr/bin/env python3
"""
Backtest delle regole di portafoglio sui CSV di prices/. Le regole hanno parametri
fissi e non vengono ottimizzate sui dati. Una decisione presa alla chiusura di un
giorno si applica dal giorno dopo, quindi nessuna strategia vede il futuro. I costi
sono proporzionali a quanto si scambia. Ogni strategia gira due volte: lorda e netta
delle tasse italiane (vedi tax_rules.py), con la tassa a ogni vendita, il bollo e,
alla fine, la tassa sulle plusvalenze non ancora vendute, come se si chiudesse tutto.
Per i decenni senza ETF UCITS si usano gli ETF americani come approssimazione.

Uso:
    python3 backtest.py
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd

import market_history
import regime
import tax_rules
from risk_rules import PROFILE

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)
RESULTS_FILE = DATA_DIR / "backtest" / "results.csv"

CORE_WEIGHTS = {"SPY": 0.40, "EFA": 0.15, "EEM": 0.05, "IEF": 0.25, "GLD": 0.15}
EQUITIES = ["SPY", "EFA", "EEM"]
ETF_COST = 0.001
CRYPTO_COST = 0.0025
TREND_DAYS = 200
VIX_ALERT = 30
VOL_TARGET = 0.10
OUT_OF_SAMPLE_START = "2018-01-01"
# Quota della parte azionaria in ogni regime, fissata prima di guardare i risultati.
REGIME_SCALE = {"risk-on": 1.0, "neutrale": 0.75, "risk-off": 0.5}
FREQUENCIES = {"giornaliera": "D", "settimanale": "W-FRI", "mensile": "ME"}


def load_prices(tickers: list[str]) -> pd.DataFrame:
    series = {}
    for ticker in tickers:
        path = market_history.PRICES_DIR / market_history._ticker_filename(ticker)
        frame = pd.read_csv(path, index_col="Date", parse_dates=True)
        series[ticker] = frame["Adj Close"]
    return pd.DataFrame(series).sort_index()


def aligned_prices(tickers: list[str]) -> pd.DataFrame:
    """Prezzi sul calendario del primo ticker: mettendo un ETF prima di BTC si
    tolgono i weekend, altrimenti gli ETF avrebbero giorni fittizi a rendimento zero."""
    prices = load_prices(tickers)
    return prices.ffill().loc[prices[tickers[0]].notna()].dropna()


def periods_per_year(index: pd.DatetimeIndex) -> float:
    """Circa 252 per gli ETF e 365 per le crypto, che scambiano anche nel weekend."""
    return len(index) / ((index[-1] - index[0]).days / 365.25)


def load_returns(prices: pd.DataFrame) -> pd.DataFrame:
    """Rendimenti giornalieri con la colonna CASH, ricavata dal Treasury a 13 settimane."""
    returns = prices.pct_change().dropna()
    bills = load_prices(["^IRX"])["^IRX"].reindex(returns.index).ffill()
    returns["CASH"] = bills / 100 / periods_per_year(returns.index)
    return returns


def rebalance_dates(index: pd.DatetimeIndex, frequency: str) -> pd.DatetimeIndex:
    """L'ultimo giorno di scambi di ogni periodo."""
    if frequency == "D":
        return index
    marker = pd.Series(index, index=index)
    return pd.DatetimeIndex(marker.resample(frequency).last().dropna())


def simulate(returns: pd.DataFrame, targets: pd.DataFrame, cost: float,
             taxed: bool = False) -> tuple[pd.Series, float, float]:
    """Applica i pesi di targets (una riga per data di decisione) lasciandoli
    variare con i prezzi tra una decisione e l'altra. Ritorna il valore del
    portafoglio, il turnover annuo e il valore finale netto dopo aver chiuso tutto.

    Con taxed segue il prezzo di carico di ogni titolo: a ogni vendita paga la
    tassa sulla plusvalenza, ogni giorno il bollo, e gli interessi della liquidità
    sono tassati al 12,5%."""
    targets = targets.reindex(columns=returns.columns, fill_value=0.0)
    columns = list(returns.columns)
    cash_column = columns.index("CASH")
    start = targets.index[0]
    decisions = {date: row.to_numpy() for date, row in targets.iloc[1:].iterrows()}
    period = returns.loc[returns.index > start]
    per_year = periods_per_year(period.index)
    daily_returns = period.to_numpy().copy()
    if taxed:
        daily_returns[:, cash_column] *= 1 - tax_rules.RATES["cash"]
    holdings = targets.iloc[0].to_numpy() * 1.0
    basis = holdings.copy()
    ledger = tax_rules.TaxLedger()
    values, traded = [], 0.0
    for date, daily in zip(period.index, daily_returns):
        holdings = holdings * (1 + daily)
        if taxed:
            holdings *= 1 - tax_rules.STAMP_DUTY / per_year
            basis[cash_column] = holdings[cash_column]
        value = holdings.sum()
        if date in decisions:
            wanted = decisions[date] * value
            changes = np.abs(wanted - holdings) / value
            trade = float(changes.sum()) / 2
            traded += trade
            # si paga su ogni titolo comprato o venduto, non sulla liquidità
            charged = float(changes.sum() - changes[cash_column])
            tax = 0.0
            if taxed:
                for i, ticker in enumerate(columns):
                    sold = holdings[i] - wanted[i]
                    if sold > 1e-12 and holdings[i] > 0:
                        share = sold / holdings[i]
                        tax += ledger.realize(ticker, sold - basis[i] * share, date.year)
                        basis[i] -= basis[i] * share
            value = value * (1 - charged * cost) - tax
            bought = np.maximum(decisions[date] * value - holdings, 0)
            holdings = decisions[date] * value
            basis = np.minimum(basis + bought, holdings) if taxed else holdings.copy()
            basis[cash_column] = holdings[cash_column]
        values.append(value)
    final_net = values[-1]
    if taxed:
        year = period.index[-1].year
        final_net -= sum(ledger.realize(ticker, holdings[i] - basis[i], year)
                         for i, ticker in enumerate(columns) if i != cash_column)
    years = len(period) / per_year
    return pd.Series(values, index=period.index), traded / years, final_net


def metrics(values: pd.Series, cash: pd.Series, turnover: float) -> dict:
    daily = values.pct_change().dropna()
    per_year = periods_per_year(values.index)
    years = len(values) / per_year
    excess = daily - cash.reindex(daily.index)
    return {
        "dal": values.index[0].date().isoformat(),
        "rendimento_annuo": values.iloc[-1] ** (1 / years) - 1,
        "volatilita": daily.std() * per_year ** 0.5,
        "sharpe": excess.mean() / daily.std() * per_year ** 0.5,
        "max_drawdown": (values / values.cummax() - 1).min(),
        "anno_peggiore": values.resample("YE").last().pct_change().min(),
        "turnover_annuo": turnover,
    }


def fixed_targets(index: pd.DatetimeIndex, weights: dict[str, float], frequency: str = "ME") -> pd.DataFrame:
    dates = rebalance_dates(index, frequency)
    return pd.DataFrame([weights] * len(dates), index=dates)


def trend_targets(prices: pd.Series, index: pd.DatetimeIndex, frequency: str, days: int = TREND_DAYS) -> pd.Series:
    """1 se il prezzo è sopra la media mobile, da usare come esposizione."""
    signal = (prices > prices.rolling(days).mean()).astype(float)
    return signal.reindex(rebalance_dates(index, frequency)).dropna()


def core_with_equity_scale(scale: pd.Series) -> pd.DataFrame:
    """Nucleo in cui la parte azionaria è moltiplicata per scale, il resto va in liquidità."""
    frame = pd.DataFrame({ticker: weight * scale if ticker in EQUITIES else weight
                          for ticker, weight in CORE_WEIGHTS.items()}, index=scale.index)
    frame["CASH"] = 1 - frame.sum(axis=1)
    return frame


def regime_scale(index: pd.DatetimeIndex, on_change: bool) -> pd.Series:
    """Esposizione azionaria decisa dal regime: a fine mese, oppure anche nel giorno
    in cui il regime cambia."""
    regimes = regime.classify(regime.signals())["regime"].reindex(index).ffill().dropna()
    dates = rebalance_dates(index, "ME")
    if on_change:
        changes = regimes.index[regimes != regimes.shift()]
        dates = dates.union(changes)
    return regimes.reindex(dates).dropna().map(REGIME_SCALE)


def single_asset_targets(ticker: str, exposure: pd.Series) -> pd.DataFrame:
    return pd.DataFrame({ticker: exposure, "CASH": 1 - exposure})


def core_strategies(returns: pd.DataFrame, prices: pd.DataFrame, vix: pd.Series) -> dict[str, pd.DataFrame]:
    index = returns.index
    months = rebalance_dates(index, "ME")
    realized_vol = (returns["SPY"].rolling(60).std() * periods_per_year(index) ** 0.5).reindex(months).dropna()
    core_vol = realized_vol * sum(CORE_WEIGHTS[t] for t in EQUITIES)
    return {
        "S&P 500 buy & hold": fixed_targets(index, {"SPY": 1.0}),
        "60/40": fixed_targets(index, {"SPY": 0.6, "IEF": 0.4}),
        "Nucleo": fixed_targets(index, CORE_WEIGHTS),
        "Nucleo + media 200gg": core_with_equity_scale(trend_targets(prices["SPY"], index, "ME")),
        "Nucleo + filtro VIX": core_with_equity_scale(
            (vix.reindex(months).ffill() < VIX_ALERT).astype(float) * 0.5 + 0.5
        ),
        "Nucleo + target volatilità": core_with_equity_scale((VOL_TARGET / core_vol).clip(upper=1.0)),
        "Nucleo + regime, mensile": core_with_equity_scale(regime_scale(index, on_change=False)),
        "Nucleo + regime, al cambio": core_with_equity_scale(regime_scale(index, on_change=True)),
    }


def timing_strategies(ticker: str, returns: pd.DataFrame, prices: pd.DataFrame) -> dict[str, pd.DataFrame]:
    index = returns.index
    strategies = {f"{ticker} buy & hold": fixed_targets(index, {ticker: 1.0})}
    for label, frequency in FREQUENCIES.items():
        exposure = trend_targets(prices[ticker], index, frequency)
        strategies[f"{ticker} media 200gg, {label}"] = single_asset_targets(ticker, exposure)
    return strategies


def run_block(block: str, strategies: dict[str, pd.DataFrame], returns: pd.DataFrame, cost: float) -> list[dict]:
    """Tutte le strategie di un blocco partono dalla stessa data."""
    start = max(targets.dropna().index[0] for targets in strategies.values())
    rows = []
    for name, targets in strategies.items():
        targets = targets.dropna().loc[start:]
        values, turnover, _ = simulate(returns, targets, cost)
        row = {"blocco": block, "strategia": name, **metrics(values, returns["CASH"], turnover)}
        taxed_values, _, final_net = simulate(returns, targets, cost, taxed=True)
        years = len(taxed_values) / periods_per_year(taxed_values.index)
        row["rendimento_netto_tasse"] = final_net ** (1 / years) - 1
        recent = values.loc[OUT_OF_SAMPLE_START:]
        if values.index[0] < pd.Timestamp(OUT_OF_SAMPLE_START):
            years = len(recent) / periods_per_year(recent.index)
            row["rendimento_dal_2018"] = (recent.iloc[-1] / recent.iloc[0]) ** (1 / years) - 1
            row["max_drawdown_dal_2018"] = (recent / recent.cummax() - 1).min()
        rows.append(row)
    return rows


def current_portfolio_targets(scale: pd.Series | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Rendimenti e pesi del portafoglio che il sistema usa oggi: 70/20/10, BTC solo sopra
    la media a 200 giorni, azioni del nucleo ridotte dal regime. Con gli ETF americani e
    il Nasdaq 100 al posto delle aziende in crescita, per avere decenni di storia.
    Con scale si prova un'altra esposizione azionaria del nucleo (model_lab.py)."""
    prices = aligned_prices([*CORE_WEIGHTS, "QQQ", "BTC-USD"])
    returns = load_returns(prices)
    index = returns.index
    trend = trend_targets(prices["BTC-USD"], index, "W-FRI")
    allocation = PROFILE["allocation"]
    growth, crypto = allocation["medio"], allocation["breve"]
    core = {ticker: weight * allocation["lungo"] for ticker, weight in CORE_WEIGHTS.items()}
    total = pd.DataFrame({**core, "QQQ": growth, "BTC-USD": crypto * trend, "CASH": crypto * (1 - trend)},
                         index=trend.index)
    if scale is None:
        scale = regime_scale(index, on_change=False)
    with_regime = total.reindex(total.index.union(scale.index)).ffill().dropna()
    scale = scale.reindex(with_regime.index).ffill()
    for ticker in EQUITIES:
        released = with_regime[ticker] * (1 - scale)
        with_regime[ticker] -= released
        with_regime["CASH"] += released
    return returns, with_regime


def current_portfolio_values() -> pd.Series:
    """Valore giornaliero del portafoglio attuale nel backtest, costi inclusi."""
    returns, targets = current_portfolio_targets()
    values, _, _ = simulate(returns, targets.dropna(), ETF_COST)
    return values


def run_all() -> pd.DataFrame:
    vix = load_prices(["^VIX"])["^VIX"]
    rows = []

    prices = aligned_prices(list(CORE_WEIGHTS))
    returns = load_returns(prices)
    rows += run_block("Nucleo", core_strategies(returns, prices, vix), returns, ETF_COST)

    prices = aligned_prices(["GLD"])
    returns = load_returns(prices)
    rows += run_block("Oro", timing_strategies("GLD", returns, prices), returns, ETF_COST)

    prices = aligned_prices(["BTC-USD"])
    returns = load_returns(prices)
    rows += run_block("Crypto", timing_strategies("BTC-USD", returns, prices), returns, CRYPTO_COST)

    returns, with_regime = current_portfolio_targets()
    index = returns.index
    allocation = PROFILE["allocation"]
    growth, crypto = allocation["medio"], allocation["breve"]
    core = {ticker: weight * allocation["lungo"] for ticker, weight in CORE_WEIGHTS.items()}
    trend = trend_targets(aligned_prices([*CORE_WEIGHTS, "QQQ", "BTC-USD"])["BTC-USD"], index, "W-FRI")
    total = pd.DataFrame({**core, "QQQ": growth, "BTC-USD": crypto * trend, "CASH": crypto * (1 - trend)},
                         index=trend.index)
    portfolios = {
        "Nucleo": fixed_targets(index, CORE_WEIGHTS),
        "70/20/10 sempre investito": fixed_targets(index, {**core, "QQQ": growth, "BTC-USD": crypto}),
        "70/20/10 con filtro BTC": total,
        "70/20/10 con filtro BTC + regime sul nucleo": with_regime,
    }
    rows += run_block("Portafoglio", portfolios, returns, ETF_COST)
    return pd.DataFrame(rows)


def main() -> None:
    results = run_all()
    RESULTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    results.to_csv(RESULTS_FILE, index=False)
    with pd.option_context("display.width", 220, "display.max_columns", None, "display.float_format", "{:.3f}".format):
        print(results.to_string(index=False))


if __name__ == "__main__":
    main()
