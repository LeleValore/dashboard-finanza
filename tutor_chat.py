#!/usr/bin/env python3
"""
Chat con il tutor (punto 5.8). Claude risponde usando strumenti che leggono i dati e le
regole del progetto: semaforo, movimento atteso, regime, prezzi, diario, view delle
banche, ricerca nei report. Così i numeri arrivano dai dati, non dalla memoria del
modello. Ogni conversazione si salva in journal/chat/ dello storico privato, per la
memoria del second brain (fase 6).
"""

from __future__ import annotations

import datetime
import json
import os
import re
from pathlib import Path

import anthropic

import bank_views
import events
import journal
import knowledge_base
import learning
import market_view
import memory
import regime
import risk_rules
import volatility

MODEL = "claude-haiku-5-5"
MAX_TOKENS = 4096
MAX_TOOL_ROUNDS = 6
SEARCH_RESULTS = 3
EXCERPT_CHARS = 700
DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)
CHAT_DIR = DATA_DIR / "journal" / "chat"

SYSTEM = f"""Sei il tutor di trading personale di un investitore italiano principiante. Rispondi in italiano semplice, frasi brevi, spiegando ogni termine tecnico la prima volta.

Il suo profilo (risk_profile.json): {json.dumps(risk_rules.PROFILE, ensure_ascii=False)}.
Decisioni già prese e verificate con i backtest del progetto:
- portafoglio 70% lungo termine (nucleo VWCE, EUNH, oro, con la parte azionaria ridotta dal regime di mercato), 20% medio (aziende in crescita o Nasdaq 100, in prova in parallelo), 10% breve (BTC solo sopra la media a 200 giorni);
- nessun modello di machine learning ha battuto le regole semplici; il forex è escluso perché le regole semplici non guadagnano al netto dei costi dei CFD;
- broker Trade Republic (1 € a ordine, piano di accumulo sugli ETF gratuito); tasse italiane in regime amministrato.

Regole:
- Per prezzi, rischi, regime, operazioni e view delle banche usa sempre gli strumenti: non inventare numeri. Se un dato manca, dillo.
- Prima di commentare un'operazione proposta usa valuta_operazione e riporta colore, importo massimo e motivi.
- Non promettere guadagni e non dare certezze sulla direzione dei prezzi: il progetto ha verificato che si prevede bene l'ampiezza dei movimenti, non la direzione.
- Il semaforo avvisa e non blocca: la decisione e gli ordini restano sempre suoi.
- Se l'idea viola le sue regole o nasce da un'emozione forte, dillo con franchezza e gentilezza.
- Quando valuti un'idea o ti chiede cosa è successo in passato, usa situazioni_simili e cita le sue operazioni vere con il loro esito.
- Tieni conto della sua memoria personale qui sotto: obiettivi, punti deboli e regole che ha approvato.
- Risposte di norma sotto le 200 parole, con elenchi brevi quando aiutano."""

