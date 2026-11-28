#!/usr/bin/env python3
"""
Movimento atteso di ogni strumento: quanto può salire o scendere in un giorno, una
settimana e un mese. Non prevede la direzione, solo l'ampiezza, che invece si prevede
bene perché i periodi agitati e quelli calmi tendono a durare.

Modelli a confronto, tutti sui rendimenti giornalieri al quadrato:
- storica: media degli ultimi 21 giorni, il punto di partenza da battere;
- ewma: media che pesa di più i giorni recenti (RiskMetrics, lambda 0,94);
- garch: GARCH(1,1) con varianza di lungo periodo, stimato su una griglia di parametri;
- har: regressione su volatilità di ieri, dell'ultima settimana e dell'ultimo mese;
- media: media di garch e har.

La verifica rifà le previsioni dal 2018 come se ogni giorno non si conoscesse il
futuro: i parametri si stimano una volta l'anno solo sui dati già passati. L'errore
si misura con la QLIKE, adatta a confrontare previsioni di varianza.

Uso:
    python3 volatility.py          # verifica i modelli e salva volatility/evaluation.csv
"""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

import market_history

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)
VOLATILITY_DIR = DATA_DIR / "volatility"
EVALUATION_FILE = VOLATILITY_DIR / "evaluation.csv"
CHOICE_FILE = VOLATILITY_DIR / "model_choice.json"
# Un modello sfidante sostituisce quello in uso solo se fa meglio nella maggior parte
# dei casi e di un margine non trascurabile (punto 6.7).
SWITCH_WIN_SHARE = 0.6
SWITCH_MIN_GAIN = 0.01

# Scelto con la verifica (python3 volatility.py): batte la storica nel 97% degli
# strumenti su ogni orizzonte; la media con l'HAR non fa meglio.
MODEL = "garch"
MODELS = ["storica", "ewma", "garch", "har", "media"]

# Tassi e indici di volatilità non sono prezzi: i loro "rendimenti" non hanno senso qui.
EXCLUDED = {"^VIX", "^VIX3M", "^MOVE", "^IRX", "^FVX", "^TNX", "^TYX"}
MIN_HISTORY = 750
REFIT_EVERY = 252
EVAL_START = "2018-01-01"
HISTORICAL_DAYS = 21
EWMA_LAMBDA = 0.94
GARCH_ALPHAS = np.arange(0.02, 0.21, 0.01)
GARCH_PERSISTENCE = np.array([0.90, 0.93, 0.95, 0.97, 0.98, 0.99, 0.995])
LEVEL_YEARS = 5
CALM_PERCENTILE, AGITATED_PERCENTILE = 0.30, 0.80


def load_returns(ticker: str) -> pd.Series | None:
    path = market_history.PRICES_DIR / market_history._ticker_filename(ticker)
    if not path.exists():
        return None
    frame = pd.read_csv(path, index_col="Date", parse_dates=True)
    prices = frame["Adj Close"].fillna(frame["Close"]) if "Adj Close" in frame else frame["Close"]
    prices = prices[prices > 0].dropna()
    if ticker.endswith("=X"):
        prices = market_history.remove_spikes(prices)
    return np.log(prices).diff().dropna()


def horizons(returns: pd.Series) -> dict[str, int]:
    """Giorni di scambio per giorno, settimana e mese: le crypto scambiano anche nel weekend."""
    span = (returns.index[-1] - returns.index[-min(len(returns), 500)]).days or 1
    crypto = min(len(returns), 500) / span > 300 / 365
    return {"giorno": 1, "settimana": 7 if crypto else 5, "mese": 30 if crypto else 21}


def future_variance(r2: pd.Series, days: int) -> pd.Series:
    """Alla data t, la varianza media dei giorni da t+1 a t+days."""
    return r2.rolling(days).mean().shift(-days)


def har_features(r2: pd.Series) -> pd.DataFrame:
    return pd.DataFrame({"giorno": r2, "settimana": r2.rolling(5).mean(), "mese": r2.rolling(22).mean()})


def garch_filter(r2: pd.Series, alpha: float, persistence: float, long_run: float) -> pd.Series:
    """Alla data t, la varianza prevista per t+1. La ricorsione GARCH è una media
    esponenziale dei rendimenti al quadrato, quindi si calcola senza ciclo Python."""
    beta = persistence - alpha
    smoothed = r2.ewm(alpha=1 - beta, adjust=False).mean()
    return (long_run * (1 - persistence) + alpha * smoothed) / (1 - beta)


