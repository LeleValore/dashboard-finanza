#!/usr/bin/env python3
"""
Portafoglio virtuale da 1.000 € che applica ogni giorno le regole del backtest con
prezzi veri, commissioni e tasse italiane simulate (vedi tax_rules.py), senza toccare
denaro reale. Lo stato resta in
paper/: portfolio.json (posizioni), trades.csv (operazioni), history.csv (valore).

Regole: nucleo 70% e crescita 20% si rivedono una volta al mese, BTC 10% una volta a
settimana, solo se sopra la media a 200 giorni (altrimenti quella quota resta liquida).
La parte azionaria del nucleo segue il regime di mercato (backtest.REGIME_SCALE): 100%
in risk-on, 75% in neutrale, 50% in risk-off; la quota tolta resta liquida.

Costi prudenti di un broker economico qualsiasi (risk_profile.json): gli acquisti degli
ETF passano da un piano di accumulo (savings_plan_eur), ogni altro ordine costa
commission_eur, le crypto anche lo spread. Si approssima il piano di accumulo con un
acquisto mensile dell'importo che serve. Fino al 19/12/2026 i costi erano quelli di
Trade Republic (1 € a ordine, piano gratuito).

Varianti (VARIANTS), ognuna con la sua cartella: "principale" ruota tra le aziende in
crescita, "nasdaq" tiene al loro posto un ETF sul Nasdaq 100. La prova dirà quale tenere.
Un'operazione parte solo se sposta più di REBALANCE_BAND del patrimonio: con importi
così piccoli la commissione fissa consumerebbe il rendimento. Si assume la possibilità
di comprare frazioni di quota, che non tutti i broker offrono.
"""

from __future__ import annotations

import csv
import datetime
import json
import os
from pathlib import Path

import pandas as pd
import yfinance as yf

import market_history
import regime
import tax_rules
from risk_rules import PROFILE

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)
PAPER_DIR = DATA_DIR / "paper"
# variante: ETF al posto della rotazione delle aziende in crescita (None = rotazione)
VARIANTS = {"principale": None, "nasdaq": "SXRV.DE"}
TRADE_FIELDS = ["date", "ticker", "side", "amount_eur", "price_eur", "commission_eur", "tax_eur", "reason"]

STARTING_CAPITAL = float(PROFILE["starting_capital_eur"])
COMMISSION_EUR = PROFILE["costs"]["commission_eur"]
SAVINGS_PLAN_EUR = PROFILE["costs"]["savings_plan_eur"]
CRYPTO_SPREAD = PROFILE["costs"]["crypto_spread"]
REBALANCE_BAND = PROFILE["costs"]["rebalance_band"]

CORE_WEIGHT = PROFILE["allocation"]["lungo"]
GROWTH_WEIGHT = PROFILE["allocation"]["medio"]
CRYPTO_WEIGHT = PROFILE["allocation"]["breve"]
CORE_POSITIONS = {"VWCE.DE": 0.60, "EUNH.DE": 0.25, "4GLD.DE": 0.15}
CORE_EQUITIES = {"VWCE.DE"}
# Stessi valori di backtest.REGIME_SCALE, verificati dal 2005 (punto 2.3 della roadmap).
REGIME_SCALE = {"risk-on": 1.0, "neutrale": 0.75, "risk-off": 0.5}
CRYPTO_TICKER = "BTC-USD"
BENCHMARK = "VWCE.DE"
GROWTH_POSITIONS = 5
GROWTH_KEEP_RANK = 10
TREND_DAYS = 200
# Confronto di ogni parte del portafoglio per la fase 7: lungo contro l'azionario globale,
# medio contro il Nasdaq 100, breve contro BTC sempre investito.
SLEEVE_BENCHMARKS = {"lungo": "VWCE.DE", "medio": "SXRV.DE", "breve": CRYPTO_TICKER}
SLEEVE_FIELDS = ["date", *SLEEVE_BENCHMARKS, *(f"confronto_{s}" for s in SLEEVE_BENCHMARKS)]
PLAN_TICKERS = {*CORE_POSITIONS, *(t for t in VARIANTS.values() if t)}


def _last_close(ticker: str) -> float | None:
    path = market_history.PRICES_DIR / market_history._ticker_filename(ticker)
    if not path.exists():
        return None
    close = pd.read_csv(path)["Close"].dropna()
    return float(close.iloc[-1]) if len(close) else None


