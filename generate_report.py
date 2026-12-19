#!/usr/bin/env python3
"""
Genera una pagina HTML statica con indici di mercato, materie prime, notizie
finanziarie e di politica globale, segnali da scraping mirato e un riassunto
operativo dei principali bank report, per avere un quadro d'insieme utile
alle decisioni di investimento. Ogni esecuzione salva anche un resoconto
testuale in days/, così si costruisce uno storico consultabile nel tempo.

Uso:
    python3 generate_report.py            # genera il report e lo apre nel browser
    python3 generate_report.py --no-browser   # genera il report senza aprirlo

Rilancia lo script quando vuoi dati aggiornati (es. ogni mattina).
"""

from __future__ import annotations

import argparse
import base64  # per incorporare salt/iv/ciphertext nell'HTML della password gate
import datetime
import difflib
import html  # per fare l'escape di testo scrappato prima di iniettarlo nell'HTML
import json
import os
import re  # usato per lo scraping mirato del calendario Myfxbook
import sys
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

import feedparser
import requests
from bs4 import BeautifulSoup  # parsing HTML per scraping mirato e bank report
from cryptography.hazmat.primitives import hashes  # cifratura password gate
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

import bank_views
import events
import forex
import growth_screener
import ideas
import knowledge_base  # ingestion PDF dei Giganti per l'assistente locale
import market_history
import model_lab
import paper_portfolio
import portfolio_risk
import quality
import regime
import risk_rules
import trial
import volatility

# ----------------------------------------------------------------------
# CONFIGURAZIONE — modifica qui ticker e fonti di notizie
# ----------------------------------------------------------------------

INDICES = {
    "FTSE MIB": "FTSEMIB.MI",
    "Euro Stoxx 50": "^STOXX50E",
    "DAX (Germania)": "^GDAXI",
    "S&P 500": "^GSPC",
    "Nasdaq Composite": "^IXIC",
    "Dow Jones": "^DJI",
    "Nikkei 225": "^N225",
}

# Materie prime seguite, con ticker Yahoo Finance verificati.
# L'uranio non ha un future scambiato su Yahoo Finance (UX=F risulta delistato),
# quindi si usa come proxy l'ETF URA (Global X Uranium).
COMMODITIES = {
    "Zucchero": "SB=F",
    "Rame": "HG=F",
    "Oro": "GC=F",
    "Palladio": "PA=F",
    "Uranio (ETF URA)": "URA",
    "Argento": "SI=F",
    "Platino": "PL=F",
    "Caffè": "KC=F",
    "Petrolio (WTI)": "CL=F",
    "Grano": "ZW=F",
}

# Principali criptovalute seguite, ticker Yahoo Finance.
DIGITAL_ASSETS = {
    "Bitcoin": "BTC-USD",
    "Ethereum": "ETH-USD",
    "Ripple (XRP)": "XRP-USD",
    "Solana": "SOL-USD",
    "BNB": "BNB-USD",
    "Cardano": "ADA-USD",
}

# Indicatori di rischio: non compaiono nel report ma finiscono nello storico prezzi
# (market_history.py) come variabili per i modelli: volatilità azionaria e
# obbligazionaria, curva dei tassi USA, dollaro, credito.
RISK_INDICATORS = {
    "VIX": "^VIX",
    "VIX 3 mesi": "^VIX3M",
    "MOVE": "^MOVE",
    "Treasury 13 settimane": "^IRX",
    "Treasury 5 anni": "^FVX",
    "Treasury 10 anni": "^TNX",
    "Treasury 30 anni": "^TYX",
    "Dollar Index": "DX-Y.NYB",
    "EUR/USD": "EURUSD=X",
    "High yield (ETF HYG)": "HYG",
    "Investment grade (ETF LQD)": "LQD",
    "Treasury 20+ anni (ETF TLT)": "TLT",
    "Treasury 7-10 anni (ETF IEF)": "IEF",
}

# Strumenti del portafoglio: gli ETF americani hanno decenni di storia e servono al
# backtest, quelli UCITS sono gli equivalenti acquistabili da un privato europeo.
PORTFOLIO_INSTRUMENTS = {
    "S&P 500 (ETF SPY)": "SPY",
    "Paesi sviluppati ex USA (ETF EFA)": "EFA",
    "Mercati emergenti (ETF EEM)": "EEM",
    "Nasdaq 100 (ETF QQQ)": "QQQ",
    "Oro (ETF GLD)": "GLD",
    "Azionario globale (UCITS VWCE)": "VWCE.DE",
    "Titoli di Stato euro (UCITS EUNH)": "EUNH.DE",
    "Oro (ETC Xetra-Gold)": "4GLD.DE",
    "Nasdaq 100 (UCITS SXRV)": "SXRV.DE",
}

NEWS_FEEDS = {
    "Finanza": [
        ("Il Sole 24 Ore - Finanza", "https://www.ilsole24ore.com/rss/finanza.xml"),
        ("Investing.com Italia", "https://it.investing.com/rss/news.rss"),
        ("CNBC Markets", "https://www.cnbc.com/id/20910258/device/rss/rss.html"),
        ("MarketWatch Top Stories", "http://feeds.marketwatch.com/marketwatch/topstories/"),
        ("WSJ Markets", "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain"),
    ],
    "Economia": [
        ("ANSA Economia", "https://www.ansa.it/sito/notizie/economia/economia_rss.xml"),
        ("Il Sole 24 Ore - Economia", "https://www.ilsole24ore.com/rss/economia.xml"),
    ],
    # Le quattro sezioni seguenti coprono le "sezioni di interesse" richieste
    # (mercati per area geografica + macroeconomia globale). Per "Mercati Emergenti"
    # non esiste un feed RSS dedicato affidabile: si usa Asia (componente principale
    # degli emergenti) come miglior approssimazione disponibile via RSS pubblico.
    "Mercati USA": [
        ("MarketWatch MarketPulse", "https://feeds.content.dowjones.io/public/rss/mw_marketpulse"),
        ("CNBC Finance", "https://www.cnbc.com/id/10000664/device/rss/rss.html"),
    ],
    "Mercati Emergenti": [
        ("CNBC Asia News", "https://www.cnbc.com/id/19832390/device/rss/rss.html"),
    ],
    "Mercati Europei": [
        ("Euronews Business", "https://www.euronews.com/rss?level=vertical&name=business"),
        ("BCE - Comunicati stampa", "https://www.ecb.europa.eu/rss/press.html"),
    ],
    "Macroeconomia Globale": [
        ("Financial Times - Global Economy", "https://www.ft.com/global-economy?format=rss"),
        ("ING Think", "https://think.ing.com/rss/"),
    ],
    "Eventi Climatici": [
        ("The Guardian - Climate Crisis", "https://www.theguardian.com/environment/climate-crisis/rss"),
    ],
    "Politica Globale": [
        ("ANSA Mondo", "https://www.ansa.it/sito/notizie/mondo/mondo_rss.xml"),
        ("BBC World", "http://feeds.bbci.co.uk/news/world/rss.xml"),
        ("Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml"),
    ],
}

# Categoria "sintetica" popolata via scraping mirato (non RSS) invece che
# tramite NEWS_FEEDS, ma con la stessa struttura dati delle altre news così da
# riusare score_news_item / dedup_news / render_news_item senza modifiche.
SCRAPED_NEWS_CATEGORY = "Calendario Economico"
MYFXBOOK_CALENDAR_URL = "https://www.myfxbook.com/forex-economic-calendar"
FOREXFACTORY_CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
SCRAPING_LIMIT = 8

# Header "da browser" usati per lo scraping mirato (Myfxbook,
# pagine insight delle banche). Alcuni siti rispondono 403 alle richieste con un
# User-Agent generico; con questi header quasi tutti i target rispondono 200.
# NOTA: verificare periodicamente Termini di Servizio e robots.txt dei siti scrappati
# prima di un uso continuativo/automatizzato — qui lo scraping è best-effort, fallisce
# in silenzio (solo un warning in console) se un sito cambia struttura o blocca l'accesso.
SCRAPING_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.google.com/",
}

# Pagine pubbliche di market outlook/insight per il riassunto "Bank Report".
# UBS e Citadel bloccano (403) le richieste dirette al momento della stesura: restano
# in lista per il fallback silenzioso richiesto, verranno semplicemente omesse dalla
# sezione finché non si userà un fetch autenticato o un browser reale.
BANK_SOURCES = {
    "BlackRock": "https://www.blackrock.com/us/individual/insights/blackrock-investment-institute/weekly-commentary",
    "JP Morgan": "https://www.jpmorgan.com/insights/global-research/outlook/market-outlook",
    "Morgan Stanley": "https://www.morganstanley.com/insights",
    "Goldman Sachs": "https://www.goldmansachs.com/insights/",
    "UBS": "https://www.ubs.com/global/en/wealth-management/insights.html",
    "Citadel": "https://www.citadel.com/news/",
    "Berkshire Hathaway": "https://www.berkshirehathaway.com/letters/letters.html",
    "Ripple": "https://ripple.com/insights/",
}
BANK_TEXT_MAX_CHARS = 2500

GROWTH_ROWS = 12
GROWTH_THEMES = 6

NEWS_PER_FEED = 6
REQUEST_TIMEOUT = 10
REQUEST_HEADERS = {"User-Agent": "Mozilla/5.0"}
MAX_WORKERS = 8

# Ticker/società seguiti con attenzione: ogni match nel titolo di una
# notizia vale un punto nel punteggio di rilevanza.
WATCHLIST = [
    "Nvidia",
    "Apple",
    "Tesla",
    "ENI",
    "Enel",
    "Intesa Sanpaolo",
    "Unicredit",
    "Stellantis",
]

# Parole chiave che segnalano notizie potenzialmente rilevanti per le
# decisioni di trading. Case-insensitive, match su sottostringa del titolo.
PRIORITY_KEYWORDS = [
    "rate cut",
    "tassi",
    "earnings",
    "trimestrale",
    "guidance",
    "downgrade",
    "upgrade",
    "sanzioni",
    "conflitto",
    "guerra",
    "Fed",
    "BCE",
    "inflazione",
    "recessione",
    "dazi",
    "tariffe",
]

# Soglia di punteggio (numero di match keyword/watchlist) oltre la quale
# una notizia entra nella sezione "Alta priorità" in cima alla pagina.
PRIORITY_THRESHOLD = 1

# Soglia di similarità (0-1) tra due titoli oltre la quale sono
# considerati duplicati e solo il primo viene mostrato.
DEDUP_SIMILARITY_THRESHOLD = 0.85

# Se True e la variabile d'ambiente ANTHROPIC_API_KEY è impostata, chiede
# all'API Anthropic un sentiment sintetico per le notizie ad alta priorità.
ENABLE_SENTIMENT = True
# Come sopra, ma per il riassunto operativo dei bank report.
ENABLE_BANK_SUMMARY = True
SENTIMENT_MODEL = "claude-haiku-5-5"

BASE_DIR = Path(__file__).parent
OUTPUT_FILE = BASE_DIR / "output" / "report.html"
# DATA_DIR è la cartella dello storico: su GitHub Actions punta al repository
# privato dei dati (vedi pages.yml), in locale di default è la cartella del progetto.
DATA_DIR = Path(os.environ.get("DATA_DIR") or BASE_DIR)
DAYS_DIR = DATA_DIR / "days"
CALENDAR_DIR = DATA_DIR / "calendar"

# Se impostata (variabile d'ambiente SITE_PASSWORD), il contenuto del
# report viene cifrato (AES-GCM, chiave derivata via PBKDF2) e mostrato solo a
# chi inserisce questa password nella pagina. Senza SITE_PASSWORD il report
# viene generato in chiaro come prima, con un avviso a console.
SITE_PASSWORD = os.environ.get("SITE_PASSWORD")
PBKDF2_ITERATIONS = 250_000


# ----------------------------------------------------------------------
# RACCOLTA DATI: INDICI E MATERIE PRIME
# ----------------------------------------------------------------------

def _fetch_one_index(name: str, ticker: str) -> dict:
    try:
        hist = market_history.fetch_history(ticker, period="5d")
        if hist.empty or len(hist) < 2:
            print(f"⚠️  {name} ({ticker}): dati insufficienti, salto")
            return {"name": name, "ticker": ticker, "error": True}
        last = hist["Close"].iloc[-1]
        prev = hist["Close"].iloc[-2]
        change = last - prev
        change_pct = (change / prev) * 100
        return {
            "name": name,
            "ticker": ticker,
            "price": last,
            "change": change,
            "change_pct": change_pct,
            "error": False,
        }
    except Exception as exc:
        print(f"⚠️  {name} ({ticker}): non raggiungibile ({exc}), salto")
        return {"name": name, "ticker": ticker, "error": True}


