# Guida: collegare il bot Telegram del tutor

Tempo: circa 5 minuti. Ti servono Telegram sul telefono e il Mac con questo progetto.
Il token del bot è una password: va solo nel file `.env` sul Mac, mai in chat,
email o screenshot.

## 1. Crea il bot (sul telefono, in Telegram)

1. Cerca **@BotFather** (ha la spunta blu) e aprilo.
2. Premi **Avvia** oppure scrivi `/start`.
3. Scrivi `/newbot`.
4. Ti chiede il **nome** che vedrai in chat: per esempio `Tutor Capital`.
5. Ti chiede lo **username**: deve finire con `bot` ed essere unico, per esempio
   `tutor_capital_tuonome_bot`. Se è già preso, prova un'altra variante.
6. BotFather risponde con un messaggio che contiene il **token**, una riga del tipo
   `1234567890:AAH...`. Tienilo per il passo 3.

## 2. Scrivi al tuo bot

Nello stesso messaggio di BotFather c'è il link al bot (`t.me/...`). Aprilo e premi
**Avvia**. Serve perché un bot non può scriverti finché non gli scrivi tu per primo.

## 3. Metti il token nel file .env (sul Mac)

1. Apri il Terminale nella cartella del progetto:
   `cd ~/Desktop/dashboard-finanza`
2. Apri il file `.env`:
   `open -e .env`
3. Trova la riga `TELEGRAM_BOT_TOKEN=` e incolla il token subito dopo l'uguale, senza
   spazi né virgolette:
   `TELEGRAM_BOT_TOKEN=1234567890:AAH...`
4. Salva (⌘S) e chiudi.

Per passare il token dal telefono al Mac puoi usare Telegram Desktop o Telegram Web
(web.telegram.org) e copiarlo da lì.

## 4. Collega tutto con un comando

Nel Terminale:

    ./telegram.sh collega

Il comando:
- trova la tua chat e salva il suo numero in `.env`;
- ti manda un messaggio di prova: «✅ Il tutor è collegato»;
- carica token e numero della chat su GitHub come segreti, così gli avvisi arrivano
  anche a Mac spento.

Se dice «Nessun messaggio trovato», torna al passo 2 e premi Avvia nel bot.
Se dice «Telegram non risponde», il token è incompleto: ricopialo nel passo 3.

## Cosa riceverai

- **Ogni mattina**, dopo il report: regime di mercato, valore del portafoglio virtuale,
  operazioni aperte, dati macro e conti trimestrali in arrivo, cambi di regime.
- **Ogni ora nei giorni di borsa**: stop toccato, obiettivo raggiunto, prezzo vicino
  allo stop delle operazioni aperte nel diario.
- **Il primo del mese**: il riepilogo della prova con denaro fittizio.
- **Se qualcosa si rompe**: dati vecchi o modelli fermi (controllo di salute).

Ogni avviso arriva una volta sola. Il tutor avvisa e basta: gli ordini li inserisci sempre tu.

## Se il token finisce in mani sbagliate

In @BotFather scrivi `/revoke`, scegli il bot e ricevi un token nuovo. Rimettilo in
`.env` e rilancia `./telegram.sh collega`.
