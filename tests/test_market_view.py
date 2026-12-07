"""Valutazione del giorno: rating dai segnali, null senza dati, rischio separato,
banche come segnale facoltativo e commento HTML senza codice inserito."""

import numpy as np
import pandas as pd
import pytest

import market_view as mv


@pytest.mark.parametrize("signals, expected", [
    ({"trend": 1, "momentum": 1, "banche": None}, "strong buy"),
    ({"trend": 1, "momentum": 1, "banche": 1}, "strong buy"),
    ({"trend": 1, "momentum": 1, "banche": -1}, "buy"),          # banche contrarie: niente strong
    ({"trend": -1, "momentum": -1, "banche": None}, "strong sell"),
    ({"trend": -1, "momentum": -1, "banche": 1}, "sell"),
    ({"trend": 1, "momentum": 0, "banche": None}, "buy"),
    ({"trend": 1, "momentum": -1, "banche": None}, "neutral"),
    ({"trend": -1, "momentum": 0, "banche": 0}, "sell"),
])
def test_rating_dai_segnali(signals, expected):
    assert mv.rating_from_signals(signals) == expected


def test_null_senza_trend_o_momentum():
    rating, score, notes = mv.combine({"trend": None, "momentum": 1, "banche": None}, None)
    assert rating is None and score is None and notes


def test_volatilita_agitata_toglie_lo_strong_buy():
    rating, _, notes = mv.combine({"trend": 1, "momentum": 1, "banche": None}, "agitato")
    assert rating == "buy" and notes


def test_segnale_banche():
    consensus = {"assets": [{"asset": "gold", "label": "Oro", "average": 0.6, "views": {"A": {"score": 1}}},
                            {"asset": "oil", "label": "Petrolio", "average": -0.2, "views": {"B": {"score": 0}}}]}
    assert mv.bank_signal("gold", consensus)[0] == 1
    assert mv.bank_signal("oil", consensus)[0] == 0
    assert mv.bank_signal("crypto", consensus) == (None, None)
    assert mv.bank_signal(None, consensus) == (None, None)


def _prices(tmp_path, ticker, drift):
    index = pd.bdate_range("2020-01-01", periods=400)
    close = 100 * np.exp(np.cumsum(np.full(len(index), drift)))
    pd.DataFrame({"Close": close}, index=index.rename("Date")).to_csv(tmp_path / f"{ticker}.csv")


def test_righe_con_rischio_separato(tmp_path, monkeypatch):
    monkeypatch.setattr(mv.market_history, "PRICES_DIR", tmp_path)
    monkeypatch.setattr(mv.market_history, "_ticker_filename", lambda t: f"{t}.csv")
    for ticker, drift in (("AAA", 0.002), ("BBB", 0.0), ("CCC", -0.002), ("GLD", -0.001)):
        _prices(tmp_path, ticker, drift)
    universe = {"AAA": ("A", "etf"), "BBB": ("B", "etf"), "CCC": ("C", "etf"), "GLD": ("Oro", "etf"),
                "NUOVO": ("Senza storia", "etf")}
    rows = {r["ticker"]: r for r in mv.instrument_rows(universe, "risk-off", None, {})}
    assert rows["AAA"]["rating"] == "strong buy"
    assert rows["CCC"]["rating"] == "strong sell"
    assert rows["NUOVO"]["rating"] is None
    # il regime non cambia il rating: sta nel rischio
    assert rows["AAA"]["rischio"]["livello"] == "alto"
    assert rows["GLD"]["rischio"]["livello"] == "rifugio"
    assert set(rows["AAA"]["segnali"]) == {"trend", "momentum", "banche"}


def test_commento_senza_chiave(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert mv.commentary({"data": "2026-12-07"}) is None


def test_commento_html_senza_codice_inserito():
    import generate_report
    html_text = generate_report._markdown_html("## Titolo\n- punto **forte**\n<script>alert(1)</script>")
    assert "<script>" not in html_text and "&lt;script&gt;" in html_text
    assert "<h3>Titolo</h3>" in html_text and "<strong>forte</strong>" in html_text
