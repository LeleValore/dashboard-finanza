"""Tasse italiane: aliquote, zainetto e sua scadenza."""

import pytest

import tax_rules


@pytest.mark.parametrize("ticker, rate", [
    ("NVDA", 0.26), ("VWCE.DE", 0.26), ("EUNH.DE", 0.125), ("4GLD.DE", 0.26), ("BTC-USD", 0.33),
])
def test_aliquote(ticker, rate):
    assert tax_rules.TaxLedger().realize(ticker, 100.0, 2026) == pytest.approx(100 * rate)


def test_la_perdita_va_nello_zainetto_e_non_paga():
    ledger = tax_rules.TaxLedger()
    assert ledger.realize("NVDA", -50.0, 2026) == 0.0
    assert ledger.available == pytest.approx(50.0)


def test_le_azioni_usano_lo_zainetto():
    ledger = tax_rules.TaxLedger()
    ledger.realize("NVDA", -60.0, 2026)
    assert ledger.realize("ASML", 100.0, 2026) == pytest.approx(40 * 0.26)
    assert ledger.available == pytest.approx(0.0)


def test_gli_etf_non_usano_lo_zainetto():
    ledger = tax_rules.TaxLedger()
    ledger.realize("NVDA", -60.0, 2026)
    assert ledger.realize("VWCE.DE", 100.0, 2026) == pytest.approx(26.0)
    assert ledger.available == pytest.approx(60.0)


def test_lo_zainetto_scade_dopo_quattro_anni():
    ledger = tax_rules.TaxLedger()
    ledger.realize("NVDA", -60.0, 2026)
    assert ledger.realize("ASML", 100.0, 2030) == pytest.approx(40 * 0.26)  # ultimo anno utile
    ledger = tax_rules.TaxLedger()
    ledger.realize("NVDA", -60.0, 2026)
    assert ledger.realize("ASML", 100.0, 2031) == pytest.approx(26.0)       # scaduto
