#!/usr/bin/env python3
"""
Diario delle operazioni (punti 5.2, 5.4 e 5.6). Ogni operazione è un file JSON in
journal/trades/ dello storico privato: testo semplice, facile da salvare con git e da
leggere anche senza l'app.

Un'operazione nasce come idea con il suo piano (motivo, ingresso, stop, obiettivo,
importo, cosa la renderebbe sbagliata), il giudizio del semaforo e una fotografia del
contesto di mercato. Poi può diventare aperta, essere scartata o venire chiusa con
l'esito, l'emozione e la lezione. Come il semaforo, il diario non blocca nulla.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
from pathlib import Path

import bank_views
import events
import regime
import risk_rules
import volatility

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)
JOURNAL_DIR = DATA_DIR / "journal" / "trades"

HORIZONS = ["breve", "medio", "lungo"]
STRATEGIES = ["trend", "rimbalzo", "notizia o evento", "crescita", "accumulo di lungo periodo", "altro"]
CONTEXT_NEWS = 3
EMOTIONS = ["calmo", "fiducioso", "curioso", "ansioso", "euforico", "frustrato", "annoiato"]
RISKY_EMOTIONS = {"ansioso", "euforico", "frustrato", "annoiato"}
STATUSES = {"idea": "Idea", "aperta": "Aperta", "chiusa": "Chiusa", "scartata": "Scartata"}
EXIT_REASONS = ["obiettivo", "stop", "scadenza", "invalidazione", "decisione mia"]
STOP_TOLERANCE = 0.005
EARLY_EXIT_R = 0.5


def _path(trade_id: str) -> Path:
    if not re.fullmatch(r"[0-9A-Za-z._-]+", trade_id):
        raise ValueError("identificativo non valido")
    return JOURNAL_DIR / f"{trade_id}.json"


def _save(trade: dict) -> dict:
    JOURNAL_DIR.mkdir(parents=True, exist_ok=True)
    _path(trade["id"]).write_text(json.dumps(trade, ensure_ascii=False, indent=2), encoding="utf-8")
    return trade


def context_snapshot(ticker: str) -> dict:
    """Il mercato al momento dell'idea, per poterla rileggere a distanza di mesi."""
    snapshot = {}
    try:
        state = regime.current()
        snapshot["regime"] = state["regime"] if state else None
        snapshot["regime_alarms"] = state["alarms"] if state else None
    except Exception:
        snapshot["regime"] = None
    vix = risk_rules._load_close("^VIX")
    snapshot["vix"] = float(vix.iloc[-1]) if vix is not None and len(vix) else None
    forecast = volatility.forecast_ticker(ticker)
    if forecast:
        snapshot.update(move_day=forecast["move_giorno"], move_week=forecast["move_settimana"],
                        move_month=forecast["move_mese"], volatility_level=forecast["level"])
    snapshot["next_earnings"] = events.next_earnings(ticker)
    close = risk_rules._load_close(ticker)
    if close is not None and len(close) > 200:
        snapshot["above_ma200"] = bool(close.iloc[-1] > close.iloc[-200:].mean())
        snapshot["momentum_6m"] = float(close.iloc[-1] / close.iloc[-127] - 1)
    try:
        assets = bank_views.build_consensus()["assets"]
        snapshot["bank_views"] = [f"{a['label']} {a['average']:+.1f}" for a in assets[:2] + assets[-2:]]
    except Exception:
        snapshot["bank_views"] = []
    days = sorted((DATA_DIR / "days").glob("*.json"))
    if days:
        report = json.loads(days[-1].read_text(encoding="utf-8"))
        snapshot["news"] = [item["title"] for item in report.get("high_priority", [])[:CONTEXT_NEWS]]
    return snapshot


def last_price(ticker: str) -> float | None:
    close = risk_rules._load_close(ticker)
    return float(close.iloc[-1]) if close is not None and len(close) else None


def suggestion(ticker: str, horizon: str) -> dict | None:
    """Prezzo, stop fuori dal rumore dell'orizzonte e obiettivo al rapporto minimo."""
    price = last_price(ticker)
    forecast = volatility.forecast_ticker(ticker)
    if price is None or forecast is None:
        return None
    period, multiple = risk_rules.STOP_NOISE[horizon]
    distance = forecast[f"move_{period}"] * multiple
    stop = price * (1 - distance)
    target = price * (1 + distance * risk_rules.PROFILE["min_reward_risk"])
    return {"price": price, "stop": stop, "target": target, "period": period, "distance": distance}


def new_trade(ticker: str, horizon: str, entry: float, stop: float, target: float | None, amount: float | None,
              reason: str, invalidation: str, emotion: str, confidence: int, status: str = "idea",
              virtual: bool = True, strategy: str = "altro") -> dict:
    """Registra un'idea o un'operazione aperta con il giudizio del semaforo, comprese le
    regole che hai approvato nel second brain."""
    import memory  # memory usa journal: l'import qui evita il ciclo

    ticker = ticker.strip().upper()
    evaluation = memory.evaluate_with_rules(ticker, entry, stop, target, amount, horizon, emotion, strategy)
    now = datetime.datetime.now()
    trade = {
        "id": f"{now:%Y%m%d-%H%M%S}-{re.sub(r'[^0-9A-Za-z.-]', '', ticker)}",
        "created": now.isoformat(timespec="seconds"),
        "ticker": ticker, "horizon": horizon, "virtual": virtual, "status": status,
        "entry": entry, "stop": stop, "target": target,
        "amount": evaluation["amount"], "max_amount": evaluation["max_amount"],
        "reason": reason.strip(), "invalidation": invalidation.strip(), "strategy": strategy,
        "emotion": emotion, "confidence": confidence,
        "light": evaluation["color"], "light_reasons": evaluation["reasons"],
        "risk_eur": evaluation["risk_eur"], "reward_risk": evaluation["reward_risk"],
        "context": context_snapshot(ticker),
        "opened": now.date().isoformat() if status == "aperta" else None,
    }
    return _save(trade)


