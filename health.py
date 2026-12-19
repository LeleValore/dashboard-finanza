#!/usr/bin/env python3
"""
Controllo di salute del sistema (punto 9.1): verifica che dati e modelli siano
aggiornati e funzionanti, così un guasto non passa inosservato per giorni.

- ogni mattina, dopo il report, GitHub Actions lo lancia con --rigido: se un controllo
  importante fallisce il job diventa rosso e GitHub manda un'email;
- ogni ora alerts.py manda i problemi su Telegram, una volta al giorno per problema.
  Così anche se il report del mattino non parte proprio, l'avviso arriva lo stesso.

Uso:
    python3 health.py            # stampa lo stato
    python3 health.py --rigido   # esce con errore se un controllo importante fallisce
"""

from __future__ import annotations

import argparse
import csv
import datetime
import json
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).parent)

# giorni di borsa (lun-ven) o di calendario oltre i quali un dato è vecchio
MAX_MARKET_DAYS = 2
MAX_CALENDAR_DAYS = 1
MAX_CRYPTO_DAYS = 2
MAX_MODEL_LAB_DAYS = 40
# il report di oggi deve esserci entro quest'ora italiana
REPORT_DEADLINE_HOUR = 10


def _today() -> datetime.date:
    return datetime.date.today()


def _rome_now() -> datetime.datetime:
    return datetime.datetime.now(ZoneInfo("Europe/Rome"))


def report_today_check() -> dict:
    """Dalle 10 il report di oggi deve esserci: GitHub a volte ritarda o salta le esecuzioni."""
    now = _rome_now()
    report = _last_dated_file(DATA_DIR / "days", "*.json")
    if now.hour < REPORT_DEADLINE_HOUR:
        return {"name": "Report di oggi", "ok": True, "critical": True,
                "detail": f"atteso entro le {REPORT_DEADLINE_HOUR}:00"}
    ok = report is not None and report >= now.date()
    return {"name": "Report di oggi", "ok": ok, "critical": True,
            "detail": "arrivato" if ok else f"non ancora arrivato alle {now:%H:%M}: lancialo a mano da GitHub Actions"}


def _market_age(date: datetime.date) -> int:
    """Giorni di borsa passati da date a oggi (festività ignorate)."""
    return int(np.busday_count(date, _today()))


def _last_csv_date(path: Path, column: str) -> datetime.date | None:
    if not path.exists():
        return None
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return datetime.date.fromisoformat(rows[-1][column][:10]) if rows else None


def _last_dated_file(folder: Path, pattern: str) -> datetime.date | None:
    dates = []
    for path in folder.glob(pattern):
        try:
            dates.append(datetime.date.fromisoformat(path.stem))
        except ValueError:
            continue
    return max(dates) if dates else None


def _check(name: str, date: datetime.date | None, age: int | None, limit: int, unit: str,
           critical: bool) -> dict:
    if date is None:
        return {"name": name, "ok": False, "critical": critical, "detail": "nessun dato trovato"}
    ok = age <= limit
    detail = f"ultimo dato del {date:%d/%m}" + ("" if ok else f", {age} {unit} fa (limite {limit})")
    return {"name": name, "ok": ok, "critical": critical, "detail": detail}


def freshness_checks() -> list[dict]:
    spy = _last_csv_date(DATA_DIR / "prices" / "SPY.csv", "Date")
    btc = _last_csv_date(DATA_DIR / "prices" / "BTC-USD.csv", "Date")
    regime_date = _last_csv_date(DATA_DIR / "regime" / "history.csv", "date")
    report = _last_dated_file(DATA_DIR / "days", "*.json")
    vol = _last_dated_file(DATA_DIR / "volatility", "*.csv")
    paper = _last_csv_date(DATA_DIR / "paper" / "history.csv", "date")
    days = lambda d: (_today() - d).days if d else None  # noqa: E731
    market = lambda d: _market_age(d) if d else None  # noqa: E731
    return [
        report_today_check(),
        _check("Report del mattino", report, days(report), MAX_CALENDAR_DAYS, "giorni", True),
        _check("Prezzi di borsa (S&P 500)", spy, market(spy), MAX_MARKET_DAYS, "giorni di borsa", True),
        _check("Prezzi crypto (BTC)", btc, days(btc), MAX_CRYPTO_DAYS, "giorni", True),
        _check("Regime di mercato", regime_date, market(regime_date), MAX_MARKET_DAYS, "giorni di borsa", True),
        _check("Movimento atteso (GARCH)", vol, days(vol), MAX_CALENDAR_DAYS, "giorni", True),
        _check("Portafoglio virtuale", paper, days(paper), MAX_CALENDAR_DAYS, "giorni", True),
    ]


def report_component_checks() -> list[dict]:
    """Le parti che il report stesso ha segnato in errore nell'ultimo giorno."""
    files = sorted((DATA_DIR / "days").glob("*.json"))
    if not files:
        return []
    status = json.loads(files[-1].read_text(encoding="utf-8")).get("system_status", [])
    broken = [s["name"] for s in status if s.get("status") == "error"]
    return [{"name": "Componenti del report", "ok": not broken, "critical": False,
             "detail": "tutti funzionanti" if not broken else "in errore: " + ", ".join(broken)}]


def model_lab_checks() -> list[dict]:
    """Il confronto mensile tra modelli è recente? Qualche sfidante batte quello in uso?"""
    path = DATA_DIR / "model_lab" / "verdict.json"
    if not path.exists():
        return [{"name": "Confronto tra modelli", "ok": False, "critical": False, "detail": "mai eseguito"}]
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):  # formato vecchio, senza data
        data = {"date": None, "verdicts": data}
    checks = []
    if data["date"]:
        date = datetime.date.fromisoformat(data["date"])
        checks.append(_check("Confronto tra modelli", date, (_today() - date).days, MAX_MODEL_LAB_DAYS,
                             "giorni", False))
    # sul solo nucleo i candidati pareggiano per rumore: conta il portafoglio vero e le altre parti
    promoted = [f"{v['modello']} ({v['blocco']})" for v in data["verdicts"]
                if v.get("promosso") and v["blocco"] != "Nucleo"]
    checks.append({"name": "Modelli sfidanti", "ok": not promoted, "critical": False,
                   "detail": "nessuno batte quelli in uso" if not promoted else
                   "da valutare, battono il modello in uso: " + ", ".join(promoted)})
    return checks


def run_checks() -> list[dict]:
    return freshness_checks() + report_component_checks() + model_lab_checks()


def problems(checks: list[dict] | None = None) -> list[dict]:
    return [c for c in (run_checks() if checks is None else checks) if not c["ok"]]


def main() -> None:
    parser = argparse.ArgumentParser(description="Controllo di salute di dati e modelli.")
    parser.add_argument("--rigido", action="store_true", help="esce con errore se un controllo importante fallisce")
    args = parser.parse_args()
    checks = run_checks()
    for check in checks:
        mark = "✅" if check["ok"] else ("🔴" if check["critical"] else "🟡")
        print(f"{mark} {check['name']}: {check['detail']}")
    if args.rigido and any(c["critical"] and not c["ok"] for c in checks):
        sys.exit("Controlli importanti falliti: vedi sopra.")


if __name__ == "__main__":
    main()
