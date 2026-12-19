#!/usr/bin/env python3
"""
App del tutor (fase 5): sito privato da aprire nel browser o da aggiungere alla schermata
Home di iPhone e Mac. Usa la stessa logica di terminale e report (risk_rules, journal,
regime, events): l'app mostra e raccoglie, non decide nulla di diverso.

Pagine: Oggi, Nuova operazione (scheda e semaforo), Diario, Revisione, Chat.

Uso:
    ./app.sh imposta-password     # una volta, per scegliere la password
    ./app.sh                      # avvia su http://127.0.0.1:8000
    ./app.sh --rete               # raggiungibile anche dall'iPhone sulla stessa rete Wi-Fi
"""

from __future__ import annotations

import argparse
import csv
import datetime
import getpass
import hmac
import html
import json
import re
import os
import secrets
import sys
import threading
import time
from pathlib import Path

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for
from markupsafe import Markup
from werkzeug.security import check_password_hash, generate_password_hash

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import events  # noqa: E402
import journal  # noqa: E402
import learning  # noqa: E402
import market_history  # noqa: E402
import memory  # noqa: E402
import paper_portfolio  # noqa: E402
import regime  # noqa: E402
import risk_rules  # noqa: E402
import trial  # noqa: E402
import tutor_chat  # noqa: E402

import anthropic  # noqa: E402

ENV_FILE = ROOT / ".env"
REPORT_URL = os.environ.get("REPORT_URL", "https://lelevalore.github.io/dashboard-finanza/")
FAILED_LOGIN_DELAY = 1.5
NEAR_STOP_MOVES = 0.5

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("APP_SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=datetime.timedelta(days=30),
)


# ----------------------------------------------------------------------
# Accesso
# ----------------------------------------------------------------------

@app.before_request
def require_login():
    if request.endpoint in ("login", "static", "manifest", "service_worker"):
        return None
    if not session.get("logged_in"):
        return redirect(url_for("login", next=request.path))
    if request.method == "POST" and not hmac.compare_digest(request.form.get("csrf", ""), session.get("csrf", "")):
        abort(400)
    return None


BULLET = re.compile(r"^\s*([-*•]|\d+[.)])\s+")
HEADING = re.compile(r"^#+\s*(.+)$")


