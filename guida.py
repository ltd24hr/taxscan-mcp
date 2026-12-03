"""TaxScan - la Guida al Risparmio Fiscale - Forfettario 2027, gratuita in cambio dei contatti.

Percorso (deciso con il titolare):
1. pagina pubblica /guida-forfettario-2027 con il modulo: nome, email, cellulare, lavoro, privacy e consenso a
   ricevere email e SMS di TaxScan (obbligatorio per avere la guida, casella separata e non spuntata);
2. codice di 6 cifre via SMS al cellulare (Brevo, transazionale);
3. codice di 6 cifre via email (lo stesso sistema dell'accesso, Resend);
4. a verifiche fatte: link personale per scaricare il PDF (con il nome in fondo a ogni pagina), email con lo stesso
   link, contatto nella lista Brevo della guida, invito ad aprire la dashboard e a prenotare una chiamata facoltativa.
Dentro la dashboard la guida e' anche tra le cose «Da fare» (/api/prova/guida).

Su Render servono: BREVO_API_KEY (con crediti SMS), BREVO_LISTA_GUIDA (id numerico della lista), facoltativo
SMS_MITTENTE (max 11 lettere, predefinito TaxScan). Senza BREVO_API_KEY l'SMS non parte e la pagina lo dice.
"""
import hashlib
import html
import io
import os
import re
import secrets
import threading
import time
from pathlib import Path

import requests

import db
import emailtpl

QUI = Path(__file__).parent
BASE_PDF = QUI / "static" / "guida" / "guida_base.pdf"
COPERTINA = QUI / "static" / "guida" / "copertina.jpg"
NOME_FILE = "Guida_al_Risparmio_Fiscale_Forfettario_2027_TaxScan.pdf"
TITOLO = "Guida al Risparmio Fiscale - Forfettario 2027"
CONSENSO_TESTO = ("Per avere la guida gratis accetto di ricevere da TaxScan email e SMS su tasse, scadenze e "
                  "servizi per la partita IVA. Posso cancellarmi quando voglio.")
LAVORI = {"professionista": "Libero professionista", "cassa": "Professionista con cassa (albo)",
          "artigiano": "Artigiano", "commerciante": "Commerciante o vendita online",
          "apertura": "Sto per aprire la partita IVA", "altro": "Altro"}

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,200}\.[^@\s]{2,}$")
_ok = False
_lock = threading.Lock()
_SMS_IP: dict = {}
_SMS_NUM: dict = {}
ULTIMO_ERRORE_SMS = ""


def _e(x):
    return html.escape(str(x if x is not None else ""))


def _tabella():
    global _ok
    if _ok:
        return
    with _lock:
        if _ok:
            return
        with db._connetti() as conn:
            with conn.cursor() as cur:
                cur.execute("""CREATE TABLE IF NOT EXISTS guida_lead (
                    id TEXT PRIMARY KEY, email TEXT NOT NULL, nome TEXT NOT NULL, cellulare TEXT NOT NULL,
                    lavoro TEXT NOT NULL DEFAULT '', consenso TEXT NOT NULL, consenso_il TIMESTAMPTZ NOT NULL DEFAULT now(),
                    ip TEXT NOT NULL DEFAULT '', sms_hash TEXT NOT NULL DEFAULT '', sms_creato DOUBLE PRECISION NOT NULL DEFAULT 0,
                    sms_tentativi INTEGER NOT NULL DEFAULT 0, sms_invii TEXT NOT NULL DEFAULT '',
                    sms_ok TIMESTAMPTZ, email_ok TIMESTAMPTZ, token TEXT UNIQUE, scaricata INTEGER NOT NULL DEFAULT 0,
                    brevo BOOLEAN NOT NULL DEFAULT false, origine TEXT NOT NULL DEFAULT '',
                    creato TIMESTAMPTZ NOT NULL DEFAULT now())""")
                cur.execute("CREATE INDEX IF NOT EXISTS guida_lead_email ON guida_lead (email)")
            conn.commit()
        _ok = True


