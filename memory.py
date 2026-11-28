#!/usr/bin/env python3
"""
Second brain del tutor (fase 6): mette insieme tutto quello che è successo e ne ricava
lezioni con i numeri.

- 6.1 archivio unico: operazioni del diario (virtuali e vere) e dei portafogli virtuali;
- 6.2 contesto di ogni operazione: per il diario la fotografia presa al momento, per i
  portafogli virtuali il regime, il VIX e le notizie di quel giorno dallo storico;
- 6.3 statistiche per strategia, orizzonte, regime, errore, emozione e semaforo;
- 6.4 situazioni simili: operazioni passate nello stesso contesto e giorni con lo
  stesso regime, con le loro notizie;
- 6.5 regole proposte: un gruppo che va chiaramente peggio del resto diventa una regola
  da approvare, con i numeri che la sostengono;
- 6.6 memoria personale: obiettivi, punti deboli, regole e lezioni, usati dalla chat;
- 6.8 quanto aveva ragione il tutor: semaforo, movimento atteso e regime contro i fatti.

Tutto resta in journal/ dello storico privato.
"""

from __future__ import annotations

import csv
import datetime
import json
import math

import numpy as np
import pandas as pd

import journal
import market_history
import paper_portfolio
import regime
import risk_rules

MEMORY_DIR = journal.DATA_DIR / "journal"
PROFILE_FILE = MEMORY_DIR / "profile.json"
RULES_FILE = MEMORY_DIR / "rules.json"
MIN_GROUP = 10
MIN_GAP_R = 0.3
MIN_T = 2.0
SIMILAR_LIMIT = 5
WEAK_POINTS = 3
DIMENSIONS = {
    "strategy": ("tipo di operazione", lambda t: t.get("strategy") or "altro"),
    "horizon": ("orizzonte", lambda t: t["horizon"]),
    "regime": ("regime", lambda t: (t.get("context") or {}).get("regime") or "sconosciuto"),
    "emotion": ("emozione all'ingresso", lambda t: t["emotion"]),
    "light": ("colore del semaforo", lambda t: t["light"]),
    "volatility": ("volatilità del titolo", lambda t: (t.get("context") or {}).get("volatility_level") or "sconosciuta"),
}


# ----------------------------------------------------------------------
# 6.1 e 6.2: archivio con il contesto
# ----------------------------------------------------------------------

def _regime_by_date() -> pd.Series:
    """Regime confermato di ogni giorno, ricalcolato con i soli dati fino a quel giorno."""
    try:
        return regime.classify(regime.signals())["regime"]
    except Exception:
        return pd.Series(dtype=str)


def _day_context(date: str, regimes: pd.Series, vix: pd.Series | None) -> dict:
    context = {}
    if len(regimes):
        past = regimes.loc[:date]
        if len(past):
            context["regime"] = past.iloc[-1]
    if vix is not None:
        past_vix = vix.loc[:date]
        if len(past_vix):
            context["vix"] = float(past_vix.iloc[-1])
    report = journal.DATA_DIR / "days" / f"{date}.json"
    if report.exists():
        data = json.loads(report.read_text(encoding="utf-8"))
        context["news"] = [item["title"] for item in data.get("high_priority", [])[:journal.CONTEXT_NEWS]]
    return context


def archive() -> list[dict]:
    """Tutte le operazioni, dalla più recente: diario e portafogli virtuali."""
    entries = []
    for trade in journal.list_trades():
        entries.append({
            "source": "diario", "date": trade["created"][:10], "ticker": trade["ticker"],
            "what": journal.STATUSES[trade["status"]] + (" · virtuale" if trade.get("virtual") else " · denaro vero"),
            "amount": trade["amount"], "result_eur": trade.get("result_eur"), "r_multiple": trade.get("r_multiple"),
            "reason": trade.get("reason") or trade.get("strategy"), "context": trade.get("context") or {},
            "id": trade["id"],
        })
    regimes = _regime_by_date()
    vix = risk_rules._load_close("^VIX")
    contexts = {}
    for variant in paper_portfolio.VARIANTS:
        trades_file = paper_portfolio.folder(variant) / "trades.csv"
        if not trades_file.exists():
            continue
        with trades_file.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                if row["date"] not in contexts:
                    contexts[row["date"]] = _day_context(row["date"], regimes, vix)
                entries.append({
                    "source": f"portafoglio virtuale {variant}", "date": row["date"], "ticker": row["ticker"],
                    "what": "Acquisto" if row["side"] == "buy" else "Vendita",
                    "amount": float(row["amount_eur"]), "result_eur": None, "r_multiple": None,
                    "reason": row["reason"], "context": contexts[row["date"]], "id": None,
                })
    return sorted(entries, key=lambda e: e["date"], reverse=True)