def _above_trend(ticker: str) -> bool:
    path = market_history.PRICES_DIR / market_history._ticker_filename(ticker)
    close = pd.read_csv(path)["Close"].dropna()
    return bool(close.iloc[-1] > close.iloc[-TREND_DAYS:].mean())


def _eur_rate(currency: str) -> float | None:
    if currency == "EUR":
        return 1.0
    try:
        close = yf.Ticker(f"{currency}EUR=X").history(period="5d")["Close"].dropna()
        return float(close.iloc[-1])
    except Exception as exc:
        print(f"⚠️  cambio {currency}/EUR non disponibile ({exc})")
        return None


def _prices_eur(currencies: dict[str, str]) -> dict[str, float] | None:
    """Prezzi in euro per {ticker: valuta}, o None se ne manca anche uno solo:
    meglio saltare un giorno che valorizzare il portafoglio con dati parziali."""
    rates = {currency: _eur_rate(currency) for currency in set(currencies.values())}
    prices = {}
    for ticker, currency in currencies.items():
        close = _last_close(ticker)
        if close is None or rates[currency] is None:
            print(f"⚠️  prezzo non disponibile per {ticker}, portafoglio virtuale non aggiornato")
            return None
        prices[ticker] = close * rates[currency]
    return prices


def folder(variant: str) -> Path:
    return PAPER_DIR if variant == "principale" else DATA_DIR / f"paper_{variant}"


def _load_state(path: Path) -> dict:
    if (path / "portfolio.json").exists():
        return json.loads((path / "portfolio.json").read_text(encoding="utf-8"))
    return {
        "started": datetime.date.today().isoformat(),
        "cash": STARTING_CAPITAL,
        "positions": {},
        "currencies": {},
        "benchmark_units": None,
        "last_monthly": None,
        "last_weekly": None,
        "commissions": 0.0,
        "basis": {},
        "tax_losses": [],
        "taxes": 0.0,
        "stamp_duty": 0.0,
    }


def _add_tax_fields(state: dict, path: Path) -> None:
    """Gli stati creati prima delle tasse non hanno i prezzi di carico: si ricostruiscono
    rileggendo le operazioni, e lo stesso file riceve la colonna tax_eur."""
    if "basis" in state:
        return
    state.update(basis={}, tax_losses=[], taxes=0.0, stamp_duty=0.0)
    trades_file = path / "trades.csv"
    if not trades_file.exists():
        return
    with trades_file.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    units, ledger = {}, tax_rules.TaxLedger(state["tax_losses"])
    for row in rows:
        ticker, amount, price = row["ticker"], float(row["amount_eur"]), float(row["price_eur"])
        if row["side"] == "buy":
            units[ticker] = units.get(ticker, 0.0) + amount / price
            state["basis"][ticker] = state["basis"].get(ticker, 0.0) + amount
        else:
            share = min(amount / price / units[ticker], 1.0)
            ledger.realize(ticker, amount - state["basis"][ticker] * share, int(row["date"][:4]))
            state["basis"][ticker] *= 1 - share
            units[ticker] -= amount / price
        row.setdefault("tax_eur", "0")
    state["tax_losses"] = ledger.losses
    state["basis"] = {t: b for t, b in state["basis"].items() if t in state["positions"]}
    with trades_file.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=TRADE_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def _portfolio_value(state: dict, prices: dict[str, float]) -> float:
    return state["cash"] + sum(units * prices[t] for t, units in state["positions"].items())


def _commission(ticker: str, amount: float) -> float:
    """Acquisti di ETF dal piano di accumulo, tutto il resto come ordine singolo."""
    if ticker == CRYPTO_TICKER:
        return COMMISSION_EUR + abs(amount) * CRYPTO_SPREAD
    if amount > 0 and ticker in PLAN_TICKERS:
        return SAVINGS_PLAN_EUR
    return COMMISSION_EUR