def _q(sql, args=(), uno=False, scrivi=False):
    _tabella()
    with db._connetti() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            r = cur.fetchone() if uno else None
        conn.commit()
    return r


def _h(codice: str, lid: str) -> str:
    return hashlib.sha256(f"{lid}:{codice}".encode()).hexdigest()


def cellulare_normale(t: str) -> str:
    """Numero in formato internazionale senza spazi (+393331234567). Senza prefisso si intende Italia."""
    t = re.sub(r"[^\d+]", "", str(t or ""))
    if t.startswith("00"):
        t = "+" + t[2:]
    if not t.startswith("+"):
        t = "+39" + t.lstrip("0") if not t.startswith("39") or len(t) < 11 else "+" + t
    cifre = t[1:]
    if not cifre.isdigit() or not 8 <= len(cifre) <= 15:
        return ""
    if cifre.startswith("39") and not re.match(r"^393\d{8,9}$", cifre):
        return ""   # in Italia serve un cellulare (inizia con 3)
    return "+" + cifre


# ------------------------------------------------------------------ invii

def manda_sms(numero: str, testo: str) -> None:
    key = (os.environ.get("BREVO_API_KEY") or "").strip()
    if not key:
        raise RuntimeError("BREVO_API_KEY non impostata")
    mitt = re.sub(r"[^A-Za-z0-9]", "", os.environ.get("SMS_MITTENTE", "TaxScan"))[:11] or "TaxScan"
    corpo = {"sender": mitt, "recipient": numero.lstrip("+"), "content": testo, "type": "transactional"}
    testa = {"api-key": key, "accept": "application/json", "content-type": "application/json"}
    r = requests.post("https://api.brevo.com/v3/transactionalSMS/send", headers=testa, json=corpo, timeout=15)
    if r.status_code == 404:   # versioni precedenti delle API Brevo
        r = requests.post("https://api.brevo.com/v3/transactionalSMS/sms", headers=testa, json=corpo, timeout=15)
    if r.status_code >= 300:
        raise RuntimeError(f"Brevo SMS {r.status_code}: {r.text[:200]}")


def _brevo_contatto(lead: dict) -> bool:
    key = (os.environ.get("BREVO_API_KEY") or "").strip()
    lista = (os.environ.get("BREVO_LISTA_GUIDA") or "").strip()
    if not key:
        return False
    nome = lead["nome"].split(" ", 1)
    corpo = {"email": lead["email"], "updateEnabled": True,
             "attributes": {"NOME": nome[0], "COGNOME": nome[1] if len(nome) > 1 else "", "SMS": lead["cellulare"],
                            "LAVORO": LAVORI.get(lead["lavoro"], lead["lavoro"]), "FONTE": "Guida forfettario 2027"}}
    if lista.isdigit():
        corpo["listIds"] = [int(lista)]
    try:
        r = requests.post("https://api.brevo.com/v3/contacts", headers={"api-key": key, "accept": "application/json",
                          "content-type": "application/json"}, json=corpo, timeout=15)
        if r.status_code >= 300 and "SMS" in r.text:   # numero gia' usato da un altro contatto: salvo senza SMS
            corpo["attributes"].pop("SMS", None)
            r = requests.post("https://api.brevo.com/v3/contacts", headers={"api-key": key, "accept": "application/json",
                              "content-type": "application/json"}, json=corpo, timeout=15)
        if r.status_code >= 300:
            print(f"guida: contatto Brevo non salvato {r.status_code} {r.text[:200]}")
            return False
        return True
    except Exception as e:
        print(f"guida: contatto Brevo non salvato: {e}")
        return False


# ------------------------------------------------------------------ percorso

def _lead(lid: str) -> dict | None:
    if not re.match(r"^[A-Za-z0-9_-]{16,40}$", str(lid or "")):
        return None
    r = _q("SELECT id,email,nome,cellulare,lavoro,sms_hash,sms_creato,sms_tentativi,sms_invii,sms_ok,email_ok,token "
           "FROM guida_lead WHERE id=%s", (lid,), uno=True)
    if not r:
        return None
    k = ["id", "email", "nome", "cellulare", "lavoro", "sms_hash", "sms_creato", "sms_tentativi", "sms_invii", "sms_ok",
         "email_ok", "token"]
    return dict(zip(k, r))


