"""Prova con denaro fittizio, punto 7.2: fedeltà al piano e disciplina."""

import datetime
import json

import pytest

import journal
import paper_portfolio
import trial

TODAY = datetime.date.today()


def _day(days_ago: int) -> str:
    return (TODAY - datetime.timedelta(days=days_ago)).isoformat()


@pytest.fixture
def prova(tmp_path, monkeypatch):
    monkeypatch.setattr(trial, "TRIAL_FILE", tmp_path / "trial.json")
    monkeypatch.setattr(trial, "PLAN_FILE", tmp_path / "plan_orders.json")
    monkeypatch.setattr(journal, "JOURNAL_DIR", tmp_path / "trades")
    monkeypatch.setattr(paper_portfolio, "folder", lambda variant: tmp_path / variant)
    (tmp_path / "trial.json").write_text(json.dumps({"start": _day(40), "fidelity_start": _day(30)}))
    (tmp_path / "principale").mkdir()

    def ordini(*days_ago):
        rows = ["date,ticker,side,amount_eur,price_eur,commission_eur,tax_eur,reason"]
        rows += [f"{_day(d)},VWCE.DE,buy,50,100,0,0,revisione mensile" for d in days_ago]
        rows += [f"{_day(d)},NVDA,sell,20,100,1,0,revisione mensile" for d in days_ago]
        (tmp_path / "principale" / "trades.csv").write_text("\n".join(rows) + "\n")

    return ordini


def _answer(batch_days_ago, answer, answered_days_ago):
    data = json.loads(trial.PLAN_FILE.read_text()) if trial.PLAN_FILE.exists() else {}
    data[_day(batch_days_ago)] = {"answer": answer, "date": _day(answered_days_ago), "note": ""}
    trial.PLAN_FILE.write_text(json.dumps(data))


def test_ordini_raggruppati_per_giorno(prova):
    prova(20, 10)
    batches = trial.plan_batches(_day(30))
    assert [len(b["orders"]) for b in batches] == [2, 2]


def test_prima_della_misura_non_contano(prova):
    prova(35, 10)  # il primo gruppo è prima di fidelity_start
    assert len(trial.pending_batches()) == 1


def test_conferme_in_tempo_in_ritardo_e_saltate(prova):
    prova(20, 15, 10, 1)
    _answer(20, trial.DONE, 19)        # in tempo
    _answer(15, trial.DONE, 5)         # in ritardo
    _answer(10, trial.SKIPPED, 9)      # non l'avrebbe fatto
    info = trial.plan_fidelity(_day(40))
    assert info["due"] == 3            # quello di ieri ha ancora tempo
    assert (info["on_time"], info["late"], info["skipped"]) == (1, 1, 1)
    assert info["share"] == pytest.approx(1 / 3)
    assert [b["id"] for b in trial.pending_batches()] == [_day(1)]


def test_mai_confermato_conta_come_ritardo(prova):
    prova(10)
    assert trial.plan_fidelity(_day(40))["late"] == 1


def test_verdetto(prova):
    prova(20, 10)
    _answer(20, trial.DONE, 20)
    _answer(10, trial.DONE, 9)
    info = trial.plan_fidelity(_day(40))
    assert trial._fidelity_verdict(info) == trial.PASSED
    assert trial._fidelity_verdict({**info, "due": 1}) == trial.IN_PROGRESS     # troppo pochi per giudicare
    assert trial._fidelity_verdict({**info, "share": 0.5}) == trial.FAILED
    assert trial._fidelity_verdict({**info, "serious_share": 0.5}) == trial.FAILED


def test_errori_gravi_nel_diario(prova):
    prova()
    base = {"ticker": "NVDA", "horizon": "breve", "entry": 100.0, "stop": 95.0, "target": 110.0, "amount": 50.0,
            "max_amount": 100.0, "emotion": "calmo", "created": f"{_day(5)}T10:00:00"}
    journal._save({**base, "id": "a", "status": "aperta", "light": "verde"})
    journal._save({**base, "id": "b", "status": "aperta", "light": "rosso"})
    journal._save({**base, "id": "c", "status": "idea", "light": "rosso"})  # solo un'idea: non conta
    info = trial.plan_fidelity(_day(40))
    assert (info["diary_trades"], info["serious"]) == (2, 1)


def test_risposta_non_valida(prova):
    with pytest.raises(ValueError):
        trial.confirm(_day(1), "forse")
