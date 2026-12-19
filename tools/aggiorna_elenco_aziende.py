#!/usr/bin/env python3
"""
Rigenera universe.csv: le aziende controllate da quality.py, cioè S&P 500, Euro Stoxx 50
e FTSE MIB, dalle pagine di Wikipedia. L'elenco cambia poche volte l'anno: si lancia a
mano ogni tanto e si salva nel repository, così il report di ogni giorno non dipende da
Wikipedia.

Uso:
    python3 tools/aggiorna_elenco_aziende.py
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pandas as pd
import requests

OUT = Path(__file__).resolve().parent.parent / "universe.csv"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; research-script)"}
SOURCES = {
    "S&P 500": ("List_of_S%26P_500_companies", "Symbol", "Security"),
    "Euro Stoxx 50": ("EURO_STOXX_50", "Ticker", "Name"),
    "FTSE MIB": ("FTSE_MIB", "Ticker", "Company"),
}


def _table(page: str, ticker_col: str) -> pd.DataFrame:
    html = requests.get(f"https://en.wikipedia.org/wiki/{page}", headers=HEADERS, timeout=30).text
    return next(t for t in pd.read_html(io.StringIO(html)) if ticker_col in t.columns and len(t) >= 30)


def main() -> None:
    rows: dict[str, dict] = {}
    for index, (page, ticker_col, name_col) in SOURCES.items():
        table = _table(page, ticker_col)
        for _, row in table.iterrows():
            ticker = str(row[ticker_col]).strip()
            if index == "S&P 500":
                ticker = ticker.replace(".", "-")  # BRK.B su Yahoo è BRK-B
            rows.setdefault(ticker, {"ticker": ticker, "name": str(row[name_col]).strip(), "index": index})
        print(f"{index}: {len(table)} aziende")
    with OUT.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["ticker", "name", "index"])
        writer.writeheader()
        writer.writerows(sorted(rows.values(), key=lambda r: (r["index"], r["ticker"])))
    print(f"Salvate {len(rows)} aziende in {OUT.name}")


if __name__ == "__main__":
    main()