def _manda_codice_sms(lead: dict) -> dict:
    ora = time.time()
    invii = [float(x) for x in (lead.get("sms_invii") or "").split(",") if x]
    invii = [t for t in invii if ora - t < 3600]
    if invii and ora - invii[-1] < 60:
        return {"ok": False, "errore": f"Aspetta {int(60 - (ora - invii[-1]))} secondi prima di chiedere un altro SMS."}
    if len(invii) >= 3:
        return {"ok": False, "errore": "Hai già chiesto 3 SMS nell'ultima ora: riprova più tardi."}
    # limite anche per numero (chi rifa' il modulo con lo stesso cellulare): 3 SMS l'ora, 6 al giorno
    per_num = [t for t in _SMS_NUM.get(lead["cellulare"], []) if ora - t < 86400]
    if len([t for t in per_num if ora - t < 3600]) >= 3 or len(per_num) >= 6:
        return {"ok": False, "errore": "A questo numero ho già mandato troppi SMS: riprova più tardi."}
    codice = f"{secrets.randbelow(1_000_000):06d}"
    _SMS_NUM[lead["cellulare"]] = per_num + [ora]
    try:
        manda_sms(lead["cellulare"], f"{codice} e' il tuo codice TaxScan per la Guida al Risparmio Fiscale. Scade tra 10 minuti.")
    except Exception as e:
        print(f"guida: SMS non mandato: {e}")
        global ULTIMO_ERRORE_SMS
        ULTIMO_ERRORE_SMS = re.sub(r"\d{1,3}(\.\d{1,3}){3}", "x.x.x.x", str(e))[:160]   # mai la chiave: solo la risposta di Brevo
        _SMS_NUM[lead["cellulare"]] = _SMS_NUM.get(lead["cellulare"], [])[:-1]          # un invio fallito non conta nel limite
        return {"ok": False, "errore": "Non riesco a mandare l'SMS in questo momento. Controlla il numero o riprova tra poco."}
    invii.append(ora)
    _q("UPDATE guida_lead SET sms_hash=%s, sms_creato=%s, sms_tentativi=0, sms_invii=%s WHERE id=%s",
       (_h(codice, lead["id"]), ora, ",".join(f"{t:.0f}" for t in invii), lead["id"]), scrivi=True)
    return {"ok": True}


def inizia(dati: dict, ip: str = "") -> dict:
    nome = re.sub(r"\s+", " ", str(dati.get("nome") or "")).strip()[:80]
    email = str(dati.get("email") or "").strip().lower()[:200]
    cell = cellulare_normale(dati.get("cellulare"))
    lavoro = str(dati.get("lavoro") or "")
    if len(nome) < 2:
        return {"ok": False, "campo": "nome", "errore": "Scrivi il tuo nome."}
    if not _EMAIL.match(email):
        return {"ok": False, "campo": "email", "errore": "Scrivi un'email valida, così: nome@esempio.it."}
    if not cell:
        return {"ok": False, "campo": "cellulare", "errore": "Scrivi un numero di cellulare valido (per esempio 333 123 4567)."}
    if lavoro not in LAVORI:
        return {"ok": False, "campo": "lavoro", "errore": "Scegli che lavoro fai."}
    if dati.get("privacy") is not True or dati.get("consenso") is not True:
        return {"ok": False, "campo": "consenso", "errore": "Per avere la guida servono entrambe le caselle."}
    ora = time.time()
    lista = [t for t in _SMS_IP.get(ip, []) if ora - t < 3600]
    if ip and len(lista) >= 6:
        return {"ok": False, "errore": "Troppe richieste da questa connessione: riprova tra un'ora."}
    _SMS_IP[ip] = lista + [ora]
    lid = secrets.token_urlsafe(18)
    _q("INSERT INTO guida_lead (id,email,nome,cellulare,lavoro,consenso,ip,origine) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
       (lid, email, nome, cell, lavoro, CONSENSO_TESTO, ip[:60], str(dati.get("origine") or "")[:120]), scrivi=True)
    esito = _manda_codice_sms(_lead(lid))
    if not esito["ok"]:
        return esito
    try:
        db.registra_evento("guida_inizio", lid, {"lavoro": lavoro})
    except Exception:
        pass
    return {"ok": True, "lid": lid, "cellulare": cell[:3] + " " + "•" * (len(cell) - 7) + " " + cell[-4:]}


