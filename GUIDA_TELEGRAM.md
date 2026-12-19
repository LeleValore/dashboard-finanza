# Guida: l'assistente all'investimento nel tuo gruppo Telegram

Tempo: circa 10 minuti. Servono Telegram e il Mac con questo progetto.
Il token del bot è una password: va solo nel file `.env` sul Mac, mai in chat,
email o screenshot.

## 1. Crea il bot

1. In Telegram cerca **@BotFather** (ha la spunta blu) e aprilo.
2. Premi **Avvia** e scrivi `/newbot`.
3. Scegli il **nome** che vedrai nel gruppo, per esempio `Assistente Capital`.
4. Scegli lo **username**: deve finire con `bot`, per esempio `assistente_capital_tuonome_bot`.
5. BotFather risponde con il **token**, una riga del tipo `1234567890:AAH...`. Tienilo per il passo 3.

## 2. Mettilo nel gruppo

1. Apri il tuo gruppo, tocca il nome in alto, poi **Aggiungi membri**, cerca lo username
   del bot e aggiungilo.
2. Nel gruppo scrivi `/start@` seguito dallo username del bot, per esempio
   `/start@assistente_capital_tuonome_bot`.

Il bot deve solo scrivere nel gruppo: non serve farlo amministratore e non legge i
vostri messaggi.

## 3. Metti il token nel file .env (sul Mac)

1. Apri il Terminale nella cartella del progetto: `cd ~/Desktop/dashboard-finanza`
2. Apri il file: `open -e .env`
3. Incolla il token dopo `TELEGRAM_BOT_TOKEN=`, senza spazi né virgolette. Salva (⌘S).

Per passare il token dal telefono al Mac puoi usare web.telegram.org.

## 4. Collega tutto con un comando

    ./telegram.sh collega

Il comando trova il gruppo, ci manda «✅ Il tutor è collegato» e carica token e numero
del gruppo su GitHub. Da lì i messaggi arrivano anche a Mac spento.

Se dice «Nessun messaggio trovato», ripeti il passo 2. Se dice «Telegram non risponde»,
il token è incompleto: ricopialo nel passo 3.

## Cosa arriverà nel gruppo

- **👀 Da guardare**: un'azienda entra tra le 5 scelte dal piano (a inizio mese) o
  Bitcoin torna sopra la media a 200 giorni (controllo settimanale). Con il perché, un
  piano (prezzo, stop, obiettivo) e quanto metterci con 2.000 € o con 20.000 € in tutto.
- **🚪 Uscita**: un'idea precedente non rispetta più le regole del piano.
- **🗓️ Piano del mese**: come dividere 500 €, 5.000 € o 50.000 €. Per qualsiasi
  altra cifra c'è la sezione «Dove investire» del report.
- **Ogni mattina**: un breve riepilogo, cambi di regime di mercato, dati macro e conti
  trimestrali in arrivo.
- **Il primo del mese**: come sono andate le segnalazioni passate.
- **Se qualcosa si rompe**: dati vecchi o modelli fermi.

Ogni messaggio arriva una volta sola. L'assistente segnala e spiega: non tocca i tuoi
soldi e non inserisce ordini. Le idee vengono da regole con un vantaggio piccolo nei
test, non da previsioni sicure: ogni segnalazione viene registrata e misurata, così
nel tempo si vede se aiuta davvero.

## Se il token finisce in mani sbagliate

In @BotFather scrivi `/revoke`, scegli il bot e ricevi un token nuovo. Rimettilo in
`.env` e rilancia `./telegram.sh collega`.