def list_trades() -> list[dict]:
    if not JOURNAL_DIR.exists():
        return []
    trades = [json.loads(p.read_text(encoding="utf-8")) for p in JOURNAL_DIR.glob("*.json")]
    return sorted(trades, key=lambda t: t["created"], reverse=True)


def get_trade(trade_id: str) -> dict | None:
    path = _path(trade_id)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def set_status(trade_id: str, status: str) -> dict:
    trade = get_trade(trade_id)
    trade["status"] = status
    if status == "aperta" and not trade.get("opened"):
        trade["opened"] = datetime.date.today().isoformat()
    return _save(trade)


def close_trade(trade_id: str, exit_price: float, exit_date: str, exit_reason: str, emotion: str,
                lesson: str) -> dict:
    """Chiude un'operazione e ne calcola il risultato netto di commissioni."""
    trade = get_trade(trade_id)
    gross = trade["amount"] * (exit_price / trade["entry"] - 1)
    trade.update(
        status="chiusa", exit_price=exit_price, exit_date=exit_date, exit_reason=exit_reason,
        exit_emotion=emotion, lesson=lesson.strip(),
        result_eur=gross - risk_rules.round_trip_cost(trade["ticker"], trade["amount"]),
        r_multiple=(exit_price - trade["entry"]) / (trade["entry"] - trade["stop"]),
    )
    trade["mistakes"] = mistakes(trade)
    return _save(trade)


def mistakes(trade: dict) -> list[str]:
    """Errori riconoscibili dai dati dell'operazione, senza giudicare l'esito."""
    found = []
    if trade["light"] == risk_rules.RED:
        found.append("aperta con semaforo rosso")
    if trade.get("target") is None:
        found.append("senza obiettivo")
    if trade["amount"] > trade["max_amount"] * 1.001:
        found.append("importo oltre il massimo consigliato")
    if trade.get("exit_price") is not None:
        if trade["exit_price"] < trade["stop"] * (1 - STOP_TOLERANCE) and trade["exit_reason"] != "stop":
            found.append("stop non rispettato")
        if 0 < trade["r_multiple"] < EARLY_EXIT_R and trade["exit_reason"] == "decisione mia":
            found.append("guadagno preso troppo presto")
    if trade["emotion"] in RISKY_EMOTIONS:
        found.append(f"entrata da {trade['emotion']}")
    return found


def _group(trades: list[dict], key) -> list[dict]:
    groups = {}
    for trade in trades:
        groups.setdefault(key(trade), []).append(trade)
    return [{"name": name, "count": len(items),
             "win_rate": sum(1 for t in items if t["result_eur"] > 0) / len(items),
             "avg_r": sum(t["r_multiple"] for t in items) / len(items),
             "result_eur": sum(t["result_eur"] for t in items)}
            for name, items in sorted(groups.items(), key=lambda kv: -len(kv[1]))]


def review(days: int = 7) -> dict:
    """Revisione del periodo: risultati, confronti per colore del semaforo ed emozione,
    errori ricorrenti e idee scartate. Le statistiche usano solo operazioni chiuse."""
    since = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    trades = list_trades()
    recent = [t for t in trades if t["created"][:10] >= since]
    closed = [t for t in trades if t["status"] == "chiusa" and t.get("exit_date", "") >= since]
    counts = {}
    for trade in closed + [t for t in recent if t["status"] == "aperta"]:
        for mistake in trade.get("mistakes") or mistakes(trade):
            counts[mistake] = counts.get(mistake, 0) + 1
    return {
        "days": days,
        "ideas": len(recent),
        "opened": sum(1 for t in recent if t["status"] in ("aperta", "chiusa")),
        "discarded": sum(1 for t in recent if t["status"] == "scartata"),
        "closed": len(closed),
        "result_eur": sum(t["result_eur"] for t in closed),
        "win_rate": sum(1 for t in closed if t["result_eur"] > 0) / len(closed) if closed else None,
        "avg_r": sum(t["r_multiple"] for t in closed) / len(closed) if closed else None,
        "by_light": _group(closed, lambda t: t["light"]),
        "by_emotion": _group(closed, lambda t: t["emotion"]),
        "by_horizon": _group(closed, lambda t: t["horizon"]),
        "mistakes": sorted(counts.items(), key=lambda kv: -kv[1]),
        "lessons": [t["lesson"] for t in closed if t.get("lesson")],
    }


def sync() -> str:
    """Salva il diario nello storico privato con git. Se l'invio non riesce, il
    salvataggio locale resta e verrà inviato la volta successiva."""
    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(DATA_DIR), *args], capture_output=True, text=True, timeout=60)

    if not (DATA_DIR / ".git").exists():
        return "storico senza git: diario salvato solo su questo computer"
    git("add", "journal")
    if git("diff", "--cached", "--quiet").returncode != 0:
        git("commit", "-q", "-m", "Aggiorna il diario delle operazioni")
    if git("pull", "-q", "--rebase").returncode != 0 or git("push", "-q").returncode != 0:
        return "diario salvato su questo computer, invio allo storico non riuscito: riprovo al prossimo salvataggio"
    return "diario salvato e inviato allo storico privato"
