"""Aziende di qualità: utili di fila, sorprese, livello, valutazione nel settore, link."""

import pytest

import quality as q


def test_utili_di_fila_e_crescita():
    m = q.earnings_metrics([120.0, 110.0, None, 100.0, 90.0, 60.0])
    assert m["streak"] == 5 and m["quarters"] == 5           # il dato mancante si salta
    assert m["yoy_growth"] == pytest.approx(120 / 60 - 1)
    assert q.earnings_metrics([50.0, -10.0, 30.0])["streak"] == 1
    assert q.earnings_metrics([])["streak"] == 0


def test_sorprese_di_fila():
    assert q.beat_streak([3.2, 1.1, 0.5, 2.0, -1.0]) == 4
    assert q.beat_streak([-0.5, 3.0]) == 0
    assert q.beat_streak([2.0, None, 3.0]) == 1


@pytest.mark.parametrize("streak, growth, beats, level", [
    (5, 0.3, 4, "alta"), (5, 0.3, 2, "buona"), (5, -0.1, 4, "no"), (3, 0.3, 4, "no"), (5, None, 4, "no"),
])
def test_livello(streak, growth, beats, level):
    assert q.quality_level(streak, growth, beats) == level


def test_valutazione_nel_settore():
    rows = [{"ticker": f"T{i}", "sector": "Tecnologia", "pe": float(pe)} for i, pe in enumerate([10, 15, 20, 25, 30, 35])]
    rows += [{"ticker": "PERDITA", "sector": "Tecnologia", "pe": None},
             {"ticker": "SOLO", "sector": "Rara", "pe": 12.0}]
    q.valuation_groups(rows)
    groups = {r["ticker"]: r["valuation"] for r in rows}
    assert groups["T0"] == "bassa" and groups["T5"] == "costosa" and groups["T2"] == "media"
    assert groups["PERDITA"] == q.MISSING_GROUP
    assert groups["SOLO"] == "bassa"   # settore con poche aziende: confronto con tutte


@pytest.mark.parametrize("ticker, url", [
    ("AAPL", "symbol=AAPL"), ("BRK-B", "symbol=BRK.B"), ("ENEL.MI", "symbol=MIL:ENEL"),
    ("SAP.DE", "symbol=XETR:SAP"), ("ADYEN.AS", "symbol=EURONEXT:ADYEN"), ("BTC-USD", "symbol=BITSTAMP:BTCUSD"),
])
def test_link_tradingview(ticker, url):
    assert q.tradingview_url(ticker).endswith(url)


def test_candidati_ordinati():
    base = {"quality": True, "above_trend": True, "valuation": "bassa", "momentum_6m": 0.1}
    rows = [
        {**base, "ticker": "A", "quality_level": "buona", "beats": 1, "yoy_growth": 0.9},
        {**base, "ticker": "B", "quality_level": "alta", "beats": 5, "yoy_growth": 0.2},
        {**base, "ticker": "C", "quality_level": "alta", "beats": 4, "yoy_growth": 40.0},   # base dell'anno prima minima
        {**base, "ticker": "D", "quality_level": "alta", "beats": 4, "yoy_growth": 0.5, "above_trend": False},
    ]
    assert [r["ticker"] for r in q.candidates(rows, "bassa")] == ["B", "C", "A"]
