#!/usr/bin/env python3
"""
Prova con denaro fittizio (fase 7): segue i cinque punti della roadmap e dice per
ognuno se è in corso, superato o non superato.

- 7.1 almeno TRIAL_DAYS giorni di prova dal giorno di inizio;
- 7.2 fedeltà al piano e disciplina: ogni gruppo di ordini del portafoglio virtuale
  (principale) va confermato nell'app entro CONFIRM_DAYS giorni, «l'avrei fatto» o «non
  l'avrei fatto», come si farebbe con i soldi veri; ne servono almeno MIN_FIDELITY fatti in
  tempo. Le operazioni del diario aperte durante la prova non devono avere errori gravi
  (stop non rispettato, semaforo rosso) in più di MAX_SERIOUS_SHARE dei casi.
  Dal 19/12/2026 sostituisce le 100 operazioni a breve: la fase 4 aveva mostrato che le
  operazioni settimanali perdono per le commissioni, quindi non ha senso chiederne 100;
- 7.3 ogni mese chiuso, il rendimento della prova confrontato con i mesi del backtest
  del portafoglio attuale: fuori dalla fascia del 90% dei mesi è un segnale da capire;
- 7.4 calo massimo dall'inizio entro il limite del profilo;
- 7.5 ogni parte del portafoglio contro il suo confronto (lungo contro VWCE, medio
  contro il Nasdaq 100, breve contro BTC sempre investito), al netto di costi e tasse.

Uso:
    python3 trial.py        # stampa lo stato della prova
"""

from __future__ import annotations

import csv
import datetime
import json

import pandas as pd

import backtest
import journal
import paper_portfolio
from risk_rules import PROFILE

TRIAL_FILE = journal.DATA_DIR / "trial" / "trial.json"
MONTHLY_FILE = journal.DATA_DIR / "trial" / "backtest_monthly.csv"
PLAN_FILE = journal.DATA_DIR / "journal" / "plan_orders.json"
TRIAL_DAYS = 91
CONFIRM_DAYS = 3
MIN_FIDELITY = 0.9
MIN_DUE_BATCHES = 2
MAX_SERIOUS_SHARE = 0.10
SERIOUS_MISTAKES = {"stop non rispettato", "aperta con semaforo rosso"}
DONE, SKIPPED = "fatto", "non fatto"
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


def fidelity_start() -> str:
    """Da quando si contano le conferme degli ordini: il giorno in cui la misura è
    entrata nell'app, perché prima non c'era modo di confermarli."""
    info = _trial_info()
    if "fidelity_start" not in info:
        info["fidelity_start"] = datetime.date.today().isoformat()
        _save_trial_info(info)
    return info["fidelity_start"]


def plan_batches(since: str) -> list[dict]:
    """Gli ordini del portafoglio virtuale principale da since in poi, raggruppati per giorno."""
    path = paper_portfolio.folder("principale") / "trades.csv"
    if not path.exists():
        return []
    batches: dict[str, dict] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if row["date"] < since:
                continue
            batch = batches.setdefault(row["date"], {"id": row["date"], "date": row["date"], "reason": row["reason"],
                                                     "orders": []})
            batch["orders"].append({"ticker": row["ticker"], "side": row["side"], "amount": float(row["amount_eur"])})
    return sorted(batches.values(), key=lambda b: b["date"])


def confirmations() -> dict:
    return json.loads(PLAN_FILE.read_text(encoding="utf-8")) if PLAN_FILE.exists() else {}


def confirm(batch_id: str, answer: str, note: str = "") -> None:
    """Registra se avresti eseguito gli ordini di quel giorno. La risposta è sempre libera."""
    if answer not in (DONE, SKIPPED):
        raise ValueError("risposta non valida")
    data = confirmations()
    data[batch_id] = {"answer": answer, "date": datetime.date.today().isoformat(), "note": note.strip()}
    PLAN_FILE.parent.mkdir(parents=True, exist_ok=True)
    PLAN_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def pending_batches() -> list[dict]:
    """Gruppi di ordini ancora da confermare, con i giorni rimasti."""
    answered = confirmations()
    today = datetime.date.today()
    result = []
    for batch in plan_batches(max(start_date(), fidelity_start())):
        if batch["id"] in answered:
            continue
        elapsed = (today - datetime.date.fromisoformat(batch["date"])).days
        result.append({**batch, "days_left": CONFIRM_DAYS - elapsed})
    return result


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


