# Tutor Trader: roadmap del prodotto

Un tutor personale che analizza i mercati, propone operazioni con un piano preciso,
controlla le tue idee prima che tu le esegua e ti fa migliorare analizzando i risultati.
Le decisioni e gli ordini restano sempre tuoi. Il tutor non garantisce guadagni: il suo
compito è darti un vantaggio misurabile e impedirti gli errori che costano di più.

**Come si usa:** lavoriamo un punto alla volta, in ordine. Un punto si spunta solo quando
funziona ed è stato verificato. Una fase si chiude solo se supera il suo controllo.

## A che punto siamo (19/12/2026)

**50 punti su 65.** Chiuse le fasi 0, 1, 2, 3, 4 e 6. Fase 5 a 7 su 8, fase 7 (prova con
denaro fittizio) in corso fino al 28/02/2027, fase 9 a 3 su 7.

| Fase | Stato |
|---|---|
| 0 Dati · 1 Regole · 2 Rischio · 3 Modelli · 4 Strategie · 6 Second brain | ✅ chiuse |
| 5 Il tutor | 7/8: manca solo Telegram (5.5) |
| 7 Prova con denaro fittizio | in corso: giorno 20 di 91; dal 19/12 conta la conferma degli ordini del piano |
| 8 Denaro vero | si apre solo se la fase 7 è superata |
| 9 Prodotto finito | 3/7: in verifica 9.6 affidabilità operativa; da fare 9.7 dati da due fonti, 9.2 schede delle regole, 9.4 manuale |

**Da fare da parte tua:**
1. Nuova chiave API di Claude: quella attuale non funziona dal 4/12, sono fermi sentiment,
   riassunti delle banche e chat (`gh secret set ANTHROPIC_API_KEY`, poi `.env`).
2. Bot Telegram: GUIDA_TELEGRAM.md, poi `./telegram.sh collega`.
3. Confermare nell'app, entro 3 giorni, ogni gruppo di ordini del piano (pagina Oggi): «l'avrei fatto» o «non l'avrei fatto».

**Prossimo lavoro del tutor:** dati da due fonti (9.7), schede delle regole con criterio di spegnimento (9.2), poi 9.4 manuale d'uso.

## Regole del prodotto

- **Il rischio viene prima del guadagno.** Massimo 1% del patrimonio per operazione,
  calo massimo complessivo accettato -25%.
- **Niente entra senza prova.** Un modello resta solo se batte le regole semplici, al
  netto di costi e tasse, su dati che non ha mai visto.
- **Prima il finto, poi il vero.** I soldi veri arrivano solo dopo aver superato la fase 7.
- **Il tutor avvisa, non blocca.** Semaforo verde, giallo o rosso con il rischio spiegato:
  la decisione resta sempre tua, anche nei test, e ogni scelta viene registrata.
- **Ogni suggerimento si spiega.** Motivo, ingresso, stop, obiettivo e cosa lo invaliderebbe.

## Le tre velocità

| Orizzonte | Durata operazione | Strumenti | Quota iniziale |
|---|---|---|---|
| Breve | Da 1 a 10 giorni | Crypto, azioni liquide, ETF | 10% |
| Medio | Da 1 a 6 mesi | Azioni in crescita | 20% |
| Lungo | Anni | ETF ed ETC | 70% |

Il breve è la parte più difficile: non produrrà un guadagno ogni giorno e sarà la prima
a essere spenta se non dimostra un vantaggio.

---

## Fase 0: Fondamenta dati ✅

- [x] 0.1 Storico giornaliero salvato nel repository privato
- [x] 0.2 Prezzi e 13 indicatori di rischio con storico lungo
- [x] 0.3 Archivio PDF delle banche con riconoscimento delle nuove edizioni
- [x] 0.4 View delle banche estratte con citazione esatta
- [x] 0.5 Backtest delle regole base con costi inclusi
- [x] 0.6 Selezione aziende per tema con archivio giornaliero
- [x] 0.7 Portafoglio virtuale da 1.000 € attivo

## Fase 1: Regole e profilo ✅

- [x] 1.1 Profilo di rischio in un unico file di configurazione
- [x] 1.2 Calcolo automatico della dimensione di ogni operazione
- [x] 1.3 Avvisi al raggiungimento della perdita giornaliera, settimanale e mensile massima
- [x] 1.4 Tasse italiane e commissioni nel backtest e nel portafoglio virtuale (Trade Republic: 1 € a ordine, piano di accumulo sugli ETF gratuito, BTC 1 € più spread)
- [x] 1.5 Ripristino del calendario economico con una fonte accessibile (Forex Factory, riserva Myfxbook)
- [x] 1.6 Stato del sistema nel report: ogni fonte con il suo esito
- [x] 1.7 Semaforo da terminale per valutare un'operazione

