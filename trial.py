#!/usr/bin/env python3
"""
Prova con denaro fittizio (fase 7): segue i cinque punti della roadmap e dice per
ognuno se è in corso, superato o non superato.

- 7.1 almeno TRIAL_DAYS giorni di prova dal giorno di inizio;
- 7.2 le segnalazioni del bot misurate sul campo: almeno MIN_SCORED idee «da guardare»
  con il risultato a un mese, e in media almeno quanto il loro confronto (ideas.py).
  Dal 19/12/2026 sostituisce le 100 operazioni a breve (la fase 4 ha mostrato che le
  operazioni settimanali perdono per le commissioni) e non richiede nessuna azione;
- 7.3 ogni mese chiuso, il rendimento della prova confrontato con i mesi del backtest
  del portafoglio attuale: fuori dalla fascia del 90% dei mesi è un segnale da capire;
- 7.4 calo massimo dall'inizio entro il limite del profilo;
- 7.5 ogni parte del portafoglio contro il suo confronto (lungo contro VWCE, medio
  contro il Nasdaq 100, breve contro BTC sempre investito), al netto di costi e tasse.

Uso:
    python3 trial.py        # stampa lo stato della prova
"""

from __future__ import annotations

import datetime
import json

import pandas as pd

import backtest
import ideas
import journal
import paper_portfolio
from risk_rules import PROFILE

TRIAL_FILE = journal.DATA_DIR / "trial" / "trial.json"
MONTHLY_FILE = journal.DATA_DIR / "trial" / "backtest_monthly.csv"
TRIAL_DAYS = 91
MIN_SCORED = 8
BAND = (0.05, 0.95)
IN_PROGRESS, PASSED, FAILED = "in corso", "superato", "non superato"


def _trial_info() -> dict:
    return json.loads(TRIAL_FILE.read_text(encoding="utf-8")) if TRIAL_FILE.exists() else {}


def _save_trial_info(info: dict) -> None:
    TRIAL_FILE.parent.mkdir(parents=True, exist_ok=True)
    TRIAL_FILE.write_text(json.dumps(info, indent=2), encoding="utf-8")


def start_date() -> str:
    """Il giorno di inizio della prova, fissato la prima volta che si chiede lo stato."""
    info = _trial_info()
    if "start" not in info:
        info["start"] = datetime.date.today().isoformat()
        _save_trial_info(info)
    return info["start"]


def _history(variant: str) -> pd.DataFrame:
    path = paper_portfolio.folder(variant) / "history.csv"
    if not path.exists():
        return pd.DataFrame(columns=["value_eur", "benchmark_eur"])
    return pd.read_csv(path, index_col="date", parse_dates=True)


def _backtest_months() -> pd.Series:
    """Rendimenti mensili del portafoglio attuale nel backtest, ricalcolati una volta al mese."""
    month = datetime.date.today().strftime("%Y-%m")
    if MONTHLY_FILE.exists():
        cached = pd.read_csv(MONTHLY_FILE)
        if len(cached) and str(cached["calcolato"].iloc[0]) == month:
            return cached["rendimento"]
    values = backtest.current_portfolio_values()
    months = values.resample("ME").last().pct_change(fill_method=None).dropna()
    MONTHLY_FILE.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"mese": months.index.strftime("%Y-%m"), "rendimento": months.values, "calcolato": month}).to_csv(
        MONTHLY_FILE, index=False)
    return pd.Series(months.values)


def duration(start: str) -> dict:
    days = (datetime.date.today() - datetime.date.fromisoformat(start)).days
    return {"days": days, "target": TRIAL_DAYS, "status": PASSED if days >= TRIAL_DAYS else IN_PROGRESS}


def ideas_outcome() -> dict:
    """Come sono andate le segnalazioni «da guardare» dopo un mese."""
    card = ideas.scorecard()
    month = card["horizons"].get("1 mese")
    status = IN_PROGRESS
    return {"ideas": card["ideas"], "scored": month["count"] if month else 0, "target": MIN_SCORED,
            "avg_return": month["avg_return"] if month else None, "avg_excess": month["avg_excess"] if month else None,
            "beat_share": month["beat_share"] if month else None, "status": status}


def _ideas_verdict(info: dict) -> str:
    if info["scored"] < MIN_SCORED:
        return IN_PROGRESS
    return PASSED if info["avg_excess"] >= 0 else FAILED