# ----------------------------------------------------------------------
# 6.3: statistiche
# ----------------------------------------------------------------------

def closed_trades() -> list[dict]:
    return [t for t in journal.list_trades() if t["status"] == "chiusa"]


def _summary(trades: list[dict]) -> dict:
    r = np.array([t["r_multiple"] for t in trades], dtype=float)
    t_stat = float(r.mean() / r.std(ddof=1) * math.sqrt(len(r))) if len(r) > 2 and r.std(ddof=1) > 0 else None
    return {"count": len(r), "win_rate": float((r > 0).mean()) if len(r) else None,
            "avg_r": float(r.mean()) if len(r) else None, "t": t_stat,
            "result_eur": float(sum(t["result_eur"] for t in trades))}


def statistics() -> dict:
    """Risultati per ogni dimensione e per ogni errore riconosciuto."""
    trades = closed_trades()
    stats = {"total": _summary(trades), "dimensions": {}, "mistakes": []}
    for key, (label, getter) in DIMENSIONS.items():
        groups = {}
        for trade in trades:
            groups.setdefault(getter(trade), []).append(trade)
        stats["dimensions"][key] = {"label": label, "groups": [{"name": name, **_summary(items)}
                                                               for name, items in sorted(groups.items())]}
    names = sorted({m for t in trades for m in t.get("mistakes", [])})
    for name in names:
        with_mistake = [t for t in trades if name in t.get("mistakes", [])]
        stats["mistakes"].append({"name": name, **_summary(with_mistake)})
    return stats


# ----------------------------------------------------------------------
# 6.4: situazioni simili
# ----------------------------------------------------------------------

def similar_trades(ticker: str, context: dict, horizon: str | None = None, exclude: str | None = None) -> list[dict]:
    """Operazioni del diario più simili: stesso titolo, stesso regime, stessa volatilità,
    stesso orizzonte e trend. Le chiuse prima, perché hanno un esito da cui imparare."""
    scored = []
    for trade in journal.list_trades():
        if trade["id"] == exclude:
            continue
        past = trade.get("context") or {}
        score = (3 * (trade["ticker"] == ticker) + 2 * (past.get("regime") == context.get("regime"))
                 + (past.get("volatility_level") == context.get("volatility_level"))
                 + (trade["horizon"] == horizon) + (past.get("above_ma200") == context.get("above_ma200")))
        if score >= 3:
            scored.append((score + (trade["status"] == "chiusa"), trade))
    return [t for _, t in sorted(scored, key=lambda s: (-s[0], s[1]["created"]))[:SIMILAR_LIMIT]]


def similar_days(regime_name: str, limit: int = SIMILAR_LIMIT) -> list[dict]:
    """Ultimi giorni salvati con lo stesso regime, con le notizie principali di allora."""
    history = regime.HISTORY_FILE
    if not history.exists():
        return []
    with history.open(newline="", encoding="utf-8") as handle:
        dates = [row["date"] for row in csv.DictReader(handle) if row["regime"] == regime_name]
    days = []
    for date in reversed(dates[:-1] or dates):
        context = _day_context(date, pd.Series(dtype=str), None)
        days.append({"date": date, "news": context.get("news", [])})
        if len(days) >= limit:
            break
    return days


