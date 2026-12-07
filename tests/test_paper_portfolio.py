"""Portafoglio virtuale: commissioni di Trade Republic e tasse trattenute alla vendita."""

import pytest

import paper_portfolio as pp


def _state(cash=1000.0):
    return {"cash": cash, "positions": {}, "basis": {}, "tax_losses": [], "commissions": 0.0, "taxes": 0.0}


def test_commissioni():
    assert pp._commission("VWCE.DE", 100) == 0.0          # acquisto dal piano di accumulo
    assert pp._commission("VWCE.DE", -100) == 1.0         # vendita: ordine singolo
    assert pp._commission("NVDA", 100) == 1.0
    assert pp._commission("BTC-USD", 100) == pytest.approx(1.0 + 0.25)


def test_acquisto_e_vendita_con_tassa(tmp_path):
    state = _state()
    pp._trade(state, tmp_path, "NVDA", 100.0, 10.0, "2026-12-01", "prova")
    assert state["positions"]["NVDA"] == pytest.approx(10.0)
    assert state["cash"] == pytest.approx(1000 - 100 - 1)
    # il prezzo raddoppia: si vende tutto a 200 €
    pp._trade(state, tmp_path, "NVDA", -200.0, 20.0, "2026-12-02", "prova")
    gain = 200 - 1 - 100
    assert state["taxes"] == pytest.approx(gain * 0.26)
    assert "NVDA" not in state["positions"]
    assert state["cash"] == pytest.approx(899 + 200 - 1 - gain * 0.26)
    assert (tmp_path / "trades.csv").read_text().count("\n") == 3


def test_vendita_in_perdita_va_nello_zainetto(tmp_path):
    state = _state()
    pp._trade(state, tmp_path, "NVDA", 100.0, 10.0, "2026-12-01", "prova")
    pp._trade(state, tmp_path, "NVDA", -50.0, 5.0, "2026-12-02", "prova")
    assert state["taxes"] == 0.0
    assert state["tax_losses"][0][1] == pytest.approx(100 - 50 + 1)


def test_non_spende_piu_della_liquidita(tmp_path):
    state = _state(cash=50.0)
    pp._trade(state, tmp_path, "NVDA", 100.0, 10.0, "2026-12-01", "prova")
    assert state["cash"] == pytest.approx(0.0)
