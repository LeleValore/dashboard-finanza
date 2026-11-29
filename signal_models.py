#!/usr/bin/env python3
"""
Modelli di segnale (punti 3.3, 3.4 e 3.6) sul dataset di signals_dataset.py.

- base: frequenze delle etichette nel periodo di addestramento, senza variabili;
- logit: regressione logistica multinomiale;
- gbm: gradient boosting a istogrammi di scikit-learn, lo stesso algoritmo di LightGBM;
- logit_cal e gbm_cal: gli stessi, addestrati escludendo gli ultimi 2 anni e poi
  ricalibrati su quegli anni con una regressione isotonica (punto 3.6).

Validazione walk-forward: per ogni anno dal 2012 si addestra solo su operazioni già
chiuse prima del 1° gennaio di quell'anno e si prevede l'anno intero. Gli iperparametri
sono fissati in anticipo e non si cercano sui dati.

Un modello stima le probabilità di obiettivo, scadenza e stop; da queste ricava il
guadagno atteso in R (multipli del rischio) e propone l'operazione solo se supera il
costo. Il confronto è con regole semplici sulle stesse occasioni e con gli stessi costi.

Uso:
    python3 signal_models.py        # salva signals/evaluation.csv e signals/calibration.csv
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.frozen import FrozenEstimator
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import log_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

import signals_dataset
from risk_rules import PROFILE
from signals_dataset import FEATURES, HORIZONS, SIGNALS_DIR

FIRST_TEST_YEAR = 2012
CLASSES = [-1, 0, 1]
SPREAD = 0.001
POSITION_SIZES = [100, 500]
CALIBRATION_YEARS = 2
MODEL_NAMES = ["base", "logit", "gbm", "logit_cal", "gbm_cal"]
CALIBRATION_BINS = [0, 0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.6, 1.0]


def make_models() -> dict:
    return {
        "logit": make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                               LogisticRegression(C=1.0, max_iter=2000)),
        "gbm": HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=15,
                                              min_samples_leaf=200, l2_regularization=1.0, random_state=0),
    }


def cost_share(data: pd.DataFrame, position: float) -> pd.Series:
    """Costo di andata e ritorno in percentuale dell'importo."""
    costs = PROFILE["costs"]
    fixed = 2 * costs["commission_eur"] / position + SPREAD
    crypto = 2 * costs["commission_eur"] / position + 2 * costs["crypto_spread"] + SPREAD
    return pd.Series(np.where(data["asset_class"] == "crypto", crypto, fixed), index=data.index)


def _store(test: pd.DataFrame, name: str, model) -> None:
    probabilities = model.predict_proba(test[FEATURES])
    for i, c in enumerate(model.classes_):
        test[f"p_{name}_{c}"] = probabilities[:, i]


def walk_forward(data: pd.DataFrame, horizon: str) -> pd.DataFrame:
    """Probabilità fuori campione di ogni modello, una riga per occasione."""
    label, exit_column, r_column = f"label_{horizon}", f"exit_{horizon}", f"r_{horizon}"
    data = data.dropna(subset=[label, r_column]).copy()
    data[label] = data[label].astype(int)
    results = []
    for year in range(FIRST_TEST_YEAR, data["date"].dt.year.max() + 1):
        start = pd.Timestamp(f"{year}-01-01")
        train = data[data[exit_column] < start]
        test = data[data["date"].dt.year == year].copy()
        if test.empty or train[label].nunique() < 3:
            continue
        frequencies = train[label].value_counts(normalize=True).reindex(CLASSES, fill_value=0)
        mean_r = train.groupby(label)[r_column].mean().reindex(CLASSES, fill_value=0)
        test["p_base_-1"], test["p_base_0"], test["p_base_1"] = (frequencies[c] for c in CLASSES)
        calibration_start = start - pd.DateOffset(years=CALIBRATION_YEARS)
        early = train[train[exit_column] < calibration_start]
        recent = train[train["date"] >= calibration_start]
        for name, model in make_models().items():
            model.fit(train[FEATURES], train[label])
            _store(test, name, model)
            if early[label].nunique() == 3 and recent[label].nunique() == 3:
                frozen = make_models()[name].fit(early[FEATURES], early[label])
                calibrated = CalibratedClassifierCV(FrozenEstimator(frozen), method="isotonic")
                _store(test, f"{name}_cal", calibrated.fit(recent[FEATURES], recent[label]))
            else:
                for c in CLASSES:
                    test[f"p_{name}_cal_{c}"] = test[f"p_{name}_{c}"]
        for name in MODEL_NAMES:
            test[f"er_{name}"] = sum(test[f"p_{name}_{c}"] * mean_r[c] for c in CLASSES)
        results.append(test)
    return pd.concat(results)


