"""
TaxScan - informativa sulla privacy (pagina /privacy).

I dati del titolare si possono impostare con variabili d'ambiente su Render senza toccare il codice:
  TITOLARE_NOME       (default "24 Tax and Consulting Ltd")
  TITOLARE_INDIRIZZO  (se vuoto, la riga non compare)
  TITOLARE_NUMERO     (default 12326663: company number)
  PRIVACY_EMAIL       (default info@ltd24ore.com)
"""

import html
import os

import dati_fisco as D

AGGIORNATA = "30 novembre 2026"


def _e(x) -> str:
    return html.escape(str(x))


def pagina() -> str:
    nome = os.environ.get("TITOLARE_NOME", "24 Tax and Consulting Ltd")
    indirizzo = os.environ.get("TITOLARE_INDIRIZZO", "").strip()
    numero = os.environ.get("TITOLARE_NUMERO", "12326663").strip()
    mail = os.environ.get("PRIVACY_EMAIL", D.CONTATTI["email"])
    dati_titolare = f"<b>{_e(nome)}</b>, società registrata nel Regno Unito"
    if numero:
        dati_titolare += f" (company number {_e(numero)})"
    if indirizzo:
        dati_titolare += f", {_e(indirizzo)}"
    dati_titolare += ", che opera con il marchio LTD24"
    return f"""<!doctype html>
<html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Privacy - TaxScan</title>
<style>
@font-face{{font-family:"Poppins";font-weight:400;font-display:swap;src:url(/font/Poppins-Regular.ttf) format("truetype")}}
@font-face{{font-family:"Poppins";font-weight:500;font-display:swap;src:url(/font/Poppins-Medium.ttf) format("truetype")}}
@font-face{{font-family:"Poppins";font-weight:700;font-display:swap;src:url(/font/Poppins-Bold.ttf) format("truetype")}}
@font-face{{font-family:"Rethink Sans";font-weight:400 800;font-display:swap;src:url(/font/RethinkSans-VariableFont_wght.ttf) format("truetype")}}
:root{{--f-tit:"Rethink Sans","Poppins",system-ui,sans-serif;--f-txt:"Poppins",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;--bg:#eef2f8;--card:#fff;--ink:#122452;--soft:#3d4a73;--accent:#4355cc;--accent-ink:#4355cc;--line:#d8e2ed}}
@media (prefers-color-scheme:dark){{:root:not([data-theme="light"]){{--bg:#0a1330;--card:#122452;--ink:#fff;--soft:#c9d3ec;--accent:#5566dd;--accent-ink:#a6b4ff;--line:#25397a}}}}
*{{box-sizing:border-box}}
h1,h2,h3,.logo{{font-family:var(--f-tit)}}
body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 var(--f-txt);padding:20px 16px 48px}}
main{{max-width:680px;margin:0 auto}}
.logo{{font-size:22px;font-weight:800;color:var(--ink)}} .logo span{{color:#05d5c8}}
h1{{font-size:26px;margin:14px 0 4px}} h2{{font-size:18px;margin:26px 0 6px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:20px 18px}}
p,li{{margin:6px 0}} ul{{padding-left:20px}} .s{{color:var(--soft);font-size:14px}}
a{{color:var(--accent-ink)}}
table{{border-collapse:collapse;width:100%;font-size:14px;margin:8px 0}} td,th{{text-align:left;padding:8px 6px;border-bottom:1px solid var(--line);vertical-align:top}}
</style></head><body><main>
<a href="/" style="text-decoration:none"><div class="logo">Tax<span>Scan</span></div></a>
<h1>Come trattiamo i tuoi dati</h1>
<p class="s">Informativa ai sensi degli artt. 13 e 14 del Regolamento UE 2016/679 (GDPR). Aggiornata il {AGGIORNATA}.</p>
<div class="card">

<h2>In breve</h2>
<ul>
<li>Usiamo i tuoi dati <b>solo per farti funzionare TaxScan</b>: calcolare le stime, mostrarti la dashboard, ricordarti le scadenze e rispondere alle tue domande.</li>
<li>Non vendiamo i tuoi dati e non li usiamo per pubblicità.</li>
<li>Puoi chiederci di vedere, correggere o <b>cancellare tutto</b> quando vuoi, e smettere di ricevere le email con un clic.</li>
<li>L'assistente della dashboard è un <b>sistema di intelligenza artificiale</b>, non una persona.</li>
</ul>

<h2>Chi è il titolare</h2>
<p>Il titolare del trattamento è {dati_titolare}, che offre TaxScan. Per qualsiasi richiesta sulla privacy scrivi a <a href="mailto:{_e(mail)}">{_e(mail)}</a>.</p>

<h2>Quali dati raccogliamo</h2>
<table>
<tr><th>Dato</th><th>Quando</th></tr>
<tr><td>Risposte all'intervista: attività, codice ATECO, data di apertura, gestione previdenziale, comune, incassi dell'anno</td><td>Quando compili l'intervista o carichi il certificato di attribuzione della partita IVA</td></tr>
<tr><td>Certificato di attribuzione della partita IVA (PDF o foto) o altro documento che carichi al suo posto (per esempio una visura o una fattura)</td><td>Solo se lo carichi: un sistema di intelligenza artificiale capisce che documento è e ne legge i dati utili alla tua scheda; non conserviamo il file</td></tr>
<tr><td>Nome e cognome del titolare, se compaiono sul documento che carichi</td><td>Li leggiamo per fartele confermare; in dashboard ed email ti salutiamo solo con il nome</td></tr>
<tr><td>Email</td><td>Quando salvi la tua situazione o usi "Accedi"</td></tr>
<tr><td>Email e risposte al simulatore della home (tipo di lavoro, incassi indicativi, da quanto hai aperto, risultato della stima)</td><td>Solo se chiedi di vedere il risparmio lasciando l'email: ti mandiamo il riepilogo e, se spunti la casella facoltativa, ogni tanto consigli per pagare meno tasse. Le conserviamo al massimo 24 mesi</td></tr>
<tr><td>Email del tuo commercialista e messaggio, se scegli di mandargli il riepilogo dal Profilo</td><td>Solo per inviargli in quel momento il riepilogo e l'elenco delle fatture che hai scelto (tu ricevi una copia). L'indirizzo lo ricorda solo il tuo browser</td></tr>
<tr><td>Fatture che crei in TaxScan: i tuoi dati da mettere in fattura (nome, codice fiscale, partita IVA, indirizzo, IBAN), la rubrica dei tuoi clienti (nome o ragione sociale, partita IVA o codice fiscale, indirizzo, codice destinatario o PEC, email) le fatture con i loro incassi e gli acquisti da fornitori esteri che registri</td><td>Solo se usi la sezione Fatture: servono a preparare le fatture, il PDF e il file XML che invii tu all'Agenzia delle Entrate. Li vedi solo tu, li puoi modificare o cancellare quando vuoi, e si cancellano con l'account. TaxScan non è il sistema di conservazione a norma delle fatture: la conservazione la fa il servizio gratuito dell'Agenzia, se aderisci</td></tr>
<tr><td>Candidature dei commercialisti partner (nome, studio, email, città, messaggio)</td><td>Solo per ricontattare chi si candida dalla pagina /commercialisti. Le conserviamo al massimo 24 mesi</td></tr>
<tr><td>Richieste delle aziende (nome, azienda, email, numero di collaboratori, messaggio)</td><td>Solo per ricontattare chi scrive dalla pagina /aziende. Le conserviamo al massimo 24 mesi</td></tr>
<tr><td>Chiavi API che crei per gli assistenti IA (nome, tipo di accesso, date di creazione e ultimo uso)</td><td>Per far lavorare sul tuo account solo gli assistenti a cui dai la chiave. Salviamo solo un'impronta della chiave, non la chiave in chiaro; le cancelli quando vuoi dal Profilo e spariscono con il tuo account</td></tr>
<tr><td>Dati della dichiarazione dei redditi guidata (incassi, contributi e acconti versati, informazioni del quadro RS, codici fiscali di chi hai pagato senza ritenuta)</td><td>Per prepararti i righi da copiare e il PDF. Se chiedi il controllo, li riceve un commercialista che collabora con TaxScan. Spariscono con il tuo account</td></tr>
<tr><td>Invio delle fatture allo SDI (servizio aggiuntivo, solo se lo attivi): le fatture emesse, la tua partita IVA, il nome e l'email</td><td>Per trasmetterle al Sistema di Interscambio dell'Agenzia delle Entrate tramite l'intermediario Openapi e conservarle a norma per 10 anni, come chiede la legge. Gli esiti dello SDI restano nella tua situazione. Le fatture conservate restano presso il conservatore per i 10 anni di legge anche se cancelli l'account</td></tr>
<tr><td>Partita IVA cercata per compilare i dati di un cliente</td><td>Il numero viene inviato al registro VIES della Commissione europea per verificare che sia attivo e leggere denominazione e indirizzo. Non lo conserviamo oltre la ricerca</td></tr>
<tr><td>Domande all'assistente e relative risposte</td><td>Quando usi la chat</td></tr>
<tr><td>Risposte al questionario di approfondimento (immobili, altri redditi, fondo pensione, progetti, interessi)</td><td>Solo se rispondi: sono collegate alla tua email e servono a mostrarti spunti più adatti; le cancelli con "Cancella i miei dati"</td></tr>
<tr><td>Risposte al sondaggio di feedback (scelte, commento, eventuale consenso a essere ricontattato)</td><td>Solo se rispondi: sono collegate alla tua email per poterti rispondere e le leggiamo noi</td></tr>
<tr><td>Dati di utilizzo (per esempio: pagina aperta, passo completato, email inviata)</td><td>Mentre usi il servizio, per capire dove migliorarlo</td></tr>
<tr><td>Dati di Fatture in Cloud (fatture, incassi)</td><td>Solo se scegli di collegare il tuo account</td></tr>
</table>
<p>Dal certificato (o dal documento che carichi al suo posto) leggiamo nome e cognome del titolare, ma non conserviamo il codice fiscale, la partita IVA né il file. Non ti chiediamo dati particolari (salute, opinioni, ecc.). <b>Nella chat non scrivere questo tipo di informazioni.</b></p>

<h2>A cosa servono e su quale base</h2>
<ul>
<li><b>Fornirti il servizio che hai chiesto</b> (stime, dashboard, calendario, assistente, ritrovare i tuoi dati): è necessario per eseguire la tua richiesta.</li>
<li><b>Mandarti email legate al servizio</b>: codice di accesso, benvenuto, un riepilogo ogni settimana con le tue scadenze, un avviso quando una scadenza è a due giorni, avvisi su cambi di norme che ti riguardano e una richiesta di feedback (con un promemoria). Puoi disiscriverti con un clic da ogni email.</li>
<li><b>Mandarti email con spunti di ottimizzazione fiscale, risparmio fiscale, bandi, agevolazioni, finanziamenti e previdenza</b>, solo se spunti la casella apposita quando salvi la tua email (è facoltativa e non è già spuntata): una email sui bandi poco dopo l'iscrizione e una sulla previdenza. Sono informazioni generali, non consulenza né offerta di prodotti. Puoi revocare il consenso in qualsiasi momento con il link di disiscrizione o scrivendo a noi.</li>
<li><b>Simulatore della home</b>: se lasci l'email per vedere il risparmio, la usiamo per mostrarti il risultato e mandarti il riepilogo che hai chiesto; le email con consigli solo se spunti la casella apposita (facoltativa, non già spuntata). Puoi disiscriverti con un clic da ogni email o chiederci di cancellare tutto.</li>
<li><b>Migliorare TaxScan</b> guardando come viene usato (dati di utilizzo e domande all'assistente): è un nostro legittimo interesse.</li>
<li><b>Rispettare obblighi di legge</b> e difenderci in caso di necessità.</li>
</ul>

<h2>L'assistente virtuale</h2>
<p>Quando fai una domanda nella chat, il testo della domanda e le cifre della tua dashboard vengono inviati a un fornitore di intelligenza artificiale (Anthropic) che genera la risposta. Le risposte sono automatiche, a scopo informativo e <b>non sono consulenza fiscale</b>: per le decisioni importanti puoi farti aiutare da un professionista. Nessuna decisione che ti riguarda viene presa in modo automatico.</p>
<p>Per riprendere il filo alla visita successiva, come farebbe un consulente che si ricorda di te, conserviamo le <b>ultime domande e risposte</b> con l'assistente (al massimo le 16 più recenti) insieme alla tua situazione. Le usiamo solo per risponderti meglio; puoi chiederne la cancellazione in qualsiasi momento, insieme agli altri dati.</p>
<p>Se imposti il <b>modello di fattura</b> nel Profilo, conserviamo i dati che ci scrivi (nome o ragione sociale, indirizzo, partita IVA, IBAN) solo per comporre le fatture che rigeneri con TaxScan. Il codice fiscale non lo conserviamo. Quando chiudi l'account dal Profilo cancelliamo tutto, compresi questi dati, e non ricevi più email da TaxScan.</p>

<h2>Lettura delle righe delle fatture (facoltativa)</h2>
<p>Se hai collegato Fatture in Cloud e scegli «Leggi le mie fatture» nel check delle attività, leggiamo solo la <b>descrizione e l'importo delle righe</b> delle fatture incassate, per riconoscere i servizi che svolgi. <b>Non leggiamo né conserviamo i dati dei tuoi clienti</b> e non salviamo le descrizioni: conserviamo soltanto le percentuali per servizio che confermi tu. Le descrizioni delle righe (senza importi) vengono analizzate da un fornitore di intelligenza artificiale (Anthropic) per proporre l'attribuzione; sei tu a confermare o correggere ogni attribuzione. Se una descrizione contiene un nome di cliente, quel nome è nel testo che viene analizzato: per questo ti consigliamo descrizioni che indichino il servizio e non la persona.</p>

<h2>Fatture caricate a mano (facoltativo)</h2>
<p>Se non usi Fatture in Cloud puoi allegare nel check delle attività una o più fatture (XML, PDF, foglio Excel o foto). Il file viene letto <b>solo per estrarre descrizione e importo delle prestazioni</b>, più la causale della fattura se c'è, perché spesso chiarisce di che prestazione si tratta, e del cliente <b>solo il tipo</b> (azienda, privato, ente o professionista), <b>il paese e il settore</b>: servono a capire quali micro-attività sono collegate al lavoro. Se il cliente è un'azienda o un ente, leggiamo anche la sua <b>ragione sociale</b> e la conserviamo nel tuo profilo, per mostrarti a chi è intestata ogni fattura: non la passiamo all'analisi con l'intelligenza artificiale e non leggiamo mai il nome dei clienti che sono persone fisiche. Di chi emette la fattura leggiamo anche partita IVA, codice fiscale e data, <b>solo per controllare che la fattura sia tua</b> e coerente con il tuo certificato di partita IVA: non li conserviamo. I file XML sono letti dal nostro programma; i PDF, i fogli Excel e le foto sono letti da un fornitore di intelligenza artificiale (Anthropic), con l'istruzione di non riportare partita IVA o indirizzo dei clienti, né il nome delle persone fisiche. <b>Non salviamo i file</b>: restano in memoria il tempo della lettura. Di ogni fattura conserviamo soltanto quello che trovi descritto nella sezione «Il tuo profilo attività» qui sotto. Una fattura contiene dati di terzi (i tuoi clienti): se preferisci, oscurali prima di caricarla. Il caricamento è sempre facoltativo e richiede una conferma esplicita.</p>

<h2>Documenti ufficiali e controllo dei dati (facoltativo)</h2>
<p>Nel «controllo dell'agente IA» puoi caricare F24 pagati, la tua dichiarazione dei redditi o un estratto INPS. Un sistema di intelligenza artificiale (Anthropic) legge il file <b>solo per estrarre i numeri</b> che servono ai calcoli: importi e codici degli F24, incassi, contributi, aliquota e imposta della dichiarazione, gestione INPS, eventuali riduzioni e data di iscrizione. <b>Non conserviamo il file</b> né il codice fiscale, l'indirizzo o altri dati personali che contiene: restano nella tua situazione solo quei numeri e un breve elenco dei documenti letti. Per trovare cosa non torna nei tuoi dati, TaxScan li rilegge anche con l'intelligenza artificiale: le mandiamo la tua situazione fiscale e le righe delle fatture, <b>senza nome, email, codice fiscale, partita IVA, IBAN o nomi dei clienti</b>. Le risposte che dai alle sue domande restano nella tua situazione come note, finché non chiudi l'account.</p>

<h2>Il tuo profilo attività</h2>
<p>Per non farti ripetere le stesse cose, ricordiamo cosa fai davvero. Nel tuo profilo conserviamo: la <b>descrizione e l'importo delle righe</b> delle fatture che hai caricato, l'attività che ne ricaviamo, le risposte che ci dai quando non capiamo una fattura, i <b>dettagli facoltativi</b> che scrivi sul lavoro svolto per ogni cliente, del cliente <b>tipo, paese, settore</b> e, solo se è un'azienda o un ente, la <b>ragione sociale</b> (mai la partita IVA, mai il nome di una persona fisica), le <b>micro-attività</b> proposte e quelle che scegli, i <b>compiti della sezione «Da fare»</b> (con quelli che hai già spuntato), il tuo nome e cognome se li ricaviamo dall'intestazione delle fatture (solo se me lo confermi) e, per ogni dato, da dove arriva (letto dalla fattura, detto da te, da confermare). <b>Non conserviamo i file, né i dati dei tuoi clienti persone fisiche.</b> Puoi correggere il profilo quando vuoi dalla sezione «Profilo» e cancellarlo con il pulsante "Cancella i miei dati". Se in una descrizione c'è il nome di un cliente, quel nome resterebbe nel testo salvato: per questo ti consigliamo descrizioni che indichino il servizio e non la persona.</p>

<h2>Report di risparmio fiscale</h2>
<p>Dopo il calcolo del risparmio nella sezione Ottimizzazione fiscale ti chiediamo l'email per inviarti il report dettagliato in PDF e mostrarti la dashboard completa. L'email la salviamo come le altre email del servizio (vedi sopra) e la usiamo per inviarti il report e gli avvisi sulla tua partita IVA. Il PDF viene preparato al momento con le cifre che hai già visto, ti viene inviato come allegato tramite il nostro fornitore di email (Resend) e <b>non lo conserviamo</b>.</p>

<h2>Controllo del contratto (facoltativo)</h2>
<p>Nella sezione «Da fare» puoi caricare il PDF o incollare il testo del contratto con un tuo cliente, per sapere quali prestazioni mancano. Il testo viene letto solo per questa analisi, inviato al fornitore di intelligenza artificiale (tramite OpenRouter, modello Claude di Anthropic) e <b>non viene conservato</b> da noi. Un contratto contiene dati del tuo cliente: se preferisci, oscura nomi e indirizzi prima di caricarlo.</p>

<h2>Guida al Risparmio Fiscale - Forfettario 2027</h2>
<p>Per scaricare gratis la guida ti chiediamo <b>nome, email, cellulare</b> e che lavoro fai. Confermiamo email e cellulare con un codice (via email e via SMS) e conserviamo data e ora delle conferme e del tuo consenso. La guida è gratuita <b>in cambio del consenso a ricevere da TaxScan email e SMS</b> su tasse, scadenze e servizi per la partita IVA: per questo, senza quel consenso, non possiamo dartela. Il consenso è facoltativo nel senso che nessuno è obbligato a richiedere la guida, e puoi revocarlo quando vuoi con il link in fondo a ogni email o scrivendoci: la guida resta tua. Nome, email, cellulare e lavoro sono salvati nel nostro database e nella nostra lista contatti presso Brevo, che usiamo anche per l'invio degli SMS. Il PDF porta il tuo nome in fondo alle pagine, perché è una copia personale.</p>
<h2>Promo «6 mesi gratis»</h2>
<p>Per attivare gratis TaxScan per 6 mesi ti chiediamo gli stessi dati della guida (<b>nome, email, cellulare</b> e lavoro), confermati con un codice via SMS e via email, e il <b>consenso a ricevere da TaxScan email e SMS</b> e a essere <b>ricontattato alla fine della prova</b> per sapere come ti sei trovato. Usiamo email e cellulare anche per evitare che la promo si attivi più volte per la stessa persona. I dati sono salvati nel nostro database e nella lista contatti presso Brevo; puoi revocare il consenso quando vuoi con il link in fondo a ogni email o scrivendoci. Alla fine dei 6 mesi TaxScan non si rinnova da solo e non ti addebitiamo nulla.</p>

<h2>Con chi condividiamo i dati</h2>
<p>Solo con i fornitori tecnici che ci servono per far funzionare il servizio, nominati responsabili del trattamento:</p>
<ul>
<li>hosting del servizio (Render) e database (Supabase);</li>
<li>invio delle email (Resend) e, per chi richiede la guida, lista contatti, email e SMS (Brevo);</li>
<li>assistente virtuale (Anthropic) e, per l'analisi delle micro-attività nella sezione Ottimizzazione fiscale, OpenRouter, che inoltra la richiesta a un modello Claude di Anthropic: ricevono solo le righe della fattura, tipo, paese e settore del cliente e i dettagli che scrivi, mai il nome del cliente né il file;</li>
<li>Fatture in Cloud, solo se colleghi il tuo account.</li>
</ul>
<p>Alcuni fornitori possono trattare dati fuori dallo Spazio Economico Europeo, con le garanzie previste dal GDPR. Se premi "Parla con un professionista" o prenoti una consulenza gratuita, quella prenotazione avviene sul calendario del professionista e vale la sua informativa.</p>

<h2>Per quanto tempo li conserviamo</h2>
<p>Finché usi TaxScan e fino a quando non ci chiedi di cancellarli. Se smetti di usare il servizio, i dati restano il tempo necessario a eventuali verifiche e poi li cancelliamo o li rendiamo anonimi. Puoi cancellare tutto da solo, in qualsiasi momento, con il pulsante "Cancella i miei dati" in fondo alla tua pagina.</p>

<h2>I tuoi diritti</h2>
<p>Puoi chiederci in ogni momento di accedere ai tuoi dati, correggerli, cancellarli, limitarne l'uso, riceverli in un formato leggibile (portabilità) e opporti al trattamento. Per cancellare i dati basta il pulsante in fondo alla tua pagina; per le altre richieste scrivi a <a href="mailto:{_e(mail)}">{_e(mail)}</a> dall'email con cui ti sei iscritto. Hai anche il diritto di presentare reclamo al <a href="https://www.garanteprivacy.it" target="_blank" rel="noopener">Garante per la protezione dei dati personali</a>.</p>

<h2>Sicurezza</h2>
<p>La tua pagina ha un indirizzo riservato e non indovinabile, l'accesso con email richiede un codice monouso e i dati viaggiano su connessione cifrata. Nessun sistema è sicuro al 100%: se succede qualcosa che ti riguarda, ti avvisiamo come previsto dalla legge.</p>

<h2>Cookie</h2>
<p>TaxScan non usa cookie di profilazione né strumenti di tracciamento di terzi.</p>

<h2>Modifiche</h2>
<p>Se cambiamo qualcosa di importante aggiorniamo questa pagina e la data in alto.</p>
</div>
<p class="s" style="text-align:center;margin-top:18px">TaxScan è un servizio offerto da <a href="{_e(D.CONTATTI['sito'])}">LTD24</a> · <a href="/">Torna a TaxScan</a></p>
</main></body></html>
"""
