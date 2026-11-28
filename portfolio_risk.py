#!/usr/bin/env python3
"""
Rischio del portafoglio intero (punto 2.4) e prove di stress (punto 2.5).

- Giornata e mese brutti: perdita che si supera circa 1 volta su 20, dal movimento
  atteso GARCH di ogni posizione e dalle correlazioni settimanali degli ultimi 2 anni.
- Quota di rischio: quanto del rischio totale viene da ogni posizione. Una posizione
  piccola ma molto agitata può pesare più di una grande e tranquilla.
- Gruppi: posizioni che si muovono quasi insieme e quindi sono in pratica una sola
  scommessa.
- Prove di stress: il portafoglio di oggi nelle grandi crisi passate, dal massimo al
  minimo dell'S&P 500. Chi non esisteva allora è approssimato con strumenti simili o
  con il Nasdaq moltiplicato per la sua sensibilità (beta).

Semplificazioni: rendimenti in valuta locale, senza l'effetto del cambio con l'euro;
le correlazioni usano rendimenti settimanali perché le borse chiudono a orari diversi.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

import market_history
import volatility
from risk_rules import PROFILE

Z_ONE_IN_20 = 1.645
CORR_WEEKS = 104
CLUSTER_CORR = 0.7
# Avviso se una posizione porta almeno il 10% del rischio e più di 2,5 volte il suo peso.
MIN_RISK_SHARE = 0.10
RISK_TO_WEIGHT = 2.5
MIN_PROXY_RETURN = -0.90
MISSING_CORR = 0.5
BETA_PROXY = "QQQ"
BETA_LIMITS = (0.5, 3.0)
SCENARIOS = {
    "Crisi finanziaria 2008": ("2007-10-09", "2009-03-09"),
    "Crisi dell'euro 2011": ("2011-04-29", "2011-10-03"),
    "Covid 2020": ("2020-02-19", "2020-03-23"),
    "Inflazione e tassi 2022": ("2022-01-03", "2022-10-12"),
}
# Per gli UCITS nati dopo le crisi: gli equivalenti americani con storia lunga.
PROXIES = {
    "VWCE.DE": {"SPY": 0.6, "EFA": 0.3, "EEM": 0.1},
    "EUNH.DE": {"IEF": 1.0},
    "4GLD.DE": {"GLD": 1.0},
}


def _prices(ticker: str) -> pd.Series | None:
    path = market_history.PRICES_DIR / market_history._ticker_filename(ticker)
    if not path.exists():
        return None
    frame = pd.read_csv(path, index_col="Date", parse_dates=True)
    prices = frame["Adj Close"].fillna(frame["Close"]) if "Adj Close" in frame else frame["Close"]
    return prices[prices > 0].dropna()


def weekly_returns(tickers: list[str]) -> pd.DataFrame:
    series = {t: p.resample("W-FRI").last() for t in tickers if (p := _prices(t)) is not None}
    return pd.DataFrame(series).pct_change(fill_method=None).iloc[-CORR_WEEKS:]


def _beta(ticker: str) -> float:
    returns = weekly_returns([ticker, BETA_PROXY]).dropna()
    if len(returns) < 26:
        return 1.0
    beta = returns[ticker].cov(returns[BETA_PROXY]) / returns[BETA_PROXY].var()
    return float(np.clip(beta, *BETA_LIMITS))


def _clusters(corr: pd.DataFrame, weights: pd.Series) -> list[dict]:
    """Gruppi di posizioni collegate da correlazioni sopra CLUSTER_CORR."""
    tickers, seen, groups = list(corr.index), set(), []
    for start in tickers:
        if start in seen:
            continue
        group, queue = [], [start]
        while queue:
            current = queue.pop()
            if current in seen:
                continue
            seen.add(current)
            group.append(current)
            queue += [t for t in tickers if t not in seen and corr.loc[current, t] > CLUSTER_CORR]
        if len(group) > 1:
            groups.append({"tickers": sorted(group), "weight": float(weights[group].sum())})
    return groups


def portfolio_risk(positions: dict[str, float], cash: float) -> dict | None:
    """positions: {ticker: valore in euro}. Ritorna perdite tipiche, quote di rischio e gruppi."""
    positions = {t: v for t, v in positions.items() if v > 0}
    if not positions:
        return None
    total = sum(positions.values()) + cash
    tickers = list(positions)
    weights = pd.Series(positions) / total
    moves = {}
    for ticker in tickers:
        forecast = volatility.forecast_ticker(ticker)
        if forecast is None:
            return None
        moves[ticker] = forecast
    corr = weekly_returns(tickers).corr().reindex(index=tickers, columns=tickers)
    matrix = corr.fillna(MISSING_CORR).to_numpy(copy=True)
    np.fill_diagonal(matrix, 1.0)
    corr = pd.DataFrame(matrix, index=tickers, columns=tickers)

    def sigma(period: str) -> tuple[float, np.ndarray]:
        vols = np.array([moves[t][f"move_{period}"] for t in tickers])
        covariance = np.outer(vols, vols) * corr.to_numpy()
        w = weights.to_numpy()
        return float(np.sqrt(w @ covariance @ w)), covariance @ w

    day, marginal = sigma("giorno")
    month, _ = sigma("mese")
    shares = weights.to_numpy() * marginal / day ** 2
    clusters = _clusters(corr, weights)
    standalone = sum(weights[t] * moves[t]["move_giorno"] for t in tickers)
    contributions = sorted(
        ({"ticker": t, "weight": float(weights[t]), "risk_share": float(s)} for t, s in zip(tickers, shares)),
        key=lambda row: row["risk_share"], reverse=True,
    )
    return {
        "value": total,
        "bad_day_eur": Z_ONE_IN_20 * day * total,
        "bad_day_pct": Z_ONE_IN_20 * day,
        "bad_month_eur": Z_ONE_IN_20 * month * total,
        "bad_month_pct": Z_ONE_IN_20 * month,
        "diversification": float(standalone / day),
        "contributions": contributions,
        "clusters": clusters,
        "warnings": _risk_warnings(contributions, clusters),
    }


def _risk_warnings(contributions: list[dict], clusters: list[dict]) -> list[str]:
    warnings = []
    for row in contributions:
        if row["risk_share"] >= MIN_RISK_SHARE and row["risk_share"] > RISK_TO_WEIGHT * row["weight"]:
            warnings.append(f"{row['ticker']} vale il {row['weight']:.0%} del portafoglio ma porta il "
                            f"{row['risk_share']:.0%} del rischio.")
    for group in clusters:
        if len(group["tickers"]) >= 3:
            warnings.append(f"{', '.join(group['tickers'])} si muovono quasi insieme: sono in pratica "
                            f"una sola scommessa del {group['weight']:.0%}.")
    return warnings


def _period_return(prices: pd.Series | None, start: str, end: str) -> float | None:
    """Rendimento tra due date, se la serie copre l'inizio della crisi."""
    if prices is None or prices.index[0] > pd.Timestamp(start) + pd.Timedelta(days=7):
        return None
    before = prices.loc[:start]
    after = prices.loc[:end]
    if before.empty or after.empty:
        return None
    return float(after.iloc[-1] / before.iloc[-1] - 1)