def _trade(state: dict, path: Path, ticker: str, amount: float, price: float, today: str, reason: str) -> None:
    """Esegue una compravendita di amount euro (negativo per vendere) e la registra.
    Su una vendita trattiene la tassa sulla plusvalenza, come farebbe la banca."""
    commission = _commission(ticker, amount)
    tax = 0.0
    if amount > 0:
        amount = min(amount, state["cash"] - commission)
        if amount <= 0:
            return
        state["basis"][ticker] = state["basis"].get(ticker, 0.0) + amount
    else:
        held = state["positions"][ticker] * price
        share = min(-amount / held, 1.0)
        basis = state["basis"].get(ticker, 0.0)
        ledger = tax_rules.TaxLedger(state["tax_losses"])
        tax = ledger.realize(ticker, -amount - commission - basis * share, int(today[:4]))
        state["tax_losses"] = ledger.losses
        state["basis"][ticker] = basis * (1 - share)
    units = amount / price
    state["positions"][ticker] = state["positions"].get(ticker, 0.0) + units
    if state["positions"][ticker] <= 1e-9:
        del state["positions"][ticker]
        state["basis"].pop(ticker, None)
    state["cash"] -= amount + commission + tax
    state["commissions"] += commission
    state["taxes"] += tax
    trades_file = path / "trades.csv"
    new_file = not trades_file.exists()
    with trades_file.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        if new_file:
            writer.writerow(TRADE_FIELDS)
        writer.writerow([today, ticker, "buy" if amount > 0 else "sell", round(abs(amount), 2),
                         round(price, 4), round(commission, 2), round(tax, 2), reason])


def _apply_targets(state: dict, path: Path, targets: dict[str, float], managed: set[str],
                   prices: dict[str, float], today: str, reason: str) -> None:
    """Porta i titoli in managed ai pesi di targets. Prima le vendite, per avere liquidità."""
    total = _portfolio_value(state, prices)
    orders = {}
    for ticker in managed:
        current = state["positions"].get(ticker, 0.0) * prices[ticker]
        delta = targets.get(ticker, 0.0) * total - current
        closing = ticker not in targets and current > 0
        if closing or abs(delta) >= REBALANCE_BAND * total:
            orders[ticker] = -current if closing else delta
    for ticker, amount in sorted(orders.items(), key=lambda item: item[1]):
        _trade(state, path, ticker, amount, prices[ticker], today, reason)


def _select_growth(state: dict, screened: list[dict]) -> list[str]:
    """Tiene le posizioni ancora tra le prime GROWTH_KEEP_RANK, così un piccolo
    cambio di classifica non genera commissioni, e completa con le migliori candidate."""
    candidates = [row["ticker"] for row in screened if row["strong_growth"]]
    keep_zone = set(candidates[:GROWTH_KEEP_RANK])
    selected = [t for t in state["positions"] if t in state.get("growth", []) and t in keep_zone]
    for ticker in candidates:
        if len(selected) >= GROWTH_POSITIONS:
            break
        if ticker not in selected:
            selected.append(ticker)
    return selected


def update_portfolio(screened: list[dict], variant: str = "principale") -> dict | None:
    """Aggiornamento giornaliero. Rilanciarlo nello stesso giorno non ripete le operazioni."""
    path = folder(variant)
    growth_etf = VARIANTS[variant]
    path.mkdir(parents=True, exist_ok=True)
    state = _load_state(path)
    _add_tax_fields(state, path)
    today = datetime.date.today()
    month, week = today.strftime("%Y-%m"), today.strftime("%G-W%V")

    state["currencies"].update({row["ticker"]: row["currency"] for row in screened if row.get("currency")})
    state["currencies"].update({ticker: "EUR" for ticker in [*CORE_POSITIONS, *VARIANTS.values()] if ticker})
    state["currencies"][CRYPTO_TICKER] = "USD"
    held = set(state["positions"]) | set(CORE_POSITIONS) | set(SLEEVE_BENCHMARKS.values())
    candidates = {growth_etf} if growth_etf else {row["ticker"] for row in screened if row["strong_growth"]}
    prices = _prices_eur({t: state["currencies"][t] for t in held | candidates if t in state["currencies"]})
    if prices is None:
        return None

    _record_sleeves(path, state, prices, today.isoformat())

    if state["benchmark_units"] is None:
        state["benchmark_units"] = STARTING_CAPITAL / prices[BENCHMARK]

    if state["last_monthly"] != month and screened:
        stamp = _portfolio_value(state, prices) * tax_rules.STAMP_DUTY / 12
        state["cash"] -= stamp
        state["stamp_duty"] += stamp
        growth = [growth_etf] if growth_etf else _select_growth(state, screened)
        previous_growth = set(state.get("growth", []))
        try:
            state_regime = regime.current()["regime"]
        except Exception as exc:
            print(f"⚠️  regime non disponibile ({exc}), nucleo pieno")
            state_regime = "risk-on"
        scale = REGIME_SCALE[state_regime]
        targets = {t: w * CORE_WEIGHT * (scale if t in CORE_EQUITIES else 1.0) for t, w in CORE_POSITIONS.items()}
        targets.update({t: GROWTH_WEIGHT / len(growth) for t in growth})
        _apply_targets(state, path, targets, set(targets) | previous_growth, prices, today.isoformat(),
                       f"revisione mensile, regime {state_regime}")
        state["growth"] = growth
        state["last_monthly"] = month

    if state["last_weekly"] != week:
        target = {CRYPTO_TICKER: CRYPTO_WEIGHT} if _above_trend(CRYPTO_TICKER) else {}
        _apply_targets(state, path, target, {CRYPTO_TICKER}, prices, today.isoformat(), "revisione settimanale BTC")
        state["last_weekly"] = week

    state["last_holdings"] = dict(state["positions"])
    state["last_prices"] = {t: prices[t] for t in set(state["positions"]) | set(SLEEVE_BENCHMARKS.values())}
    (path / "portfolio.json").write_text(json.dumps(state, indent=2), encoding="utf-8")
    value = _portfolio_value(state, prices)
    benchmark = state["benchmark_units"] * prices[BENCHMARK]
    _record_history(path, today.isoformat(), value, benchmark)
    return {"variant": variant, **_summary(state, path, prices, value, benchmark)}


