"""Diario: risultato netto di commissioni, multiplo di R ed errori riconosciuti."""

import pytest

import journal


@pytest.fixture(autouse=True)
def diario_temporaneo(tmp_path, monkeypatch):
    monkeypatch.setattr(journal, "JOURNAL_DIR", tmp_path)


def _open_trade(**overrides):
    trade = {"id": "prova-1", "ticker": "NVDA", "horizon": "breve", "entry": 100.0, "stop": 95.0,
             "target": 110.0, "amount": 100.0, "max_amount": 100.0, "light": "verde", "emotion": "calmo",
             "status": "aperta"}
    trade.update(overrides)
    return journal._save(trade)


def test_chiusura_all_obiettivo():
    _open_trade()
    trade = journal.close_trade("prova-1", 110.0, "2026-12-07", "obiettivo", "calmo", "")
    assert trade["r_multiple"] == pytest.approx(2.0)
    # 10% di 100 € meno le commissioni di andata e ritorno del profilo
    assert trade["result_eur"] == pytest.approx(10.0 - journal.risk_rules.round_trip_cost("NVDA", 100.0))
    assert trade["mistakes"] == []


def test_stop_non_rispettato():
    _open_trade()
    trade = journal.close_trade("prova-1", 90.0, "2026-12-07", "decisione mia", "ansioso", "")
    assert trade["r_multiple"] == pytest.approx(-2.0)
    assert "stop non rispettato" in trade["mistakes"]


def test_errori_all_apertura():
    trade = _open_trade(light="rosso", target=None, amount=150.0, emotion="euforico")
    found = journal.mistakes(trade)
    assert {"aperta con semaforo rosso", "senza obiettivo", "importo oltre il massimo consigliato",
            "entrata da euforico"} <= set(found)


def test_identificativo_non_valido():
    with pytest.raises(ValueError):
        journal._path("../fuori")
