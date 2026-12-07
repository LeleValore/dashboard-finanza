"""HMM: ritrova stati noti e il filtro non guarda il futuro."""

import numpy as np

import hmm


def _synthetic(n=4000, seed=1):
    rng = np.random.default_rng(seed)
    states, s = [], 0
    for _ in range(n):
        if rng.random() < 0.01:
            s = 1 - s
        states.append(s)
    states = np.array(states)
    x = np.where(states == 0, rng.normal(0.0005, 0.008, n), rng.normal(-0.001, 0.025, n))[:, None]
    return x, states


def test_ritrova_gli_stati():
    x, states = _synthetic()
    params = hmm.fit(x, k=2)
    vols = np.sqrt(params.variances[:, 0])
    assert vols[0] < vols[1]                       # stato 0 = il più calmo
    alpha, _ = hmm.forward_filter(x, params)
    assert ((alpha[:, 1] > 0.5) == states).mean() > 0.9


def test_il_filtro_non_vede_il_futuro():
    x, _ = _synthetic()
    params = hmm.fit(x, k=2)
    alpha, _ = hmm.forward_filter(x, params)
    changed = x.copy()
    changed[3000:] *= 5                            # cambia solo il futuro dopo il giorno 3000
    alpha_changed, _ = hmm.forward_filter(changed, params)
    assert np.allclose(alpha[:3000], alpha_changed[:3000])