def situation(ticker: str, horizon: str = "medio") -> dict:
    """Cosa è successo in situazioni simili a quella di oggi per questo titolo."""
    context = journal.context_snapshot(ticker.strip().upper())
    trades = similar_trades(ticker.strip().upper(), context, horizon)
    keys = ["created", "ticker", "horizon", "status", "light", "emotion", "strategy", "result_eur", "r_multiple",
            "lesson", "mistakes"]
    return {
        "contesto_di_oggi": {k: context.get(k) for k in ("regime", "volatility_level", "above_ma200", "vix")},
        "operazioni_simili": [{k: t.get(k) for k in keys if t.get(k) not in (None, "", [])} for t in trades],
        "giorni_con_lo_stesso_regime": similar_days(context.get("regime")) if context.get("regime") else [],
    }


# ----------------------------------------------------------------------
# 6.5 e 6.6: regole proposte e memoria personale
# ----------------------------------------------------------------------

def _load(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _write(path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def rule_candidates() -> list[dict]:
    """Gruppi con almeno MIN_GROUP operazioni chiuse che fanno almeno MIN_GAP_R peggio del
    resto, con una differenza abbastanza netta da non sembrare caso (t di Welch ≥ MIN_T)."""
    trades = closed_trades()
    approved = {r["id"] for r in _load(RULES_FILE, [])}
    candidates = []
    for key, (label, getter) in DIMENSIONS.items():
        for name in sorted({getter(t) for t in trades}):
            inside = np.array([t["r_multiple"] for t in trades if getter(t) == name], dtype=float)
            outside = np.array([t["r_multiple"] for t in trades if getter(t) != name], dtype=float)
            if len(inside) < MIN_GROUP or len(outside) < MIN_GROUP:
                continue
            gap = inside.mean() - outside.mean()
            spread = math.sqrt(inside.var(ddof=1) / len(inside) + outside.var(ddof=1) / len(outside))
            t_stat = gap / spread if spread > 0 else 0.0
            rule_id = f"{key}:{name}"
            if gap <= -MIN_GAP_R and t_stat <= -MIN_T and rule_id not in approved:
                candidates.append({
                    "id": rule_id, "dimension": key, "value": name,
                    "text": f"Con {label} «{name}» riduci l'importo o rinuncia: le tue operazioni vanno peggio.",
                    "evidence": f"{len(inside)} operazioni con R medio {inside.mean():+.2f}, contro {outside.mean():+.2f} "
                                f"delle altre {len(outside)} (t = {t_stat:.1f})",
                })
    return candidates


def approve_rule(rule_id: str) -> dict | None:
    rule = next((r for r in rule_candidates() if r["id"] == rule_id), None)
    if rule:
        rules = _load(RULES_FILE, [])
        rules.append({**rule, "approved": datetime.date.today().isoformat()})
        _write(RULES_FILE, rules)
    return rule


def remove_rule(rule_id: str) -> None:
    _write(RULES_FILE, [r for r in _load(RULES_FILE, []) if r["id"] != rule_id])


def approved_rules() -> list[dict]:
    return _load(RULES_FILE, [])


def rule_warnings(trade_like: dict) -> list[str]:
    """Le regole approvate che valgono per un'operazione proposta."""
    warnings = []
    for rule in approved_rules():
        _, getter = DIMENSIONS[rule["dimension"]]
        try:
            if getter(trade_like) == rule["value"]:
                warnings.append(f"Regola tua, approvata il {rule['approved']}: {rule['text']} ({rule['evidence']}).")
        except KeyError:
            continue
    return warnings


def evaluate_with_rules(ticker: str, entry: float, stop: float, target: float | None, amount: float | None,
                        horizon: str, emotion: str, strategy: str) -> dict:
    """Il semaforo con in più le regole che hai approvato: possono solo aggiungere avvisi."""
    evaluation = risk_rules.evaluate_trade(ticker, entry, stop, target, amount, horizon)
    trade_like = {"horizon": horizon, "emotion": emotion, "strategy": strategy, "light": evaluation["color"],
                  "context": journal.context_snapshot(ticker) if approved_rules() else {}}
    extra = rule_warnings(trade_like)
    if extra:
        evaluation["reasons"] = evaluation["reasons"] + extra
        if evaluation["color"] == risk_rules.GREEN:
            evaluation["color"] = risk_rules.YELLOW
    return evaluation


def personal_memory() -> dict:
    """Obiettivi e note scritti da te, punti deboli e lezioni ricavati dal diario."""
    profile = _load(PROFILE_FILE, {"goals": "", "notes": ""})
    counts = {}
    for trade in closed_trades():
        for mistake in trade.get("mistakes", []):
            counts[mistake] = counts.get(mistake, 0) + 1
    weak = sorted(counts.items(), key=lambda kv: -kv[1])[:WEAK_POINTS]
    lessons = [t["lesson"] for t in closed_trades() if t.get("lesson")][:10]
    return {**profile, "weak_points": [f"{name} ({n} volte)" for name, n in weak],
            "rules": [r["text"] for r in approved_rules()], "lessons": lessons}


def save_profile(goals: str, notes: str) -> None:
    _write(PROFILE_FILE, {"goals": goals.strip(), "notes": notes.strip(),
                          "updated": datetime.date.today().isoformat()})


def memory_text() -> str:
    """La memoria personale in poche righe, per la chat."""
    memory = personal_memory()
    parts = []
    if memory["goals"]:
        parts.append(f"Obiettivi: {memory['goals']}")
    if memory["notes"]:
        parts.append(f"Note sue: {memory['notes']}")
    if memory["weak_points"]:
        parts.append("Punti deboli dal diario: " + "; ".join(memory["weak_points"]))
    if memory["rules"]:
        parts.append("Regole che ha approvato: " + " ".join(memory["rules"]))
    if memory["lessons"]:
        parts.append("Sue lezioni recenti: " + " | ".join(memory["lessons"][:5]))
    return "\n".join(parts) or "Ancora nessuna memoria personale: il diario è vuoto."


# ----------------------------------------------------------------------
# 6.8: quanto aveva ragione il tutor
# ----------------------------------------------------------------------

def _forecast_check() -> dict | None:
    """Previsioni del movimento atteso salvate ogni giorno contro il giorno dopo."""
    files = sorted((journal.DATA_DIR / "volatility").glob("20*.csv"))
    rows, closes = [], {}
    for path in files:
        forecasts = pd.read_csv(path)
        for _, f in forecasts.iterrows():
            if f["ticker"] not in closes:
                price_file = market_history.PRICES_DIR / market_history._ticker_filename(f["ticker"])
                closes[f["ticker"]] = (pd.read_csv(price_file, index_col="Date", parse_dates=True)["Close"].dropna()
                                       if price_file.exists() else None)
            close = closes[f["ticker"]]
            if close is None:
                continue
            after = close.loc[close.index > pd.Timestamp(f["date"])]
            before = close.loc[:f["date"]]
            if after.empty or before.empty:
                continue
            move = math.log(after.iloc[0] / before.iloc[-1])
            rows.append((abs(move) <= f["move_giorno"], move < -1.645 * f["move_giorno"]))
    if not rows:
        return None
    inside = sum(r[0] for r in rows) / len(rows)
    bad = sum(r[1] for r in rows) / len(rows)
    return {"cases": len(rows), "inside": inside, "bad_days": bad}


def _regime_check() -> list[dict]:
    """Volatilità dell'S&P 500 nei 21 giorni dopo ogni giorno salvato, per regime."""
    history = regime.HISTORY_FILE
    if not history.exists():
        return []
    with history.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    spy = regime._close("SPY", adjusted=True)
    returns = spy.pct_change()
    by_regime = {}
    for row in rows:
        future = returns.loc[returns.index > pd.Timestamp(row["date"])].iloc[:21]
        if len(future) == 21:
            by_regime.setdefault(row["regime"], []).append(float(future.std() * 252 ** 0.5))
    return [{"regime": name, "days": len(v), "vol": sum(v) / len(v)} for name, v in sorted(by_regime.items())]


def advice_check() -> dict:
    """Le promesse del tutor messe alla prova con quello che è successo dopo."""
    by_light = statistics()["dimensions"]["light"]["groups"]
    return {"light": by_light, "forecast": _forecast_check(), "regime": _regime_check()}