def plan_fidelity(start: str) -> dict:
    """Quota dei gruppi di ordini confermati come eseguiti entro CONFIRM_DAYS giorni, e
    disciplina delle operazioni del diario aperte durante la prova."""
    today = datetime.date.today()
    answered = confirmations()
    due, on_time, skipped, late = 0, 0, 0, 0
    for batch in plan_batches(max(start, fidelity_start())):
        batch_date = datetime.date.fromisoformat(batch["date"])
        answer = answered.get(batch["id"])
        if answer is None and (today - batch_date).days <= CONFIRM_DAYS:
            continue  # c'è ancora tempo
        due += 1
        if answer is None:
            late += 1
        elif answer["answer"] == SKIPPED:
            skipped += 1
        elif (datetime.date.fromisoformat(answer["date"]) - batch_date).days <= CONFIRM_DAYS:
            on_time += 1
        else:
            late += 1
    trades = [t for t in journal.list_trades()
              if t["status"] in ("aperta", "chiusa") and t.get("created", "")[:10] >= start]
    serious = sum(1 for t in trades if SERIOUS_MISTAKES & set(journal.mistakes(t)))
    return {
        "due": due, "on_time": on_time, "skipped": skipped, "late": late,
        "share": on_time / due if due else None, "target": MIN_FIDELITY,
        "diary_trades": len(trades), "serious": serious,
        "serious_share": serious / len(trades) if trades else None, "max_serious": MAX_SERIOUS_SHARE,
        "status": IN_PROGRESS,
    }


def _fidelity_verdict(info: dict) -> str:
    if info["due"] < MIN_DUE_BATCHES:
        return IN_PROGRESS
    disciplined = info["serious_share"] is None or info["serious_share"] <= MAX_SERIOUS_SHARE
    return PASSED if info["share"] >= MIN_FIDELITY and disciplined else FAILED


def monthly_comparison(start: str) -> dict:
    """Mesi interi di prova contro la fascia del 90% dei mesi del backtest."""
    history = _history("principale").loc[start:]
    reference = _backtest_months()
    low, high = reference.quantile(BAND[0]), reference.quantile(BAND[1])
    month_ends = history["value_eur"].resample("ME").last()
    first = pd.Timestamp(start)
    months = []
    previous = history["value_eur"].iloc[0] if len(history) else None
    for end, value in month_ends.items():
        complete = end.normalize() < pd.Timestamp(datetime.date.today()).normalize().replace(day=1)
        if previous is not None and complete and end > first:
            ret = value / previous - 1
            months.append({"month": end.strftime("%Y-%m"), "return": ret, "inside": low <= ret <= high})
        previous = value
    outside = sum(not m["inside"] for m in months)
    status = IN_PROGRESS if not months else (FAILED if outside > max(1, len(months) // 3) else PASSED)
    return {"months": months, "low": float(low), "high": float(high), "median": float(reference.median()),
            "status": status}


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
        "7.2": ("Fedeltà al piano e disciplina", plan_fidelity(start)),
        "7.3": ("Confronto mensile con il backtest", monthly_comparison(start)),
        "7.4": ("Calo massimo entro il limite", drawdown(start)),
        "7.5": ("Rendimento contro il confronto", sleeves(start)),
    }
    finished = points["7.1"][1]["status"] == PASSED
    if finished:
        points["7.2"][1]["status"] = _fidelity_verdict(points["7.2"][1])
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
    fidelity = p["7.2"][1]
    if fidelity["due"]:
        lines.append(f"Ordini del piano confermati in tempo: {fidelity['on_time']} su {fidelity['due']} "
                     f"(serve almeno il {MIN_FIDELITY:.0%}).")
    else:
        lines.append("Ordini del piano: nessun gruppo ancora da valutare.")
    if fidelity["diary_trades"]:
        lines.append(f"Operazioni del diario: {fidelity['diary_trades']}, con errori gravi {fidelity['serious']}.")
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