def add_timestral(predictions: pd.DataFrame, horizon: str) -> pd.DataFrame:
    """Aggiunge le previsioni di Timestral (timestral_eval.py), se ci sono: solo le
    occasioni previste da entrambi entrano nel confronto, perché vale alla pari."""
    path = SIGNALS_DIR / "predictions_timestral.csv"
    if not path.exists():
        return predictions
    timestral = pd.read_csv(path, parse_dates=["date"])[["date", "ticker", f"er_timestral_{horizon}"]]
    merged = predictions.merge(timestral.rename(columns={f"er_timestral_{horizon}": "er_timestral"}),
                               on=["date", "ticker"], how="inner")
    print(f"{horizon}: confronto con Timestral su {len(merged)} occasioni")
    return merged


def _summary(name: str, horizon: str, position: float, trades: pd.DataFrame, r_column: str,
             opportunities: int, years: float) -> dict:
    """Statistiche di una regola: la t si calcola sulla media per data, perché le
    operazioni dello stesso venerdì non sono indipendenti."""
    if trades.empty:
        return {"orizzonte": horizon, "importo": position, "regola": name, "operazioni": 0}
    by_date = trades.groupby("date")["net_r"].mean()
    return {
        "orizzonte": horizon, "importo": position, "regola": name,
        "operazioni": len(trades), "operazioni_anno": len(trades) / years,
        "quota_occasioni": len(trades) / opportunities,
        "r_lordo": trades[r_column].mean(), "r_netto": trades["net_r"].mean(),
        "rendimento_netto": trades["net_ret"].mean(),
        "obiettivo_preso": (trades[f"label_{horizon}"] == 1).mean(),
        "t_netto": by_date.mean() / by_date.std() * np.sqrt(len(by_date)) if len(by_date) > 1 else np.nan,
        "anni_positivi": (trades.groupby(trades["date"].dt.year)["net_r"].mean() > 0).mean(),
    }


def evaluate(predictions: pd.DataFrame, horizon: str) -> list[dict]:
    r_column, ret_column = f"r_{horizon}", f"ret_{horizon}"
    years = (predictions["date"].max() - predictions["date"].min()).days / 365.25
    rows = []
    for position in POSITION_SIZES:
        data = predictions.copy()
        cost = cost_share(data, position)
        # costo in R: quante unità di rischio si perdono in commissioni e spread
        data["cost_r"] = cost / data[f"risk_{horizon}"]
        data["net_r"] = data[r_column] - data["cost_r"]
        data["net_ret"] = data[ret_column] - cost
        # le regole semplici ricevono lo stesso filtro sui costi dei modelli: senza, un
        # modello vincerebbe solo perché evita le operazioni in cui la commissione pesa troppo
        affordable = data["er_base"] > data["cost_r"]
        rules = {
            "sempre": pd.Series(True, index=data.index),
            "sempre, se il costo è coperto": affordable,
            "trend (sopra media 200 e 6 mesi positivi)": affordable & (data["ma200_dist"] > 0) & (data["mom_126"] > 0),
            "forza relativa (primo 30% a 6 mesi)": affordable & (data["rank_mom_126"] > 0.7),
            "logit": data["er_logit"] > data["cost_r"],
            "gbm": data["er_gbm"] > data["cost_r"],
            "logit calibrato": data["er_logit_cal"] > data["cost_r"],
            "gbm calibrato": data["er_gbm_cal"] > data["cost_r"],
        }
        if "er_timestral" in data:
            rules["timestral"] = data["er_timestral"] > data["cost_r"]
        for name, mask in rules.items():
            rows.append(_summary(name, horizon, position, data[mask.fillna(False)], r_column, len(data), years))
    return rows