def conferma_sms(lid: str, codice: str) -> dict:
    lead = _lead(lid)
    if not lead:
        return {"ok": False, "errore": "Richiesta non trovata: ricarica la pagina e riparti."}
    if lead["sms_ok"]:
        return _passa_a_email(lead)
    codice = re.sub(r"\D", "", str(codice or ""))
    if lead["sms_tentativi"] >= 5:
        return {"ok": False, "errore": "Troppi tentativi: chiedi un nuovo SMS."}
    if time.time() - float(lead["sms_creato"] or 0) > 600:
        return {"ok": False, "errore": "Il codice è scaduto: chiedi un nuovo SMS."}
    if not lead["sms_hash"] or _h(codice, lid) != lead["sms_hash"]:
        _q("UPDATE guida_lead SET sms_tentativi=sms_tentativi+1 WHERE id=%s", (lid,), scrivi=True)
        return {"ok": False, "errore": "Il codice non è giusto: controlla l'SMS e riprova."}
    _q("UPDATE guida_lead SET sms_ok=now(), sms_hash='' WHERE id=%s", (lid,), scrivi=True)
    return _passa_a_email(lead)


def _passa_a_email(lead: dict) -> dict:
    import auth
    try:
        auth.manda_codice(lead["email"])
    except Exception as e:
        print(f"guida: email codice non mandata: {e}")
        return {"ok": False, "errore": "Cellulare confermato, ma non riesco a mandarti l'email adesso: tocca «Rimanda l'email» tra poco."}
    return {"ok": True, "passo": "email", "email": lead["email"]}


def rimanda(lid: str, tipo: str) -> dict:
    lead = _lead(lid)
    if not lead:
        return {"ok": False, "errore": "Richiesta non trovata: ricarica la pagina e riparti."}
    if tipo == "sms":
        return _manda_codice_sms(lead)
    if not lead["sms_ok"]:
        return {"ok": False, "errore": "Prima conferma il cellulare."}
    return _passa_a_email(lead)


def conferma_email(lid: str, codice: str) -> dict:
    import auth
    lead = _lead(lid)
    if not lead or not lead["sms_ok"]:
        return {"ok": False, "errore": "Prima conferma il cellulare."}
    if not lead["email_ok"]:
        try:
            auth.verifica_codice(lead["email"], re.sub(r"\D", "", str(codice or "")))
        except ValueError:
            return {"ok": False, "errore": "Il codice non è giusto o è scaduto: controlla anche lo spam, o chiedine uno nuovo."}
        token = secrets.token_urlsafe(24)
        _q("UPDATE guida_lead SET email_ok=now(), token=%s WHERE id=%s", (token, lid), scrivi=True)
        lead["token"] = token
        threading.Thread(target=_dopo_verifica, args=(dict(lead),), daemon=True).start()
        try:
            db.registra_evento("guida_iscritto", lid, {"lavoro": lead["lavoro"]})
        except Exception:
            pass
    return {"ok": True, "scarica": f"/guida/scarica/{lead['token']}", "nome": lead["nome"].split(" ")[0]}


