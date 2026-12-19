"""Assistente: idee mensili sulle azioni con lista tenuta, BTC settimanale, piano per
una cifra con meno strumenti se è piccola, scorecard e testi sicuri per Telegram."""

import datetime

import pandas as pd
import pytest

import ideas


def _row(ticker, strong=True, score=80.0, above="True"):
    return {"ticker": ticker, "name": f"Azienda {ticker}", "strong_growth": str(strong), "score": str(score),
            "momentum_6m": "0.2", "theme": "IA", "above_trend": above}


def _classifica(*tickers):
    return [_row(t, score=100 - i) for i, t in enumerate(tickers)]


def test_azioni_una_volta_al_mese_con_lista_tenuta():
    state = {}
    assert ideas.stock_ideas(_classifica("A", "B", "C", "D", "E", "F"), state, "2026-11") == []  # primo mese
    assert state["growth_list"] == ["A", "B", "C", "D", "E"]
    # nello stesso mese niente segnali, anche se la classifica cambia
    assert ideas.stock_ideas(_classifica("Z", "A"), state, "2026-11") == []
    # mese nuovo: B scende al 7° posto ma resta tra le prime 10, E esce del tutto
    found = ideas.stock_ideas(_classifica("A", "G", "C", "D", "H", "I", "B"), state, "2026-12")
    actions = {(i["action"], i["ticker"]) for i in found}
    assert actions == {("da guardare", "G"), ("uscita", "E")}
    assert state["growth_list"] == ["A", "B", "C", "D", "G"]


def test_classifica_vuota_non_genera_uscite():
    state = {"growth_month": "2026-11", "growth_list": ["A", "B"]}
    empty = [_row("A", strong=False), _row("B", strong=False)]
    assert ideas.stock_ideas(empty, state, "2026-12") == []
    assert state["growth_month"] == "2026-11"  # si riprova il giorno dopo


def test_btc_settimanale(monkeypatch):
    values = iter([True, True, False])
    monkeypatch.setattr(ideas, "above_trend", lambda ticker: next(values))
    state = {}
    assert ideas.btc_idea(state, "2026-W50") == []                      # prima volta: solo memoria
    assert ideas.btc_idea(state, "2026-W50") == []                      # stessa settimana: niente
    assert ideas.btc_idea(state, "2026-W51") == []                      # ancora sopra
    found = ideas.btc_idea(state, "2026-W52")
    assert [i["action"] for i in found] == ["uscita"]


@pytest.mark.parametrize("amount", [300, 1_000, 5_000, 50_000])
def test_piano_somma_e_ordini_minimi(amount):
    picks = [{"ticker": t, "name": t} for t in "ABCDE"]
    parts = ideas.allocation(amount, "risk-off", picks, btc_above=True)
    assert sum(p["amount"] for p in parts) == pytest.approx(amount, abs=0.05)
    for p in parts:
        if not p["ticker"].startswith("LIQUIDITA") and p["ticker"] != ideas.CORE_EQUITY:
            assert p["amount"] >= ideas.MIN_ORDER


def test_piano_piccolo_usa_meno_strumenti():
    picks = [{"ticker": t, "name": t} for t in "ABCDE"]
    small = {p["ticker"] for p in ideas.allocation(500, "risk-on", picks, True)}
    big = {p["ticker"] for p in ideas.allocation(50_000, "risk-on", picks, True)}
    assert len(small) < len(big)
    assert set("ABCDE") <= big and not set("ABCDE") & small


def test_regime_teso_mette_liquidita():
    parts = {p["ticker"]: p["amount"] for p in ideas.allocation(10_000, "risk-off", [], False)}
    assert parts["LIQUIDITA"] == pytest.approx(10_000 * 0.7 * 0.6 * 0.5)
    assert parts["LIQUIDITA_BTC"] == pytest.approx(1_000)


def test_testo_telegram_con_escape():
    idea = {"kind": "azione", "action": "uscita", "ticker": "X&Y", "name": "<Bad> & Co", "reason": "a<b"}
    text = ideas.idea_text(idea, "risk-on")
    assert "<Bad>" not in text and "&lt;Bad&gt; &amp; Co" in text


def test_scorecard(tmp_path, monkeypatch):
    monkeypatch.setattr(ideas, "LOG_FILE", tmp_path / "log.csv")
    index = pd.bdate_range("2026-01-01", periods=50)  # più di un mese di borsa, meno di tre
    prices = {"AAA": pd.Series(range(100, 150), index=index, dtype=float),
              "QQQ": pd.Series([100.0] * 50, index=index)}
    monkeypatch.setattr(ideas, "_close", lambda t: prices.get(t))
    ideas._log({"id": "1", "date": index[0].date().isoformat(), "kind": "azione", "action": "da guardare",
                "ticker": "AAA", "name": "A", "price": 100.0, "benchmark": "QQQ", "benchmark_price": 100.0})
    card = ideas.scorecard()
    month = card["horizons"]["1 mese"]
    assert month["count"] == 1 and month["avg_return"] == pytest.approx(0.21) and month["avg_excess"] == pytest.approx(0.21)
    assert "3 mesi" not in card["horizons"]


def test_messaggio_con_valuta():
    idea = {"kind": "azione", "action": "da guardare", "ticker": "PANW", "name": "Palo Alto", "rank": 3, "score": 68.0,
            "momentum": 0.68, "theme": "Cybersicurezza", "currency": "USD",
            "plan": {"price": 487.45, "stop": 455.26, "target": 551.82, "distance": 0.066,
                     "sizes": {2000: 200.0, 20000: 2000.0}}}
    text = ideas.idea_text(idea, "risk-on")
    assert "prezzo 487.45 USD" in text and "obiettivo 551.82 USD" in text and "in euro" in text


def test_idee_di_qualita_una_volta_al_mese(monkeypatch):
    rows = [{"ticker": t, "name": t, "sector": f"Settore {t}", "valuation": v, "pe": 10.0, "beats": 4, "streak": 5,
             "yoy_growth": 0.3, "momentum_6m": 0.1, "quality": True, "quality_level": lvl, "above_trend": True}
            for t, v, lvl in [("A", "bassa", "alta"), ("B", "bassa", "buona"), ("C", "media", "alta"),
                              ("D", "costosa", "alta"), ("E.MI", "bassa", "alta")]]
    state = {}
    found = ideas.quality_ideas(rows, state, "2026-12")
    assert {i["ticker"] for i in found} == {"A", "E.MI", "C"}      # solo qualità alta, niente costose
    assert {i["ticker"]: i["benchmark"] for i in found}["E.MI"] == "FTSEMIB.MI"
    assert ideas.quality_ideas(rows, state, "2026-12") == []      # stesso mese: niente
    text = ideas.quality_text(found)
    assert "TradingView" not in text or "tradingview.com" in text
    assert text.count("<b>") == 4 and "da studiare" in text


def test_idee_di_qualita_un_settore_alla_volta():
    rows = [{"ticker": t, "name": t, "sector": sec, "valuation": "bassa", "pe": 8.0, "beats": 4, "streak": 5,
             "yoy_growth": 0.5, "momentum_6m": m, "quality": True, "quality_level": "alta", "above_trend": True}
            for t, sec, m in [("PSX", "Energia", 0.5), ("VLO", "Energia", 0.4), ("MPC", "Energia", 0.3),
                              ("GEN", "Tecnologia", 0.2), ("TGT", "Consumi di base", 0.1)]]
    found = ideas.quality_ideas(rows, {}, "2026-12")
    assert [i["ticker"] for i in found] == ["PSX", "GEN", "TGT"]