def quality(predictions: pd.DataFrame, horizon: str) -> tuple[list[dict], list[dict]]:
    """Log loss contro il modello base e tabella di calibrazione per obiettivo e stop."""
    y = predictions[f"label_{horizon}"].astype(int)
    scores, calibration = [], []
    for name in MODEL_NAMES:
        p = predictions[[f"p_{name}_{c}" for c in CLASSES]].to_numpy()
        p = p / p.sum(axis=1, keepdims=True)
        score = {"orizzonte": horizon, "modello": name, "log_loss": log_loss(y, p, labels=CLASSES)}
        for outcome, column in [(1, "errore_calibrazione_obiettivo"), (-1, "errore_calibrazione_stop")]:
            prob = predictions[f"p_{name}_{outcome}"]
            hit = (y == outcome).astype(float)
            groups = pd.DataFrame({"p": prob, "hit": hit}).groupby(pd.cut(prob, CALIBRATION_BINS), observed=True)
            score[column] = sum(len(g) * abs(g["p"].mean() - g["hit"].mean()) for _, g in groups) / len(prob)
        scores.append(score)
        for outcome in [1, -1]:
            prob = predictions[f"p_{name}_{outcome}"]
            bins = pd.cut(prob, CALIBRATION_BINS)
            table = pd.DataFrame({"prevista": prob, "osservata": (y == outcome).astype(float), "bin": bins})
            for interval, group in table.groupby("bin", observed=True):
                calibration.append({"orizzonte": horizon, "modello": name, "esito": "obiettivo" if outcome == 1 else "stop",
                                    "fascia": str(interval), "casi": len(group),
                                    "prevista": group["prevista"].mean(), "osservata": group["osservata"].mean()})
    return scores, calibration


def by_class(predictions: pd.DataFrame, horizon: str, position: float) -> pd.DataFrame:
    """R netto per classe di strumento, per capire da dove arriva un eventuale vantaggio."""
    data = predictions.copy()
    data["cost_r"] = cost_share(data, position) / data[f"risk_{horizon}"]
    data["net_r"] = data[f"r_{horizon}"] - data["cost_r"]
    rows = []
    for kind, group in data.groupby("asset_class"):
        for name, mask in {"costo coperto": group["er_base"] > group["cost_r"],
                           "logit": group["er_logit"] > group["cost_r"]}.items():
            chosen = group[mask]
            rows.append({"orizzonte": horizon, "importo": position, "classe": kind, "regola": name,
                         "operazioni": len(chosen), "r_netto": chosen["net_r"].mean() if len(chosen) else np.nan})
    return pd.DataFrame(rows)


def main() -> None:
    data = signals_dataset.load_dataset()
    evaluation, scores, calibration = [], [], []
    SIGNALS_DIR.mkdir(parents=True, exist_ok=True)
    for horizon in HORIZONS:
        predictions = add_timestral(walk_forward(data, horizon), horizon)
        predictions.to_csv(SIGNALS_DIR / f"predictions_{horizon}.csv", index=False)
        evaluation += evaluate(predictions, horizon)
        s, c = quality(predictions, horizon)
        scores += s
        calibration += c
    SIGNALS_DIR.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(evaluation).to_csv(SIGNALS_DIR / "evaluation.csv", index=False)
    pd.DataFrame(calibration).to_csv(SIGNALS_DIR / "calibration.csv", index=False)
    with pd.option_context("display.width", 250, "display.max_columns", None, "display.float_format", "{:.3f}".format):
        print(pd.DataFrame(scores).to_string(index=False))
        print(pd.DataFrame(evaluation).to_string(index=False))
        print(pd.DataFrame(calibration).query("modello != 'base'").to_string(index=False))


if __name__ == "__main__":
    main()
