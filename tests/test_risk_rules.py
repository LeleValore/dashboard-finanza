"""Semaforo e limiti: importo massimo, costi, limiti di perdita. Il semaforo avvisa e
non blocca mai: anche in rosso restituisce una valutazione."""

import pytest

import risk_rules


@pytest.fixture(autouse=True)
def senza_mercato(monkeypatch):
    # niente prezzi né storico: si prova solo la logica delle regole
    monkeypatch.setattr(risk_rules, "market_warnings", lambda *args, **kwargs: [])
    monkeypatch.setattr(risk_rules, "read_history", lambda: [])


def test_costo_andata_e_ritorno():
    costs = risk_rules.PROFILE["costs"]
    assert risk_rules.round_trip_cost("NVDA", 100) == pytest.approx(costs["commission_eur"] * 2)
    assert risk_rules.round_trip_cost("BTC-USD", 100) == pytest.approx(
        (costs["commission_eur"] + 100 * costs["crypto_spread"]) * 2)


def test_importo_massimo_limitato_dal_peso():
    # rischio 1% di 1000 € con stop al 5%: 200 €, ma il peso massimo a medio è il 10% (100 €)
    assert risk_rules.max_amount(1000, 100, 95, "medio") == pytest.approx(100)


def test_importo_massimo_limitato_dal_rischio():
    # stop al 20%: 10 € di rischio / 0,20 = 50 €, sotto il peso massimo
    assert risk_rules.max_amount(1000, 100, 80, "medio") == pytest.approx(50)


def test_operazione_pulita_e_verde():
    result = risk_rules.evaluate_trade("NVDA", 100, 80, target=150, amount=50, horizon="medio", capital=1000)
    assert result["color"] == risk_rules.GREEN
    assert result["reasons"] == []


def test_stop_sopra_il_prezzo_e_rosso_ma_non_blocca():
    result = risk_rules.evaluate_trade("NVDA", 100, 105, target=150, capital=1000)
    assert result["color"] == risk_rules.RED
    assert result["max_amount"] == 0.0


def test_importo_troppo_grande_e_rosso():
    result = risk_rules.evaluate_trade("NVDA", 100, 80, target=150, amount=300, horizon="medio", capital=1000)
    assert result["color"] == risk_rules.RED
    assert len(result["reasons"]) == 2  # oltre il rischio per operazione e oltre il peso massimo


def test_senza_obiettivo_e_giallo():
    result = risk_rules.evaluate_trade("NVDA", 100, 80, amount=50, horizon="medio", capital=1000)
    assert result["color"] == risk_rules.YELLOW


def test_rapporto_guadagno_rischio_basso_e_giallo():
    result = risk_rules.evaluate_trade("NVDA", 100, 80, target=120, amount=50, horizon="medio", capital=1000)
    assert result["color"] == risk_rules.YELLOW


def _history(values):
    return [{"date": f"2026-01-{i + 1:02d}", "value_eur": str(v)} for i, v in enumerate(values)]


def test_limite_giornaliero():
    assert any("giornaliera" in b for b in risk_rules.loss_limit_breaches(_history([1000, 1000, 960])))
    assert risk_rules.loss_limit_breaches(_history([1000, 1000, 980])) == []


def test_calo_massimo():
    breaches = risk_rules.loss_limit_breaches(_history([1000, 900, 850, 800, 760, 740]))
    assert any("Calo dal massimo" in b for b in breaches)