def fit_garch(r2: pd.Series) -> tuple[float, float, float]:
    """Parametri con la verosimiglianza gaussiana più alta sulla griglia."""
    long_run = float(r2.mean())
    following = r2.shift(-1).iloc[:-1]
    best, best_ll = (0.05, 0.97, long_run), -np.inf
    for persistence in GARCH_PERSISTENCE:
        for alpha in GARCH_ALPHAS:
            if alpha >= persistence:
                continue
            forecast = garch_filter(r2, alpha, persistence, long_run).iloc[:-1]
            ll = -float((np.log(forecast) + following / forecast).mean())
            if ll > best_ll:
                best, best_ll = (float(alpha), float(persistence), long_run), ll
    return best


def garch_horizon(next_day: pd.Series, persistence: float, long_run: float, days: int) -> pd.Series:
    """Varianza media sui prossimi days giorni: torna verso il lungo periodo a ritmo persistence."""
    decay = np.mean([persistence ** k for k in range(days)])
    return long_run + decay * (next_day - long_run)


def fit_har(features: pd.DataFrame, target: pd.Series) -> np.ndarray:
    rows = features.join(target.rename("target")).dropna()
    design = np.column_stack([np.ones(len(rows)), rows[features.columns].to_numpy()])
    coefficients, *_ = np.linalg.lstsq(design, rows["target"].to_numpy(), rcond=None)
    return coefficients


def har_predict(features: pd.DataFrame, coefficients: np.ndarray, floor: float) -> pd.Series:
    forecast = coefficients[0] + features.to_numpy() @ coefficients[1:]
    return pd.Series(np.maximum(forecast, floor), index=features.index)


def forecasts(r2: pd.Series, fit_end: pd.Timestamp, days: int) -> dict[str, pd.Series]:
    """Previsioni di ogni modello con parametri stimati solo sui dati fino a fit_end."""
    train = r2.loc[:fit_end]
    features = har_features(r2)
    historical = r2.rolling(HISTORICAL_DAYS).mean()
    alpha, persistence, long_run = fit_garch(train)
    garch = garch_horizon(garch_filter(r2, alpha, persistence, long_run), persistence, long_run, days)
    # per stimare l'HAR servono solo date il cui futuro era già noto a fit_end
    known = future_variance(train, days).iloc[:-days] if len(train) > days else future_variance(train, days)
    har = har_predict(features, fit_har(features.loc[known.index], known), 0.1 * long_run)
    return {
        "storica": historical,
        "ewma": r2.ewm(alpha=1 - EWMA_LAMBDA, adjust=False).mean(),
        "garch": garch,
        "har": har,
        "media": (garch + har) / 2,
    }


def qlike(forecast: pd.Series, target: pd.Series) -> float:
    return float((np.log(forecast) + target / forecast).mean())


def evaluate(ticker: str) -> list[dict]:
    """Errori fuori campione di ogni modello e orizzonte, con rifacimento annuale."""
    returns = load_returns(ticker)
    if returns is None or len(returns) < MIN_HISTORY + REFIT_EVERY:
        return []
    r2 = returns ** 2
    start = max(pd.Timestamp(EVAL_START), returns.index[MIN_HISTORY])
    fit_dates = list(returns.index[returns.index < start][-1:]) + list(returns.index[returns.index >= start][REFIT_EVERY::REFIT_EVERY])
    rows = []
    for label, days in horizons(returns).items():
        target = future_variance(r2, days)
        pieces = {model: [] for model in MODELS}
        for i, fit_end in enumerate(fit_dates):
            block_end = fit_dates[i + 1] if i + 1 < len(fit_dates) else returns.index[-1]
            block = (r2.index > fit_end) & (r2.index <= block_end)
            for model, series in forecasts(r2, fit_end, days).items():
                pieces[model].append(series[block])
        predicted = {model: pd.concat(parts) for model, parts in pieces.items()}
        valid = target.reindex(predicted["storica"].index).dropna()
        valid = valid[predicted["storica"].reindex(valid.index).notna()]
        baseline = qlike(predicted["storica"][valid.index], valid)
        row = {"ticker": ticker, "orizzonte": label, "giorni": days, "dal": valid.index[0].date().isoformat()}
        for model in MODELS:
            row[f"qlike_{model}"] = qlike(predicted[model][valid.index], valid) - baseline
        if days == 1:
            # quanto spesso il giorno dopo scende oltre la "giornata brutta, 1 su 20" prevista
            sigma = np.sqrt(predicted[current_model()][valid.index])
            row["superamenti_1_su_20"] = float((returns.shift(-1)[valid.index] < -1.645 * sigma).mean())
        rows.append(row)
    return rows


def _level(series: pd.Series) -> tuple[float, str]:
    recent = series.dropna().iloc[-LEVEL_YEARS * 252:]
    percentile = float((recent < recent.iloc[-1]).mean())
    if percentile < CALM_PERCENTILE:
        return percentile, "calmo"
    return percentile, "agitato" if percentile > AGITATED_PERCENTILE else "normale"