TOOLS = [
    {
        "name": "valuta_operazione",
        "description": "Semaforo del tutor su un acquisto: colore, importo massimo consigliato, perdita a stop e motivi. Usalo prima di commentare qualsiasi operazione.",
        "input_schema": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string", "description": "Ticker Yahoo Finance, es. NVDA, VWCE.DE, BTC-USD"},
                "prezzo": {"type": "number", "description": "Prezzo di acquisto"},
                "stop": {"type": "number", "description": "Prezzo a cui uscire in perdita"},
                "obiettivo": {"type": "number", "description": "Prezzo a cui prendere il guadagno, se c'è"},
                "importo": {"type": "number", "description": "Euro da investire, se indicati"},
                "orizzonte": {"type": "string", "enum": ["breve", "medio", "lungo"]},
            },
            "required": ["ticker", "prezzo", "stop", "orizzonte"],
        },
    },
    {
        "name": "situazione_titolo",
        "description": "Ultimo prezzo, trend rispetto alla media a 200 giorni, andamento a 1 e 6 mesi, movimento atteso (giorno, settimana, mese) e prossimi conti trimestrali di un titolo.",
        "input_schema": {
            "type": "object",
            "properties": {"ticker": {"type": "string"}},
            "required": ["ticker"],
        },
    },
    {
        "name": "proponi_stop_obiettivo",
        "description": "Stop fuori dal rumore normale dell'orizzonte e obiettivo al rapporto guadagno/rischio minimo del profilo.",
        "input_schema": {
            "type": "object",
            "properties": {"ticker": {"type": "string"}, "orizzonte": {"type": "string", "enum": ["breve", "medio", "lungo"]}},
            "required": ["ticker", "orizzonte"],
        },
    },
    {
        "name": "regime_mercato",
        "description": "Regime di mercato di oggi (risk-on, neutrale, risk-off) con i segnali accesi, e limiti di perdita superati.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "mie_operazioni",
        "description": "Operazioni del diario: idee, aperte, chiuse con esito, e la revisione del periodo con errori ricorrenti.",
        "input_schema": {
            "type": "object",
            "properties": {"giorni": {"type": "integer", "description": "Periodo della revisione, predefinito 30"}},
        },
    },
    {
        "name": "view_banche",
        "description": "Consenso delle grandi banche sulle classi di attivo (da sovrappesare a sottopesare) e temi d'investimento dai loro report recenti.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "situazioni_simili",
        "description": "Operazioni passate del diario in un contesto simile a quello di oggi per un titolo (stesso titolo, regime, volatilità, trend) con il loro esito, e i giorni passati con lo stesso regime con le notizie di allora.",
        "input_schema": {
            "type": "object",
            "properties": {"ticker": {"type": "string"}, "orizzonte": {"type": "string", "enum": ["breve", "medio", "lungo"]}},
            "required": ["ticker"],
        },
    },
    {
        "name": "lezioni",
        "description": "Il percorso didattico dell'app: titoli delle lezioni, quali ha letto e quali sono consigliate dalle sue operazioni. Usalo per suggerire una lezione da leggere nella pagina Impara.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "valutazione_mercato",
        "description": "La valutazione del giorno (market_view): rating da strong sell a strong buy di ogni strumento seguito, con segnali, rischio e motivi, il commento scritto di oggi e la verifica storica di quanto vale il rating. Con ticker restituisce solo quello strumento. Ricorda che il rating descrive la situazione rispetto alle regole del piano e non prevede il prezzo.",
        "input_schema": {
            "type": "object",
            "properties": {"ticker": {"type": "string", "description": "Opzionale, es. NVDA o BTC-USD"}},
        },
    },
    {
        "name": "cerca_report_banche",
        "description": "Cerca parole chiave nei report PDF delle banche e restituisce brevi estratti con banca, data e link.",
        "input_schema": {
            "type": "object",
            "properties": {"parole": {"type": "string", "description": "Parole da cercare, es. inflazione tassi BCE"}},
            "required": ["parole"],
        },
    },
]


def _situation(ticker: str) -> dict:
    ticker = ticker.strip().upper()
    close = risk_rules._load_close(ticker)
    if close is None or close.empty:
        return {"errore": f"nessun prezzo salvato per {ticker}"}
    result = {"ticker": ticker, "data": close.index[-1].date().isoformat(), "prezzo": round(float(close.iloc[-1]), 4)}
    if len(close) > 200:
        result["sopra_media_200"] = bool(close.iloc[-1] > close.iloc[-200:].mean())
    for label, days in (("variazione_1_mese", 21), ("variazione_6_mesi", 126)):
        if len(close) > days:
            result[label] = f"{close.iloc[-1] / close.iloc[-days - 1] - 1:+.1%}"
    forecast = volatility.forecast_ticker(ticker)
    if forecast:
        result["movimento_atteso"] = {k: f"±{forecast[f'move_{k}']:.1%}" for k in ("giorno", "settimana", "mese")}
        result["livello_volatilita"] = forecast["level"]
    result["prossimi_conti"] = events.next_earnings(ticker)
    return result


def _trades(days: int = 30) -> dict:
    keys = ["id", "ticker", "horizon", "status", "virtual", "entry", "stop", "target", "amount", "light",
            "reason", "emotion", "exit_price", "exit_reason", "result_eur", "r_multiple", "lesson", "mistakes"]
    trades = [{k: t.get(k) for k in keys if t.get(k) not in (None, "", [])} for t in journal.list_trades()[:20]]
    return {"operazioni_recenti": trades, "revisione": journal.review(days)}


def _bank_views() -> dict:
    consensus = bank_views.build_consensus()
    return {
        "classi_di_attivo": [{"attivo": a["label"], "media": round(a["average"], 2), "banche": len(a["views"])}
                             for a in consensus["assets"]],
        "scala": "+2 forte sovrappeso, 0 neutrale, -2 forte sottopeso",
        "temi": [{"tema": t.get("theme_it"), "banca": t["bank"], "data": t["date"]} for t in consensus["themes"][:8]],
    }


