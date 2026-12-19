#!/usr/bin/env python3
"""
Percorso didattico (punto 5.7): lezioni brevi sui concetti che il tutor usa, in un
ordine pensato per chi inizia. Una lezione diventa "consigliata per te" quando le tue
operazioni mostrano l'errore o l'avviso che spiega, e ne riporta gli esempi dal diario.
Le lezioni lette si salvano in journal/lessons.json dello storico.
"""

from __future__ import annotations

import datetime
import json

import journal

READ_FILE = journal.DATA_DIR / "journal" / "lessons.json"

# triggers: errori di journal.mistakes oppure parole presenti nei motivi del semaforo
LESSONS = [
    {
        "id": "rischio", "title": "Quanto rischiare su ogni operazione", "minutes": 3,
        "triggers": ["importo oltre il massimo consigliato", "oltre il limite di"],
        "body": """Il segreto di chi resta sul mercato a lungo non è indovinare, è **non perdere troppo quando sbaglia**.

La regola del tuo profilo è semplice: se scatta lo stop, perdi al massimo l'**1% del patrimonio**. Con 1.000 € sono 10 €.

Da qui si ricava l'importo: se lo stop è al 5% sotto il prezzo, puoi investire 10 € / 5% = 200 €. Se lo stop è al 10%, solo 100 €. Più lo stop è lontano, più l'importo è piccolo, e il rischio resta lo stesso.

Perché funziona: anche 10 errori di fila costano circa il 10%, da cui si recupera. Chi rischia il 10% a operazione, dopo 10 errori ha perso più della metà.

**Da ricordare:** prima decidi lo stop, poi l'importo. Mai il contrario.""",
    },
    {
        "id": "stop", "title": "Lo stop: dove metterlo e perché rispettarlo", "minutes": 4,
        "triggers": ["stop non rispettato", "normale rumore"],
        "body": """Lo **stop** è il prezzo a cui esci se l'idea si è rivelata sbagliata. Si decide prima di comprare, a mente fredda.

Due errori opposti:
- **Stop troppo vicino:** ogni titolo oscilla di un certo "rumore" normale. Se lo stop sta dentro quel rumore, scatta per caso anche quando l'idea era giusta. Il tutor ti propone uno stop fuori dal movimento tipico del tuo orizzonte: un giorno per il breve, una settimana per il medio, un mese per il lungo.
- **Stop spostato o ignorato:** il prezzo arriva allo stop e speri che risalga. È l'errore che trasforma piccole perdite in grandi perdite.

**Da ricordare:** uno stop si può allargare solo prima di comprare, riducendo l'importo. Dopo, si rispetta.""",
    },
    {
        "id": "rapporto", "title": "Guadagno potenziale e rischio", "minutes": 3,
        "triggers": ["senza obiettivo", "volte il rischio", "Manca l'obiettivo"],
        "body": """Ogni operazione ha un **rischio** (dall'ingresso allo stop) e un **guadagno potenziale** (dall'ingresso all'obiettivo). Il rapporto tra i due si misura in **R**: 1 R è quanto perdi se scatta lo stop.

Il tuo profilo chiede almeno **2 R di guadagno per 1 R di rischio**. Il motivo è matematico: con un rapporto di 2, ti basta avere ragione una volta su tre per non perdere.

- 3 vinte su 10: 3 × 2 − 7 × 1 = **−1 R**
- 4 vinte su 10: 4 × 2 − 6 × 1 = **+2 R**

Senza obiettivo non sai se l'operazione vale il rischio, ed è facile uscire troppo presto o troppo tardi.

**Da ricordare:** scrivi sempre l'obiettivo. Se per raggiungere 2 R serve un prezzo irrealistico, l'operazione non vale.""",
    },
    {
        "id": "trend", "title": "Comprare con il trend o contro", "minutes": 3,
        "triggers": ["contro il trend"],
        "body": """La **media a 200 giorni** è il prezzo medio degli ultimi circa 10 mesi. Se il prezzo sta sopra, il trend di lungo periodo è al rialzo; sotto, al ribasso.

Comprare sotto la media vuol dire scommettere che la discesa sia finita. A volte è vero, ma statisticamente è più difficile: nei nostri test, le regole che comprano solo sopra la media hanno avuto cali molto più piccoli.

Non è un divieto. Il semaforo te lo segnala perché, se compri contro il trend, è meglio farlo con importi più piccoli e con un motivo chiaro.

**Da ricordare:** «è sceso tanto, quindi è a sconto» non è un motivo. Un titolo sceso del 50% può scendere di un altro 50%.""",
    },
    {
        "id": "volatilita", "title": "Il movimento atteso", "minutes": 3,
        "triggers": ["più agitato"],
        "body": """Non si può prevedere se un prezzo salirà o scenderà, ma si può prevedere **quanto si muoverà**. I periodi agitati tendono a durare, e così quelli calmi.

Il tutor calcola ogni giorno il **movimento atteso** con un modello chiamato GARCH: in circa 2 casi su 3 il prezzo resta entro quel valore. Lo trovi nel report e nella scheda operazione.

Come usarlo:
- per mettere lo stop fuori dal rumore normale;
- per scegliere l'importo: su un titolo molto agitato, l'importo deve essere più piccolo per rischiare la stessa cifra;
- per non spaventarti: un −3% in un giorno su un titolo che si muove del 4% al giorno è normale.

**Da ricordare:** quando un titolo è «agitato», le sorprese sono più grandi in entrambe le direzioni.""",
    },
    {
        "id": "regime", "title": "Il regime di mercato", "minutes": 3,
        "triggers": ["risk-off"],
        "body": """Il **regime** misura quanto è teso il mercato nel suo insieme, con 7 segnali: trend dell'S&P 500, paura (VIX), credito, tassi, dollaro, rame e oro.

Dal 2008, nei periodi **risk-off** le oscillazioni del mese successivo sono state più del doppio e i mesi sotto il −5% tre volte più frequenti. Il rendimento medio però non è stato peggiore: dopo le paure arrivano spesso i rimbalzi.

Per questo il regime serve a **ridurre gli importi**, non a vendere tutto. Il portafoglio virtuale riduce la parte azionaria del nucleo al 75% in neutrale e al 50% in risk-off: dal 2005 il calo massimo è sceso dal 30% al 21% con lo stesso rendimento.

**Da ricordare:** in risk-off fai meno, più piccolo, e rispetta gli stop.""",
    },
    {
        "id": "costi", "title": "Commissioni: il costo nascosto", "minutes": 3,
        "triggers": ["commissioni"],
        "body": """Con un capitale piccolo, le commissioni pesano più di quanto sembri. Con un broker economico un ordine costa da 1 a qualche euro.

Su un acquisto da 40 € paghi 1 € per comprare e 1 € per vendere: il **5%** se ne va prima ancora di iniziare. Su 400 € è lo 0,5%.

Nei nostri test:
- le operazioni a una settimana su azioni con 100 € perdevano quasi sempre, solo per le commissioni;
- la rotazione mensile delle aziende rendeva l'1,9% l'anno, che diventava l'11,6% solo tenendo i titoli più a lungo.

**Da ricordare:** usa il piano di accumulo gratuito per gli ETF, fai poche operazioni e non troppo piccole.""",
    },
    {
        "id": "emozioni", "title": "Emozioni e decisioni", "minutes": 4,
        "triggers": ["entrata da"],
        "body": """Le decisioni peggiori nascono da quattro stati d'animo:
- **euforia**, dopo una serie di guadagni: ti senti invincibile e aumenti gli importi;
- **ansia**, quando il mercato scende: vendi tutto nel momento peggiore;
- **frustrazione**, dopo una perdita: vuoi «recuperare subito» con un'operazione più grande;
- **noia**: operi solo per fare qualcosa.

Per questo il diario ti chiede come ti senti. Dopo qualche decina di operazioni, la revisione ti mostrerà se le operazioni fatte da ansioso o euforico vanno peggio delle altre.

**Da ricordare:** se l'emozione è forte, salva l'idea e decidi domani. Il mercato ci sarà ancora.""",
    },
    {
        "id": "uscite", "title": "Lasciar correre i guadagni", "minutes": 3,
        "triggers": ["guadagno preso troppo presto"],
        "body": """Un errore molto comune: si chiudono subito le operazioni in guadagno, per paura di perderlo, e si tengono a lungo quelle in perdita, sperando che risalgano. Il risultato è che si guadagna poco e si perde tanto.

Il tuo piano prevede un rapporto di 2: per funzionare, le operazioni vincenti devono arrivare vicino all'obiettivo. Se esci sempre a +0,3 R, anche avendo ragione spesso il risultato totale è negativo, soprattutto dopo le commissioni.

Puoi uscire prima dell'obiettivo, ma per un motivo scritto in anticipo nell'invalidazione, non per paura.

**Da ricordare:** decidi le uscite prima di entrare. Poi lascia lavorare il piano.""",
    },
    {
        "id": "eventi", "title": "Conti trimestrali e dati macro", "minutes": 3,
        "triggers": ["conti trimestrali", "dati macro"],
        "body": """Alcuni giorni sono diversi dagli altri.

- **Conti trimestrali:** quattro volte l'anno ogni azienda pubblica i risultati. Quel giorno il titolo può aprire con un salto del 10-20%, **saltando lo stop**: se lo stop è a −5% e il titolo apre a −15%, esci a −15%.
- **Dati macro:** inflazione, lavoro e tassi negli USA e nell'area euro muovono tutto il mercato, soprattutto nelle ore dell'uscita.

Il tutor te li segnala nel report, nella pagina Oggi e nel semaforo.

**Da ricordare:** prima dei conti, o non entri o entri con un importo pensato per un salto più grande dello stop.""",
    },
    {
        "id": "tasse", "title": "Tasse, zainetto e bollo", "minutes": 4,
        "triggers": [],
        "body": """In regime amministrato la banca paga le tasse per te, ma conviene sapere come funzionano.

- **26%** sui guadagni da azioni, ETF ed ETC; **12,5%** sugli ETF di titoli di Stato; **33%** sulle crypto.
- Le **perdite** vanno nello «zainetto» e si possono usare per 4 anni per pagare meno tasse sui guadagni. Attenzione: i guadagni degli ETF non possono usare lo zainetto.
- **Bollo:** 0,2% l'anno sul valore del deposito.

La conseguenza più importante: ogni vendita in guadagno fa pagare subito le tasse. Nei nostri test le strategie che comprano e vendono spesso perdevano molto di più dopo le tasse.

**Da ricordare:** comprare e tenere rimanda le tasse, e quei soldi continuano a lavorare per te.""",
    },
    {
        "id": "diversificazione", "title": "Diversificare davvero", "minutes": 3,
        "triggers": ["si muovono quasi insieme", "porta il"],
        "body": """Avere 5 titoli non vuol dire essere diversificati. Se sono tutti titoli tecnologici americani, nei giorni brutti scendono insieme: sono in pratica una sola scommessa.

Il tutor misura due cose nel rischio del portafoglio:
- la **quota di rischio** di ogni posizione: una posizione piccola ma molto agitata può pesare più di una grande e tranquilla;
- i **gruppi** di posizioni che si muovono insieme.

Il nucleo del tuo portafoglio unisce azioni di tutto il mondo, titoli di Stato e oro proprio perché si muovono in modo diverso.

**Da ricordare:** chiediti sempre «cosa succede a tutto il portafoglio se questo va male?».""",
    },
    {
        "id": "leva", "title": "Leva e CFD: perché il tutor è prudente", "minutes": 3,
        "triggers": [],
        "body": """La **leva** ti fa muovere più soldi di quelli che hai: con leva 10, 100 € muovono una posizione da 1.000 €. Guadagni e perdite si moltiplicano per 10: un movimento del −10% azzera il conto.

I **CFD** sono il modo con cui i privati usano la leva su valute, indici e materie prime. Secondo l'ESMA, l'autorità europea, il 74-89% dei conti di privati in CFD perde denaro.

Nei nostri test sulle valute, nessuna regola semplice ha guadagnato al netto dei costi dei CFD dal 2005, e con leva 10 tutte avrebbero azzerato il conto.

**Da ricordare:** la leva non migliora una strategia, ingrandisce i suoi errori.""",
    },
]


def _read_state() -> dict:
    return json.loads(READ_FILE.read_text(encoding="utf-8")) if READ_FILE.exists() else {}


def mark_read(lesson_id: str) -> None:
    state = _read_state()
    state[lesson_id] = datetime.date.today().isoformat()
    READ_FILE.parent.mkdir(parents=True, exist_ok=True)
    READ_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def _examples(lesson: dict, trades: list[dict]) -> list[dict]:
    """Operazioni del diario che hanno mostrato l'errore o l'avviso della lezione."""
    found = []
    for trade in trades:
        signals = (trade.get("mistakes") or journal.mistakes(trade)) + trade.get("light_reasons", [])
        if any(trigger.lower() in signal.lower() for trigger in lesson["triggers"] for signal in signals):
            found.append(trade)
    return found


def path() -> list[dict]:
    """Le lezioni in ordine, con lette, consigliate ed esempi dalle tue operazioni."""
    trades = journal.list_trades()
    state = _read_state()
    return [{**lesson, "read": state.get(lesson["id"]), "examples": _examples(lesson, trades)} for lesson in LESSONS]


def get(lesson_id: str) -> dict | None:
    return next((lesson for lesson in path() if lesson["id"] == lesson_id), None)