def scenario_return(ticker: str, start: str, end: str) -> tuple[float, str]:
    actual = _period_return(_prices(ticker), start, end)
    if actual is not None:
        return actual, "dati reali"
    if ticker in PROXIES:
        parts = {p: _period_return(_prices(p), start, end) for p in PROXIES[ticker]}
        if all(r is not None for r in parts.values()):
            return sum(w * parts[p] for p, w in PROXIES[ticker].items()), "approssimato con " + "+".join(PROXIES[ticker])
    beta = _beta(ticker)
    # una relazione lineare esagera nei crolli: senza tetto un beta alto darebbe perdite oltre il 100%
    return max(beta * _period_return(_prices(BETA_PROXY), start, end), MIN_PROXY_RETURN), f"Nasdaq × {beta:.1f}"


def stress_tests(positions: dict[str, float], cash: float) -> list[dict]:
    """Perdita del portafoglio di oggi in ogni crisi, confrontata con il calo massimo accettato."""
    total = sum(positions.values()) + cash
    results = []
    for name, (start, end) in SCENARIOS.items():
        details = []
        change = 0.0
        for ticker, value in positions.items():
            ret, method = scenario_return(ticker, start, end)
            change += value / total * ret
            details.append({"ticker": ticker, "return": ret, "method": method})
        results.append({
            "scenario": name, "start": start, "end": end, "return": change, "eur": change * total,
            "over_limit": change <= -PROFILE["max_drawdown"], "details": details,
        })
    return results