def _dopo_verifica(lead: dict) -> None:
    if _brevo_contatto(lead):
        _q("UPDATE guida_lead SET brevo=true WHERE id=%s", (lead["id"],), scrivi=True)
    try:
        import auth
        link = f"{emailtpl.PUBLIC_URL}/guida/scarica/{lead['token']}"
        auth.manda_email(lead["email"], "La tua Guida al Risparmio Fiscale - Forfettario 2027", emailtpl.cornice(
            f"Ecco la tua guida, {lead['nome'].split(' ')[0]}",
            "<p>Grazie per aver confermato email e cellulare. Questa è la tua copia personale della <b>Guida al Risparmio Fiscale - "
            "Forfettario 2027</b>: quanto paghi, quando, e come pagare meno restando in regola.</p>"
            "<p>A febbraio ti mandiamo la versione aggiornata con i valori INPS 2027.</p>",
            ("Scarica la guida", link),
            f"<p style='font-size:13px;color:#3d4a73'>Vuoi vedere i tuoi numeri? <a href='{emailtpl.PUBLIC_URL}/colloquio/nuovo?src=guida'>"
            "Apri la tua dashboard gratuita</a>: in due minuti calcoli quanto mettere da parte e quanto puoi risparmiare.</p>"))
    except Exception as e:
        print(f"guida: email con la guida non mandata: {e}")


# ------------------------------------------------------------------ PDF personale

_BASE: bytes | None = None


def pdf_personale(nome: str) -> bytes:
    """La guida con «Copia personale di <nome>» in fondo a ogni pagina (dalla terza)."""
    global _BASE
    from pypdf import PdfReader, PdfWriter
    from reportlab.lib.colors import Color
    from reportlab.pdfgen import canvas
    if _BASE is None:
        _BASE = BASE_PDF.read_bytes()
    nome = re.sub(r"[^\w À-ÿ'.-]", "", str(nome or ""))[:60].strip() or "chi l'ha scaricata"
    base = PdfReader(io.BytesIO(_BASE))
    w, h = float(base.pages[0].mediabox.width), float(base.pages[0].mediabox.height)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(w, h))
    c.setFont("Helvetica", 6.6)
    c.setFillColor(Color(0.6, 0.63, 0.72))
    c.drawRightString(w - 62.4 - 26, 19.6, f"Copia personale di {nome}")   # a destra, prima del numero di pagina
    c.save()
    timbro = PdfReader(io.BytesIO(buf.getvalue())).pages[0]
    out = PdfWriter()
    for i, p in enumerate(base.pages):
        pagina_out = out.add_page(p)   # prima nel writer, poi il timbro (pypdf 7 non timbra pagine fuori dal writer)
        if i >= 2:
            pagina_out.merge_page(timbro)
    try:
        out.metadata = {"/Title": TITOLO, "/Author": "TaxScan", "/Subject": f"Copia personale di {nome}"}
    except Exception as e:
        print(f"guida: metadati non scritti: {e!r}")
    o = io.BytesIO()
    out.write(o)
    return o.getvalue()


def scarica(token: str) -> tuple[bytes, str] | None:
    if not re.match(r"^[A-Za-z0-9_-]{20,60}$", str(token or "")):
        return None
    r = _q("SELECT id, nome FROM guida_lead WHERE token=%s AND email_ok IS NOT NULL", (token,), uno=True)
    if not r:
        return None
    _q("UPDATE guida_lead SET scaricata=scaricata+1 WHERE id=%s", (r[0],), scrivi=True)
    return pdf_personale(r[1]), NOME_FILE


def per_dashboard(c: str) -> bytes | None:
    """Download dalla sezione «Da fare»: il nome dal profilo, altrimenti dall'email."""
    if not re.match(r"^[A-Za-z0-9_-]{4,64}$", str(c or "")):
        return None
    d = db.carica_dashboard(c)
    if d is None:
        return None
    sch = d.get("_scheda") or {}
    nome = " ".join(x for x in [sch.get("nome"), sch.get("cognome")] if x) or str(d.get("nome") or "")
    if not nome:
        try:
            import azioni
            nome = azioni.verificata(c)[0]
        except Exception:
            nome = ""
    try:
        db.registra_evento("guida_dashboard", c)
    except Exception:
        pass
    return pdf_personale(nome)


# ------------------------------------------------------------------ pagina pubblica

