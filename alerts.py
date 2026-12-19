#!/usr/bin/env python3
"""
Avvisi su Telegram (punto 5.5). Gira su GitHub Actions, quindi funziona anche con il
Mac spento:
- ogni ora nei giorni di borsa controlla le operazioni aperte del diario con il prezzo
  del momento: stop toccato, obiettivo raggiunto, prezzo vicino allo stop;
- ogni mattina, dopo il report, segnala cambio di regime, limiti di perdita, conti
  trimestrali e dati macro in arrivo, operazioni del portafoglio virtuale e manda un
  breve riepilogo.
Ogni avviso parte una volta sola: quelli già inviati sono in alerts/sent.json.

Configurazione: TELEGRAM_BOT_TOKEN e TELEGRAM_CHAT_ID (segreti di GitHub o .env).

Uso:
    python3 alerts.py --trova-chat     # dopo aver scritto /start al bot, mostra il chat id
    python3 alerts.py --prova          # manda un messaggio di prova
    python3 alerts.py --orario         # controllo delle operazioni aperte
    python3 alerts.py --giornaliero    # avvisi del mattino e riepilogo
"""

from __future__ import annotations

import argparse
import csv
import datetime
import html
import json
import os
import sys
from pathlib import Path

import requests

import events
import health
import ideas
import journal
import market_history
import paper_portfolio
import risk_rules
import trial

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)
SENT_FILE = DATA_DIR / "alerts" / "sent.json"
REPORT_URL = os.environ.get("REPORT_URL", "https://lelevalore.github.io/dashboard-finanza/")
TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"
NEAR_STOP_MOVES = 0.5
EARNINGS_DAYS = 2
SENT_KEEP_DAYS = 90
REGIME_ICONS = {"risk-on": "🟢", "neutrale": "🟡", "risk-off": "🔴"}


def _telegram(method: str, **params) -> dict:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    response = requests.post(TELEGRAM_API.format(token=token, method=method), data=params, timeout=20)
    response.raise_for_status()
    return response.json()


def send(text: str) -> bool:
    try:
        _telegram("sendMessage", chat_id=os.environ["TELEGRAM_CHAT_ID"], text=text, parse_mode="HTML",
                  disable_web_page_preview="true")
        return True
    except requests.RequestException as exc:
        # il messaggio d'errore di requests contiene l'URL con il token: non va stampato
        print(f"⚠️  invio Telegram non riuscito ({type(exc).__name__})")
        return False


def _load_sent() -> dict:
    return json.loads(SENT_FILE.read_text(encoding="utf-8")) if SENT_FILE.exists() else {}


def _save_sent(sent: dict) -> None:
    cutoff = (datetime.date.today() - datetime.timedelta(days=SENT_KEEP_DAYS)).isoformat()
    SENT_FILE.parent.mkdir(parents=True, exist_ok=True)
    SENT_FILE.write_text(json.dumps({k: d for k, d in sent.items() if d >= cutoff}, indent=1, sort_keys=True),
                         encoding="utf-8")


def _live_price(ticker: str) -> float | None:
    """Ultimo prezzo disponibile, anche a mercato aperto. Non tocca lo storico dei prezzi."""
    try:
        close = market_history.fetch_history(ticker, period="5d")["Close"].dropna()
        return float(close.iloc[-1]) if len(close) else None
    except Exception:
        return None


def _e(text) -> str:
    return html.escape(str(text))


def trade_alerts() -> list[tuple[str, str]]:
    """(chiave, messaggio) per le operazioni aperte del diario."""
    found = []
    today = datetime.date.today().isoformat()
    for trade in journal.list_trades():
        if trade["status"] != "aperta":
            continue
        price = _live_price(trade["ticker"])
        if price is None:
            continue
        r_now = (price - trade["entry"]) / (trade["entry"] - trade["stop"])
        name = f"<b>{_e(trade['ticker'])}</b>{' (virtuale)' if trade.get('virtual') else ''}"
        move = (trade.get("context") or {}).get("move_day") or 0.02
        if price <= trade["stop"]:
            found.append((f"stop:{trade['id']}",
                          f"🔴 Stop toccato su {name}: prezzo {price:.2f}, stop {trade['stop']:.2f} ({r_now:+.1f} R).\n"
                          "Il piano dice di uscire. Poi chiudi l'operazione nel diario."))
        elif trade.get("target") and price >= trade["target"]:
            found.append((f"target:{trade['id']}",
                          f"🟢 Obiettivo raggiunto su {name}: prezzo {price:.2f}, obiettivo {trade['target']:.2f} "
                          f"({r_now:+.1f} R).\nDecidi se uscire come da piano e chiudi l'operazione nel diario."))
        elif price <= trade["stop"] * (1 + NEAR_STOP_MOVES * move):
            found.append((f"near:{trade['id']}:{today}",
                          f"🟡 {name} è vicino allo stop: prezzo {price:.2f}, stop {trade['stop']:.2f}.\n"
                          "Nessuna azione richiesta: lo stop è lì apposta. Non spostarlo."))
    return found


