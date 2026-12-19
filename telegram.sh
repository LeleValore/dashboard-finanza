#!/usr/bin/env bash
# Collega il bot Telegram del tutor (punto 5.5). Il token sta solo in .env: questo
# script non lo stampa mai e lo passa a GitHub attraverso lo standard input.
#
# Uso:
#   ./telegram.sh collega   # trova la chat, manda un messaggio di prova, carica i segreti su GitHub
#   ./telegram.sh prova     # manda solo un messaggio di prova
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

if [ -x "$HOME/.venvs/dashboard-finanza/bin/python" ]; then
  PYTHON="$HOME/.venvs/dashboard-finanza/bin/python"
elif [ -x .venv/bin/python ]; then
  PYTHON=.venv/bin/python
else
  PYTHON=python3
fi

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Ho creato il file .env: aprilo, incolla il token dopo TELEGRAM_BOT_TOKEN= e rilancia." >&2
  exit 1
fi
set -a; source .env; set +a

if [ -z "${TELEGRAM_BOT_TOKEN:-}" ]; then
  echo "Nel file .env manca il token: incollalo dopo TELEGRAM_BOT_TOKEN= (senza spazi né virgolette) e rilancia." >&2
  exit 1
fi

case "${1:-}" in
  collega)
    output=$("$PYTHON" alerts.py --trova-chat)
    found=$(echo "$output" | grep '^TELEGRAM_CHAT_ID=' || true)
    if [ -z "$found" ]; then
      echo "$output" >&2
      exit 1
    fi
    if [ "$(echo "$found" | wc -l | tr -d ' ')" -gt 1 ]; then
      groups=$(echo "$found" | grep "(gruppo" || true)
      if [ "$(echo "$groups" | grep -c . || true)" -eq 1 ]; then
        found="$groups"   # c'è un solo gruppo: gli avvisi vanno lì
      else
        echo "Il bot ha ricevuto messaggi da più chat:" >&2
        echo "$found" >&2
        echo "Copia nel file .env la riga della chat giusta e lancia ./telegram.sh prova" >&2
        exit 1
      fi
    fi
    chat_id=$(echo "$found" | sed -E 's/^TELEGRAM_CHAT_ID=([-0-9]+).*/\1/')
    if grep -q '^TELEGRAM_CHAT_ID=' .env; then
      sed -i '' -E "s/^TELEGRAM_CHAT_ID=.*/TELEGRAM_CHAT_ID=${chat_id}/" .env
    else
      echo "TELEGRAM_CHAT_ID=${chat_id}" >> .env
    fi
    export TELEGRAM_CHAT_ID="$chat_id"
    echo "Chat trovata e salvata in .env: $(echo "$found" | sed -E "s/^[^(]*//")"
    result=$("$PYTHON" alerts.py --prova)
    if [ "$result" != "inviato" ]; then
      echo "Il messaggio di prova non è partito: controlla di aver copiato tutto il token." >&2
      exit 1
    fi
    echo "Messaggio di prova inviato: guarda Telegram."
    if command -v gh >/dev/null 2>&1; then
      printf %s "$TELEGRAM_BOT_TOKEN" | gh secret set TELEGRAM_BOT_TOKEN
      printf %s "$TELEGRAM_CHAT_ID" | gh secret set TELEGRAM_CHAT_ID
      echo "Segreti caricati su GitHub: da ora gli avvisi arrivano anche a Mac spento."
    else
      echo "Manca il comando gh: carica i due segreti a mano su GitHub (Settings > Secrets and variables > Actions)."
    fi
    ;;
  prova)
    "$PYTHON" alerts.py --prova
    ;;
  *)
    echo "Uso: ./telegram.sh collega | prova" >&2
    exit 1
    ;;
esac