@app.template_filter("testo")
def simple_markdown(text: str) -> Markup:
    """Grassetti, elenchi e a capo delle risposte del tutor, dopo aver neutralizzato l'HTML."""
    blocks = []
    for paragraph in re.split(r"\n\s*\n", html.escape(text)):
        lines = paragraph.strip().splitlines()
        if lines and all(BULLET.match(line) for line in lines):
            items = "".join("<li>" + BULLET.sub("", line) + "</li>" for line in lines)
            blocks.append(f"<ul>{items}</ul>")
        else:
            blocks.append("<p>" + "<br>".join(HEADING.sub(r"<strong>\1</strong>", line) for line in lines) + "</p>")
    return Markup(re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", "".join(blocks)))


@app.context_processor
def inject_globals():
    return {"csrf": session.get("csrf", ""), "lights": risk_rules.LIGHTS, "statuses": journal.STATUSES}


@app.route("/accesso", methods=["GET", "POST"])
def login():
    password_hash = os.environ.get("APP_PASSWORD_HASH")
    if request.method == "POST":
        if password_hash and check_password_hash(password_hash, request.form.get("password", "")):
            session.clear()
            session.permanent = True
            session["logged_in"] = True
            session["csrf"] = secrets.token_hex(16)
            target = request.args.get("next", "/")
            return redirect(target if target.startswith("/") and not target.startswith("//") else "/")
        time.sleep(FAILED_LOGIN_DELAY)
        flash("Password sbagliata.")
    return render_template("login.html", configured=bool(password_hash))


@app.route("/esci", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


# ----------------------------------------------------------------------
# Oggi
# ----------------------------------------------------------------------

def _paper_overview() -> list[dict]:
    rows = []
    for variant in paper_portfolio.VARIANTS:
        history_file = paper_portfolio.folder(variant) / "history.csv"
        if not history_file.exists():
            continue
        with history_file.open(newline="", encoding="utf-8") as handle:
            history = list(csv.DictReader(handle))
        if history:
            value = float(history[-1]["value_eur"])
            rows.append({"variant": variant, "date": history[-1]["date"], "value": value,
                         "change": value / paper_portfolio.STARTING_CAPITAL - 1})
    return rows


def _held_tickers() -> set[str]:
    held = set()
    for variant in paper_portfolio.VARIANTS:
        state_file = paper_portfolio.folder(variant) / "portfolio.json"
        if state_file.exists():
            held |= set(json.loads(state_file.read_text(encoding="utf-8"))["positions"])
    return held


def _open_trade_status(trade: dict) -> dict:
    """Dove si trova un'operazione aperta rispetto a stop e obiettivo."""
    price = journal.last_price(trade["ticker"])
    move = (trade.get("context") or {}).get("move_day") or 0.02
    status = {"price": price, "label": "in corso", "tone": "neutral"}
    if price is None:
        status["label"] = "prezzo non disponibile"
    elif price <= trade["stop"]:
        status.update(label="stop toccato", tone="negative")
    elif trade.get("target") and price >= trade["target"]:
        status.update(label="obiettivo raggiunto", tone="positive")
    elif price <= trade["stop"] * (1 + NEAR_STOP_MOVES * move):
        status.update(label="vicino allo stop", tone="negative")
    if price is not None:
        status["r_now"] = (price - trade["entry"]) / (trade["entry"] - trade["stop"])
    return status


@app.route("/")
def today():
    try:
        state = regime.current()
    except Exception:
        state = None
    open_trades = [{**t, "now": _open_trade_status(t)} for t in journal.list_trades() if t["status"] == "aperta"]
    return render_template(
        "today.html",
        regime=state,
        regime_advice={"risk-on": "Condizioni normali: segui il piano.",
                       "neutrale": "Qualche tensione: niente operazioni fuori piano.",
                       "risk-off": "Mercato teso: importi più piccoli per le nuove operazioni."},
        breaches=risk_rules.loss_limit_breaches(risk_rules.read_history()),
        paper=_paper_overview(),
        macro=events.upcoming_macro(),
        earnings=events.upcoming_earnings(tickers=_held_tickers() | {t["ticker"] for t in open_trades}),
        open_trades=open_trades,
        plan_orders=trial.pending_batches(),
        confirm_days=trial.CONFIRM_DAYS,
        report_url=REPORT_URL,
    )


@app.route("/piano/<batch_id>", methods=["POST"])
def confirm_plan(batch_id: str):
    """Conferma degli ordini del piano (punto 7.2 della prova)."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", batch_id):
        abort(404)
    answer = request.form.get("answer", "")
    if answer not in (trial.DONE, trial.SKIPPED):
        abort(400)
    trial.confirm(batch_id, answer, request.form.get("note", ""))
    flash(journal.sync())
    return redirect(url_for("today"))


# ----------------------------------------------------------------------
# Nuova operazione: scheda e semaforo
# ----------------------------------------------------------------------

def _known_tickers() -> list[str]:
    return sorted(p.stem for p in market_history.PRICES_DIR.glob("*.csv"))


def _number(name: str) -> float | None:
    value = request.form.get(name, "").replace(",", ".").strip()
    return float(value) if value else None


@app.route("/operazione", methods=["GET", "POST"])
def new_trade():
    form = request.form if request.method == "POST" else request.args
    evaluation, error = None, None
    if request.method == "POST":
        try:
            ticker = form.get("ticker", "").strip().upper()
            entry, stop, target, amount = (_number(n) for n in ("entry", "stop", "target", "amount"))
            horizon = form.get("horizon", "medio")
            if not ticker or entry is None or stop is None:
                raise ValueError("Servono almeno titolo, prezzo e stop.")
            action = form.get("action", "check")
            if action in ("idea", "aperta"):
                trade = journal.new_trade(
                    ticker, horizon, entry, stop, target, amount, form.get("reason", ""),
                    form.get("invalidation", ""), form.get("emotion", "calmo"), int(form.get("confidence", 3)),
                    status=action, virtual=form.get("real") != "on",
                    strategy=form.get("strategy") if form.get("strategy") in journal.STRATEGIES else "altro",
                )
                flash(journal.sync())
                return redirect(url_for("trade_detail", trade_id=trade["id"]))
            evaluation = memory.evaluate_with_rules(ticker, entry, stop, target, amount, horizon,
                                                    form.get("emotion", "calmo"), form.get("strategy", "altro"))
        except ValueError as exc:
            error = str(exc)
    return render_template("new_trade.html", form=form, evaluation=evaluation, error=error,
                           tickers=_known_tickers(), horizons=journal.HORIZONS, emotions=journal.EMOTIONS,
                           strategies=journal.STRATEGIES)


@app.route("/suggerimento")
def suggest():
    ticker = request.args.get("ticker", "").strip().upper()
    horizon = request.args.get("horizon", "medio")
    if horizon not in journal.HORIZONS:
        abort(400)
    return jsonify(journal.suggestion(ticker, horizon) or {})


# ----------------------------------------------------------------------
# Diario e revisione
# ----------------------------------------------------------------------

@app.route("/diario")
def diary():
    trades = journal.list_trades()
    status = request.args.get("stato")
    if status in journal.STATUSES:
        trades = [t for t in trades if t["status"] == status]
    return render_template("diary.html", trades=trades, selected=status)


@app.route("/diario/<trade_id>", methods=["GET", "POST"])
def trade_detail(trade_id: str):
    try:
        trade = journal.get_trade(trade_id)
    except ValueError:
        abort(404)
    if trade is None:
        abort(404)
    if request.method == "POST":
        action = request.form.get("action")
        if action in ("aperta", "scartata"):
            journal.set_status(trade_id, action)
        elif action == "chiudi":
            exit_price = _number("exit_price")
            if exit_price is None:
                flash("Serve il prezzo di uscita.")
                return redirect(url_for("trade_detail", trade_id=trade_id))
            journal.close_trade(trade_id, exit_price, request.form.get("exit_date") or datetime.date.today().isoformat(),
                                request.form.get("exit_reason", "decisione mia"),
                                request.form.get("exit_emotion", "calmo"), request.form.get("lesson", ""))
        flash(journal.sync())
        return redirect(url_for("trade_detail", trade_id=trade_id))
    now = _open_trade_status(trade) if trade["status"] == "aperta" else None
    similar = memory.similar_trades(trade["ticker"], trade.get("context") or {}, trade["horizon"], exclude=trade_id)
    return render_template("trade.html", trade=trade, now=now, similar=similar, exit_reasons=journal.EXIT_REASONS,
                           emotions=journal.EMOTIONS, today=datetime.date.today().isoformat())


@app.route("/revisione")
def weekly_review():
    days = request.args.get("giorni", 7, type=int)
    return render_template("review.html", review=journal.review(max(1, min(days, 3650))),
                           stats=memory.statistics(), candidates=memory.rule_candidates(),
                           rules=memory.approved_rules(), check=memory.advice_check(),
                           min_group=memory.MIN_GROUP)


@app.route("/regole/<path:rule_id>", methods=["POST"])
def rule_action(rule_id: str):
    if request.form.get("action") == "approva":
        flash("Regola approvata: il semaforo la userà da ora." if memory.approve_rule(rule_id) else "Regola non trovata.")
    else:
        memory.remove_rule(rule_id)
        flash("Regola tolta.")
    threading.Thread(target=journal.sync, daemon=True).start()
    return redirect(url_for("weekly_review"))


@app.route("/memoria", methods=["GET", "POST"])
def personal_memory():
    if request.method == "POST":
        memory.save_profile(request.form.get("goals", ""), request.form.get("notes", ""))
        flash(journal.sync())
        return redirect(url_for("personal_memory"))
    return render_template("memory.html", memory=memory.personal_memory(), archive=memory.archive()[:60])


# ----------------------------------------------------------------------
# Prova con denaro fittizio
# ----------------------------------------------------------------------

@app.route("/prova")
def trial_status():
    return render_template("trial.html", state=trial.status(), trial_days=trial.TRIAL_DAYS)


# ----------------------------------------------------------------------
# Percorso didattico
# ----------------------------------------------------------------------

@app.route("/impara")
def lessons():
    return render_template("lessons.html", lessons=learning.path())


@app.route("/impara/<lesson_id>", methods=["GET", "POST"])
def lesson(lesson_id: str):
    item = learning.get(lesson_id)
    if item is None:
        abort(404)
    if request.method == "POST":
        learning.mark_read(lesson_id)
        threading.Thread(target=journal.sync, daemon=True).start()
        return redirect(url_for("lessons"))
    return render_template("lesson.html", lesson=item)


# ----------------------------------------------------------------------
# Chat con il tutor
# ----------------------------------------------------------------------

# Conversazioni in corso, in memoria: si perdono al riavvio, ma ogni scambio resta in
# journal/chat/ dello storico.
CHATS: dict[str, dict] = {}
CHAT_ERRORS = {
    anthropic.AuthenticationError: "Chiave Claude mancante o non valida: controlla ANTHROPIC_API_KEY nel file .env.",
    anthropic.PermissionDeniedError: "La chiave Claude non ha i permessi necessari.",
    anthropic.RateLimitError: "Troppe richieste in poco tempo o credito esaurito: riprova tra poco o controlla il credito.",
    anthropic.APIConnectionError: "Non riesco a raggiungere Claude: controlla la connessione.",
}


def _current_chat() -> dict:
    chat_id = session.get("chat_id")
    if chat_id not in CHATS:
        chat_id = secrets.token_hex(8)
        session["chat_id"] = chat_id
        CHATS[chat_id] = {"history": [], "messages": []}
    return CHATS[chat_id]


@app.route("/chat", methods=["GET", "POST"])
def chat():
    conversation = _current_chat()
    if request.method == "POST":
        question = request.form.get("question", "").strip()
        if question:
            conversation["messages"].append({"role": "user", "text": question})
            checkpoint = len(conversation["history"])
            try:
                answer, tools = tutor_chat.reply(conversation["history"], question)
            except Exception as exc:
                del conversation["history"][checkpoint:]
                answer = next((m for cls, m in CHAT_ERRORS.items() if isinstance(exc, cls)),
                              f"Errore nella risposta del tutor ({type(exc).__name__}).")
                tools = []
            else:
                tutor_chat.save_exchange(session["chat_id"], question, answer, tools)
                threading.Thread(target=journal.sync, daemon=True).start()
            conversation["messages"].append({"role": "tutor", "text": answer, "tools": tools})
        return redirect(url_for("chat") + "#fine")
    return render_template("chat.html", messages=conversation["messages"], configured=bool(os.environ.get("ANTHROPIC_API_KEY")))


@app.route("/chat/nuova", methods=["POST"])
def new_chat():
    CHATS.pop(session.pop("chat_id", None), None)
    return redirect(url_for("chat"))


# ----------------------------------------------------------------------
# App installabile
# ----------------------------------------------------------------------

@app.route("/manifest.webmanifest")
def manifest():
    return app.send_static_file("manifest.webmanifest"), 200, {"Content-Type": "application/manifest+json"}


@app.route("/sw.js")
def service_worker():
    return app.send_static_file("sw.js"), 200, {"Content-Type": "application/javascript", "Cache-Control": "no-cache"}


# ----------------------------------------------------------------------
# Avvio
# ----------------------------------------------------------------------

def _write_env(values: dict[str, str]) -> None:
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else []
    lines = [line for line in lines if line.split("=", 1)[0] not in values]
    lines += [f"{key}={value}" for key, value in values.items()]
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ENV_FILE.chmod(0o600)


def set_password() -> None:
    password = getpass.getpass("Nuova password dell'app: ")
    if len(password) < 10:
        sys.exit("Usa almeno 10 caratteri.")
    if getpass.getpass("Ripetila: ") != password:
        sys.exit("Le due password non coincidono.")
    values = {"APP_PASSWORD_HASH": generate_password_hash(password)}
    if not os.environ.get("APP_SECRET_KEY"):
        values["APP_SECRET_KEY"] = secrets.token_hex(32)
    _write_env(values)
    print("Password salvata in .env, solo in forma cifrata.")


def main() -> None:
    parser = argparse.ArgumentParser(description="App del tutor.")
    parser.add_argument("command", nargs="?", choices=["imposta-password"])
    parser.add_argument("--rete", action="store_true", help="accetta connessioni dagli altri dispositivi della rete")
    parser.add_argument("--porta", type=int, default=8000)
    args = parser.parse_args()
    if args.command == "imposta-password":
        set_password()
        return
    if not os.environ.get("APP_PASSWORD_HASH"):
        sys.exit("Prima imposta la password: ./app.sh imposta-password")
    host = "0.0.0.0" if args.rete else "127.0.0.1"
    print(f"Tutor su http://{'<indirizzo del Mac>' if args.rete else '127.0.0.1'}:{args.porta}  (Ctrl+C per fermare)")
    app.run(host=host, port=args.porta, debug=False)


if __name__ == "__main__":
    main()