**Controllo:** il sistema segnala in rosso un'operazione che viola una regola.

## Fase 2: Previsione del rischio ✅

- [x] 2.1 Previsione della volatilità per ogni strumento: GARCH, che batte la volatilità storica nel 97% degli strumenti dal 2018; collegata al semaforo
- [x] 2.2 Regime di mercato: risk-on, neutrale, risk-off da 7 segnali con soglie fisse; in risk-off dal 2008 volatilità del mese dopo 30% contro 13% in risk-on
- [x] 2.3 Esposizione adattata al regime, confrontata con il nucleo semplice: azioni del nucleo al 100/75/50% a fine mese; dal 2005 calo massimo −21% contro −30% di un nucleo fisso con la stessa esposizione media e lo stesso rendimento netto; dal 2014 costa 0,9 punti l'anno
- [x] 2.4 Rischio del portafoglio: perdita in una giornata e in un mese brutti, quota di rischio di ogni posizione, gruppi che si muovono insieme
- [x] 2.5 Prova di stress: il portafoglio di oggi nelle crisi del 2008, 2011, 2020 e 2022, confrontato con il limite di calo
- [x] 2.6 Rischio da eventi: dati macro in arrivo e date dei conti trimestrali, nel report e nel semaforo

**Controllo:** la previsione batte la volatilità storica e riduce il calo massimo a parità di rendimento.

## Fase 3: Modelli di segnale ✅

- [x] 3.1 Dataset di variabili senza informazioni dal futuro: 59.000 righe settimanali su 49 strumenti
- [x] 3.2 Etichette a tripla barriera: obiettivo, stop o scadenza, con stop a 1 movimento atteso e obiettivo a 2
- [x] 3.3 Regressione multinomiale con validazione walk-forward dal 2012: previsioni migliori del caso, ma non batte le regole semplici a parità di filtro sui costi
- [x] 3.4 Gradient boosting come sfidante (versione di scikit-learn, stesso algoritmo di LightGBM): fa peggio della regressione
- [x] 3.5 Timestral come sfidante (versione 28M, senza addestramento, 32.000 occasioni dal 2012): a un mese +0,03 R per operazione con posizioni da 100 € contro +0,11 della forza relativa; non batte le regole semplici
- [x] 3.6 Probabilità calibrate: errore medio sotto il 2% dove cade la maggior parte delle previsioni, troppo sicure agli estremi; la ricalibrazione isotonica peggiora e non si usa
- [x] 3.7 Modelli di regime e rischio (model_lab.py, verifica dal 2005 con regola decisa prima): HMM a 2 e 3 stati, target di volatilità con GARCH, insieme di segnali, momentum corretto per il rischio, HMM sul BTC. Nessuno batte il regime a sette segnali sul portafoglio 70/20/10; l'HMM a 2 stati lo pareggia e compare nel report come seconda opinione; l'HMM sul BTC perde soldi. Il confronto si ripete ogni mese

**Controllo:** almeno un modello batte le regole semplici fuori campione, al netto dei costi. Se nessuno ci riesce, restano le regole semplici.

**Esito (29/11/2026):** nessun modello, Timestral compreso, batte le regole semplici; restano le regole semplici. Lezione principale: con posizioni da 100 € la commissione fissa rende in perdita quasi tutte le operazioni a una settimana.

Il codice degli esperimenti 3.1-3.6 (signals_dataset.py, signal_models.py, timestral_eval.py) è stato tolto il 07/12/2026 perché non serve al sistema: si recupera dalla cronologia di git, per esempio con `git show a7bd544:signal_models.py`. model_lab.py (3.7) resta perché il confronto si ripete ogni mese.

## Fase 4: Strategie per orizzonte ✅