def drawdown(start: str) -> dict:
    limit = PROFILE["max_drawdown"]
    result = {"limit": limit, "variants": {}}
    worst = 0.0
    for variant in paper_portfolio.VARIANTS:
        values = _history(variant).loc[start:]["value_eur"]
        if len(values):
            dd = float((values / values.cummax() - 1).min())
            result["variants"][variant] = dd
            worst = min(worst, dd)
    result["status"] = FAILED if worst <= -limit else IN_PROGRESS
    return result


def sleeves(start: str) -> dict:
    """Rendimento di ogni parte dall'inizio della prova contro il suo confronto."""
    result = {"variants": {}}
    beaten = []
    for variant in paper_portfolio.VARIANTS:
        path = paper_portfolio.folder(variant) / "sleeves.csv"
        if not path.exists():
            continue
        data = pd.read_csv(path, index_col="date", parse_dates=True).loc[start:]
        parts = {}
        for name in paper_portfolio.SLEEVE_BENCHMARKS:
            own = float((1 + data[name]).prod() - 1)
            other = float((1 + data[f"confronto_{name}"]).prod() - 1)
            parts[name] = {"return": own, "benchmark": other, "ahead": own >= other}
            beaten.append(own >= other)
        total = _history(variant).loc[start:]
        if len(total):
            parts["totale"] = {"return": float(total["value_eur"].iloc[-1] / total["value_eur"].iloc[0] - 1),
                               "benchmark": float(total["benchmark_eur"].iloc[-1] / total["benchmark_eur"].iloc[0] - 1)}
            parts["totale"]["ahead"] = parts["totale"]["return"] >= parts["totale"]["benchmark"]
        result["variants"][variant] = {"days": len(data), "parts": parts}
    result["status"] = IN_PROGRESS
    return result


def status() -> dict:
    """Lo stato dei cinque punti. Finché la prova non è finita, 7.4 e 7.5 restano «in
    corso» anche se vanno bene: il verdetto si dà a fine prova."""
    start = start_date()
    points = {
        "7.1": ("Almeno 3 mesi di prova", duration(start)),
        "7.2": ("Segnalazioni del bot misurate", ideas_outcome()),
        "7.3": ("Confronto mensile con il backtest", monthly_comparison(start)),
        "7.4": ("Calo massimo entro il limite", drawdown(start)),
        "7.5": ("Rendimento contro il confronto", sleeves(start)),
    }
    finished = points["7.1"][1]["status"] == PASSED
    if finished:
        points["7.2"][1]["status"] = _ideas_verdict(points["7.2"][1])
        if points["7.4"][1]["status"] != FAILED:
            points["7.4"][1]["status"] = PASSED
        main = points["7.5"][1]["variants"].get("principale", {}).get("parts", {})
        points["7.5"][1]["status"] = PASSED if main.get("totale", {}).get("ahead") else FAILED
    return {"start": start, "finished": finished, "points": points}


def summary_text() -> str:
    """Riepilogo breve, per Telegram e per il terminale."""
    state = status()
    p = state["points"]
    lines = [f"Prova iniziata il {state['start']}, giorno {p['7.1'][1]['days']} di {TRIAL_DAYS}."]
    outcome = p["7.2"][1]
    if outcome["scored"]:
        lines.append(f"Segnalazioni con un mese di storia: {outcome['scored']}, in media {outcome['avg_return']:+.1%}, "
                     f"{outcome['avg_excess']:+.1%} rispetto al confronto.")
    else:
        lines.append(f"Segnalazioni registrate: {outcome['ideas']}; i risultati arrivano un mese dopo la prima.")
    comparison = p["7.3"][1]
    for month in comparison["months"][-3:]:
        mark = "dentro" if month["inside"] else "FUORI"
        lines.append(f"{month['month']}: {month['return']:+.1%}, {mark} la fascia normale del backtest "
                     f"({comparison['low']:+.1%} / {comparison['high']:+.1%}).")
    for variant, dd in p["7.4"][1]["variants"].items():
        lines.append(f"Calo massimo {variant}: {dd:.1%} (limite -{p['7.4'][1]['limit']:.0%}).")
    for variant, info in p["7.5"][1]["variants"].items():
        total = info["parts"].get("totale")
        if total:
            lines.append(f"{variant.capitalize()}: {total['return']:+.1%} contro {total['benchmark']:+.1%} del confronto.")
    return "\n".join(lines)


def main() -> None:
    print(summary_text())


if __name__ == "__main__":
    main()
