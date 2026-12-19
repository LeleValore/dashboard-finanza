"""Controllo di salute: dati vecchi o mancanti vengono segnalati."""

import datetime
import json

import health


def _write(tmp_path, days_old):
    date = (datetime.date.today() - datetime.timedelta(days=days_old)).isoformat()
    for folder, name, header, row in [
        ("prices", "SPY.csv", "Date,Close", f"{date},1"), ("prices", "BTC-USD.csv", "Date,Close", f"{date},1"),
        ("regime", "history.csv", "date,regime", f"{date},risk-on"), ("paper", "history.csv", "date,value_eur", f"{date},1"),
    ]:
        (tmp_path / folder).mkdir(exist_ok=True)
        (tmp_path / folder / name).write_text(f"{header}\n{row}\n")
    (tmp_path / "days").mkdir(exist_ok=True)
    (tmp_path / "days" / f"{date}.json").write_text(json.dumps({"system_status": [
        {"name": "Notizie", "status": "ok"}, {"name": "Sentiment", "status": "error"}]}))
    (tmp_path / "volatility").mkdir(exist_ok=True)
    (tmp_path / "volatility" / f"{date}.csv").write_text("ticker\n")


def test_dati_freschi(tmp_path, monkeypatch):
    monkeypatch.setattr(health, "DATA_DIR", tmp_path)
    monkeypatch.setattr(health, "_rome_now", lambda: datetime.datetime.combine(datetime.date.today(), datetime.time(11)))
    _write(tmp_path, 0)
    assert all(c["ok"] for c in health.freshness_checks())
    broken = health.report_component_checks()[0]
    assert not broken["ok"] and "Sentiment" in broken["detail"]


def test_dati_vecchi(tmp_path, monkeypatch):
    monkeypatch.setattr(health, "DATA_DIR", tmp_path)
    _write(tmp_path, 6)
    stale = [c for c in health.freshness_checks() if not c["ok"] and c["name"] != "Report di oggi"]
    assert len(stale) == 6 and all(c["critical"] for c in stale)


def test_dati_mancanti(tmp_path, monkeypatch):
    monkeypatch.setattr(health, "DATA_DIR", tmp_path)
    assert all(not c["ok"] for c in health.freshness_checks())


def test_modello_sfidante_promosso(tmp_path, monkeypatch):
    monkeypatch.setattr(health, "DATA_DIR", tmp_path)
    (tmp_path / "model_lab").mkdir()
    (tmp_path / "model_lab" / "verdict.json").write_text(json.dumps({
        "date": datetime.date.today().isoformat(),
        "verdicts": [{"blocco": "Nucleo", "modello": "A", "promosso": True},
                     {"blocco": "Portafoglio 70/20/10", "modello": "B", "promosso": True}]}))
    checks = {c["name"]: c for c in health.model_lab_checks()}
    assert checks["Confronto tra modelli"]["ok"]
    assert not checks["Modelli sfidanti"]["ok"] and "B" in checks["Modelli sfidanti"]["detail"]
    assert "A (" not in checks["Modelli sfidanti"]["detail"]


def test_report_di_oggi_entro_le_dieci(tmp_path, monkeypatch):
    monkeypatch.setattr(health, "DATA_DIR", tmp_path)
    _write(tmp_path, 1)  # c'è solo il report di ieri
    today = datetime.date.today()
    monkeypatch.setattr(health, "_rome_now", lambda: datetime.datetime.combine(today, datetime.time(8)))
    assert health.report_today_check()["ok"]
    monkeypatch.setattr(health, "_rome_now", lambda: datetime.datetime.combine(today, datetime.time(10, 30)))
    check = health.report_today_check()
    assert not check["ok"] and check["critical"]
    _write(tmp_path, 0)
    assert health.report_today_check()["ok"]