def pagina() -> str:
    import privacy
    head = privacy.pagina().split("</style>", 1)[0].replace("<title>Privacy - TaxScan</title>",
                                                             "<title>Guida al Risparmio Fiscale - Forfettario 2027, gratis | TaxScan</title>")
    opz = "".join(f'<option value="{k}">{_e(v)}</option>' for k, v in LAVORI.items())
    stile = """
main{max-width:980px}
.eroe{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.05fr);gap:28px;align-items:start;margin-top:10px}
.cop{border-radius:16px;overflow:hidden;box-shadow:0 18px 40px rgba(18,36,82,.18);background:#cfcbcb}
.cop img{display:block;width:100%;height:auto}
.kick{font-family:var(--f-tit);font-weight:700;color:var(--accent-ink);letter-spacing:.1em;text-transform:uppercase;font-size:12px}
h1{font-size:32px;line-height:1.12;margin:6px 0 10px}
.lead{font-size:16px;color:var(--soft);margin:0 0 14px}
.punti{list-style:none;padding:0;margin:0 0 18px}.punti li{padding:6px 0 6px 28px;position:relative}
.punti li:before{content:"";position:absolute;left:4px;top:13px;width:12px;height:7px;border-left:2.5px solid #05a89e;border-bottom:2.5px solid #05a89e;transform:rotate(-45deg)}
.f label{display:block;font-weight:600;font-size:14px;margin:10px 0 0}
.f input[type=text],.f input[type=email],.f input[type=tel],.f select,.f input.cod{display:block;width:100%;font:inherit;font-size:16px;padding:11px 13px;margin-top:5px;border-radius:10px;border:1px solid var(--line);background:var(--card);color:var(--ink)}
.f .due{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:10px}
.f .chk{display:flex;gap:10px;align-items:flex-start;font-weight:400;font-size:13.5px;line-height:1.45;margin-top:12px}
.f .chk input{width:18px;height:18px;margin-top:2px;flex:none}
.btn{display:block;width:100%;margin-top:16px;font:inherit;font-weight:700;font-size:16px;padding:14px 18px;border:0;border-radius:12px;background:var(--accent);color:#fff;cursor:pointer}
.btn[disabled]{opacity:.6;cursor:wait}
.err{color:#b42318;font-size:14px;margin-top:10px;min-height:1px}
.nota{font-size:12.5px;color:var(--soft);margin-top:10px}
input.cod{letter-spacing:.4em;font-size:24px!important;text-align:center;font-weight:700}
.lnk{background:none;border:0;color:var(--accent-ink);font:inherit;font-size:14px;text-decoration:underline;cursor:pointer;padding:0;margin-top:10px}
.ok h2{margin-top:0}.ok .btn{text-align:center;text-decoration:none}
.ok .sec{display:block;text-align:center;margin-top:10px;padding:12px;border:1px solid var(--line);border-radius:12px;text-decoration:none;font-weight:600}
.dentro{margin:34px 0 0}.dentro h2{font-size:20px}
.parti{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-top:10px}
.parti div{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px;font-size:14px}
.parti b{display:block;font-family:var(--f-tit);font-size:15px;margin-bottom:2px}
[hidden]{display:none!important}
@media(max-width:760px){.eroe{grid-template-columns:minmax(0,1fr)}.cop{max-width:230px;margin:0 auto}.parti{grid-template-columns:minmax(0,1fr)}h1{font-size:27px}.f .due{grid-template-columns:minmax(0,1fr)}}
"""
    corpo = f"""</style>
<meta name="description" content="Scarica gratis la Guida al Risparmio Fiscale - Forfettario 2027: quanto paghi, le scadenze, le novità 2027 e come pagare meno in regola. 72 pagine illustrate, in parole semplici.">
<meta property="og:title" content="Guida al Risparmio Fiscale - Forfettario 2027, gratis">
<meta property="og:image" content="{emailtpl.PUBLIC_URL}/guida/copertina.jpg">
</head><body><main>
<a href="/" style="text-decoration:none"><div class="logo">Tax<span>Scan</span></div></a>
<div class="eroe">
<div class="cop"><img src="/guida/copertina.jpg" alt="Copertina della Guida al Risparmio Fiscale - Forfettario 2027: l'assistente di TaxScan mostra le tasse che scendono, con un salvadanaio e i personaggi della guida" width="900" height="1273"></div>
<div>
<div class="kick">Gratis · PDF · 72 pagine</div>
<h1>Guida al Risparmio Fiscale<br>Forfettario 2027</h1>
<p class="lead">Quanto paghi davvero, quando, e come pagare meno restando in regola. In parole semplici, con esempi veri e le novità della legge di bilancio 2027.</p>
<ul class="punti">
<li>Le nuove soglie 2027: 100.000 € per l'imposta, 85.000 € per l'IVA</li>
<li>Contributi e imposta calcolati per professionisti, artigiani e commercianti</li>
<li>Il secondo anno senza sorprese: saldi, acconti e F24 spiegati</li>
<li>Le attività con coefficienti diversi: il modo più efficace per pagare meno</li>
</ul>
<div class="card">
<form class="f" id="f1" novalidate>
<label>Nome e cognome<input type="text" id="nome" autocomplete="name" maxlength="80" required></label>
<div class="due">
<label>Email<input type="email" id="email" autocomplete="email" inputmode="email" maxlength="200" required></label>
<label>Cellulare<input type="tel" id="cellulare" autocomplete="tel" inputmode="tel" placeholder="333 123 4567" maxlength="20" required></label>
</div>
<label>Che lavoro fai?<select id="lavoro" required><option value="">Scegli…</option>{opz}</select></label>
<label class="chk"><input type="checkbox" id="privacy"> <span>Ho letto l'<a href="/privacy" target="_blank">informativa privacy</a>.</span></label>
<label class="chk"><input type="checkbox" id="consenso"> <span>{_e(CONSENSO_TESTO)}</span></label>
<button class="btn" id="b1" type="submit">Ricevi la guida gratis</button>
<div class="err" id="e1" aria-live="polite"></div>
<p class="nota">Ti mandiamo un codice via SMS e uno via email per confermare che i contatti sono tuoi. Niente spam: tasse, scadenze e novità utili.</p>
</form>
<form class="f" id="f2" hidden novalidate>
<h2 style="margin-top:0">Controlla il telefono</h2>
<p>Ti ho mandato un SMS con un codice di 6 cifre al numero <b id="tel"></b>.</p>
<label>Codice SMS<input class="cod" id="c2" inputmode="numeric" autocomplete="one-time-code" maxlength="6"></label>
<button class="btn" id="b2" type="submit">Conferma il cellulare</button>
<div class="err" id="e2" aria-live="polite"></div>
<button class="lnk" type="button" id="r2">Non è arrivato? Mandalo di nuovo</button>
</form>
<form class="f" id="f3" hidden novalidate>
<h2 style="margin-top:0">Ultimo passo: la tua email</h2>
<p>Cellulare confermato. Ora ti ho mandato un codice di 6 cifre a <b id="mail"></b> (guarda anche nello spam).</p>
<label>Codice email<input class="cod" id="c3" inputmode="numeric" autocomplete="one-time-code" maxlength="6"></label>
<button class="btn" id="b3" type="submit">Conferma e scarica la guida</button>
<div class="err" id="e3" aria-live="polite"></div>
<button class="lnk" type="button" id="r3">Non è arrivata? Mandala di nuovo</button>
</form>
<div class="ok" id="f4" hidden>
<h2>Ecco la tua guida, <span id="nm"></span></h2>
<p>Ti abbiamo mandato anche un'email con il link, così la ritrovi quando vuoi.</p>
<a class="btn" id="dl" href="#">Scarica la guida (PDF)</a>
<a class="sec" href="/colloquio/nuovo?src=guida">Apri la tua dashboard gratuita: vedi quanto puoi risparmiare</a>
<a class="sec" href="{_e(_calendly())}" target="_blank" rel="noopener">Prenota una chiamata gratuita di 15 minuti (facoltativa)</a>
</div>
</div>
</div>
</div>
<section class="dentro">
<h2>Cosa c'è dentro</h2>
<div class="parti">
<div><b>1. Il forfettario in parole semplici</b>Chi può entrare, i coefficienti, come si apre, il 5% dei primi anni.</div>
<div><b>2. Quanto pago davvero</b>Imposta e contributi, conto per conto, e quanto mettere da parte.</div>
<div><b>3. Le scadenze</b>Calendario 2027, saldi e acconti, F24, ravvedimento, rate.</div>
<div><b>4. Come pagare meno, in regola</b>Più attività, riduzione INPS, acconti, soglia, errori da evitare.</div>
<div><b>5. Tutti i giorni</b>Fattura, fattura elettronica, estero, dichiarazione dei redditi.</div>
<div><b>6. Casi frequenti</b>Dipendente, pensionato, NASpI, maternità, creator, affitti brevi, vendite online.</div>
</div>
<p class="s" style="margin-top:18px">Informazioni generali aggiornate a novembre 2026, con le novità previste dal disegno di legge di bilancio 2027: non sostituiscono il parere di un professionista.</p>
</section>
</main>
<script>
(function(){{var L='';function $(i){{return document.getElementById(i)}}
function post(u,d){{return fetch(u,{{method:'POST',headers:{{'content-type':'application/json'}},body:JSON.stringify(d)}}).then(function(r){{return r.json()}}).catch(function(){{return {{ok:false,errore:'Connessione assente: riprova.'}}}})}}
function busy(b,on,t){{b.disabled=on;if(t)b.textContent=t}}
function mostra(n){{['f1','f2','f3','f4'].forEach(function(i){{$(i).hidden=i!==n}})}}
$('f1').onsubmit=function(e){{e.preventDefault();var b=$('b1');$('e1').textContent='';busy(b,true,'Ti mando l\\u2019SMS…');
 post('/api/guida/inizia',{{nome:$('nome').value,email:$('email').value,cellulare:$('cellulare').value,lavoro:$('lavoro').value,privacy:$('privacy').checked,consenso:$('consenso').checked,origine:location.search.slice(1,120)}}).then(function(j){{busy(b,false,'Ricevi la guida gratis');
 if(!j.ok){{$('e1').textContent=j.errore||'Qualcosa non va: riprova.';if(j.campo&&$(j.campo))$(j.campo).focus();return}}L=j.lid;$('tel').textContent=j.cellulare;mostra('f2');$('c2').focus()}})}};
$('f2').onsubmit=function(e){{e.preventDefault();var b=$('b2');$('e2').textContent='';busy(b,true,'Controllo…');
 post('/api/guida/sms',{{lid:L,codice:$('c2').value}}).then(function(j){{busy(b,false,'Conferma il cellulare');if(!j.ok){{$('e2').textContent=j.errore;return}}$('mail').textContent=j.email;mostra('f3');$('c3').focus()}})}};
$('f3').onsubmit=function(e){{e.preventDefault();var b=$('b3');$('e3').textContent='';busy(b,true,'Controllo…');
 post('/api/guida/email',{{lid:L,codice:$('c3').value}}).then(function(j){{busy(b,false,'Conferma e scarica la guida');if(!j.ok){{$('e3').textContent=j.errore;return}}$('nm').textContent=j.nome;$('dl').href=j.scarica;mostra('f4');location.href=j.scarica}})}};
$('r2').onclick=function(){{post('/api/guida/rimanda',{{lid:L,tipo:'sms'}}).then(function(j){{$('e2').textContent=j.ok?'SMS mandato di nuovo.':j.errore}})}};
$('r3').onclick=function(){{post('/api/guida/rimanda',{{lid:L,tipo:'email'}}).then(function(j){{$('e3').textContent=j.ok?'Email mandata di nuovo.':j.errore}})}};
}})();
</script></body></html>"""
    return head + stile + corpo


def _calendly() -> str:
    try:
        import dati_fisco as D
        return D.CONTATTI["consulenza_gratuita"].replace("utm_source=taxscan", "utm_source=taxscan_guida")
    except Exception:
        return "/chi-siamo"