- [x] 4.1 Breve: resta BTC sopra la media a 200 giorni (38% netto contro 55% di BTC sempre investito, ma calo massimo −72% contro −83%); escluse la rotazione settimanale tra crypto (2,5% netto con i costi di Trade Republic) e le operazioni settimanali su azioni (le commissioni le rendono in perdita)
- [x] 4.2 Medio: rotazione mensile tra le 5 aziende più forti a 6 mesi, che si tengono finché restano tra le prime 10; con broker da 1 € rende quanto il Nasdaq 100, con broker da 0 € di più (numeri ottimistici: aziende scelte col senno di poi)
- [x] 4.3 Lungo: nucleo con regime e piano di accumulo; con commissione fissa conviene comprare un solo ETF al mese, il più sottopesato
- [x] 4.4 Allocazione tra i tre orizzonti: confermato 70/20/10, dal 2015 12,1% netto con Trade Republic, calo massimo −20%; la variante con il Nasdaq 100 al posto della rotazione fa 12,5% e gira in parallelo nel portafoglio virtuale
- [x] 4.5 Forex: trend e momentum su 9 coppie, in acquisto e in vendita, con costi da CFD: nessun guadagno dal 2005 (paniere −2,4% l'anno netto, circa zero anche senza finanziamento); escluso come strategia, le valute restano nel report come informazione

**Controllo:** ogni strategia ha un'aspettativa positiva dopo costi e tasse, altrimenti viene esclusa.

## Fase 5: Il tutor

- [x] 5.1 Interfaccia scelta: sito privato installabile su iPhone e Mac (PWA), con server e login
- [x] 5.2 Scheda operazione: motivo, ingresso, stop, obiettivo, dimensione, invalidazione, con stop e obiettivo proposti dal movimento atteso
- [x] 5.3 Controllo delle tue idee: semaforo su un'operazione prima che tu la faccia, nell'app
- [x] 5.4 Diario delle operazioni con motivo, emozioni, fotografia del mercato ed esito, salvato nello storico privato
- [ ] 5.5 Avvisi su telefono per segnali e stop: pronti (alerts.py, ogni ora e ogni mattina su GitHub); manca il bot, da creare con GUIDA_TELEGRAM.md e `./telegram.sh collega`
- [x] 5.6 Revisione settimanale con errori ricorrenti, risultati per colore del semaforo ed emozione, lezioni
- [x] 5.7 Percorso didattico legato alle tue operazioni: 13 lezioni, consigliate in base a errori e avvisi del semaforo, con gli esempi dal diario
- [x] 5.8 Chat con il tutor su mercati, report e tuo storico: Claude Haiku 5.5 con 9 strumenti che leggono i dati del progetto, conversazioni salvate nello storico

**Controllo:** per una settimana fai tutto il ciclo dal tutor: idea, controllo, diario, revisione.

## Fase 6: Second brain ✅

Il tutor ricorda tutto e migliora con l'esperienza. Ogni lezione si basa sui tuoi dati, non su impressioni.

- [x] 6.1 Archivio unico di tutte le operazioni, virtuali e reali, dall'idea all'esito (pagina Memoria)
- [x] 6.2 Fotografia automatica del contesto a ogni operazione: regime, VIX, view, notizie, segnali; per i portafogli virtuali ricostruita dallo storico di quel giorno
- [x] 6.3 Statistiche per strategia, orizzonte, regime, volatilità, tipo di errore, emozione e colore del semaforo
- [x] 6.4 Ricerca nella memoria: operazioni simili con il loro esito e giorni con lo stesso regime con le notizie di allora, nell'app e nella chat
- [x] 6.5 Lezioni apprese: con almeno 10 operazioni in un gruppo che va chiaramente peggio (t ≥ 2) il tutor propone una regola con i numeri; approvata, entra nel semaforo
- [x] 6.6 Memoria personale: obiettivi, note, punti deboli, regole e lezioni usati in ogni risposta della chat
- [x] 6.7 Riaddestramento periodico: ogni mese GitHub rifà la verifica del movimento atteso; uno sfidante sostituisce il modello in uso solo se vince nel 60% dei casi con margine
- [x] 6.8 Controllo dei consigli passati: semaforo contro esiti, movimento atteso contro il giorno dopo, regime contro la volatilità del mese dopo

**Controllo:** alla domanda "cosa è successo l'ultima volta in una situazione simile?" il tutor risponde citando operazioni vere, e ogni regola appresa mostra i numeri che la sostengono.

## Fase 7: Prova con denaro fittizio

**In corso dal 29/11/2026.** Il tutor misura ogni giorno i cinque punti (trial.py, pagina Prova dell'app, riepilogo su Telegram il primo di ogni mese). I punti si spuntano solo a fine prova, con il verdetto.

Al 19/12/2026: giorno 20 di 91; portafoglio principale +3,4% contro +0,6% del confronto, variante Nasdaq +1,5%; novembre +1,1%, dentro la fascia normale del backtest; calo massimo −1,6%.

Cambio del 19/12/2026: il 7.2 non chiede più 100 operazioni a breve. La fase 4 ha mostrato che le operazioni settimanali perdono per le commissioni e che la parte a breve è solo BTC sopra la media a 200 giorni: chiederne 100 spingeva a fare proprio ciò che i dati sconsigliano. E 3 mesi di rendimento non bastano a distinguere bravura e fortuna. La prova misura quindi ciò che rende affidabile il passaggio ai soldi veri: se esegui il piano, e con quale disciplina.

- [ ] 7.1 Almeno 3 mesi di prova complessiva con il sistema completo
- [ ] 7.2 Fedeltà al piano e disciplina: almeno il 90% dei gruppi di ordini del piano confermati nell'app entro 3 giorni (contano dal 19/12/2026, ne servono almeno 2) e al massimo il 10% di operazioni del diario con stop non rispettato o semaforo rosso; le operazioni del diario sono facoltative
- [ ] 7.3 Confronto mensile tra risultati reali della prova e backtest
- [ ] 7.4 Il calo massimo resta dentro il limite
- [ ] 7.5 Il rendimento netto batte il confronto scelto per ogni orizzonte

**Controllo:** tutti i punti superati. Le parti che falliscono tornano alla fase 3 o 4, oppure si spengono.

## Fase 8: Denaro vero, importi piccoli

- [ ] 8.1 Scelta del broker e verifica di costi e regime fiscale (scelto Trade Republic il 28/11/2026, costi già nei backtest; da verificare all'apertura del conto)
- [ ] 8.2 Verifica fiscale con un commercialista
- [ ] 8.3 Capitale iniziale che puoi permetterti di perdere
- [ ] 8.4 Ordini inseriti da te, mai automatici
- [ ] 8.5 Confronto tra risultati reali e prova per 3 mesi

**Controllo:** i risultati reali sono coerenti con la prova e rispetti le regole.

## Fase 9: Prodotto finito

- [x] 9.1 Monitoraggio: avviso se dati o modelli smettono di funzionare (health.py: dati fermi, parti del report in errore, modelli sfidanti che battono quelli in uso; email da GitHub ogni mattina e Telegram ogni ora). Al primo giro ha trovato la chiave API di Claude non più valida dal 4/12
- [ ] 9.2 Verifica automatica del degrado delle strategie: una scheda per ogni regola in uso (cosa fa, prove, rendimento e perdita tipici) con un criterio di spegnimento deciso prima, controllato ogni mese
- [x] 9.3 Test automatici sulle parti che gestiscono rischio e denaro: 37 test (tasse e zainetto, semaforo, limiti di perdita, costi del backtest, diario, portafoglio virtuale, HMM senza sguardo al futuro, controllo di salute), rifatti a ogni modifica su GitHub; verificato che falliscono se si rompe il calcolo dei costi o dello zainetto
- [ ] 9.4 Manuale d'uso
- [x] 9.5 Report comodo dal telefono: riquadro «In breve», barra delle sezioni, sezioni richiudibili, tabelle con la prima colonna fissa, icona sulla schermata Home, password ricordata se lo scegli (verificato a 390 px, tema chiaro e scuro)
- [ ] 9.6 Affidabilità operativa: il report prova a partire cinque volte ogni mattina e lavora solo la prima (GitHub ritarda o salta le esecuzioni programmate: il 14/12 non è partito); avviso se alle 10 manca il report di oggi; versioni delle librerie bloccate (requirements.txt e constraints.txt), aggiornate a mano dopo i test. Da spuntare dopo una settimana di report puntuali
- [ ] 9.7 Dati da due fonti: prezzi confrontati con una seconda fonte gratuita, dato segnalato e non usato se le fonti divergono

**Prodotto finito quando:** ogni giorno ricevi dati aggiornati e segnali spiegati, il tutor
controlla le tue idee, ricorda ogni operazione e impara dai risultati, il rischio è sotto controllo e i risultati sono
misurati onestamente contro i confronti.

---

## Miglioramenti futuri

- Dati a pagamento: bilanci storici, dati intraday, fonti di news
- Più banche e più lingue nei report
- Strategie su opzioni, solo dopo aver dimostrato disciplina sul resto
- Collegamento diretto al broker con conferma manuale
- Apertura ad altri utenti, solo dopo una verifica legale: in Italia la consulenza finanziaria è regolamentata