def sleeve(ticker: str) -> str:
    if ticker in CORE_POSITIONS:
        return "lungo"
    return "breve" if ticker == CRYPTO_TICKER else "medio"


def _record_sleeves(path: Path, state: dict, prices: dict[str, float], today: str) -> None:
    """Rendimento di ieri di ogni parte, calcolato sulle quote di ieri ai prezzi di oggi:
    così i soldi spostati da una parte all'altra non falsano il risultato. Una parte
    tutta liquida rende zero. Si salta il giorno se è già registrato."""
    holdings, last = state.get("last_holdings"), state.get("last_prices")
    sleeves_file = path / "sleeves.csv"
    if not holdings or not last:
        return
    if sleeves_file.exists() and today in sleeves_file.read_text(encoding="utf-8"):
        return
    row = {"date": today}
    for name, benchmark in SLEEVE_BENCHMARKS.items():
        units = {t: u for t, u in holdings.items() if sleeve(t) == name and t in prices and t in last}
        before = sum(u * last[t] for t, u in units.items())
        row[name] = round(sum(u * prices[t] for t, u in units.items()) / before - 1, 6) if before else 0.0
        row[f"confronto_{name}"] = round(prices[benchmark] / last[benchmark] - 1, 6) if benchmark in last else 0.0
    new_file = not sleeves_file.exists()
    with sleeves_file.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=SLEEVE_FIELDS)
        if new_file:
            writer.writeheader()
        writer.writerow(row)


def _record_history(path: Path, date: str, value: float, benchmark: float) -> None:
    history_file = path / "history.csv"
    rows = []
    if history_file.exists():
        with history_file.open(newline="", encoding="utf-8") as handle:
            rows = [row for row in csv.DictReader(handle) if row["date"] != date]
    rows.append({"date": date, "value_eur": round(value, 2), "benchmark_eur": round(benchmark, 2)})
    with history_file.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["date", "value_eur", "benchmark_eur"])
        writer.writeheader()
        writer.writerows(rows)


def _summary(state: dict, path: Path, prices: dict[str, float], value: float, benchmark: float) -> dict:
    positions = [
        {"ticker": ticker, "value": units * prices[ticker], "weight": units * prices[ticker] / value}
        for ticker, units in state["positions"].items()
    ]
    trades = []
    if (path / "trades.csv").exists():
        with (path / "trades.csv").open(newline="", encoding="utf-8") as handle:
            trades = list(csv.DictReader(handle))[-8:]
    return {
        "started": state["started"],
        "value": value,
        "benchmark": benchmark,
        "cash": state["cash"],
        "commissions": state["commissions"],
        "taxes": state["taxes"] + state["stamp_duty"],
        "tax_losses": sum(amount for _, amount in state["tax_losses"]),
        "positions": sorted(positions, key=lambda p: p["value"], reverse=True),
        "trades": trades[::-1],
    }
