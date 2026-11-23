#!/usr/bin/env python3
"""
Tasse italiane semplificate per un conto in regime amministrato, dove la banca
trattiene l'imposta a ogni vendita. Usate dal backtest e dal portafoglio virtuale.

- Aliquote: 26% su azioni, ETF ed ETC; 12,5% sugli ETF di titoli di Stato (si
  approssima l'intero ETF come titoli di Stato); 33% sulle crypto dal 2026.
- Le minusvalenze finiscono nello "zainetto" e si possono usare per 4 anni dopo
  quello in cui sono nate.
- Le plusvalenze degli ETF sono redditi di capitale: pagano sempre la tassa piena e
  non possono usare lo zainetto. Azioni, ETC e crypto invece lo usano.
- Imposta di bollo dello 0,2% l'anno sul valore del deposito.

Non sono gestiti: dividendi (gli ETF del portafoglio sono ad accumulazione),
coefficienti di compensazione tra aliquote diverse, ritenute estere.
"""

from __future__ import annotations

RATES = {"etf": 0.26, "etf_govt": 0.125, "etc": 0.26, "stock": 0.26, "crypto": 0.33, "cash": 0.125}
CAPITAL_INCOME = {"etf", "etf_govt", "cash"}
LOSS_YEARS = 4
STAMP_DUTY = 0.002

TAX_CLASSES = {
    "VWCE.DE": "etf", "EUNH.DE": "etf_govt", "4GLD.DE": "etc",
    # ETF americani usati dal backtest come approssimazione dei corrispondenti UCITS
    "SPY": "etf", "EFA": "etf", "EEM": "etf", "QQQ": "etf", "IEF": "etf_govt", "GLD": "etc",
    "CASH": "cash",
}


def tax_class(ticker: str) -> str:
    if ticker in TAX_CLASSES:
        return TAX_CLASSES[ticker]
    return "crypto" if ticker.endswith("-USD") else "stock"


class TaxLedger:
    """Zainetto fiscale: losses è una lista di [anno, importo] ancora utilizzabili."""

    def __init__(self, losses: list[list] | None = None):
        self.losses = losses if losses is not None else []

    def _expire(self, year: int) -> None:
        self.losses = [[y, amount] for y, amount in self.losses if year - y <= LOSS_YEARS and amount > 1e-9]

    def realize(self, ticker: str, gain: float, year: int) -> float:
        """Registra una plusvalenza (o minusvalenza se negativa) e ritorna la tassa dovuta."""
        self._expire(year)
        if gain <= 0:
            if gain < 0:
                self.losses.append([year, -gain])
            return 0.0
        kind = tax_class(ticker)
        if kind not in CAPITAL_INCOME:
            for loss in sorted(self.losses):
                used = min(loss[1], gain)
                loss[1] -= used
                gain -= used
            self._expire(year)
        return gain * RATES[kind]

    @property
    def available(self) -> float:
        return sum(amount for _, amount in self.losses)