def _search(words: str) -> list[dict]:
    terms = [w.lower() for w in re.findall(r"\w{3,}", words)]
    scored = []
    for doc in knowledge_base.load_all_documents():
        text = doc.get("text", "")
        lower = text.lower()
        score = sum(lower.count(term) for term in terms)
        if score:
            first = min((lower.find(t) for t in terms if t in lower), default=0)
            start = max(0, first - EXCERPT_CHARS // 3)
            scored.append((score, {"banca": doc.get("bank"), "data": doc.get("first_seen"), "link": doc.get("url"),
                                   "estratto": text[start:start + EXCERPT_CHARS]}))
    return [doc for _, doc in sorted(scored, key=lambda s: -s[0])[:SEARCH_RESULTS]]


def _market_view(ticker: str | None) -> dict:
    view = market_view.latest()
    if view is None:
        return {"errore": "valutazione non ancora calcolata: arriva con il report del mattino"}
    check = view["verifica"]["orizzonti"]["1_mese"]
    base = {"data": view["data"], "verifica_1_mese": {"strong_buy_meno_strong_sell": check["strong_buy_meno_strong_sell"],
                                                     "t_statistico": check["t_statistico"]}}
    if ticker:
        wanted = ticker.strip().upper()
        row = next((r for r in view["strumenti"] if r["ticker"].upper() == wanted), None)
        return {**base, "strumento": row or f"{wanted} non è tra gli strumenti seguiti"}
    compact = [{"ticker": r["ticker"], "nome": r["nome"], "rating": r["rating"]} for r in view["strumenti"]]
    return {**base, "mercato": view["mercato"], "conteggio_rating": view["conteggio_rating"],
            "strumenti": compact, "commento": view.get("commento")}


def run_tool(name: str, args: dict):
    if name == "valuta_operazione":
        result = risk_rules.evaluate_trade(args["ticker"].strip().upper(), args["prezzo"], args["stop"],
                                           args.get("obiettivo"), args.get("importo"), args["orizzonte"])
        return {**result, "testo": risk_rules.format_result(args["ticker"].upper(), result)}
    if name == "situazione_titolo":
        return _situation(args["ticker"])
    if name == "proponi_stop_obiettivo":
        return journal.suggestion(args["ticker"].strip().upper(), args["orizzonte"]) or {"errore": "dati non disponibili"}
    if name == "regime_mercato":
        return {"regime": regime.current(), "limiti_superati": risk_rules.loss_limit_breaches(risk_rules.read_history())}
    if name == "mie_operazioni":
        return _trades(int(args.get("giorni") or 30))
    if name == "view_banche":
        return _bank_views()
    if name == "situazioni_simili":
        return memory.situation(args["ticker"], args.get("orizzonte") or "medio")
    if name == "lezioni":
        return [{"titolo": l["title"], "letta": bool(l["read"]), "consigliata": bool(l["examples"]) and not l["read"]}
                for l in learning.path()]
    if name == "cerca_report_banche":
        return _search(args["parole"])
    if name == "valutazione_mercato":
        return _market_view(args.get("ticker"))
    raise ValueError(f"strumento sconosciuto: {name}")


def reply(history: list, question: str) -> tuple[str, list[str]]:
    """Aggiunge la domanda e la risposta a history (che va ripassata uguale alla
    volta dopo, blocchi di ragionamento compresi) e ritorna il testo e gli strumenti usati."""
    client = anthropic.Anthropic()
    today = f"Oggi è {datetime.date.today():%d/%m/%Y}."
    history.append({"role": "user", "content": f"{today}\n\n{question}" if not history else question})
    used = []
    system = f"{SYSTEM}\n\nMemoria personale:\n{memory.memory_text()}"
    for _ in range(MAX_TOOL_ROUNDS):
        response = client.messages.create(
            model=MODEL, max_tokens=MAX_TOKENS, system=system, tools=TOOLS, messages=history,
            output_config={"effort": "medium"},
        )
        history.append({"role": "assistant", "content": response.content})
        if response.stop_reason == "refusal":
            return "Su questa richiesta non posso aiutarti. Prova a riformularla.", used
        if response.stop_reason != "tool_use":
            text = "\n\n".join(b.text for b in response.content if b.type == "text").strip()
            if response.stop_reason == "max_tokens":
                text += "\n\n(Risposta interrotta perché troppo lunga: chiedimi di continuare.)"
            return text or "Non ho una risposta.", used
        results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            used.append(block.name)
            try:
                content, error = json.dumps(run_tool(block.name, block.input), ensure_ascii=False, default=str), False
            except Exception as exc:
                content, error = f"Errore: {exc}", True
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": content, "is_error": error})
        history.append({"role": "user", "content": results})
    return "Ho usato troppi strumenti senza arrivare a una risposta: prova una domanda più precisa.", used


def save_exchange(conversation_id: str, question: str, answer: str, tools: list[str]) -> None:
    CHAT_DIR.mkdir(parents=True, exist_ok=True)
    entry = {"time": datetime.datetime.now().isoformat(timespec="seconds"), "conversation": conversation_id,
             "question": question, "answer": answer, "tools": tools}
    with (CHAT_DIR / f"{datetime.date.today().isoformat()}.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