def fetch_quotes(mapping: dict[str, str]) -> list[dict]:
    """Scarica prezzo e variazione per un gruppo di ticker Yahoo Finance.

    Generica su INDICES e COMMODITIES,
    che aveva una fetch_indices() dedicata solo agli indici.
    """
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = [executor.submit(_fetch_one_index, name, ticker) for name, ticker in mapping.items()]
        return [f.result() for f in futures]


# ----------------------------------------------------------------------
# RACCOLTA DATI: NOTIZIE RSS
# ----------------------------------------------------------------------

def _fetch_one_feed(source_name: str, url: str) -> list[dict]:
    try:
        response = requests.get(url, timeout=REQUEST_TIMEOUT, headers=REQUEST_HEADERS)
        response.raise_for_status()
        parsed = feedparser.parse(response.content)
        return [
            {
                "source": source_name,
                "title": entry.get("title", "").strip(),
                "link": entry.get("link", "#"),
                "published": entry.get("published", ""),
            }
            for entry in parsed.entries[:NEWS_PER_FEED]
        ]
    except Exception as exc:
        print(f"⚠️  feed {source_name} non raggiungibile ({exc}), salto")
        return []


def fetch_news() -> dict:
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        future_map = {
            category: [executor.submit(_fetch_one_feed, source_name, url) for source_name, url in feeds]
            for category, feeds in NEWS_FEEDS.items()
        }
        sections = {
            category: [item for future in futures for item in future.result()]
            for category, futures in future_map.items()
        }
    return sections


# ----------------------------------------------------------------------
# SCRAPING MIRATO: CALENDARIO ECONOMICO MYFXBOOK
# ----------------------------------------------------------------------