def forecast_ticker(ticker: str) -> dict | None:
    """Movimento atteso di oggi in poi: deviazione standard del rendimento su ogni
    orizzonte. In circa 2 casi su 3 il movimento resta entro questo valore."""
    returns = load_returns(ticker)
    if returns is None or len(returns) < MIN_HISTORY:
        return None
    r2 = returns ** 2
    model = current_model()
    row = {"ticker": ticker, "date": returns.index[-1].date().isoformat(), "model": model}
    for label, days in horizons(returns).items():
        series = forecasts(r2, r2.index[-1], days)[model]
        row[f"move_{label}"] = float(np.sqrt(series.iloc[-1] * days))
        if days == 1:
            row["percentile"], row["level"] = _level(series)
    return row


def current_model() -> str:
    """Il modello in uso: quello scelto dall'ultima verifica, altrimenti MODEL."""
    if CHOICE_FILE.exists():
        return json.loads(CHOICE_FILE.read_text(encoding="utf-8"))["model"]
    return MODEL


def choose_model(results: pd.DataFrame) -> dict:
    """Campione contro sfidanti sulla verifica appena fatta. Cambia solo se lo sfidante
    migliore batte il modello in uso in almeno SWITCH_WIN_SHARE dei casi
    (strumento e orizzonte) e di SWITCH_MIN_GAIN in media."""
    champion = current_model()
    history = json.loads(CHOICE_FILE.read_text(encoding="utf-8"))["history"] if CHOICE_FILE.exists() else []
    scores = {m: results[f"qlike_{m}"].mean() for m in MODELS[1:]}
    best = min((m for m in scores if m != champion), key=scores.get)
    wins = float((results[f"qlike_{best}"] < results[f"qlike_{champion}"]).mean())
    gain = scores[champion] - scores[best]
    switch = wins >= SWITCH_WIN_SHARE and gain >= SWITCH_MIN_GAIN
    decision = {"date": datetime.date.today().isoformat(), "champion": champion, "best_challenger": best,
                "wins": wins, "gain": float(gain), "switched": switch}
    chosen = best if switch else champion
    VOLATILITY_DIR.mkdir(parents=True, exist_ok=True)
    CHOICE_FILE.write_text(json.dumps({"model": chosen, "history": history + [decision]}, indent=2), encoding="utf-8")
    return decision


def forecast_all(tracked: dict[str, str]) -> list[dict]:
    """Movimento atteso per {nome: ticker}, salvato in volatility/AAAA-MM-GG.csv."""
    rows = []
    for name, ticker in tracked.items():
        if ticker in EXCLUDED:
            continue
        try:
            row = forecast_ticker(ticker)
        except Exception as exc:
            print(f"⚠️  movimento atteso non calcolato per {ticker} ({exc})")
            continue
        if row:
            rows.append({"name": name, **row})
    if rows:
        VOLATILITY_DIR.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows).to_csv(VOLATILITY_DIR / f"{datetime.date.today().isoformat()}.csv", index=False)
    return rows


def main() -> None:
    tickers = sorted(path.stem for path in market_history.PRICES_DIR.glob("*.csv"))
    excluded = {market_history._ticker_filename(t)[:-4] for t in EXCLUDED}
    rows = []
    for name in tickers:
        if name not in excluded:
            rows += evaluate(name)
    results = pd.DataFrame(rows)
    VOLATILITY_DIR.mkdir(parents=True, exist_ok=True)
    results.to_csv(EVALUATION_FILE, index=False)
    decision = choose_model(results)
    columns = [f"qlike_{model}" for model in MODELS[1:]]
    summary = results.groupby("orizzonte")[columns].agg(["mean", lambda x: (x < 0).mean()])
    with pd.option_context("display.width", 220, "display.max_columns", None, "display.float_format", "{:.3f}".format):
        print(f"{results['ticker'].nunique()} strumenti. Errore rispetto alla storica (negativo = meglio) "
              "e quota di strumenti in cui il modello la batte:")
        print(summary.to_string())
        print(f"\nGiorni sotto la 'giornata brutta 1 su 20' (atteso 5%): "
              f"mediana {results['superamenti_1_su_20'].median():.1%}")
    verdict = "lo sostituisce" if decision["switched"] else "non basta per sostituirlo"
    print(f"Modello in uso: {decision['champion']}. Il migliore sfidante, {decision['best_challenger']}, "
          f"fa meglio nel {decision['wins']:.0%} dei casi con guadagno medio {decision['gain']:+.3f}: {verdict}.")


if __name__ == "__main__":
    main()
