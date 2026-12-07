"""Il simulatore del backtest: costi solo sui titoli comprati o venduti (non sulla
liquidità), nessun costo se i pesi non cambiano, tasse sulla plusvalenza."""

import pandas as pd
import pytest

import backtest


def _returns(spy):
    index = pd.bdate_range("2024-01-01", periods=len(spy))
    return pd.DataFrame({"SPY": spy, "CASH": [0.0] * len(spy)}, index=index)


def test_costo_solo_sul_titolo_comprato():
    returns = _returns([0.0] * 5)
    targets = pd.DataFrame({"SPY": [0.0, 1.0], "CASH": [1.0, 0.0]}, index=returns.index[[0, 2]])
    values, _, _ = backtest.simulate(returns, targets, cost=0.01)
    assert values.iloc[-1] == pytest.approx(0.99)  # 1% una volta, non due


def test_nessun_costo_se_i_pesi_non_cambiano():
    returns = _returns([0.0] * 5)
    targets = pd.DataFrame({"SPY": [1.0, 1.0], "CASH": [0.0, 0.0]}, index=returns.index[[0, 2]])
    values, turnover, _ = backtest.simulate(returns, targets, cost=0.01)
    assert values.iloc[-1] == pytest.approx(1.0)
    assert turnover == pytest.approx(0.0)


def test_rendimenti_applicati():
    returns = _returns([0.0, 0.10, 0.0, 0.0])
    targets = pd.DataFrame({"SPY": [1.0], "CASH": [0.0]}, index=returns.index[[0]])
    values, _, _ = backtest.simulate(returns, targets, cost=0.0)
    assert values.iloc[-1] == pytest.approx(1.10)


def test_tassa_sulla_plusvalenza_alla_chiusura():
    returns = _returns([0.0, 0.10, 0.0, 0.0])
    targets = pd.DataFrame({"SPY": [1.0], "CASH": [0.0]}, index=returns.index[[0]])
    _, _, final_net = backtest.simulate(returns, targets, cost=0.0, taxed=True)
    # 10% di guadagno tassato al 26%, meno un piccolo bollo giornaliero
    assert final_net == pytest.approx(1 + 0.10 * 0.74, abs=0.001)