def fetch_myfxbook_calendar(limit: int = SCRAPING_LIMIT) -> list[dict]:
    """Scraping del calendario economico di Myfxbook (solo eventi a impatto
    alto, per tenere la sezione essenziale: solo le news macro che contano
    davvero).

    myfxbook.com/robots.txt non esclude questa pagina, ma resta comunque
    scraping non ufficiale: fallisce in silenzio se il sito cambia struttura
    o blocca l'accesso (già capitato con header troppo minimali, da cui gli
    header "da browser" in SCRAPING_HEADERS).
    """
    try:
        response = requests.get(MYFXBOOK_CALENDAR_URL, headers=SCRAPING_HEADERS, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")

        results = []
        for row in soup.select("tr"):
            link = row.select_one("a.calendar-event-link")
            if not link:
                continue
            impact_el = row.select_one("[class*='impact_']")
            impact = impact_el.get_text(strip=True) if impact_el else ""
            if impact.lower() != "high":
                continue
            title = link.get_text(strip=True)
            if title.lower().startswith("myfxbook") and "sentiment" in title.lower():
                continue  # indicatore ricorrente del sito, non un vero evento di calendario

            country_el = row.select_one("i[title]")
            country = country_el.get("title") if country_el else ""
            cells = [c.get_text(strip=True) for c in row.select("td.calendarToggleCell")]
            currency = next((c for c in cells if re.fullmatch(r"[A-Z]{3}", c)), "")
            href = link.get("href", "")
            label = f"{country} {currency}".strip()

            results.append({
                "source": "Myfxbook - Calendario economico",
                "title": f"{label}: {title} — impatto alto",
                "link": href if href.startswith("http") else f"https://www.myfxbook.com{href}",
                "published": "",
                "force_priority": True,
            })
            if len(results) >= limit:
                break
        return results
    except Exception as exc:
        print(f"⚠️  Myfxbook non raggiungibile ({exc}), salto")
        return []


def fetch_forexfactory_calendar(limit: int = SCRAPING_LIMIT) -> list[dict] | None:
    """Calendario della settimana dal file JSON pubblico di Forex Factory.

    A differenza di Myfxbook risponde anche dai server di GitHub e riporta
    previsione e dato precedente. Tiene solo gli eventi ad alto impatto da
    oggi in avanti e salva la settimana intera nello storico privato, così in
    seguito si sa quali giorni avevano dati macro importanti. Il file copre solo la
    settimana in corso: nel weekend è normale non trovare eventi. None se la fonte
    non risponde.
    """
    try:
        response = requests.get(FOREXFACTORY_CALENDAR_URL, headers=SCRAPING_HEADERS, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        events = response.json()
    except Exception as exc:
        print(f"⚠️  Forex Factory non raggiungibile ({exc}), salto")
        return None

    today = datetime.date.today()
    CALENDAR_DIR.mkdir(parents=True, exist_ok=True)
    (CALENDAR_DIR / f"{today.isoformat()}.json").write_text(json.dumps(events, ensure_ascii=False, indent=1), encoding="utf-8")

    rome = ZoneInfo("Europe/Rome")
    results = []
    for event in events:
        if event.get("impact") != "High":
            continue
        try:
            when = datetime.datetime.fromisoformat(event["date"]).astimezone(rome)
        except (KeyError, ValueError):
            continue
        if when.date() < today:
            continue
        details = [f"previsto {event['forecast']}" if event.get("forecast") else "",
                   f"precedente {event['previous']}" if event.get("previous") else ""]
        details = ", ".join(d for d in details if d)
        results.append({
            "source": "Forex Factory - Calendario economico",
            "title": f"{when:%d/%m %H:%M} {event.get('country', '')}: {event.get('title', '')}"
                     + (f" ({details})" if details else "") + " — impatto alto",
            "link": "https://www.forexfactory.com/calendar",
            "published": when.isoformat(),
            "force_priority": True,
            "_when": when,
        })
    results.sort(key=lambda item: item.pop("_when"))
    return results[:limit]


def fetch_scraped_news() -> tuple[list[dict], bool]:
    """Eventi del calendario e se una fonte ha risposto."""
    events = fetch_forexfactory_calendar()
    if events is None:
        events = fetch_myfxbook_calendar()
        return events, bool(events)
    return events, True


# ----------------------------------------------------------------------
# BANK REPORT: SCRAPING + RIASSUNTO OPERATIVO
# ----------------------------------------------------------------------

def fetch_bank_page(name: str, url: str) -> dict | None:
    """Scarica una pagina pubblica di insight/outlook ed estrae un testo
    grezzo (titolo + paragrafi/titoletti più lunghi di 40 caratteri) da
    passare al riassunto. Nessun contenuto dietro login o paywall."""
    try:
        response = requests.get(url, headers=SCRAPING_HEADERS, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        title = soup.title.get_text(strip=True) if soup.title else name
        blocks = [tag.get_text(" ", strip=True) for tag in soup.find_all(["p", "h2", "h3"])]
        text = " ".join(b for b in blocks if len(b) > 40)[:BANK_TEXT_MAX_CHARS]
        if not text:
            print(f"⚠️  {name}: pagina raggiunta ma nessun testo utile estratto, salto")
            return None
        return {"title": title, "text": text}
    except Exception as exc:
        print(f"⚠️  {name} non raggiungibile ({exc}), salto")
        return None


def _response_text(response) -> str:
    """Testo della risposta: il modello può far precedere blocchi di thinking,
    che contano anche in max_tokens."""
    return next((b.text for b in response.content if b.type == "text"), "").strip()


def summarize_bank_report(bank_name: str, text: str) -> str | None:
    """Chiede all'API Anthropic un riassunto operativo sintetico (2-3 frasi,
    in italiano) del contenuto scrappato dalla pagina insight della banca."""
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not ENABLE_BANK_SUMMARY or not api_key:
        return None
    try:
        import anthropic

        client = anthropic.Anthropic(api_key=api_key)
        response = client.messages.create(
            model=SENTIMENT_MODEL,
            max_tokens=2048,
            output_config={"effort": "low"},
            messages=[{
                "role": "user",
                "content": (
                    f"Il testo seguente è stato estratto dalla pagina pubblica di market outlook/insight "
                    f"di {bank_name}. Scrivi un riassunto operativo in italiano di 2-3 frasi, utile per "
                    "decisioni di investimento (view di mercato, asset class citate, rischi principali). "
                    "Se il testo non contiene un vero outlook di mercato, rispondi esattamente: "
                    "'Nessun outlook di mercato rilevante nel contenuto disponibile.'\n\n"
                    f"Testo:\n{text}"
                ),
            }],
        )
        return _response_text(response) or None
    except Exception as exc:
        print(f"⚠️  riassunto non disponibile per {bank_name} ({exc})")
        return None


def build_bank_reports() -> list[dict]:
    """Scraping + riassunto per ogni banca in BANK_SOURCES. Le banche non
    raggiungibili (pagina cambiata, blocco anti-bot, ecc.) vengono omesse
    dalla sezione senza bloccare il resto dello script."""
    names = list(BANK_SOURCES.keys())
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = [executor.submit(fetch_bank_page, name, BANK_SOURCES[name]) for name in names]
        pages = [f.result() for f in futures]

    reports = []
    for name, page in zip(names, pages):
        if not page:
            continue
        summary = summarize_bank_report(name, page["text"])
        ai_summary = bool(summary)
        if not summary:
            # Senza ANTHROPIC_API_KEY (o se la chiamata fallisce): mostra comunque
            # un estratto grezzo del testo scrappato, invece di saltare la banca.
            summary = page["text"][:280].rsplit(" ", 1)[0] + "…"
        reports.append({"bank": name, "summary": summary, "link": BANK_SOURCES[name], "ai_summary": ai_summary})
    return reports


# ----------------------------------------------------------------------
# RILEVANZA, DEDUPLICA E SENTIMENT
# ----------------------------------------------------------------------

def score_news_item(item: dict) -> dict:
    """Assegna un punteggio di rilevanza in base a match con watchlist/keyword."""
    title_lower = item["title"].lower()
    matched = [
        term for term in (WATCHLIST + PRIORITY_KEYWORDS)
        if term.lower() in title_lower
    ]
    item["relevance_score"] = len(matched)
    item["matched_terms"] = matched
    return item


def dedup_news(items: list[dict]) -> list[dict]:
    """Rimuove notizie con titolo troppo simile a una già vista (feed diversi)."""
    kept = []
    for item in items:
        title_norm = item["title"].strip().lower()
        is_duplicate = any(
            difflib.SequenceMatcher(None, title_norm, other["title"].strip().lower()).ratio()
            >= DEDUP_SIMILARITY_THRESHOLD
            for other in kept
        )
        if not is_duplicate:
            kept.append(item)
    return kept


def fetch_sentiment(title: str) -> str | None:
    """Chiede all'API Anthropic un sentiment sintetico (positivo/neutro/negativo)."""
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not ENABLE_SENTIMENT or not api_key:
        return None
    try:
        import anthropic

        client = anthropic.Anthropic(api_key=api_key)
        response = client.messages.create(
            model=SENTIMENT_MODEL,
            max_tokens=1024,
            output_config={"effort": "low"},
            messages=[{
                "role": "user",
                "content": (
                    "Classifica il sentiment di questo titolo di notizia finanziaria "
                    "con una sola parola tra: positivo, neutro, negativo.\n\n"
                    f"Titolo: {title}"
                ),
            }],
        )
        text = _response_text(response).lower()
        for label in ("positivo", "neutro", "negativo"):
            if label in text:
                return label
        return None
    except Exception as exc:
        print(f"⚠️  sentiment non disponibile per '{title[:40]}...' ({exc})")
        return None


def process_news(news: dict) -> tuple[dict, list[dict]]:
    """Deduplica, assegna punteggio e separa la sezione ad alta priorità."""
    processed = {}
    high_priority = []
    for category, items in news.items():
        items = dedup_news(items)
        items = [score_news_item(i) for i in items]
        processed[category] = items
        high_priority.extend(
            i for i in items
            if i["relevance_score"] >= PRIORITY_THRESHOLD or i.get("force_priority")
        )

    high_priority.sort(key=lambda i: i["relevance_score"], reverse=True)

    if ENABLE_SENTIMENT and os.environ.get("ANTHROPIC_API_KEY"):
        for item in high_priority:
            item["sentiment"] = fetch_sentiment(item["title"])
    else:
        for item in high_priority:
            item["sentiment"] = None

    return processed, high_priority


# ----------------------------------------------------------------------
# STORICO
# ----------------------------------------------------------------------

def _format_quote_line(q: dict) -> str:
    if q["error"]:
        return f"  {q['name']}: dati non disponibili"
    sign = "+" if q["change"] >= 0 else ""
    return (
        f"  {q['name']}: {q['price']:,.2f} "
        f"({sign}{q['change']:,.2f}, {sign}{q['change_pct']:.2f}%)"
    )


def save_history(
    indices: list[dict],
    commodities: list[dict],
    digital_assets: list[dict],
    news: dict,
    high_priority: list[dict],
    bank_reports: list[dict],
    system_status: list[dict],
) -> tuple[Path, Path]:
    """Salva un resoconto della run odierna in days/AAAA-MM-GG.txt e .json.

    Una run al giorno sovrascrive i file di quel giorno, così lo storico
    resta un file per data anche rilanciando lo script più volte. Il
    .txt è per lettura rapida, il .json per riguardare lo storico in modo
    strutturato (es. filtrare per punteggio di rilevanza) in futuro.
    """
    DAYS_DIR.mkdir(parents=True, exist_ok=True)
    today = datetime.date.today().isoformat()
    txt_path = DAYS_DIR / f"{today}.txt"
    json_path = DAYS_DIR / f"{today}.json"

    lines = [f"Resoconto DisciplinedCapital — {today}", "=" * 50, ""]

    lines.append("INDICI DI MERCATO")
    lines.append("-" * 17)
    for idx in indices:
        lines.append(_format_quote_line(idx))
    lines.append("")

    lines.append("MATERIE PRIME")
    lines.append("-" * 13)
    for c in commodities:
        lines.append(_format_quote_line(c))
    lines.append("")

    lines.append("DIGITAL ASSET")
    lines.append("-" * 13)
    for d in digital_assets:
        lines.append(_format_quote_line(d))
    lines.append("")

    if bank_reports:
        lines.append("GIGANTI")
        lines.append("-" * 7)
        for b in bank_reports:
            lines.append(f"  - [{b['bank']}] {b['summary']}")
            lines.append(f"    {b['link']}")
        lines.append("")

    for category, items in news.items():
        lines.append(category.upper())
        lines.append("-" * len(category))
        if not items:
            lines.append("  (nessuna notizia disponibile)")
        for item in items:
            lines.append(f"  - [{item['source']}] {item['title']}")
            lines.append(f"    {item['link']}")
        lines.append("")

    txt_path.write_text("\n".join(lines), encoding="utf-8")

    json_data = {
        "date": today,
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "indices": [{k: v for k, v in idx.items()} for idx in indices],
        "commodities": [{k: v for k, v in c.items()} for c in commodities],
        "digital_assets": [{k: v for k, v in d.items()} for d in digital_assets],
        "news": news,
        "high_priority": high_priority,
        "bank_report": bank_reports,
        "system_status": system_status,
    }
    json_path.write_text(json.dumps(json_data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    return txt_path, json_path


# ----------------------------------------------------------------------
# RENDER HTML
# ----------------------------------------------------------------------

def render_index_card(idx: dict) -> str:
    if idx["error"]:
        return f"""
        <div class="card">
          <div class="card-name">{html.escape(idx['name'])}</div>
          <div class="card-error">Dati non disponibili</div>
        </div>"""

    direction = "up" if idx["change"] >= 0 else "down"
    decimals = 4 if abs(idx["price"]) < 10 else 2  # cambi e crypto da pochi centesimi
    arrow = "▲" if idx["change"] >= 0 else "▼"
    sign = "+" if idx["change"] >= 0 else ""
    return f"""
        <div class="card">
          <div class="card-name">{html.escape(idx['name'])}</div>
          <div class="card-price">{idx['price']:,.{decimals}f}</div>
          <div class="card-change {direction}"><span class="arrow">{arrow}</span>{sign}{idx['change']:,.{decimals}f} ({sign}{idx['change_pct']:.2f}%)</div>
        </div>"""


SENTIMENT_LABELS = {
    "positivo": ("badge-positive", "Positivo"),
    "neutro": ("badge-neutral", "Neutro"),
    "negativo": ("badge-negative", "Negativo"),
}


def render_news_item(item: dict) -> str:
    badges = ""
    sentiment = item.get("sentiment")
    if sentiment in SENTIMENT_LABELS:
        css_class, label = SENTIMENT_LABELS[sentiment]
        badges += f'<span class="badge {css_class}">{label}</span>'

    return f"""
        <li>
          <a href="{html.escape(item['link'])}" target="_blank" rel="noopener noreferrer">{html.escape(item['title'])}</a>
          <span class="news-meta"><span class="news-source">{html.escape(item['source'])}</span>{badges}</span>
        </li>"""


def render_bank_card(item: dict) -> str:
    return f"""
        <div class="bank-card">
          <div class="bank-name">{html.escape(item['bank'])}</div>
          <p class="bank-summary">{html.escape(item['summary'])}</p>
          <a class="bank-link" href="{html.escape(item['link'])}" target="_blank" rel="noopener noreferrer">Fonte →</a>
        </div>"""


def render_stance_cell(view: dict | None) -> str:
    if view is None:
        return '<td class="stance-empty">–</td>'
    score = view["score"]
    tone = "positive" if score > 0 else "negative" if score < 0 else "neutral"
    previous = view["previous"]
    change = ""
    if previous is not None and previous != score:
        change = f' <span class="stance-change">{"▲" if score > previous else "▼"}</span>'
    return f'<td><span class="stance {tone}">{score:+d}</span>{change}</td>'


def render_views_section(consensus: dict) -> str:
    """Tabella delle view per asset class e schede degli ultimi report analizzati."""
    if not consensus["documents"]:
        return ""
    table_html = ""
    if consensus["assets"]:
        header = "".join(f"<th>{html.escape(bank)}</th>" for bank in consensus["banks"])
        rows = ""
        for asset in consensus["assets"]:
            cells = "".join(render_stance_cell(asset["views"].get(bank)) for bank in consensus["banks"])
            rows += f"""
          <tr><th scope="row">{html.escape(asset['label'])}</th><td class="stance-average">{asset['average']:+.1f}</td>{cells}</tr>"""
        table_html = f"""
      <p class="search-hint">Da -2 (forte sottopeso) a +2 (forte sovrappeso), solo view esplicite degli ultimi {bank_views.CONSENSUS_MAX_AGE_DAYS} giorni. ▲▼ indicano il cambio rispetto alla view precedente.</p>
      <div class="views-scroll">
        <table class="views-table">
          <thead><tr><th>Asset class</th><th>Media</th>{header}</tr></thead>
          <tbody>{rows}
          </tbody>
        </table>
      </div>"""

    cards_html = ""
    for doc in consensus["documents"]:
        analysis = doc["analysis"]
        risks = sorted(analysis["risks"], key=lambda r: r["severity"] != "high")[:3]
        risks_html = "".join(f"<li>{html.escape(r['risk_it'])}</li>" for r in risks)
        date = analysis.get("published_date") or doc.get("first_seen", "")
        cards_html += f"""
        <div class="bank-card">
          <div class="bank-name">{html.escape(doc['bank'])} &middot; {html.escape(date)}</div>
          <p class="bank-summary">{html.escape(analysis['summary_it'])}</p>
          <ul class="bank-risks">{risks_html}</ul>
          <a class="bank-link" href="{html.escape(doc['url'])}" target="_blank" rel="noopener noreferrer">PDF →</a>
        </div>"""
    return f"""
    <section>
      <h2>📊 View dei Giganti</h2>{table_html}
      <div class="bank-grid">{cards_html}
      </div>
    </section>"""


def coverage_check(name: str, done: int, total: int) -> dict:
    """Verde se è arrivato tutto, giallo se in parte, rosso se non è arrivato nulla."""
    status = "ok" if done == total else "partial" if done else "error"
    return {"name": name, "status": status, "detail": f"{done}/{total}"}


def build_system_status(quotes: list[dict], total_news: int, calendar: tuple[int, bool], high_priority: list[dict],
                        bank_reports: list[dict], pending_documents: int, saved_tickers: int, tracked: int,
                        growth_rows: list[dict], paper_summary: dict | None,
                        volatility_rows: list[dict], regime_state: dict | None, risk: dict | None,
                        earnings_found: int, earnings_tracked: int) -> list[dict]:
    """Lo stato di ogni fonte: un fallimento non deve mai passare inosservato."""
    limits = risk_rules.loss_limit_breaches(risk_rules.read_history())
    return [
        coverage_check("Quotazioni", sum(1 for q in quotes if not q["error"]), len(quotes)),
        {"name": "Notizie", "status": "ok" if total_news else "error", "detail": str(total_news)},
        {"name": "Calendario economico", "status": "ok" if calendar[1] else "error",
         "detail": f"{calendar[0]} eventi in arrivo" if calendar[1] else "fonte non raggiungibile"},
        coverage_check("Sentiment", sum(1 for i in high_priority if i.get("sentiment")), len(high_priority)),
        coverage_check("Pagine dei Giganti", len(bank_reports), len(BANK_SOURCES)),
        coverage_check("Riassunti dei Giganti", sum(1 for b in bank_reports if b["ai_summary"]), len(bank_reports)),
        {"name": "Analisi PDF", "status": "partial" if pending_documents else "ok",
         "detail": f"{pending_documents} in attesa"},
        coverage_check("Storico prezzi", saved_tickers, tracked),
        {"name": "Aziende in crescita", "status": "ok" if growth_rows else "error", "detail": str(len(growth_rows))},
        {"name": "Regime di mercato", "status": "ok" if regime_state else "error",
         "detail": regime_state["regime"] if regime_state else "non calcolato"},
        {"name": "Movimento atteso", "status": "ok" if volatility_rows else "error",
         "detail": f"{len(volatility_rows)} strumenti"},
        {"name": "Rischio del portafoglio", "status": "ok" if risk else "error",
         "detail": "calcolato" if risk else "non calcolato"},
        coverage_check("Date dei conti", earnings_found, earnings_tracked),
        {"name": "Portafoglio virtuale", "status": "ok" if paper_summary else "error",
         "detail": "aggiornato" if paper_summary else "non aggiornato"},
        {"name": "Limiti di perdita", "status": "error" if limits else "ok",
         "detail": " ".join(limits) or "rispettati"},
    ]


def render_status_section(system_status: list[dict]) -> str:
    """Riepilogo in cima al report: si apre da solo se qualcosa non funziona."""
    tones = {"ok": ("positive", "OK"), "partial": ("neutral", "Parziale"), "error": ("negative", "Errore")}
    problems = sum(1 for check in system_status if check["status"] != "ok")
    rows = "".join(
        f"<tr><th scope=\"row\">{html.escape(c['name'])}</th>"
        f"<td><span class=\"stance {tones[c['status']][0]}\">{tones[c['status']][1]}</span></td>"
        f"<td>{html.escape(c['detail'])}</td></tr>"
        for c in system_status
    )
    title = f"⚠️ Stato del sistema: {problems} da controllare" if problems else "✅ Stato del sistema: tutto ok"
    return f"""
    <details class="status-panel"{' open' if problems else ''}>
      <summary>{title}</summary>
      <div class="views-scroll">
        <table class="views-table"><tbody>{rows}</tbody></table>
      </div>
    </details>"""


def _format_pct(value: float | None) -> str:
    return "–" if value is None else f"{value * 100:+.0f}%"


def render_growth_section(rows: list[dict], report_themes: list[dict]) -> str:
    """Le migliori aziende per punteggio e i temi d'investimento emersi dai PDF."""
    if not rows:
        return ""
    body = ""
    for row in rows[:GROWTH_ROWS]:
        banks = sorted(set(row["banks_company"]) | set(row["banks_theme"]))
        badge = '<span class="stance positive">Forte crescita</span>' if row["strong_growth"] else ""
        body += f"""
          <tr><th scope="row">{html.escape(str(row['name']))} <span class="stance-empty">{html.escape(row['ticker'])}</span></th>
          <td>{html.escape(row['theme'])}</td><td>{row['score']:.0f}</td>
          <td>{_format_pct(row['revenue_growth'])}</td><td>{_format_pct(row['earnings_growth'])}</td>
          <td>{_format_pct(row.get('momentum_6m'))}</td><td>{badge}</td><td>{html.escape(', '.join(banks)) or '–'}</td></tr>"""
    themes_html = "".join(
        f"<li><strong>{html.escape(t['theme_it'])}</strong> ({html.escape(t['bank'])}): {html.escape(t['rationale_it'])}</li>"
        for t in report_themes[:GROWTH_THEMES]
    )
    return f"""
    <section>
      <h2>🚀 Aziende in forte crescita</h2>
      <p class="search-hint">Candidate da studiare, non consigli d'acquisto. Punteggio 0-100 su ricavi, utili, margini e momentum a 6 mesi rispetto alle altre aziende seguite. "Report" indica le banche che citano l'azienda o il suo tema.</p>
      <div class="views-scroll">
        <table class="views-table">
          <thead><tr><th>Azienda</th><th>Tema</th><th>Punteggio</th><th>Ricavi</th><th>Utili</th><th>6 mesi</th><th>Segnale</th><th>Report</th></tr></thead>
          <tbody>{body}
          </tbody>
        </table>
      </div>
      <ul class="bank-risks">{themes_html}</ul>
    </section>"""


VOLATILITY_LEVELS = {"calmo": "positive", "normale": "neutral", "agitato": "negative"}
REGIME_DISPLAY = {
    "risk-on": ("🟢", "Risk-on", "Condizioni normali: segui il piano."),
    "neutrale": ("🟡", "Neutrale", "Qualche tensione: niente operazioni fuori piano e stop sempre rispettati."),
    "risk-off": ("🔴", "Risk-off", "Mercato teso. Dal 2008 in questo regime le oscillazioni del mese dopo sono "
                 "state più del doppio e i mesi sotto il −5% tre volte più frequenti. Riduci gli importi delle "
                 "nuove operazioni. Non vuol dire vendere tutto: in media il mese dopo non è andato peggio."),
}


IDEA_ICONS = {"da guardare": "👀", "uscita": "🚪"}


def render_invest_section(regime_state: dict | None) -> str:
    """«Dove investire»: la cifra scritta dall'utente divisa secondo il piano (calcolo nel
    browser con le stesse regole di ideas.allocation), le idee recenti e la scorecard."""
    regime_name = regime_state["regime"] if regime_state else None
    picks = ideas.current_picks()
    btc_above = ideas.above_trend(ideas.BTC)
    params = {
        "allocation": ideas.ALLOCATION, "regimeScale": ideas.REGIME_SCALE.get(regime_name or "risk-on", 1.0),
        "core": [{"ticker": t, "name": n, "weight": w} for t, (n, w) in ideas.CORE.items()],
        "coreEquity": ideas.CORE_EQUITY, "growth": [{"ticker": r["ticker"], "name": r["name"]} for r in picks],
        "growthFallback": {"ticker": ideas.GROWTH_FALLBACK[0], "name": ideas.GROWTH_FALLBACK[1]},
        "picks": ideas.GROWTH_PICKS, "btcAbove": bool(btc_above), "minOrder": ideas.MIN_ORDER,
        "commission": ideas.COMMISSION,
    }
    data = json.dumps(params, ensure_ascii=False).replace("</", "<\\/")
    recent = ideas.recent()
    items = ""
    for idea in recent[:12]:
        plan = idea.get("plan")
        detail = (f" · prezzo {plan['price']:.2f}, stop {plan['stop']:.2f}, obiettivo {plan['target']:.2f}" if plan else "")
        items += (f"<li>{IDEA_ICONS.get(idea['action'], '')} {html.escape(idea['date'])} "
                  f"<strong>{html.escape(str(idea['name']))}</strong> ({html.escape(idea['ticker'])}): "
                  f"{html.escape(idea['action'])}{detail}</li>")
    if not items:
        items = "<li>Nessuna idea negli ultimi 45 giorni: le azioni si rivedono a inizio mese, BTC ogni settimana.</li>"
    picks_text = ", ".join(f"{html.escape(str(r['name']))} ({html.escape(r['ticker'])})" for r in picks) or "nessuna"
    btc_text = {True: "sopra la media a 200 giorni: il piano lo tiene", False: "sotto la media a 200 giorni: il piano resta fuori",
                None: "dati non disponibili"}[btc_above]
    card = ideas.scorecard()
    return f"""
    <section data-open>
      <h2>💶 Dove investire</h2>
      <p class="search-hint">Scrivi quanto vuoi investire: la cifra viene divisa secondo il piano 70/20/10 verificato nei backtest, con la parte azionaria ridotta dal regime di mercato. Con cifre piccole si usano meno strumenti, perché la commissione (circa {ideas.COMMISSION:.0f} € a ordine) peserebbe troppo. È un suggerimento da valutare: la scelta e gli ordini restano tuoi.</p>
      <form id="invest-form" class="search-form" onsubmit="return false">
        <input type="number" id="invest-amount" class="search-input" min="50" step="50" value="1000" inputmode="numeric" aria-label="Cifra da investire in euro">
        <button type="submit" class="search-button">Dividi</button>
      </form>
      <div id="invest-result"></div>
      <script type="application/json" id="invest-data">{data}</script>
      <h3>Idee del momento</h3>
      <ul class="bank-risks">
        <li>Aziende scelte dal piano questo mese: {picks_text}.</li>
        <li>Bitcoin: {btc_text}.</li>
        {items}
      </ul>
      <p class="search-hint">{html.escape(ideas.scorecard_text(card))} Investi solo soldi che non ti servono per almeno 5 anni, dopo aver messo da parte un fondo per le emergenze.</p>
    </section>"""


QUALITY_LEVEL_TONES = {"alta": "positive", "buona": "neutral"}
QUALITY_ROWS = 15
QUALITY_GROUP_TITLES = {"bassa": "Valutazione bassa: costano meno della media del loro settore",
                        "media": "Valutazione nella media del settore",
                        "costosa": "Valutazione alta: il mercato le paga care"}


def render_quality_section(rows: list[dict]) -> str:
    """Aziende di qualità divise per valutazione nel loro settore, con filtro per settore."""
    if not rows:
        return ""
    sectors = sorted({r["sector"] for r in rows if r["quality"] and r["above_trend"]})
    options = "".join(f'<option value="{html.escape(x)}">{html.escape(x)}</option>' for x in sectors)
    groups = ""
    for group, title in QUALITY_GROUP_TITLES.items():
        chosen = quality.candidates(rows, group)
        body = ""
        for r in chosen[:QUALITY_ROWS * 3]:
            growth = "–" if r["yoy_growth"] is None else ("oltre +100%" if r["yoy_growth"] > 1 else f"{r['yoy_growth'] * 100:+.0f}%")
            body += (f'<tr data-sector="{html.escape(r["sector"])}"><th scope="row" class="invest-name">'
                     f'<a href="{html.escape(r["tradingview"])}" target="_blank" rel="noopener">{html.escape(r["name"])}</a>'
                     f'<span class="invest-part">{html.escape(r["ticker"])} · {html.escape(r["sector"])}</span></th>'
                     f'<td><span class="stance {QUALITY_LEVEL_TONES.get(r["quality_level"], "neutral")}">{r["quality_level"]}</span></td>'
                     f'<td>{r["pe"]:.0f}</td><td>{growth}</td><td>{r["beats"]}/{r["streak"]}</td>'
                     f'<td>{(r["momentum_6m"] or 0) * 100:+.0f}%</td></tr>')
        if not body:
            body = '<tr><td colspan="6">Nessuna azienda in questo gruppo oggi.</td></tr>'
        groups += f"""
      <h3>{html.escape(title)} ({len(chosen)})</h3>
      <div class="views-scroll">
        <table class="views-table quality-table">
          <thead><tr><th>Azienda</th><th>Qualità</th><th>P/E</th><th>Utile sull'anno</th><th>Sopra stime / in utile</th><th>6 mesi</th></tr></thead>
          <tbody>{body}</tbody>
        </table>
      </div>"""
    levels = {level: sum(r["quality_level"] == level for r in rows) for level in ("alta", "buona")}
    return f"""
    <section>
      <h2>🏢 Aziende di qualità</h2>
      <p class="search-hint">{len(rows)} aziende di tutti i settori (S&amp;P 500, Euro Stoxx 50, FTSE MIB). Qualità <strong>alta</strong> ({levels['alta']}): utile positivo negli ultimi {quality.QUALITY_STREAK}+ trimestri di fila, in crescita sull'anno e sopra le stime degli analisti per {quality.QUALITY_STREAK} trimestri di fila; <strong>buona</strong> ({levels['buona']}): utile positivo e in crescita. Qui solo quelle sopra la media a 200 giorni, divise per valutazione: il rapporto prezzo/utili (P/E) confrontato con le aziende dello stesso settore. Tocca il nome per il grafico su TradingView. Sono aziende da studiare: il filtro non si può verificare sul passato con dati gratuiti.</p>
      <form class="search-form" onsubmit="return false">
        <select id="quality-sector" class="search-input" aria-label="Settore">
          <option value="">Tutti i settori</option>{options}
        </select>
      </form>
      {groups}
    </section>"""


def render_summary_section(regime_state: dict | None, paper_summary: dict | None, risk: dict | None,
                           macro: list[dict], earnings: list[dict], held: set[str]) -> str:
    """«In breve»: le quattro cose da guardare per prime, pensate per lo schermo del telefono."""
    cards = []
    if regime_state:
        icon, label, _ = REGIME_DISPLAY[regime_state["regime"]]
        cards.append(("Regime", f"{icon} {label}", f"{regime_state['alarms']} segnali su {regime_state['available']}", ""))
    if paper_summary:
        gain = paper_summary["value"] / paper_portfolio.STARTING_CAPITAL - 1
        bench = paper_summary["benchmark"] / paper_portfolio.STARTING_CAPITAL - 1
        cards.append(("Portafoglio virtuale", f"{paper_summary['value']:.0f} €",
                      f"{gain * 100:+.2f}% · confronto {bench * 100:+.2f}%", "up" if gain >= 0 else "down"))
    if risk:
        cards.append(("Giornata brutta", f"−{risk['bad_day_eur']:.0f} €", f"mese brutto −{risk['bad_month_eur']:.0f} €", ""))
    upcoming = [(f"{e['when']:%d/%m %H:%M}", f"{e['country']} {e['title']}") for e in macro]
    upcoming += [(f"{e['date'][8:10]}/{e['date'][5:7]}", f"conti di {e['ticker']}") for e in earnings if e["ticker"] in held]
    if upcoming:
        more = f" (+{len(upcoming) - 1} altri)" if len(upcoming) > 1 else ""
        cards.append(("Prossimo evento", upcoming[0][0], upcoming[0][1] + more, ""))
    else:
        cards.append(("Prossimo evento", "Nessuno", "nessun dato importante in arrivo", ""))
    body = "".join(
        f'<div class="card"><div class="card-name">{html.escape(name)}</div><div class="card-price">{html.escape(value)}</div>'
        f'<div class="card-change {tone}">{html.escape(detail)}</div></div>'
        for name, value, detail, tone in cards
    )
    return f"""
    <section data-open>
      <h2>⚡ In breve</h2>
      <div class="grid">{body}
      </div>
    </section>"""


def render_regime_section(state: dict | None) -> str:
    """Il regime di oggi con i segnali che lo determinano."""
    if state is None:
        return ""
    icon, label, advice = REGIME_DISPLAY[state["regime"]]
    pending = ""
    if state["raw"] != state["regime"]:
        pending = (f" I segnali di oggi indicano {REGIME_DISPLAY[state['raw']][1].lower()}: "
                   f"il cambio vale se dura {regime.CONFIRM_DAYS} giorni di fila.")
    items = "".join(
        f"<li>{'– Senza dati' if s['alarm'] is None else '⚠️ Sì' if s['alarm'] else '✅ No'} · {html.escape(s['label'])}</li>"
        for s in state["signals"]
    )
    second = state.get("hmm")
    second_html = ""
    if second:
        agree = (second["state"] == "calmo") == (state["regime"] == "risk-on")
        verdict = ("Concorda con il regime." if agree else
                   "Non concorda con il regime: è un segnale da guardare con più attenzione, ma decide il regime.")
        second_html = (f'<p class="search-hint">Seconda opinione, modello a stati nascosti (HMM) sull\'S&amp;P 500: '
                       f'mercato <strong>{html.escape(second["state"])}</strong>, probabilità di fase agitata '
                       f'{second["turbulent"] * 100:.0f}%. {verdict} Verificato dal 2005 (model_lab.py): fa quanto il '
                       f'regime a sette segnali, non meglio, quindi resta un parere e non cambia il portafoglio.</p>')
    return f"""
    <section>
      <h2>🚦 Regime di mercato</h2>
      <div class="card"><div class="card-price">{icon} {label}</div>
        <div class="card-name">dal {html.escape(state['since'])} · {state['alarms']} segnali su {state['available']} in allarme</div>
        <p class="bank-summary">{html.escape(advice + pending)}</p>
      </div>
      <ul class="bank-risks">{items}</ul>
      {second_html}
    </section>"""


def render_volatility_section(rows: list[dict], paper_summary: dict | None) -> str:
    """Movimento atteso delle posizioni del portafoglio virtuale, degli strumenti del
    portafoglio, delle crypto e degli indici. Il CSV del giorno contiene tutti gli altri."""
    if not rows:
        return ""
    held = [p["ticker"] for p in paper_summary["positions"]] if paper_summary else []
    order = [*held, *PORTFOLIO_INSTRUMENTS.values(), *DIGITAL_ASSETS.values(), *INDICES.values(), *forex.PAIRS.values()]
    by_ticker = {row["ticker"]: row for row in rows}
    body = ""
    for ticker in dict.fromkeys(order):
        row = by_ticker.get(ticker)
        if row is None:
            continue
        mark = " ⭐" if ticker in held else ""
        body += f"""
          <tr><th scope="row">{html.escape(str(row['name']))}{mark} <span class="stance-empty">{html.escape(ticker)}</span></th>
          <td>±{row['move_giorno'] * 100:.1f}%</td><td>±{row['move_settimana'] * 100:.1f}%</td><td>±{row['move_mese'] * 100:.1f}%</td>
          <td>{-1.645 * row['move_giorno'] * 100:.1f}%</td>
          <td><span class="stance {VOLATILITY_LEVELS[row['level']]}">{row['level']}</span></td></tr>"""
    return f"""
    <section>
      <h2>📏 Movimento atteso</h2>
      <p class="search-hint">Quanto può muoversi ogni strumento, in su o in giù: in circa 2 casi su 3 il movimento resta entro questi valori. La direzione non si può prevedere, l'ampiezza sì. "Giornata brutta" è il calo che si supera in circa 1 giorno su 20. Il livello confronta il rischio di oggi con gli ultimi 5 anni. ⭐ = posizione del portafoglio virtuale. Modello: {html.escape(volatility.MODEL.upper())}, verificato dal 2018 contro la volatilità storica.</p>
      <div class="views-scroll">
        <table class="views-table">
          <thead><tr><th>Strumento</th><th>Giorno</th><th>Settimana</th><th>Mese</th><th>Giornata brutta</th><th>Livello</th></tr></thead>
          <tbody>{body}
          </tbody>
        </table>
      </div>
    </section>"""


STRESS_BADGES = {True: '<span class="stance negative">oltre il limite</span>',
                 False: '<span class="stance positive">entro il limite</span>'}


def render_risk_section(risk: dict | None, stress: list[dict], earnings: list[dict], macro: list[dict],
                        held: set[str]) -> str:
    """Rischio del portafoglio virtuale, prove di stress ed eventi in arrivo."""
    if risk is None:
        return ""
    contributions = "".join(
        f"<tr><th scope=\"row\">{html.escape(c['ticker'])}</th><td>{c['weight'] * 100:.1f}%</td>"
        f"<td>{c['risk_share'] * 100:.1f}%</td></tr>"
        for c in risk["contributions"]
    )
    limit = risk_rules.PROFILE["max_drawdown"]
    stress_rows = "".join(
        f"<tr><th scope=\"row\">{html.escape(t['scenario'])}</th><td>{t['return'] * 100:+.1f}%</td>"
        f"<td>{t['eur']:+.0f} €</td><td>{STRESS_BADGES[t['over_limit']]}</td></tr>"
        for t in stress
    )
    approximations = sorted({f"{d['ticker']} ({d['method']})" for t in stress for d in t["details"] if d["method"] != "dati reali"})
    event_items = [f"<li>{e['when']:%d/%m %H:%M} {html.escape(e['country'])}: {html.escape(e['title'])}</li>" for e in macro]
    for e in earnings:
        star = " ⭐" if e["ticker"] in held else ""
        reaction = f", ultima volta {e['last_reaction'] * 100:+.1f}%" if e["last_reaction"] is not None else ""
        event_items.append(f"<li>Conti di {html.escape(e['ticker'])}{star}: {html.escape(e['date'])}{reaction}</li>")
    warnings = "".join(f"<li>⚠️ {html.escape(w)}</li>" for w in risk["warnings"])
    return f"""
    <section data-open>
      <h2>🧯 Rischio del portafoglio</h2>
      <p class="search-hint">Perdite che si superano circa 1 volta su 20, dal movimento atteso di ogni posizione e da come si sono mosse insieme negli ultimi 2 anni. Prove di stress: il portafoglio di oggi nelle crisi passate, senza l'effetto del cambio euro/dollaro.</p>
      <div class="grid">
        <div class="card"><div class="card-name">Giornata brutta</div><div class="card-price">−{risk['bad_day_eur']:.0f} €</div><div class="card-change">−{risk['bad_day_pct'] * 100:.1f}%</div></div>
        <div class="card"><div class="card-name">Mese brutto</div><div class="card-price">−{risk['bad_month_eur']:.0f} €</div><div class="card-change">−{risk['bad_month_pct'] * 100:.1f}%</div></div>
        <div class="card"><div class="card-name">Diversificazione</div><div class="card-price">{risk['diversification']:.2f}</div><div class="card-change">1 = nessun beneficio</div></div>
      </div>
      <ul class="bank-risks">{warnings}</ul>
      <div class="views-scroll">
        <table class="views-table">
          <thead><tr><th>Posizione</th><th>Peso</th><th>Quota del rischio</th></tr></thead>
          <tbody>{contributions}</tbody>
        </table>
      </div>
      <div class="views-scroll">
        <table class="views-table">
          <thead><tr><th>Crisi</th><th>Portafoglio</th><th>In euro</th><th>Limite −{limit * 100:.0f}%</th></tr></thead>
          <tbody>{stress_rows}</tbody>
        </table>
      </div>
      <p class="search-hint">Approssimati perché non esistevano in tutte le crisi: {html.escape(', '.join(approximations)) or 'nessuno'}.</p>
      <h3>Eventi in arrivo</h3>
      <ul class="bank-risks">{''.join(event_items) or '<li>Nessun dato macro importante o conto trimestrale in arrivo.</li>'}</ul>
    </section>"""


def render_paper_section(summary: dict | None, alternatives: list[dict] | None = None) -> str:
    """Valore del portafoglio virtuale, posizioni e ultime operazioni."""
    if summary is None:
        return ""
    gain = summary["value"] / paper_portfolio.STARTING_CAPITAL - 1
    benchmark_gain = summary["benchmark"] / paper_portfolio.STARTING_CAPITAL - 1
    positions = "".join(
        f"<tr><th scope=\"row\">{html.escape(p['ticker'])}</th><td>{p['value']:.2f} €</td><td>{p['weight'] * 100:.1f}%</td></tr>"
        for p in summary["positions"]
    )
    trades = "".join(
        f"<tr><th scope=\"row\">{html.escape(t['date'])}</th><td>{'Acquisto' if t['side'] == 'buy' else 'Vendita'} {html.escape(t['ticker'])}</td>"
        f"<td>{float(t['amount_eur']):.2f} €</td><td>{html.escape(t['reason'])}</td></tr>"
        for t in summary["trades"]
    )
    variants = "".join(
        f"<li>Variante {html.escape(a['variant'])} (Nasdaq 100 al posto della rotazione), dal {html.escape(a['started'])}: "
        f"{a['value']:.2f} € ({a['value'] / paper_portfolio.STARTING_CAPITAL - 1:+.2%}), commissioni {a['commissions']:.2f} €</li>"
        for a in alternatives or []
    )
    variants_html = f'<ul class="bank-risks">{variants}</ul>' if variants else ""
    return f"""
    <section data-open>
      <h2>🧪 Portafoglio virtuale</h2>
      <p class="search-hint">Simulazione con denaro fittizio dal {html.escape(summary['started'])}: nessun ordine reale. Finora commissioni {summary['commissions']:.2f} €, tasse e bollo {summary['taxes']:.2f} €, perdite da recuperare (zainetto) {summary['tax_losses']:.2f} €.</p>
      <div class="grid">
        <div class="card"><div class="card-name">Valore</div><div class="card-price">{summary['value']:.2f} €</div><div class="card-change">{gain * 100:+.2f}%</div></div>
        <div class="card"><div class="card-name">Azionario globale (confronto)</div><div class="card-price">{summary['benchmark']:.2f} €</div><div class="card-change">{benchmark_gain * 100:+.2f}%</div></div>
        <div class="card"><div class="card-name">Liquidità</div><div class="card-price">{summary['cash']:.2f} €</div></div>
      </div>
      {variants_html}
      <div class="views-scroll">
        <table class="views-table">
          <thead><tr><th>Posizione</th><th>Valore</th><th>Peso</th></tr></thead>
          <tbody>{positions}</tbody>
        </table>
      </div>
      <div class="views-scroll">
        <table class="views-table">
          <thead><tr><th>Data</th><th>Operazione</th><th>Importo</th><th>Motivo</th></tr></thead>
          <tbody>{trades}</tbody>
        </table>
      </div>
    </section>"""


def encrypt_for_password(plaintext: str, password: str) -> dict:
    """Cifra plaintext con AES-256-GCM, chiave derivata dalla password via
    PBKDF2-HMAC-SHA256. Salt/iv/iterazioni cambiano ad ogni run. Il formato
    (salt, iv, ciphertext in base64 + numero iterazioni) è pensato per essere
    decifrato lato browser con la Web Crypto API (vedi render_lock_screen)."""
    salt = os.urandom(16)
    iv = os.urandom(12)
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=PBKDF2_ITERATIONS)
    key = kdf.derive(password.encode("utf-8"))
    ciphertext = AESGCM(key).encrypt(iv, plaintext.encode("utf-8"), None)
    return {
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
        "iterations": PBKDF2_ITERATIONS,
    }


def render_lock_screen(wrap_html: str, password: str) -> str:
    """Avvolge il contenuto del report (già renderizzato in wrap_html) dietro
    una schermata con password. Il contenuto viene cifrato qui in Python e
    decifrato solo nel browser, dopo password corretta, con crypto.subtle
    (PBKDF2 + AES-GCM): senza password l'HTML pubblicato non contiene il
    report in chiaro, solo testo cifrato."""
    payload = encrypt_for_password(wrap_html, password)
    return f"""
  <div id="lock-screen" class="lock-screen">
    <form id="lock-form" class="lock-card">
      <div class="eyebrow">Accesso riservato</div>
      <h1>DisciplinedCapital</h1>
      <p class="lock-hint">Inserisci la password per vedere il report.</p>
      <input type="password" id="lock-password" class="lock-input" autocomplete="current-password" autofocus required>
      <label class="lock-remember"><input type="checkbox" id="lock-remember"> Ricorda su questo dispositivo</label>
      <button type="submit" class="lock-button">Accedi</button>
      <p id="lock-error" class="lock-error" hidden>Password errata, riprova.</p>
    </form>
  </div>
  <div id="app" hidden></div>
  <script>
  (function () {{
    const SALT_B64 = {json.dumps(payload["salt"])};
    const IV_B64 = {json.dumps(payload["iv"])};
    const CIPHERTEXT_B64 = {json.dumps(payload["ciphertext"])};
    const ITERATIONS = {payload["iterations"]};

    function b64ToBytes(b64) {{
      return Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    }}

    async function decrypt(password) {{
      const keyMaterial = await crypto.subtle.importKey(
        "raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveKey"]
      );
      const key = await crypto.subtle.deriveKey(
        {{ name: "PBKDF2", salt: b64ToBytes(SALT_B64), iterations: ITERATIONS, hash: "SHA-256" }},
        keyMaterial,
        {{ name: "AES-GCM", length: 256 }},
        false,
        ["decrypt"]
      );
      const plainBuf = await crypto.subtle.decrypt(
        {{ name: "AES-GCM", iv: b64ToBytes(IV_B64) }},
        key,
        b64ToBytes(CIPHERTEXT_B64)
      );
      return new TextDecoder().decode(plainBuf);
    }}

    const form = document.getElementById("lock-form");
    const errorEl = document.getElementById("lock-error");
    const lockScreen = document.getElementById("lock-screen");
    const app = document.getElementById("app");

    const STORE_KEY = "dc-report-password";
    function stored() {{ try {{ return localStorage.getItem(STORE_KEY); }} catch (e) {{ return null; }} }}
    function remember(value) {{
      try {{ value ? localStorage.setItem(STORE_KEY, value) : localStorage.removeItem(STORE_KEY); }} catch (e) {{}}
    }}

    async function unlock(password) {{
      app.innerHTML = await decrypt(password);
      lockScreen.remove();
      app.hidden = false;
      if (window.initReport) window.initReport();
    }}

    form.addEventListener("submit", async (event) => {{
      event.preventDefault();
      errorEl.hidden = true;
      const password = document.getElementById("lock-password").value;
      const keep = document.getElementById("lock-remember").checked;
      try {{
        await unlock(password);
        if (keep) remember(password);
      }} catch (err) {{
        errorEl.hidden = false;
      }}
    }});

    const saved = stored();
    if (saved) {{
      unlock(saved).catch(() => remember(null));  // password cambiata: si richiede di nuovo
    }}
  }})();
  </script>"""


def render_html(
    indices: list[dict],
    commodities: list[dict],
    digital_assets: list[dict],
    news: dict,
    high_priority: list[dict],
    bank_reports: list[dict],
    search_index: list[dict],
    consensus: dict,
    growth_rows: list[dict],
    paper_summary: dict | None,
    system_status: list[dict],
    volatility_rows: list[dict],
    regime_state: dict | None,
    risk_html: str,
    paper_alternatives: list[dict],
    currencies: list[dict],
    summary_html: str = "",
    invest_html: str = "",
    quality_html: str = "",
) -> str:
    now = datetime.datetime.now().strftime("%d/%m/%Y %H:%M")
    indices_html = "\n".join(render_index_card(i) for i in indices)
    commodities_html = "\n".join(render_index_card(c) for c in commodities)
    digital_assets_html = "\n".join(render_index_card(d) for d in digital_assets)
    currencies_html = "\n".join(render_index_card(c) for c in currencies)

    bank_html = ""
    if bank_reports:
        cards_html = "\n".join(render_bank_card(b) for b in bank_reports)
        bank_html = f"""
    <section>
      <h2>🏦 Giganti</h2>
      <div class="bank-grid">{cards_html}
      </div>
    </section>"""

    views_html = render_views_section(consensus)
    growth_html = render_growth_section(growth_rows, consensus["themes"])
    paper_html = render_paper_section(paper_summary, paper_alternatives)
    volatility_html = render_volatility_section(volatility_rows, paper_summary)
    regime_html = render_regime_section(regime_state)
    status_html = render_status_section(system_status)

    search_index_json = json.dumps(search_index, ensure_ascii=False).replace("</", "<\\/")
    search_html = f"""
    <section>
      <h2>🔍 Ricerca Giganti</h2>
      <p class="search-hint">Cerca per parola chiave nei bank report PDF catalogati nella knowledge base locale (nessuna API, ricerca nel browser).</p>
      <form id="giganti-search-form" class="search-form">
        <input type="text" id="giganti-search-query" class="search-input" placeholder="Es. tassi, inflazione, Goldman Sachs…" autocomplete="off">
        <button type="submit" class="search-button">Cerca</button>
      </form>
      <div id="giganti-search-results" class="search-results"></div>
      <script type="application/json" id="giganti-search-data">{search_index_json}</script>
    </section>"""

    news_sections_html = ""
    for category, items in news.items():
        if not items:
            continue
        items_html = "\n".join(render_news_item(i) for i in items)
        news_sections_html += f"""
        <section class="news-section">
          <h2>{html.escape(category)}</h2>
          <ul class="news-list">{items_html}
          </ul>
        </section>"""

    wrap_html = f"""
  <div class="wrap">
    <header>
      <div class="eyebrow">Report giornaliero</div>
      <h1>DisciplinedCapital</h1>
      <div class="updated">Aggiornato il {now}</div>
    </header>
{status_html}
{summary_html}
{invest_html}
{regime_html}
    <section>
      <h2>Indici di mercato</h2>
      <div class="grid">{indices_html}
      </div>
    </section>

    <section>
      <h2>Materie Prime</h2>
      <div class="grid">{commodities_html}
      </div>
    </section>

    <section>
      <h2>Digital Asset</h2>
      <div class="grid">{digital_assets_html}
      </div>
    </section>

    <section>
      <h2>Valute</h2>
      <p class="search-hint">Solo informazione: muovono il valore in euro delle posizioni in dollari. Nessuna regola semplice ha guadagnato sulle valute dal 2005 al netto dei costi dei CFD (forex.py), quindi il tutor non dà segnali sul forex.</p>
      <div class="grid">{currencies_html}
      </div>
    </section>
{paper_html}
{risk_html}
{volatility_html}
{quality_html}
{growth_html}
{views_html}
{bank_html}
{search_html}
{news_sections_html}
    <footer>Generato localmente da generate_report.py &middot; dati indici/materie prime/digital asset via Yahoo Finance, notizie via RSS e scraping mirato &middot; storico giornaliero in days/</footer>
  </div>"""

    body_html = render_lock_screen(wrap_html, SITE_PASSWORD) if SITE_PASSWORD else wrap_html

    return f"""<!doctype html>
<html lang="it">
<head>
<meta charset="utf-8">
<title>DisciplinedCapital</title>
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#2563eb">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Capital">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<link rel="apple-touch-icon" href="icon-180.png">
<link rel="manifest" href="manifest.webmanifest">
<style>
  :root {{
    --bg: #f5f6f8;
    --card-bg: #ffffff;
    --text: #1a1d23;
    --muted: #6b7280;
    --border: #e5e7eb;
    --up: #16a34a;
    --down: #dc2626;
    --accent: #2563eb;
    --accent-soft: #eef3ff;
    --positive-bg: #dcfce7;
    --positive-text: #15803d;
    --negative-bg: #fee2e2;
    --negative-text: #b91c1c;
    --neutral-bg: #e5e7eb;
    --neutral-text: #4b5563;
    --shadow: 0 1px 2px rgba(16, 24, 40, 0.04), 0 1px 3px rgba(16, 24, 40, 0.06);
    --shadow-hover: 0 6px 14px rgba(16, 24, 40, 0.09), 0 2px 4px rgba(16, 24, 40, 0.06);
  }}
  @media (prefers-color-scheme: dark) {{
    :root {{
      --bg: #14161a;
      --card-bg: #1e2127;
      --text: #e8e9eb;
      --muted: #9ca3af;
      --border: #2d313a;
      --up: #4ade80;
      --down: #f87171;
      --accent: #60a5fa;
      --accent-soft: #1c2433;
      --positive-bg: #14321f;
      --positive-text: #4ade80;
      --negative-bg: #3a1a1a;
      --negative-text: #f87171;
      --neutral-bg: #2d313a;
      --neutral-text: #9ca3af;
      --shadow: 0 1px 2px rgba(0, 0, 0, 0.35);
      --shadow-hover: 0 8px 18px rgba(0, 0, 0, 0.4);
    }}
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 2.5rem 1.5rem 4rem;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    line-height: 1.45;
    -webkit-font-smoothing: antialiased;
  }}
  .wrap {{ max-width: 1040px; margin: 0 auto; }}
  header {{ margin-bottom: 2.5rem; padding-bottom: 1.5rem; border-bottom: 1px solid var(--border); }}
  .eyebrow {{
    text-transform: uppercase;
    letter-spacing: 0.08em;
    font-size: 0.72rem;
    font-weight: 700;
    color: var(--accent);
    margin-bottom: 0.45rem;
  }}
  h1 {{ margin: 0 0 0.35rem; font-size: 1.85rem; letter-spacing: -0.02em; }}
  .updated {{ color: var(--muted); font-size: 0.88rem; }}
  h3 {{ font-size: 0.95rem; margin: 1.2rem 0 0.5rem; }}
  h2 {{ font-size: 1.05rem; font-weight: 700; margin: 0 0 1rem; padding-bottom: 0.5rem; border-bottom: 2px solid var(--border); }}
  .grid {{
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
    gap: 0.9rem;
    margin-bottom: 2.75rem;
  }}
  .card {{
    background: var(--card-bg);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 1.1rem 1.2rem;
    box-shadow: var(--shadow);
    transition: box-shadow 0.15s ease, transform 0.15s ease;
  }}
  .card:hover {{ box-shadow: var(--shadow-hover); transform: translateY(-1px); }}
  .card-name {{ font-size: 0.82rem; color: var(--muted); margin-bottom: 0.45rem; font-weight: 500; }}
  .card-price {{ font-size: 1.45rem; font-weight: 700; letter-spacing: -0.01em; }}
  .card-change {{ font-size: 0.88rem; margin-top: 0.3rem; font-weight: 600; display: flex; align-items: center; gap: 0.3rem; }}
  .card-change .arrow {{ font-size: 0.7rem; }}
  .card-change.up {{ color: var(--up); }}
  .card-change.down {{ color: var(--down); }}
  .card-error {{ color: var(--muted); font-size: 0.88rem; }}
  .bank-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
    gap: 0.9rem;
    margin-bottom: 2.75rem;
  }}
  .bank-card {{
    background: var(--card-bg);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 1.1rem 1.2rem;
    box-shadow: var(--shadow);
    transition: box-shadow 0.15s ease, transform 0.15s ease;
  }}
  .bank-card:hover {{ box-shadow: var(--shadow-hover); transform: translateY(-1px); }}
  .bank-name {{ font-weight: 700; margin-bottom: 0.5rem; }}
  .bank-summary {{ font-size: 0.9rem; color: var(--text); margin: 0 0 0.6rem; line-height: 1.5; }}
  .bank-link {{ font-size: 0.82rem; color: var(--accent); text-decoration: none; font-weight: 600; }}
  .bank-link:hover {{ text-decoration: underline; }}
  .status-panel {{ background: var(--card-bg); border: 1px solid var(--border); border-radius: 12px; padding: 0.8rem 1.1rem; margin-bottom: 2rem; }}
  .status-panel summary {{ cursor: pointer; font-weight: 600; }}
  .status-panel .views-scroll {{ margin: 0.7rem 0 0; }}
  .bank-risks {{ font-size: 0.82rem; color: var(--muted); margin: 0 0 0.6rem; padding-left: 1.1rem; line-height: 1.45; }}
  .views-scroll {{ overflow-x: auto; margin-bottom: 1.2rem; }}
  .views-table {{ width: 100%; border-collapse: collapse; font-size: 0.88rem; }}
  .views-table th, .views-table td {{ padding: 0.45rem 0.7rem; border-bottom: 1px solid var(--border); text-align: center; white-space: nowrap; }}
  .views-table thead th {{ color: var(--muted); font-weight: 600; }}
  .views-table th:first-child {{ text-align: left; font-weight: 600; }}
  .stance {{ display: inline-block; min-width: 2rem; padding: 0.1rem 0.35rem; border-radius: 6px; font-weight: 600; }}
  .stance.positive {{ background: var(--positive-bg); color: var(--positive-text); }}
  .stance.negative {{ background: var(--negative-bg); color: var(--negative-text); }}
  .stance.neutral {{ background: var(--neutral-bg); color: var(--neutral-text); }}
  .stance-average {{ font-weight: 700; }}
  .stance-empty {{ color: var(--muted); }}
  .stance-change {{ font-size: 0.7rem; color: var(--muted); }}
  .news-section {{ margin-bottom: 2.4rem; }}
  .news-list {{ list-style: none; margin: 0; padding: 0; }}
  .news-list li {{
    padding: 0.75rem 0.5rem;
    margin: 0 -0.5rem;
    border-bottom: 1px solid var(--border);
    border-radius: 8px;
    display: flex;
    flex-direction: column;
    gap: 0.2rem;
    transition: background 0.15s ease;
  }}
  .news-list li:hover {{ background: var(--accent-soft); }}
  .news-list li:last-child {{ border-bottom: none; }}
  .news-list a {{
    color: var(--text);
    text-decoration: none;
    font-size: 0.97rem;
    font-weight: 500;
  }}
  .news-list a:hover {{ color: var(--accent); text-decoration: underline; }}
  .news-meta {{ display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }}
  .news-source {{ color: var(--muted); font-size: 0.78rem; }}
  .badge {{
    font-size: 0.7rem;
    font-weight: 700;
    padding: 0.15rem 0.55rem;
    border-radius: 999px;
    letter-spacing: 0.01em;
  }}
  .badge-positive {{ background: var(--positive-bg); color: var(--positive-text); }}
  .badge-negative {{ background: var(--negative-bg); color: var(--negative-text); }}
  .badge-neutral {{ background: var(--neutral-bg); color: var(--neutral-text); }}
  footer {{
    color: var(--muted);
    font-size: 0.8rem;
    margin-top: 3.5rem;
    padding-top: 1.5rem;
    border-top: 1px solid var(--border);
    text-align: center;
  }}
  .lock-screen {{
    min-height: 100vh;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 1.5rem;
  }}
  .lock-card {{
    width: 100%;
    max-width: 320px;
    background: var(--card-bg);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 1.75rem 1.5rem;
    box-shadow: var(--shadow);
    text-align: center;
  }}
  .lock-card h1 {{ font-size: 1.3rem; margin: 0 0 0.6rem; }}
  .lock-hint {{ color: var(--muted); font-size: 0.88rem; margin: 0 0 1.2rem; }}
  .lock-input {{
    width: 100%;
    padding: 0.6rem 0.75rem;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--bg);
    color: var(--text);
    font-size: 0.95rem;
    margin-bottom: 0.9rem;
  }}
  .lock-button {{
    width: 100%;
    padding: 0.65rem 0.75rem;
    border: none;
    border-radius: 8px;
    background: var(--accent);
    color: #fff;
    font-size: 0.95rem;
    font-weight: 600;
    cursor: pointer;
  }}
  .lock-button:hover {{ opacity: 0.9; }}
  .lock-error {{ color: var(--negative-text); font-size: 0.85rem; margin: 0.9rem 0 0; }}
  .search-hint {{ color: var(--muted); font-size: 0.85rem; margin: 0 0 0.9rem; }}
  .search-form {{ display: flex; gap: 0.6rem; margin-bottom: 1rem; }}
  .search-input {{
    flex: 1;
    padding: 0.6rem 0.75rem;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--card-bg);
    color: var(--text);
    font-size: 0.92rem;
    font-family: inherit;
  }}
  .search-button {{
    padding: 0.6rem 1.1rem;
    border: none;
    border-radius: 8px;
    background: var(--accent);
    color: #fff;
    font-size: 0.92rem;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
  }}
  .search-button:hover {{ opacity: 0.9; }}
  .search-results {{ font-size: 0.92rem; }}
  .search-results-empty {{ color: var(--muted); }}
  .search-result {{
    background: var(--card-bg);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 0.9rem 1.1rem;
    margin-bottom: 0.7rem;
  }}
  .search-result-meta {{ font-weight: 700; margin-bottom: 0.4rem; }}
  .search-result-meta .search-result-date {{ color: var(--muted); font-weight: 500; font-size: 0.82rem; margin-left: 0.4rem; }}
  .search-result-excerpt {{ color: var(--text); line-height: 1.5; margin: 0 0 0.5rem; }}
  .search-result-excerpt mark {{ background: var(--priority-bg, var(--accent-soft)); color: inherit; border-radius: 3px; }}
  .search-result-link {{ font-size: 0.82rem; color: var(--accent); text-decoration: none; font-weight: 600; }}
  .search-result-link:hover {{ text-decoration: underline; }}
  .section-nav {{
    position: sticky; top: 0; z-index: 10;
    display: flex; gap: 0.4rem; overflow-x: auto; scrollbar-width: none;
    margin: 0 -1.5rem 1.5rem; padding: 0.6rem 1.5rem;
    background: var(--bg); border-bottom: 1px solid var(--border);
  }}
  .section-nav::-webkit-scrollbar {{ display: none; }}
  .section-nav a {{
    flex: none; padding: 0.35rem 0.75rem; border-radius: 999px; font-size: 0.82rem; font-weight: 600;
    background: var(--card-bg); border: 1px solid var(--border); color: var(--text); text-decoration: none;
  }}
  .section-nav a:active {{ background: var(--accent-soft); }}
  section {{ scroll-margin-top: 3.5rem; }}
  section > h2 {{ display: flex; justify-content: space-between; align-items: center; gap: 0.5rem; }}
  section.collapsible > h2 {{ cursor: pointer; user-select: none; }}
  section.collapsible > h2::after {{ content: "▾"; color: var(--muted); font-size: 0.9rem; transition: transform 0.15s ease; }}
  section.collapsible.collapsed > h2::after {{ transform: rotate(-90deg); }}
  section.collapsed > *:not(h2) {{ display: none !important; }}
  section.collapsed {{ margin-bottom: 1.2rem; }}
  .views-table th:first-child {{ position: sticky; left: 0; background: var(--bg); z-index: 1; }}
  .status-panel .views-table th:first-child {{ background: var(--card-bg); }}
  .invest-name {{ white-space: normal !important; position: static !important; }}
  .invest-part {{ display: block; font-size: 0.74rem; font-weight: 500; color: var(--muted); }}
  .to-top {{
    position: fixed; right: 1rem; bottom: calc(1rem + env(safe-area-inset-bottom)); z-index: 20;
    width: 2.75rem; height: 2.75rem; border-radius: 50%; border: none;
    background: var(--accent); color: #fff; font-size: 1.2rem; box-shadow: var(--shadow-hover);
    opacity: 0; pointer-events: none; transition: opacity 0.2s ease;
  }}
  .to-top.visible {{ opacity: 0.9; pointer-events: auto; }}
  .lock-remember {{ display: flex; align-items: center; justify-content: center; gap: 0.4rem;
    font-size: 0.85rem; color: var(--muted); margin: -0.3rem 0 0.9rem; }}
  @media (hover: none) {{
    .card:hover, .bank-card:hover {{ transform: none; box-shadow: var(--shadow); }}
    .news-list li:hover {{ background: none; }}
  }}
  @media (max-width: 700px) {{
    body {{ padding: 1rem 0.9rem calc(4rem + env(safe-area-inset-bottom)); }}
    .section-nav {{ margin: 0 -0.9rem 1.2rem; padding: 0.55rem 0.9rem; }}
    header {{ margin-bottom: 1.2rem; padding-bottom: 0.9rem; }}
    h1 {{ font-size: 1.45rem; }}
    h2 {{ font-size: 1rem; margin-bottom: 0.8rem; }}
    .grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0.6rem; margin-bottom: 1.8rem; }}
    .bank-grid {{ grid-template-columns: 1fr; margin-bottom: 1.8rem; }}
    .card, .bank-card {{ padding: 0.8rem 0.85rem; border-radius: 10px; }}
    .card-name {{ font-size: 0.75rem; margin-bottom: 0.25rem; }}
    .card-price {{ font-size: 1.12rem; overflow-wrap: anywhere; }}
    .card-change {{ font-size: 0.76rem; flex-wrap: wrap; }}
    .views-table {{ font-size: 0.8rem; }}
    .views-table th, .views-table td {{ padding: 0.4rem 0.5rem; }}
    .views-scroll {{ margin-left: -0.9rem; margin-right: -0.9rem; padding: 0 0.9rem; }}
    .search-hint, .bank-risks {{ font-size: 0.8rem; }}
    .news-section {{ margin-bottom: 1.6rem; }}
    .news-list a {{ font-size: 0.92rem; }}
    .search-form {{ flex-direction: column; }}
    .search-input, .lock-input {{ font-size: 16px; }}
    .status-panel {{ margin-bottom: 1.2rem; }}
    footer {{ margin-top: 2rem; }}
  }}
</style>
</head>
<body>
{body_html}
<script>
(function () {{
  function getIndex() {{
    const dataEl = document.getElementById("giganti-search-data");
    if (!dataEl) return [];
    try {{
      return JSON.parse(dataEl.textContent || "[]");
    }} catch (err) {{
      return [];
    }}
  }}

  function buildExcerpt(text, terms) {{
    const lower = text.toLowerCase();
    let matchAt = -1;
    for (const term of terms) {{
      const idx = lower.indexOf(term);
      if (idx !== -1 && (matchAt === -1 || idx < matchAt)) matchAt = idx;
    }}
    const start = Math.max(0, (matchAt === -1 ? 0 : matchAt) - 120);
    const end = Math.min(text.length, start + 320);
    let excerpt = (start > 0 ? "…" : "") + text.slice(start, end) + (end < text.length ? "…" : "");
    terms.forEach(function (term) {{
      const re = new RegExp("(" + term.replace(/[.*+?^${{}}()|[\\]\\\\]/g, "\\\\$&") + ")", "gi");
      excerpt = excerpt.replace(re, "<mark>$1</mark>");
    }});
    return excerpt;
  }}

  function escapeHtml(str) {{
    const div = document.createElement("div");
    div.textContent = str;
    return div.innerHTML;
  }}

  function renderResults(container, docs, terms) {{
    if (!docs.length) {{
      container.innerHTML = '<p class="search-results-empty">Nessun risultato per questa ricerca.</p>';
      return;
    }}
    container.innerHTML = docs.map(function (doc) {{
      const excerptHtml = buildExcerpt(doc.text || "", terms);
      return (
        '<div class="search-result">' +
        '<div class="search-result-meta">' + escapeHtml(doc.bank) +
        '<span class="search-result-date">' + escapeHtml(doc.date || "") + "</span></div>" +
        '<p class="search-result-excerpt">' + excerptHtml + "</p>" +
        '<a class="search-result-link" href="' + encodeURI(doc.url) + '" target="_blank" rel="noopener noreferrer">Fonte →</a>' +
        "</div>"
      );
    }}).join("");
  }}

  document.addEventListener("submit", function (event) {{
    if (!event.target || event.target.id !== "giganti-search-form") return;
    event.preventDefault();

    const queryEl = document.getElementById("giganti-search-query");
    const resultsEl = document.getElementById("giganti-search-results");
    const query = (queryEl.value || "").trim().toLowerCase();
    if (!resultsEl) return;

    const terms = query.split(/\s+/).filter(function (t) {{ return t.length > 1; }});
    if (!terms.length) {{
      resultsEl.innerHTML = '<p class="search-results-empty">Scrivi almeno una parola da cercare.</p>';
      return;
    }}

    const index = getIndex();
    if (!index.length) {{
      resultsEl.innerHTML = '<p class="search-results-empty">Nessun bank report catalogato ancora nella knowledge base.</p>';
      return;
    }}

    const scored = index
      .map(function (doc) {{
        const haystack = ((doc.title || "") + " " + (doc.text || "")).toLowerCase();
        const score = terms.reduce(function (acc, term) {{
          return acc + haystack.split(term).length - 1;
        }}, 0);
        return {{ doc: doc, score: score }};
      }})
      .filter(function (entry) {{ return entry.score > 0; }})
      .sort(function (a, b) {{ return b.score - a.score; }})
      .slice(0, 8)
      .map(function (entry) {{ return entry.doc; }});

    renderResults(resultsEl, scored, terms);
  }});
}})();
</script>
<script>
// Navigazione per il telefono: barra delle sezioni, sezioni richiudibili, torna su.
// Va chiamata dopo che il report è visibile (anche dopo lo sblocco con password).
// «Dove investire»: stesse regole di ideas.allocation, calcolate nel browser.
function initInvest() {{
  var dataEl = document.getElementById("invest-data");
  var form = document.getElementById("invest-form");
  if (!dataEl || !form) return;
  var P = JSON.parse(dataEl.textContent);
  function eur(v) {{ return v.toLocaleString("it-IT", {{ maximumFractionDigits: 0 }}) + " €"; }}
  function esc(t) {{ var d = document.createElement("div"); d.textContent = t; return d.innerHTML; }}
  function allocate(amount) {{
    var lines = [], core = amount * P.allocation.lungo;
    P.core.forEach(function (c) {{
      lines.push({{ ticker: c.ticker, name: c.name, amount: core * c.weight * (c.ticker === P.coreEquity ? P.regimeScale : 1), part: "Lungo" }});
    }});
    var equityWeight = P.core.filter(function (c) {{ return c.ticker === P.coreEquity; }})[0].weight;
    if (P.regimeScale < 1) lines.push({{ ticker: "CASH", name: "Liquidità (conto deposito o BOT): mercato teso", amount: core * equityWeight * (1 - P.regimeScale), part: "Lungo" }});
    var growth = amount * P.allocation.medio, picks = P.growth.slice(0, P.picks);
    if (picks.length && growth / picks.length >= P.minOrder) {{
      picks.forEach(function (g) {{ lines.push({{ ticker: g.ticker, name: g.name, amount: growth / picks.length, part: "Medio" }}); }});
    }} else {{
      lines.push({{ ticker: P.growthFallback.ticker, name: P.growthFallback.name, amount: growth, part: "Medio" }});
    }}
    var crypto = amount * P.allocation.breve;
    lines.push(P.btcAbove ? {{ ticker: "BTC-USD", name: "Bitcoin", amount: crypto, part: "Breve" }}
                          : {{ ticker: "CASH_BTC", name: "Liquidità: Bitcoin sotto la media a 200 giorni", amount: crypto, part: "Breve" }});
    var kept = [], moved = 0;
    lines.forEach(function (l) {{
      var cash = l.ticker.indexOf("CASH") === 0;
      if (!cash && l.ticker !== P.coreEquity && l.amount < P.minOrder) moved += l.amount; else kept.push(l);
    }});
    if (moved) {{
      var target = kept.filter(function (l) {{ return l.ticker === P.coreEquity; }})[0];
      if (!target) {{ target = {{ ticker: P.coreEquity, name: P.core[0].name, amount: 0, part: "Lungo" }}; kept.push(target); }}
      target.amount += moved;
    }}
    return kept.filter(function (l) {{ return l.amount > 0.5; }});
  }}
  function show() {{
    var amount = parseFloat(document.getElementById("invest-amount").value);
    var out = document.getElementById("invest-result");
    if (!(amount > 0)) {{ out.innerHTML = '<p class="search-hint">Scrivi una cifra in euro.</p>'; return; }}
    var lines = allocate(amount), orders = lines.filter(function (l) {{ return l.ticker.indexOf("CASH") !== 0; }}).length;
    var rows = lines.map(function (l) {{
      var code = l.ticker.indexOf("CASH") === 0 ? "" : " · " + esc(l.ticker);
      return '<tr><th scope="row" class="invest-name">' + esc(l.name) + '<span class="invest-part">' + l.part + code + "</span></th><td>" + eur(l.amount) + "</td><td>" + (l.amount / amount * 100).toFixed(0) + "%</td></tr>";
    }}).join("");
    var note = amount < 1000 ? "Con cifre sotto i 1.000 € spesso conviene un piano di accumulo mensile sull'azionario globale e aggiungere il resto più avanti." : "";
    out.innerHTML = '<div class="views-scroll"><table class="views-table"><thead><tr><th>Dove</th><th>Quanto</th><th>Peso</th></tr></thead><tbody>' + rows +
      '</tbody></table></div><p class="search-hint">' + orders + " ordini, circa " + eur(orders * P.commission) + " di commissioni. " + note + "</p>";
  }}
  form.addEventListener("submit", function (e) {{ e.preventDefault(); show(); }});
  show();
}}

window.initReport = function () {{
  var wrap = document.querySelector(".wrap");
  if (!wrap || wrap.dataset.ready) return;
  wrap.dataset.ready = "1";
  var mobile = window.matchMedia("(max-width: 700px)").matches;
  var nav = document.createElement("nav");
  nav.className = "section-nav";
  var used = {{}};
  wrap.querySelectorAll("section").forEach(function (section) {{
    var h2 = section.querySelector(":scope > h2");
    if (!h2) return;
    var label = h2.textContent.trim();
    var slug = label.toLowerCase().normalize("NFD").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "sezione";
    while (used[slug]) slug += "-x";
    used[slug] = true;
    section.id = slug;
    section.classList.add("collapsible");
    if (mobile && !section.hasAttribute("data-open")) section.classList.add("collapsed");
    h2.addEventListener("click", function () {{ section.classList.toggle("collapsed"); }});
    var link = document.createElement("a");
    link.href = "#" + slug;
    link.textContent = label;
    link.addEventListener("click", function (event) {{
      event.preventDefault();
      section.classList.remove("collapsed");
      section.scrollIntoView({{ behavior: "smooth", block: "start" }});
    }});
    nav.appendChild(link);
  }});
  var header = wrap.querySelector("header");
  if (header) header.after(nav);
  initInvest();
  var sector = document.getElementById("quality-sector");
  if (sector) sector.addEventListener("change", function () {{
    document.querySelectorAll(".quality-table tbody tr[data-sector]").forEach(function (tr, i) {{
      tr.hidden = sector.value !== "" && tr.dataset.sector !== sector.value;
    }});
  }});
  var top = document.createElement("button");
  top.className = "to-top";
  top.type = "button";
  top.setAttribute("aria-label", "Torna su");
  top.textContent = "↑";
  top.addEventListener("click", function () {{ window.scrollTo({{ top: 0, behavior: "smooth" }}); }});
  document.body.appendChild(top);
  window.addEventListener("scroll", function () {{ top.classList.toggle("visible", window.scrollY > 600); }}, {{ passive: true }});
}};
if (!document.getElementById("lock-screen")) window.initReport();
</script>
</body>
</html>"""


# ----------------------------------------------------------------------
# MAIN
# ----------------------------------------------------------------------

def parse_args():
    parser = argparse.ArgumentParser(
        description="Genera DisciplinedCapital (indici, materie prime, digital asset, notizie, Giganti)."
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="non aprire automaticamente il report nel browser",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    print("DisciplinedCapital")
    print("-" * 40)

    print("[1/11] Scarico indici di mercato, materie prime e digital asset...")
    indices = fetch_quotes(INDICES)
    commodities = fetch_quotes(COMMODITIES)
    digital_assets = fetch_quotes(DIGITAL_ASSETS)
    currencies = fetch_quotes(forex.PAIRS)
    ok_indices = sum(1 for i in indices if not i["error"])
    ok_commodities = sum(1 for c in commodities if not c["error"])
    ok_digital_assets = sum(1 for d in digital_assets if not d["error"])
    print(
        f"      {ok_indices}/{len(indices)} indici, {ok_commodities}/{len(commodities)} materie prime, "
        f"{ok_digital_assets}/{len(digital_assets)} digital asset aggiornati"
    )

    print("[2/11] Scarico notizie (feed RSS)...")
    news_raw = fetch_news()
    total_raw = sum(len(items) for items in news_raw.values())
    for category, items in news_raw.items():
        print(f"      {category}: {len(items)} notizie")

    print("[3/11] Calendario economico (Forex Factory, riserva Myfxbook; solo impatto alto)...")
    scraped_items, calendar_ok = fetch_scraped_news()
    if scraped_items:
        news_raw.setdefault(SCRAPED_NEWS_CATEGORY, []).extend(scraped_items)
    total_raw += len(scraped_items)
    print(f"      {len(scraped_items)} eventi ad alto impatto")

    print("[4/11] Deduplico, calcolo rilevanza e sentiment...")
    news, high_priority = process_news(news_raw)
    total_news = sum(len(items) for items in news.values())
    duplicates_removed = total_raw - total_news
    print(f"      {total_news} notizie uniche ({duplicates_removed} duplicati rimossi)")
    print(f"      {len(high_priority)} notizie ad alta priorità")

    print("[5/11] Giganti: scraping e riassunto operativo...")
    bank_reports = build_bank_reports()
    print(f"      {len(bank_reports)}/{len(BANK_SOURCES)} banche disponibili")

    print("[6/11] Knowledge base: scraping nuovi PDF dei Giganti...")
    kb_summary = knowledge_base.ingest_new_reports(BANK_SOURCES)
    total_new_docs = sum(kb_summary.values())
    search_index = knowledge_base.build_search_index()
    print(f"      {total_new_docs} nuovi documenti aggiunti, {len(search_index)} nell'indice di ricerca")

    print("[7/11] Analisi strutturata dei PDF...")
    analyzed = bank_views.analyze_pending_documents()
    view_rows = bank_views.export_views_csv()
    consensus = bank_views.build_consensus()
    print(f"      {analyzed} documenti analizzati, {view_rows} view nello storico")

    print("[8/11] Storico prezzi e indicatori di rischio...")
    tracked = {**INDICES, **COMMODITIES, **DIGITAL_ASSETS, **RISK_INDICATORS, **PORTFOLIO_INSTRUMENTS,
               **forex.PAIRS, **growth_screener.tracked_companies()}
    # lo stesso ticker sotto due nomi (EUR/USD) verrebbe scaricato e scritto due volte in parallelo
    # i titoli segnalati dall'assistente servono per misurare com'è andata ogni idea
    tracked.update({f"idea {t}": t for t in ideas.logged_tickers()})
    tracked = {name: ticker for ticker, name in {t: n for n, t in tracked.items()}.items()}
    saved_tickers = market_history.update_price_history(tracked)
    print(f"      {saved_tickers}/{len(tracked)} ticker aggiornati")
    volatility_rows = volatility.forecast_all(tracked)
    print(f"      movimento atteso per {len(volatility_rows)} strumenti")
    try:
        regime_state = regime.current()
    except Exception as exc:
        print(f"⚠️  regime di mercato non calcolato ({exc})")
        regime_state = None
    if regime_state:
        print(f"      regime {regime_state['regime']} ({regime_state['alarms']}/{regime_state['available']} allarmi)")
        try:
            regime_state["hmm"] = model_lab.hmm_today()
            print(f"      seconda opinione HMM: {regime_state['hmm']['state']} "
                  f"({regime_state['hmm']['turbulent']:.0%} di probabilità di fase agitata)")
        except Exception as exc:
            print(f"⚠️  seconda opinione HMM non calcolata ({exc})")

    companies = list(growth_screener.tracked_companies().values())
    earnings_found = events.update_earnings(companies)
    print(f"      date dei conti per {earnings_found}/{len(companies)} aziende")

    print("[9/11] Aziende in forte crescita...")
    documents = [d for d in knowledge_base.load_all_documents() if d.get("bank") not in bank_views.SKIP_ANALYSIS_BANKS]
    growth_rows = growth_screener.screen_companies(consensus["themes"], documents)
    growth_screener.save_snapshot(growth_rows)
    print(f"      {len(growth_rows)} aziende valutate, {sum(1 for r in growth_rows if r['strong_growth'])} in forte crescita")

    print("[10/11] Portafoglio virtuale...")
    paper_summary = paper_portfolio.update_portfolio(growth_rows)
    paper_alternatives = [summary for variant in paper_portfolio.VARIANTS if variant != "principale"
                          if (summary := paper_portfolio.update_portfolio(growth_rows, variant))]
    if paper_summary:
        print(f"      valore {paper_summary['value']:.2f} €, confronto {paper_summary['benchmark']:.2f} €")
    print(f"      prova con denaro fittizio iniziata il {trial.start_date()}")
    risk, stress, held = None, [], set()
    if paper_summary:
        held = {p["ticker"] for p in paper_summary["positions"]}
        positions = {p["ticker"]: p["value"] for p in paper_summary["positions"]}
        try:
            risk = portfolio_risk.portfolio_risk(positions, paper_summary["cash"])
            stress = portfolio_risk.stress_tests(positions, paper_summary["cash"])
        except Exception as exc:
            print(f"⚠️  rischio del portafoglio non calcolato ({exc})")
    if risk:
        print(f"      giornata brutta −{risk['bad_day_eur']:.0f} €, mese brutto −{risk['bad_month_eur']:.0f} €")
    upcoming_earnings, upcoming_macro = events.upcoming_earnings(), events.upcoming_macro()
    risk_html = render_risk_section(risk, stress, upcoming_earnings, upcoming_macro, held)
    summary_html = render_summary_section(regime_state, paper_summary, risk, upcoming_macro, upcoming_earnings, held)
    # per ultime le ~600 aziende di qualità: se Yahoo rallenta per le troppe richieste, il
    # resto del report ha già tutti i suoi dati
    quality_rows = []
    try:
        quality_rows = quality.update()
        levels = {level: sum(r["quality_level"] == level for r in quality_rows) for level in ("alta", "buona")}
        print(f"      aziende di qualità: {levels['alta']} alta, {levels['buona']} buona su {len(quality_rows)}")
    except Exception as exc:
        print(f"⚠️  aziende di qualità non aggiornate ({type(exc).__name__}: {exc})")
    invest_html = quality_html = ""
    try:
        new_ideas = ideas.daily_ideas()
        print(f"      idee nuove di oggi: {len(new_ideas)}")
        invest_html = render_invest_section(regime_state)
        quality_html = render_quality_section(quality_rows or quality.latest())
    except Exception as exc:
        print(f"⚠️  idee e pagina «Dove investire» non calcolate ({type(exc).__name__}: {exc})")

    system_status = build_system_status(
        indices + commodities + digital_assets + currencies, total_news, (len(scraped_items), calendar_ok), high_priority, bank_reports,
        bank_views.count_pending_documents(), saved_tickers, len(tracked), growth_rows, paper_summary,
        volatility_rows, regime_state, risk, earnings_found, len(companies),
    )

    print("[11/11] Genero report e storico...")
    if SITE_PASSWORD:
        print("      🔒 Report protetto da password (SITE_PASSWORD impostata)")
    else:
        print("      ⚠️  SITE_PASSWORD non impostata: il report NON è protetto da password")
    html_output = render_html(
        indices, commodities, digital_assets, news, high_priority, bank_reports, search_index, consensus,
        growth_rows, paper_summary, system_status, volatility_rows, regime_state, risk_html, paper_alternatives,
        currencies, summary_html, invest_html, quality_html,
    )
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.write_text(html_output, encoding="utf-8")
    txt_file, json_file = save_history(
        indices, commodities, digital_assets, news, high_priority, bank_reports, system_status
    )

    print("-" * 40)
    print(f"Report:  {OUTPUT_FILE}")
    print(f"Storico: {txt_file}")
    print(f"         {json_file}")
    print(
        f"Totale:  {ok_indices} indici, {ok_commodities} materie prime, {ok_digital_assets} digital asset, "
        f"{total_news} notizie ({len(high_priority)} alta priorità), {len(bank_reports)} Giganti"
    )

    if not args.no_browser:
        webbrowser.open(f"file://{OUTPUT_FILE.resolve()}")


if __name__ == "__main__":
    try:
        main()
    except requests.exceptions.RequestException:
        print("Errore di rete: controlla la connessione a Internet e riprova.", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("\nInterrotto dall'utente.", file=sys.stderr)
        sys.exit(1)