def _regime_change() -> list[tuple[str, str]]:
    history_file = DATA_DIR / "regime" / "history.csv"
    if not history_file.exists():
        return []
    with history_file.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    if len(rows) < 2 or rows[-1]["regime"] == rows[-2]["regime"]:
        return []
    new = rows[-1]["regime"]
    advice = {"risk-on": "Condizioni normali: segui il piano.",
              "neutrale": "Qualche tensione: niente operazioni fuori piano.",
              "risk-off": "Mercato teso: importi più piccoli per le nuove operazioni. Non vuol dire vendere tutto."}[new]
    return [(f"regime:{rows[-1]['date']}",
             f"{REGIME_ICONS[new]} Il regime di mercato è passato da {_e(rows[-2]['regime'])} a <b>{_e(new)}</b> "
             f"({rows[-1]['alarms']} segnali su {rows[-1]['available']} in allarme).\n{advice}")]


def health_alerts() -> list[tuple[str, str]]:
    """Dati o modelli fermi o in errore (punto 9.1): un messaggio al giorno per problema."""
    today = datetime.date.today().isoformat()
    found = []
    for check in health.problems():
        icon = "🔴" if check["critical"] else "🟡"
        found.append((f"health:{check['name']}:{today}",
                      f"{icon} <b>Controllo del sistema</b>: {_e(check['name'])}, {_e(check['detail'])}.\n"
                      "Finché non si sistema, i numeri del report su questo punto potrebbero essere vecchi."))
    return found


def daily_alerts() -> list[tuple[str, str]]:
    today = datetime.date.today().isoformat()
    found = _regime_change()
    breaches = risk_rules.loss_limit_breaches(risk_rules.read_history())
    if breaches:
        found.append((f"limits:{today}", "🔴 Limiti di perdita superati:\n" + "\n".join(_e(b) for b in breaches)))
    held = {t["ticker"] for t in journal.list_trades() if t["status"] == "aperta"}
    for variant in paper_portfolio.VARIANTS:
        state_file = paper_portfolio.folder(variant) / "portfolio.json"
        if state_file.exists():
            held |= set(json.loads(state_file.read_text(encoding="utf-8"))["positions"])
    for item in events.upcoming_earnings(days=EARNINGS_DAYS, tickers=held):
        found.append((f"earnings:{item['ticker']}:{item['date']}",
                      f"📅 Il {item['date']} escono i conti di <b>{_e(item['ticker'])}</b>: quel giorno il prezzo "
                      "può saltare oltre lo stop."))
    macro = events.upcoming_macro(days=1)
    if macro:
        lines = [f"{e['when']:%H:%M} {_e(e['country'])} {_e(e['title'])}" for e in macro]
        found.append((f"macro:{today}", "📊 Dati macro importanti nelle prossime 24 ore:\n" + "\n".join(lines)))
    start = trial.start_date()
    if datetime.date.today().day == 1 and start < today:
        found.append((f"trial:{today[:7]}", "🧪 <b>Prova con denaro fittizio, riepilogo del mese</b>\n" + _e(trial.summary_text())))
    return found + idea_alerts()


def idea_alerts() -> list[tuple[str, str]]:
    """Le idee di oggi (registrate dal report del mattino) e, una volta al mese, il piano
    per dividere una cifra. I testi vengono da ideas.py, che fa già l'escape dei nomi."""
    found = []
    regime_name = None
    history_file = DATA_DIR / "regime" / "history.csv"
    if history_file.exists():
        with history_file.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        regime_name = rows[-1]["regime"] if rows else None
    today_ideas = ideas.load_day()
    for idea in today_ideas:
        if idea["kind"] != "qualità":
            found.append((f"idea:{idea['id']}", ideas.idea_text(idea, regime_name)))
    quality_found = [i for i in today_ideas if i["kind"] == "qualità"]
    if quality_found:
        found.append((f"quality:{quality_found[0]['date']}", ideas.quality_text(quality_found)))
    month = datetime.date.today().strftime("%Y-%m")
    found.append((f"plan:{month}", ideas.monthly_plan_text(regime_name, ideas.current_picks(), ideas.above_trend(ideas.BTC))))
    return found


