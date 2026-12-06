#!/usr/bin/env python3
"""
Strategie per orizzonte (fase 4), costruite sulle regole semplici che hanno retto alla
fase 3. Tutte nette di tasse italiane (tax_rules.py) e di costi, in due scenari:
- "broker 1 €": 1 € a ordine più lo spread;
- "broker 0 €": solo lo spread, come nei broker con ordini e piani di accumulo gratuiti.
La commissione fissa pesa in proporzione all'importo di ogni posizione, quindi dipende
dal capitale: si usa quello del profilo di rischio.

- 4.1 breve: rotazione settimanale tra le crypto, solo sopra la media a 200 giorni.
- 4.2 medio: rotazione mensile tra le aziende in crescita per forza relativa a 6 mesi,
  solo se sopra la media a 200 giorni. Attenzione: le aziende sono scelte oggi tra
  quelle andate bene, quindi i rendimenti assoluti sono ottimistici; il confronto
  corretto è con le stesse aziende a pesi uguali.
- 4.3 lungo: piano di accumulo mensile sul nucleo con il regime, confrontando chi compra
  tutti gli ETF ogni mese con chi compra solo il più sottopesato.
- 4.4 allocazione tra i tre orizzonti, tra poche combinazioni fissate in anticipo.

Uso:
    python3 strategies.py        # salva strategies/results.csv
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd

import backtest
import growth_screener
import tax_rules
from risk_rules import PROFILE

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)
RESULTS_FILE = DATA_DIR / "strategies" / "results.csv"

CAPITAL = float(PROFILE["starting_capital_eur"])
ALLOCATION = PROFILE["allocation"]
COMMISSION = PROFILE["costs"]["commission_eur"]
CRYPTO_SPREAD = PROFILE["costs"]["crypto_spread"]
SPREAD = 0.001
BROKERS = {"broker 1 €": COMMISSION, "broker 0 €": 0.0}

CRYPTO = ["BTC-USD", "ETH-USD", "XRP-USD", "SOL-USD", "BNB-USD", "ADA-USD"]
CRYPTO_PICKS = 2
CRYPTO_MOMENTUM_DAYS = 28
STOCK_PICKS = 5
STOCK_MOMENTUM_DAYS = 126
KEEP_RANK = 10
TREND_DAYS = 200
START = "2005-01-01"
PAC_MONTHLY = 100.0
ALLOCATIONS = {
    "70/20/10 (attuale)": (0.70, 0.20, 0.10),
    "80/20/0": (0.80, 0.20, 0.0),
    "80/10/10": (0.80, 0.10, 0.10),
    "90/10/0": (0.90, 0.10, 0.0),
    "60/30/10": (0.60, 0.30, 0.10),
}


def _prices(tickers: list[str], calendar: str) -> pd.DataFrame:
    """Prezzi sul calendario di calendar, vuoti prima della quotazione."""
    prices = backtest.load_prices([calendar, *tickers])
    prices = prices.loc[prices[calendar].notna()].ffill(limit=5)
    return prices[tickers]


def _returns(prices: pd.DataFrame) -> pd.DataFrame:
    returns = prices.pct_change(fill_method=None).fillna(0.0)
    bills = backtest.load_prices(["^IRX"])["^IRX"].reindex(returns.index).ffill()
    returns["CASH"] = bills.fillna(0) / 100 / backtest.periods_per_year(returns.index)
    return returns.iloc[1:]


def rotation_targets(prices: pd.DataFrame, frequency: str, picks: int, momentum_days: int,
                     keep_rank: int | None = None, score: pd.DataFrame | None = None) -> pd.DataFrame:
    """A ogni data, pesi uguali sui picks titoli con il momentum migliore tra quelli
    sopra la media a 200 giorni; i posti non coperti restano liquidi. Con keep_rank un
    titolo già in portafoglio resta finché è tra i primi keep_rank, per comprare e
    vendere meno. Con score la classifica usa quel punteggio al posto del momentum."""
    momentum = prices / prices.shift(momentum_days) - 1 if score is None else score
    above = prices > prices.rolling(TREND_DAYS).mean()
    dates = backtest.rebalance_dates(prices.index, frequency)
    rows, held = [], []
    for date in dates:
        ranking = list(momentum.loc[date][above.loc[date]].dropna().sort_values(ascending=False).index)
        kept = [t for t in held if t in ranking[:keep_rank]] if keep_rank else []
        chosen = (kept + [t for t in ranking if t not in kept])[:picks]
        held = chosen
        row = {ticker: 1.0 / picks for ticker in chosen}
        row["CASH"] = 1.0 - len(chosen) / picks
        rows.append(row)
    return pd.DataFrame(rows, index=dates).fillna(0.0)


def equal_weight_targets(prices: pd.DataFrame, frequency: str) -> pd.DataFrame:
    """Tutti i titoli già quotati da almeno un anno, a pesi uguali."""
    listed = prices.notna() & prices.shift(252).notna()
    dates = backtest.rebalance_dates(prices.index, frequency)
    frame = listed.loc[dates].astype(float)
    return frame.div(frame.sum(axis=1).replace(0, np.nan), axis=0).fillna(0.0).assign(CASH=0.0)


def per_trade_cost(position_eur: float, commission: float, crypto: bool) -> float:
    """Costo per euro scambiato, una sola direzione, come lo vuole backtest.simulate."""
    if crypto:
        return commission / position_eur + CRYPTO_SPREAD + SPREAD / 2
    return commission / position_eur + SPREAD / 2


def run(name: str, horizon: str, broker: str, targets: pd.DataFrame, returns: pd.DataFrame,
        cost: float) -> tuple[dict, pd.Series]:
    targets = targets.loc[targets.index >= START].dropna(how="all")
    gross, turnover, _ = backtest.simulate(returns, targets, cost)
    net, _, final_net = backtest.simulate(returns, targets, cost, taxed=True)
    years = len(net) / backtest.periods_per_year(net.index)
    row = {"orizzonte": horizon, "broker": broker, "strategia": name,
           **backtest.metrics(gross, returns["CASH"], turnover),
           "rendimento_netto_tasse": final_net ** (1 / years) - 1}
    recent = gross.loc["2018-01-01":]
    if gross.index[0] < pd.Timestamp("2018-01-01"):
        recent_years = len(recent) / backtest.periods_per_year(recent.index)
        row["rendimento_dal_2018"] = (recent.iloc[-1] / recent.iloc[0]) ** (1 / recent_years) - 1
    return row, net


def short_term(broker: str, commission: float) -> tuple[list[dict], dict]:
    prices = _prices(CRYPTO, "BTC-USD")
    returns = _returns(prices)
    # BTC da solo occupa tutta la quota a breve, la rotazione la divide tra CRYPTO_PICKS posizioni
    single = per_trade_cost(CAPITAL * ALLOCATION["breve"], commission, crypto=True)
    rotation = per_trade_cost(CAPITAL * ALLOCATION["breve"] / CRYPTO_PICKS, commission, crypto=True)
    strategies = {
        "BTC sempre investito": backtest.fixed_targets(returns.index, {"BTC-USD": 1.0}, "W-FRI"),
        "BTC sopra la media 200 (attuale)": backtest.single_asset_targets(
            "BTC-USD", backtest.trend_targets(prices["BTC-USD"], returns.index, "W-FRI")),
        f"rotazione crypto, migliori {CRYPTO_PICKS} a 4 settimane": rotation_targets(
            prices, "W-FRI", CRYPTO_PICKS, CRYPTO_MOMENTUM_DAYS),
    }
    rows, series = [], {}
    for name, targets in strategies.items():
        cost = rotation if name.startswith("rotazione") else single
        row, net = run(name, "breve", broker, targets.loc[targets.index >= returns.index[TREND_DAYS]], returns, cost)
        rows.append(row)
        series[name] = net
    return rows, series


def medium_term(broker: str, commission: float) -> tuple[list[dict], dict]:
    stocks = list(growth_screener.tracked_companies().values())
    prices = _prices([*stocks, "QQQ"], "SPY")
    returns = _returns(prices)
    cost = per_trade_cost(CAPITAL * ALLOCATION["medio"] / STOCK_PICKS, commission, crypto=False)
    stock_prices = prices[stocks]
    strategies = {
        "Nasdaq 100 (QQQ)": backtest.fixed_targets(returns.index, {"QQQ": 1.0}),
        "tutte le aziende a pesi uguali": equal_weight_targets(stock_prices, "ME"),
        f"rotazione mensile, migliori {STOCK_PICKS} a 6 mesi": rotation_targets(
            stock_prices, "ME", STOCK_PICKS, STOCK_MOMENTUM_DAYS),
        f"rotazione mensile, migliori {STOCK_PICKS}, tiene finché tra i primi {KEEP_RANK}": rotation_targets(
            stock_prices, "ME", STOCK_PICKS, STOCK_MOMENTUM_DAYS, KEEP_RANK),
        f"rotazione mensile, migliori 3, tiene finché tra i primi {KEEP_RANK}": rotation_targets(
            stock_prices, "ME", 3, STOCK_MOMENTUM_DAYS, KEEP_RANK),
    }
    # le aziende a pesi uguali hanno molte posizioni piccole: costo per posizione più alto
    listed = int(equal_weight_targets(stock_prices, "ME").iloc[-1].gt(0).sum())
    costs = {f"rotazione mensile, migliori 3, tiene finché tra i primi {KEEP_RANK}":
             per_trade_cost(CAPITAL * ALLOCATION["medio"] / 3, commission, False),
             "tutte le aziende a pesi uguali": per_trade_cost(CAPITAL * ALLOCATION["medio"] / listed, commission, False),
             "Nasdaq 100 (QQQ)": per_trade_cost(CAPITAL * ALLOCATION["medio"], commission, False)}
    rows, series = [], {}
    for name, targets in strategies.items():
        row, net = run(name, "medio", broker, targets, returns, costs.get(name, cost))
        rows.append(row)
        series[name] = net
    return rows, series


def long_term(broker: str, commission: float) -> tuple[list[dict], dict]:
    prices = backtest.aligned_prices(list(backtest.CORE_WEIGHTS))
    returns = backtest.load_returns(prices)
    cost = per_trade_cost(CAPITAL * ALLOCATION["lungo"] / len(backtest.CORE_WEIGHTS), commission, False)
    strategies = {
        "Nucleo": backtest.fixed_targets(returns.index, backtest.CORE_WEIGHTS),
        "Nucleo + regime (attuale)": backtest.core_with_equity_scale(backtest.regime_scale(returns.index, False)),
    }
    rows, series = [], {}
    for name, targets in strategies.items():
        row, net = run(name, "lungo", broker, targets, returns, cost)
        rows.append(row)
        series[name] = net
    rows += [accumulation_plan(prices, broker, commission, one_at_a_time) for one_at_a_time in (False, True)]
    return rows, series


def _irr(flows: list[float], final: float, per_year: int = 12) -> float:
    """Rendimento annuo di un piano con versamenti mensili, per bisezione."""
    low, high = -0.99, 1.0
    for _ in range(100):
        rate = (low + high) / 2
        monthly = (1 + rate) ** (1 / per_year)
        value = sum(f * monthly ** (len(flows) - i) for i, f in enumerate(flows))
        low, high = (rate, high) if value < final else (low, rate)
    return rate


def accumulation_plan(prices: pd.DataFrame, broker: str, commission: float, one_at_a_time: bool) -> dict:
    """Piano di accumulo: CAPITAL all'inizio e PAC_MONTHLY ogni mese sul nucleo, con la
    parte azionaria guidata dal regime. Non vende mai: ogni versamento va a ciò che è
    sottopeso, così le tasse si pagano solo alla fine."""
    monthly = prices.resample("ME").last().loc[START:]
    scale = backtest.regime_scale(prices.index, False).reindex(monthly.index, method="ffill").fillna(1.0)
    tickers = list(backtest.CORE_WEIGHTS)
    holdings = pd.Series(0.0, index=tickers)
    basis = pd.Series(0.0, index=tickers)
    flows, paid = [], 0.0
    previous = None
    for date, row in monthly.iterrows():
        if previous is not None:
            holdings *= row / previous
            holdings *= 1 - tax_rules.STAMP_DUTY / 12
        amount = CAPITAL if previous is None else PAC_MONTHLY
        flows.append(amount)
        weights = pd.Series({t: w * (scale[date] if t in backtest.EQUITIES else 1.0) for t, w in backtest.CORE_WEIGHTS.items()})
        weights /= weights.sum()
        gap = (weights * (holdings.sum() + amount) - holdings).clip(lower=0)
        if one_at_a_time and previous is not None:
            buys = pd.Series(0.0, index=tickers)
            buys[gap.idxmax()] = amount
        else:
            buys = gap / gap.sum() * amount if gap.sum() > 0 else weights * amount
        fees = sum(commission + b * SPREAD / 2 for b in buys if b > 0)
        buys *= (amount - fees) / amount
        paid += fees
        holdings += buys
        basis += buys
        previous = row
    ledger = tax_rules.TaxLedger()
    year = monthly.index[-1].year
    tax = sum(ledger.realize(t, holdings[t] - basis[t], year) for t in tickers)
    final = holdings.sum() - tax
    name = "PAC 100 €/mese, " + ("un solo ETF al mese" if one_at_a_time else "tutti gli ETF ogni mese")
    return {"orizzonte": "lungo", "broker": broker, "strategia": name, "dal": monthly.index[0].date().isoformat(),
            "versato": sum(flows), "valore_netto_finale": final, "commissioni_totali": paid,
            "rendimento_netto_tasse": _irr(flows, final)}


def combined(series: dict[str, pd.Series], broker: str) -> list[dict]:
    """Le tre strategie attuali insieme, ribilanciate ogni mese, per ogni allocazione."""
    parts = {"lungo": series["Nucleo + regime (attuale)"], "medio": series[f"rotazione mensile, migliori {STOCK_PICKS}, tiene finché tra i primi {KEEP_RANK}"],
             "breve": series["BTC sopra la media 200 (attuale)"]}
    monthly = pd.DataFrame({k: v.resample("ME").last() for k, v in parts.items()}).dropna().pct_change().dropna()
    # stessa combinazione con il Nasdaq 100 al posto della rotazione, per il broker da 1 €
    monthly["medio_qqq"] = series["Nasdaq 100 (QQQ)"].resample("ME").last().pct_change().reindex(monthly.index)
    rows = []
    for name, weights in {**ALLOCATIONS, "70/20/10 con Nasdaq 100 al posto della rotazione": (0.70, 0.0, 0.10, 0.20)}.items():
        weights = (*weights, 0.0) if len(weights) == 3 else weights
        returns = monthly @ np.array(weights)
        value = (1 + returns).cumprod()
        years = len(returns) / 12
        rows.append({"orizzonte": "insieme", "broker": broker, "strategia": name,
                     "dal": monthly.index[0].date().isoformat(),
                     "rendimento_netto_tasse": value.iloc[-1] ** (1 / years) - 1,
                     "volatilita": returns.std() * 12 ** 0.5,
                     "max_drawdown": (value / value.cummax() - 1).min(),
                     "anno_peggiore": value.resample("YE").last().pct_change().min()})
    return rows


def run_all() -> pd.DataFrame:
    rows = []
    for broker, commission in BROKERS.items():
        series = {}
        for block in (short_term, medium_term, long_term):
            block_rows, block_series = block(broker, commission)
            rows += block_rows
            series.update(block_series)
        rows += combined(series, broker)
    return pd.DataFrame(rows)


def main() -> None:
    results = run_all()
    RESULTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    results.to_csv(RESULTS_FILE, index=False)
    columns = ["orizzonte", "broker", "strategia", "dal", "rendimento_annuo", "rendimento_netto_tasse", "max_drawdown",
               "anno_peggiore", "turnover_annuo", "rendimento_dal_2018", "versato", "valore_netto_finale", "commissioni_totali"]
    with pd.option_context("display.width", 250, "display.max_columns", None, "display.float_format", "{:.3f}".format):
        print(results.reindex(columns=columns).to_string(index=False))


if __name__ == "__main__":
    main()
