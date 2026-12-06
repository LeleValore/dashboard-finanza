#!/usr/bin/env python3
"""
Modello a stati nascosti (HMM gaussiano) per il regime di mercato.

L'idea: il mercato passa tra pochi «stati» che non si vedono direttamente (calmo,
teso, crisi), ognuno con il suo rendimento medio e la sua volatilità, e tende a
restare nello stato in cui si trova. Il modello stima dai dati passati come sono fatti
gli stati e quanto durano, poi ogni giorno calcola la probabilità di essere in
ciascuno usando solo i dati fino a quel giorno (filtro in avanti).

Attenzione a un errore comune: il percorso di Viterbi o le probabilità «smussate»
usano anche i giorni successivi, quindi in un backtest vedono il futuro. Qui si usa
solo il filtro in avanti e i parametri si stimano una volta l'anno sui dati già passati.

Scritto in numpy, senza librerie esterne: covarianza diagonale, stima con
Baum-Welch (EM) e stati ordinati dalla volatilità, così lo stato 0 è sempre il più
calmo anche dopo una nuova stima.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

MIN_VARIANCE = 1e-8


@dataclass(frozen=True)
class HMMParams:
    start: np.ndarray        # (k,)
    transition: np.ndarray   # (k, k), righe che sommano a 1
    means: np.ndarray        # (k, d)
    variances: np.ndarray    # (k, d)

    @property
    def expected_duration(self) -> np.ndarray:
        """Giorni medi di permanenza in ogni stato."""
        return 1 / (1 - np.diag(self.transition))


def _emission(x: np.ndarray, params: HMMParams) -> np.ndarray:
    """Densità gaussiana diagonale di ogni osservazione in ogni stato, (n, k), in scala log."""
    diff = x[:, None, :] - params.means[None, :, :]
    return -0.5 * (np.log(2 * np.pi * params.variances)[None] + diff ** 2 / params.variances[None]).sum(axis=2)


def _scaled_likelihood(log_b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Verosimiglianze divise per il massimo di ogni riga, per evitare underflow."""
    shift = log_b.max(axis=1, keepdims=True)
    return np.exp(log_b - shift), shift[:, 0]


def forward_filter(x: np.ndarray, params: HMMParams) -> tuple[np.ndarray, float]:
    """Probabilità di ogni stato al giorno t con i dati fino a t, e log-verosimiglianza."""
    b, shift = _scaled_likelihood(_emission(x, params))
    n, k = b.shape
    alpha = np.empty((n, k))
    log_likelihood = 0.0
    prior = params.start
    transition = params.transition
    for t in range(n):
        a = prior * b[t]
        total = a.sum()
        alpha[t] = a / total
        log_likelihood += np.log(total) + shift[t]
        prior = alpha[t] @ transition
    return alpha, log_likelihood


def _backward(b: np.ndarray, transition: np.ndarray, scales: np.ndarray) -> np.ndarray:
    n, k = b.shape
    beta = np.ones((n, k))
    for t in range(n - 2, -1, -1):
        beta[t] = transition @ (b[t + 1] * beta[t + 1]) / scales[t + 1]
    return beta


def _initial(x: np.ndarray, k: int, rng: np.random.Generator) -> HMMParams:
    """Stati iniziali dai quantili della volatilità (prima colonna al quadrato), con un po' di rumore."""
    order = np.argsort(np.abs(x[:, 0]))
    groups = np.array_split(order, k)
    means = np.array([x[g].mean(axis=0) for g in groups])
    variances = np.array([x[g].var(axis=0) + MIN_VARIANCE for g in groups])
    variances *= rng.uniform(0.8, 1.25, size=variances.shape)
    transition = np.full((k, k), 0.02 / (k - 1))
    np.fill_diagonal(transition, 0.98)
    return HMMParams(np.full(k, 1 / k), transition, means, variances)


def _sorted(params: HMMParams) -> HMMParams:
    """Stati ordinati dalla volatilità della prima colonna: 0 = il più calmo."""
    order = np.argsort(params.variances[:, 0])
    return HMMParams(params.start[order], params.transition[np.ix_(order, order)],
                     params.means[order], params.variances[order])


def fit(x: np.ndarray, k: int = 3, iterations: int = 60, tolerance: float = 1e-4,
        initial: HMMParams | None = None, restarts: int = 2, seed: int = 0) -> HMMParams:
    """Baum-Welch. Con initial parte dai parametri dell'anno prima (più veloce e stabile)."""
    rng = np.random.default_rng(seed)
    starts = [initial] if initial is not None else [_initial(x, k, rng) for _ in range(restarts)]
    best, best_ll = None, -np.inf
    for params in starts:
        previous = -np.inf
        for _ in range(iterations):
            b, shift = _scaled_likelihood(_emission(x, params))
            n = len(x)
            alpha = np.empty((n, k))
            scales = np.empty(n)
            prior = params.start
            for t in range(n):
                a = prior * b[t]
                scales[t] = a.sum()
                alpha[t] = a / scales[t]
                prior = alpha[t] @ params.transition
            log_likelihood = float(np.log(scales).sum() + shift.sum())
            beta = _backward(b, params.transition, scales)
            gamma = alpha * beta
            gamma /= gamma.sum(axis=1, keepdims=True)
            xi = (alpha[:-1, :, None] * params.transition[None] * (b[1:] * beta[1:])[:, None, :]
                  / scales[1:, None, None]).sum(axis=0)
            transition = xi / xi.sum(axis=1, keepdims=True)
            weights = gamma.sum(axis=0)
            means = gamma.T @ x / weights[:, None]
            variances = np.maximum(gamma.T @ x ** 2 / weights[:, None] - means ** 2, MIN_VARIANCE)
            params = HMMParams(gamma[0], transition, means, variances)
            if log_likelihood - previous < tolerance * abs(log_likelihood):
                break
            previous = log_likelihood
        if log_likelihood > best_ll:
            best, best_ll = params, log_likelihood
    return _sorted(best)