def digest() -> str:
    lines = [f"☀️ <b>Buongiorno</b>, ecco il {datetime.date.today():%d/%m}."]
    history_file = DATA_DIR / "regime" / "history.csv"
    if history_file.exists():
        with history_file.open(newline="", encoding="utf-8") as handle:
            last = list(csv.DictReader(handle))[-1]
        lines.append(f"{REGIME_ICONS.get(last['regime'], '')} Regime {_e(last['regime'])}, "
                     f"{last['alarms']} segnali su {last['available']} in allarme.")
    for variant in paper_portfolio.VARIANTS:
        history_file = paper_portfolio.folder(variant) / "history.csv"
        if history_file.exists():
            with history_file.open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            if rows:
                value = float(rows[-1]["value_eur"])
                change = value / paper_portfolio.STARTING_CAPITAL - 1
                lines.append(f"🧪 Virtuale {_e(variant)}: {value:.2f} € ({change:+.2%})")
    open_trades = sum(1 for t in journal.list_trades() if t["status"] == "aperta")
    lines.append(f"📒 Operazioni aperte: {open_trades}")
    lines.append(f'<a href="{REPORT_URL}">Apri il report</a>')
    return "\n".join(lines)


def run(found: list[tuple[str, str]], extra: str | None = None) -> int:
    sent = _load_sent()
    today = datetime.date.today().isoformat()
    count = 0
    for key, text in found:
        if key not in sent and send(text):
            sent[key] = today
            count += 1
    if extra and f"digest:{today}" not in sent and send(extra):
        sent[f"digest:{today}"] = today
        count += 1
    _save_sent(sent)
    return count


def find_chat() -> None:
    """Le chat in cui il bot ha ricevuto qualcosa: la chat privata o il gruppo in cui è
    stato aggiunto. I gruppi hanno un numero negativo."""
    try:
        updates = _telegram("getUpdates").get("result", [])
    except requests.RequestException as exc:
        # il messaggio d'errore conterrebbe l'URL con il token: non va stampato
        print(f"Telegram non risponde ({type(exc).__name__}): controlla di aver copiato tutto il token.")
        return
    chats = {}
    for update in updates:
        for key in ("message", "my_chat_member", "channel_post"):
            chat = (update.get(key) or {}).get("chat")
            if chat:
                kind = "gruppo" if chat.get("type") in ("group", "supergroup") else chat.get("type", "")
                chats[chat["id"]] = f"{kind}: {chat.get('title') or chat.get('first_name', '')}"
    if not chats:
        print("Nessun messaggio trovato: aggiungi il bot al gruppo, scrivi /start nel gruppo e riprova.")
    for chat_id, label in chats.items():
        print(f"TELEGRAM_CHAT_ID={chat_id}   ({label})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Avvisi del tutor su Telegram.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--orario", action="store_true")
    group.add_argument("--giornaliero", action="store_true")
    group.add_argument("--prova", action="store_true")
    group.add_argument("--trova-chat", action="store_true")
    args = parser.parse_args()
    if not os.environ.get("TELEGRAM_BOT_TOKEN"):
        print("TELEGRAM_BOT_TOKEN non impostato: avvisi Telegram disattivati.")
        return
    if args.trova_chat:
        find_chat()
        return
    if not os.environ.get("TELEGRAM_CHAT_ID"):
        sys.exit("Manca TELEGRAM_CHAT_ID: lancia prima python3 alerts.py --trova-chat")
    if args.prova:
        print("inviato" if send("✅ Il tutor è collegato: da ora riceverai qui i suoi avvisi.") else "non inviato")
        return
    try:
        found = health_alerts() + trade_alerts()
    except Exception as exc:  # un controllo rotto non deve fermare gli avvisi sulle operazioni
        print(f"⚠️  controllo di salute non riuscito ({exc})")
        found = trade_alerts()
    if args.giornaliero:
        found = daily_alerts() + found
    print(f"{run(found, digest() if args.giornaliero else None)} avvisi inviati")


if __name__ == "__main__":
    main()
