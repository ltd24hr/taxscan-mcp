"""TaxScan - pagamenti: chi ha attivato TaxScan (47 EUR per 12 mesi), l'email di acquisto dopo l'analisi e il report a chi paga.

Il percorso:
1. la persona fa l'Ottimizzazione fiscale e vede quanto puo' risparmiare (gratis);
2. chiede il report: se non ha ancora pagato, i dati del report si salvano e le arriva l'EMAIL DI ACQUISTO
   (il suo risparmio, l'offerta di lancio, la garanzia, il pulsante per la pagina pubblica /acquista);
3. paga (Stripe): il pagamento arriva al webhook, la situazione si segna come «attiva» e il report PDF parte via email;
4. da quel momento si aprono anche «Da fare» e «Bandi e agevolazioni».

Si attiva da solo quando su Render c'e' ACQUISTA_LINK (il link di pagamento): senza, tutto resta aperto come prima.
Su Render servono anche STRIPE_WEBHOOK_SECRET (la chiave «whsec_...» del webhook Stripe, evento checkout.session.completed).
Nel Payment Link di Stripe conviene impostare, dopo il pagamento, il ritorno a  https://taxscan.it/prova?pagato=1
Servizio aggiuntivo «Invio allo SDI» (59 EUR, 100 fatture, 12 mesi): ACQUISTA_LINK_SDI e' il Payment Link di TaxScan + SDI,
ACQUISTA_LINK_SOLO_SDI quello del solo servizio (per chi ha gia' TaxScan); SDI_PAYMENT_LINKS e SDI_SOLO_PAYMENT_LINKS i loro
id «plink_...», separati da virgola, per riconoscerli nel webhook.
Chi paga in altro modo (bonifico) si attiva a mano: /admin/pagato?chiave=...&email=...  (oppure &c=...).
"""
import datetime
import hashlib
import hmac
import json
import os
import re
import time
from urllib.parse import urlencode

import db

PREZZO = 47
PREZZO_PIENO = 589
OFFERTA = "Offerta di lancio: 12 mesi a 47 € invece di 589 €"
GARANZIA = ("Garanzia soddisfatto o rimborsato: se non ottieni un risparmio fiscale almeno doppio rispetto al costo "
            "del software, ti rimborsiamo tutto e non paghi.")
_ID = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,200}\.[^@\s]{2,}$")


def attivo() -> bool:
    """Il pagamento e' attivo solo quando esiste il link di pagamento: prima, nessuna sezione si chiude."""
    return (os.environ.get("ACQUISTA_LINK") or "").strip().startswith("https://")


# ------------------------------------------------------------------ archivio (tabella prova_doc)

def _get(path: str):
    try:
        import prova
        prova._tabella()
        with db._connetti() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT dati FROM prova_doc WHERE path = %s", (path,))
                r = cur.fetchone()
        return r[0] if r else None
    except Exception as e:
        print(f"pagamenti: lettura {path} non riuscita: {e}")
        return None


def _set(path: str, dati: dict) -> None:
    import prova
    from psycopg2.extras import Json
    prova._tabella()
    with db._connetti() as conn:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO prova_doc (path, dati) VALUES (%s, %s) "
                        "ON CONFLICT (path) DO UPDATE SET dati = EXCLUDED.dati, aggiornato = now()", (path, Json(dati)))
        conn.commit()


def _email_di(c: str) -> str:
    try:
        import azioni
        return azioni.email_attiva(c) or ""
    except Exception:
        return ""


def _c_di_email(email: str) -> str:
    """La situazione di chi ha confermato questa email nell'app (o e' iscritto con quella email)."""
    email = (email or "").strip().lower()
    if not email:
        return ""
    try:
        with db._connetti() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT c FROM prova_email WHERE email = %s ORDER BY "
                            "coalesce((to_jsonb(prova_email)->>'verificata')::boolean, false) DESC, creato DESC LIMIT 1", (email,))
                r = cur.fetchone()
                if r:
                    return r[0]
        return db.dashboard_di_utente(email) or ""
    except Exception:
        return ""


def pagato(c: str) -> bool:
    if not c or not _ID.match(c):
        return False
    if _get("pagato/" + c):
        return True
    em = _email_di(c)
    return bool(em and _get("pagato_email/" + em))


def scadenza(c: str) -> str:
    d = _get("pagato/" + c) or (_get("pagato_email/" + _email_di(c)) if _email_di(c) else None) or {}
    return str(d.get("fino_al") or "")


def link_checkout(c: str = "", email: str = "", fonte: str = "app") -> str:
    import emailtpl
    q = {k: v for k, v in (("c", c), ("email", email), ("utm_source", fonte)) if v}
    return f"{emailtpl.PUBLIC_URL}/acquista" + ("?" + urlencode(q) if q else "")


def per_pagina(c: str) -> dict:
    """Per la pagina dell'app: se il pagamento e' attivo, se questa persona ha gia' pagato e dove si paga."""
    if not attivo():
        return {"on": False, "ok": True, "link": ""}
    ok = pagato(c)
    try:
        import guida
        promo = (not ok) and guida.promo_attiva()
    except Exception:
        promo = False
    return {"on": True, "ok": ok, "link": "" if ok else link_checkout(c, _email_di(c), "app"), "fino": scadenza(c) if ok else "",
            "promo6": promo, "em": _email_di(c) if promo else ""}


# ------------------------------------------------------------------ il report: si salva, e parte a chi paga

def salva_dati_report(c: str, pulito: dict) -> None:
    if c and _ID.match(c):
        try:
            _set("report/" + c, {"dati": pulito, "salvato": datetime.datetime.now().isoformat(timespec="seconds")})
        except Exception as e:
            print(f"pagamenti: dati del report non salvati: {e}")


def _eur(x) -> str:
    return f"{int(round(float(x or 0))):,}".replace(",", ".") + " €"


def email_acquisto(c: str, email: str, pulito: dict) -> bool:
    """L'email dopo l'analisi: il suo risparmio, l'offerta di lancio, la garanzia e il pulsante per acquistare.
    Una al giorno al massimo per situazione (se l'analisi si ripete, non la tempestiamo)."""
    import requests
    import auth
    import emailtpl
    if not (auth.RESEND_API_KEY and email and _EMAIL.match(email)):
        return False
    ultimo = _get("email_acquisto/" + c) or {}
    ris = float(pulito.get("risparmio") or 0)
    if ultimo.get("t") and time.time() - float(ultimo["t"]) < 86400 and abs(float(ultimo.get("ris") or 0) - ris) < 1:
        return True
    nome = (str(pulito.get("nome") or "").split(" ")[0] or "").capitalize()
    lav = str(((pulito.get("principale") or {}).get("nome")) or "").strip().rstrip(".")
    lav = (lav[0].lower() + lav[1:]) if len(lav) > 1 and not lav[:2].isupper() else lav
    link = link_checkout(c, email, "email_acquisto")
    sit = pulito.get("situazione") or {}
    bottone = (f"<p style='margin:22px 0'><a href='{emailtpl._e(link)}' style='display:inline-block;background:#4355cc;color:#ffffff;"
               "text-decoration:none;font-weight:700;font-size:17px;padding:14px 24px;border-radius:12px'>Attiva TaxScan a 47 €</a></p>")
    corpo = (f"<p>Ciao{(' ' + emailtpl._e(nome)) if nome else ''},</p>"
             + (f"<p>ho finito l'analisi del tuo lavoro{(' di ' + emailtpl._e(lav)) if lav else ''}: con le fatture impostate come ti propongo "
                f"puoi pagare circa <b>{_eur(ris)} in meno l'anno</b>, cioè {_eur(ris / 12)} in più ogni mese nel tuo netto.</p>"
                if ris > 0 else
                f"<p>ho finito l'analisi del tuo lavoro{(' di ' + emailtpl._e(lav)) if lav else ''}. Con le prestazioni che fai oggi il risparmio è "
                "piccolo, ma ci sono altre cose che possiamo sistemare insieme: scadenze, acconti, contributi.</p>")
             + "<p>Attivando TaxScan ricevi <b>il report completo</b>, con il tuo nome e la tua situazione: cosa ho trovato, come rifare le "
               "fatture e il calcolo passo per passo. E si aprono <b>Da fare</b>, con i passi in ordine da seguire con me, e "
               "<b>Bandi e agevolazioni</b> per la tua attività.</p>"
             + "<p style='font-size:17px'><b>Offerta di lancio: 12 mesi a 47&nbsp;€</b> invece di <s style='color:#8a93ad'>589&nbsp;€</s></p>"
             + f"<p>{emailtpl._e(GARANZIA)}</p>"
             + bottone
             + (f"<p>{emailtpl._e(sit.get('prossima'))}</p>" if sit.get("prossima") else "")
             + "<p style='color:#5b6475;font-size:13px'>Le cifre sono stime fatte sui dati che mi hai dato, non una promessa di risultato. "
               "Se vuoi, un commercialista può verificarle con te.</p>")
    oggetto = ((f"{nome}, " if nome else "") + (f"hai {_eur(ris)} l'anno di risparmio da sbloccare" if ris > 0 else "la tua analisi TaxScan è pronta"))
    try:
        r = requests.post(auth.RESEND_URL, headers={"Authorization": f"Bearer {auth.RESEND_API_KEY}"}, timeout=20,
                          json={"from": auth.MITTENTE, "to": email, "subject": oggetto,
                                "html": emailtpl.cornice("La tua analisi è pronta", corpo)})
        r.raise_for_status()
        _set("email_acquisto/" + c, {"t": time.time(), "ris": ris, "email": email})
        db.registra_evento("email_acquisto", c, {"risparmio": int(ris)})
        return True
    except Exception as e:
        print(f"pagamenti: email di acquisto non inviata: {e}")
        return False


def consegna_report(c: str, email: str, mesi: int = 12, omaggio: bool = False) -> bool:
    """Dopo il pagamento: il report PDF parte via email (se l'analisi c'e' gia'), altrimenti un benvenuto che dice cosa fare."""
    import prova
    import report_pdf
    import requests
    import auth
    import emailtpl
    salvato = (_get("report/" + c) or {}).get("dati") if c else None
    if salvato:
        try:
            pdf = report_pdf.genera_v2(salvato)
            ok = prova._manda_report(email, pdf, salvato.get("nome") or "", float(salvato.get("risparmio") or 0),
                                     (salvato.get("principale") or {}).get("nome") or "", salvato.get("situazione"), c)
            db.registra_evento("report_dopo_pagamento", c or email, {"inviato": ok})
            return ok
        except Exception as e:
            print(f"pagamenti: report dopo il pagamento non inviato: {e}")
    if not auth.RESEND_API_KEY:
        return False
    link = f"{emailtpl.PUBLIC_URL}/prova" + (f"?c={c}&vai=g" if c else "")
    try:
        requests.post(auth.RESEND_URL, headers={"Authorization": f"Bearer {auth.RESEND_API_KEY}"}, timeout=20,
                      json={"from": auth.MITTENTE, "to": email, "subject": "TaxScan è attivo: iniziamo",
                            "html": emailtpl.cornice("TaxScan è attivo", ("<p>Ciao,</p><p>ti abbiamo attivato TaxScan <b>gratis per " + str(mesi) + " mesi</b>: puoi usare tutto, senza carta e senza rinnovo automatico.</p>" if omaggio else "<p>Ciao,</p><p>grazie: TaxScan è attivo per " + str(mesi) + " mesi.</p>")
                                                     + 
                                                     "<p>Il primo passo è l'<b>Ottimizzazione fiscale</b>: carica due o tre fatture e trovo dove "
                                                     "puoi pagare meno. Appena finisce, ti mando il report completo.</p>"
                                                     f"<p><a href='{emailtpl._e(link)}' style='color:#4355cc;font-weight:700'>Inizia l'Ottimizzazione fiscale</a></p>")}).raise_for_status()
        return True
    except Exception as e:
        print(f"pagamenti: benvenuto dopo il pagamento non inviato: {e}")
        return False


def segna_pagato(c: str = "", email: str = "", fonte: str = "", importo: float = PREZZO, rif: str = "", mesi: int = 12) -> dict:
    """La persona ha pagato (o ha un omaggio): «mesi» da oggi, 12 di base. Si ricorda per la situazione e per l'email (cosi' vale su ogni dispositivo)."""
    email = (email or "").strip().lower()
    if email and not _EMAIL.match(email):
        email = ""
    c = c if (c and _ID.match(c)) else _c_di_email(email)
    if not c and not email:
        return {"ok": False, "errore": "Mi serve l'email o la situazione di chi ha pagato."}
    oggi = datetime.date.today()
    mesi = max(1, min(int(mesi or 12), 24))
    fino = _piu_mesi(oggi, mesi)
    rec = {"dal": oggi.isoformat(), "fino_al": fino.isoformat(), "fonte": fonte, "importo": importo, "rif": rif[:80], "email": email, "c": c}
    if rif and _get("pagamento/" + rif):
        return {"ok": True, "gia": True, "c": c}
    if c:
        _set("pagato/" + c, rec)
    if email:
        _set("pagato_email/" + email, rec)
    if rif:
        _set("pagamento/" + rif, rec)
    try:
        db.registra_evento("pagato", c or email, {"fonte": fonte, "importo": importo})
    except Exception:
        pass
    try:
        if fonte not in ("omaggio", "promo6"):   # una prova gratuita non fa scattare il premio a chi ha invitato
            _premia_invito(c)
    except Exception as e:
        print(f"pagamenti: premio invito non assegnato: {e}")
    dest = email or (_email_di(c) if c else "")
    inviato = consegna_report(c, dest, mesi, fonte in ("omaggio", "promo6")) if dest else False
    return {"ok": True, "c": c, "email": dest, "report_inviato": inviato, "fino_al": fino.isoformat()}



# ------------------------------------------------------------------ passaparola
# Ogni persona ha un link d'invito (taxscan.it/?invito=CODICE). Chi arriva da quel link e poi attiva TaxScan
# regala a chi l'ha invitato 3 mesi in piu' (fino a 4 amici, cioe' un anno). L'invitato paga il prezzo normale.
MESI_PREMIO = 3
MAX_PREMI = 4
_COD = re.compile(r"^[A-Za-z0-9]{6,16}$")


def _piu_mesi(d: datetime.date, mesi: int) -> datetime.date:
    m = d.month - 1 + mesi
    a, m = d.year + m // 12, m % 12 + 1
    import calendar
    return datetime.date(a, m, min(d.day, calendar.monthrange(a, m)[1]))


def codice_invito(c: str) -> str:
    if not c or not _ID.match(c):
        return ""
    rec = _get("invito_di/" + c)
    if rec and rec.get("codice"):
        return rec["codice"]
    import secrets
    alf = "abcdefghjkmnpqrstuvwxyz23456789"
    for _ in range(5):
        cod = "".join(secrets.choice(alf) for _ in range(8))
        if not _get("invito/" + cod):
            break
    _set("invito/" + cod, {"c": c})
    _set("invito_di/" + c, {"codice": cod, "premiati": []})
    return cod


def info_invito(c: str) -> dict:
    import emailtpl
    cod = codice_invito(c)
    if not cod:
        return {"ok": False}
    rec = _get("invito_di/" + c) or {}
    n = len(rec.get("premiati") or [])
    return {"ok": True, "on": attivo(), "link": f"{emailtpl.PUBLIC_URL}/?invito={cod}", "amici": n, "mesi": n * MESI_PREMIO,
            "max": MAX_PREMI, "premio": MESI_PREMIO}


def registra_invito(c_nuovo: str, cod: str) -> dict:
    """Chi e' arrivato da un link d'invito: lo ricordo, il premio scatta quando attiva TaxScan."""
    if not c_nuovo or not _ID.match(c_nuovo) or not _COD.match(cod or ""):
        return {"ok": False}
    r = _get("invito/" + cod)
    if not r or r.get("c") == c_nuovo or _get("invitato/" + c_nuovo) or pagato(c_nuovo):
        return {"ok": True, "registrato": False}
    _set("invitato/" + c_nuovo, {"da": r["c"], "quando": datetime.date.today().isoformat(), "premiato": False})
    try:
        db.registra_evento("invito_registrato", c_nuovo, {})
    except Exception:
        pass
    return {"ok": True, "registrato": True}


def _premia_invito(c_nuovo: str) -> None:
    inv = _get("invitato/" + c_nuovo) if c_nuovo else None
    if not inv or inv.get("premiato"):
        return
    c_inv = inv.get("da") or ""
    rec = _get("invito_di/" + c_inv) or {"premiati": []}
    premiati = list(rec.get("premiati") or [])
    inv["premiato"] = True
    _set("invitato/" + c_nuovo, inv)
    if c_nuovo in premiati or len(premiati) >= MAX_PREMI or not _ID.match(c_inv):
        return
    oggi = datetime.date.today()
    p = _get("pagato/" + c_inv) or (_get("pagato_email/" + _email_di(c_inv)) if _email_di(c_inv) else None)
    try:
        base = max(oggi, datetime.date.fromisoformat(str((p or {}).get("fino_al") or "")))
    except ValueError:
        base = oggi
    fino = _piu_mesi(base, MESI_PREMIO)
    nuovo = dict(p) if p else {"dal": oggi.isoformat(), "fonte": "invito", "importo": 0, "rif": "", "email": "", "c": c_inv}
    nuovo["fino_al"] = fino.isoformat()
    nuovo["mesi_regalati"] = int(nuovo.get("mesi_regalati") or 0) + MESI_PREMIO
    _set("pagato/" + c_inv, nuovo)
    premiati.append(c_nuovo)
    rec["premiati"] = premiati
    _set("invito_di/" + c_inv, rec)
    try:
        db.registra_evento("invito_premiato", c_inv, {"amici": len(premiati)})
    except Exception:
        pass
    email = _email_di(c_inv)
    if email:
        try:
            import auth
            import emailtpl
            import requests
            link = f"{emailtpl.PUBLIC_URL}/prova?c={c_inv}"
            requests.post(auth.RESEND_URL, headers={"Authorization": f"Bearer {auth.RESEND_API_KEY}"}, timeout=20,
                          json={"from": auth.MITTENTE, "to": email, "subject": f"Hai {MESI_PREMIO} mesi di TaxScan in più",
                                "html": emailtpl.cornice("Grazie per il passaparola",
                                                         f"<p>Ciao,</p><p>una persona che hai invitato ha appena attivato TaxScan: "
                                                         f"come promesso, hai <b>{MESI_PREMIO} mesi in più</b>. Ora TaxScan è attivo fino al "
                                                         f"<b>{fino.strftime('%d/%m/%Y')}</b>.</p>"
                                                         f"<p><a href='{emailtpl._e(link)}' style='color:#4355cc;font-weight:700'>Apri TaxScan</a></p>")}
                          ).raise_for_status()
        except Exception as e:
            print(f"pagamenti: email del premio invito non inviata: {e}")

# ------------------------------------------------------------------ Stripe

def _firma_ok(corpo: bytes, intestazione: str, segreto: str, tolleranza: int = 600) -> bool:
    try:
        parti = dict(p.split("=", 1) for p in intestazione.split(",") if "=" in p)
        t = int(parti.get("t", "0"))
        firme = [p.split("=", 1)[1] for p in intestazione.split(",") if p.startswith("v1=")]
        if not firme or abs(time.time() - t) > tolleranza:
            return False
        atteso = hmac.new(segreto.encode(), f"{t}.".encode() + corpo, hashlib.sha256).hexdigest()
        return any(hmac.compare_digest(atteso, f) for f in firme)
    except Exception:
        return False


def webhook_stripe(corpo: bytes, intestazione: str) -> tuple[int, dict]:
    segreto = (os.environ.get("STRIPE_WEBHOOK_SECRET") or "").strip()
    if not segreto:
        return 503, {"ok": False, "errore": "webhook non configurato"}
    if not _firma_ok(corpo, intestazione or "", segreto):
        return 400, {"ok": False, "errore": "firma non valida"}
    ev = json.loads(corpo.decode("utf-8"))
    if ev.get("type") not in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
        return 200, {"ok": True, "ignorato": ev.get("type")}
    s = (ev.get("data") or {}).get("object") or {}
    if s.get("payment_status") not in ("paid", "no_payment_required"):
        return 200, {"ok": True, "in_attesa": True}
    email = ((s.get("customer_details") or {}).get("email") or s.get("customer_email") or "").strip().lower()
    plink = str(s.get("payment_link") or "")
    if plink and plink in _elenco("SDI_SOLO_PAYMENT_LINKS"):
        # solo il servizio aggiuntivo di invio allo SDI, per chi ha gia' TaxScan: non allunga l'abbonamento
        import sdi
        c = str(s.get("client_reference_id") or "")
        c = c if _ID.match(c) else _c_di_email(email)
        if s.get("id") and _get("pagamento/" + str(s["id"])):
            return 200, {"ok": True, "gia": True}
        ok = bool(c) and sdi.abbona(c, scadenza(c), str(s.get("id") or ""))
        if s.get("id"):
            _set("pagamento/" + str(s["id"]), {"sdi": True, "c": c, "email": email})
        if not ok:
            print(f"pagamenti: servizio SDI pagato ma situazione non trovata ({email[:3]}...)")
        return 200, {"ok": ok}
    esito = segna_pagato(str(s.get("client_reference_id") or ""), email, "stripe", (s.get("amount_total") or PREZZO * 100) / 100, str(s.get("id") or ""))
    if esito.get("ok") and not esito.get("gia") and plink and plink in _elenco("SDI_PAYMENT_LINKS"):
        try:
            import sdi
            sdi.abbona(esito.get("c") or "", esito.get("fino_al") or "", str(s.get("id") or ""))
        except Exception as e:
            print(f"pagamenti: servizio SDI non attivato: {e}")
    return 200, esito


def _elenco(nome: str) -> list:
    return [x.strip() for x in (os.environ.get(nome) or "").split(",") if x.strip()]


def registra(mcp) -> None:
    from starlette.responses import JSONResponse, HTMLResponse
    import asyncio

    @mcp.custom_route("/api/stripe/webhook", methods=["POST"])
    async def stripe_webhook(request):
        corpo = await request.body()
        try:
            stato, esito = await asyncio.to_thread(webhook_stripe, corpo, request.headers.get("stripe-signature", ""))
        except Exception as e:
            print(f"pagamenti: webhook stripe in errore: {e}")
            return JSONResponse({"ok": False}, status_code=500)
        return JSONResponse(esito, status_code=stato)

    @mcp.custom_route("/api/prova/invito", methods=["POST"])
    async def prova_invito(request):
        try:
            q = await request.json()
            c = str(q.get("c", ""))
            if q.get("op") == "registra":
                esito = await asyncio.to_thread(registra_invito, c, str(q.get("codice", "")))
            else:
                if not _ID.match(c) or not await asyncio.to_thread(db.carica_dashboard, c):
                    return JSONResponse({"ok": False}, status_code=404)
                esito = await asyncio.to_thread(info_invito, c)
        except Exception as e:
            print(f"pagamenti: invito {e}")
            return JSONResponse({"ok": False}, status_code=500)
        return JSONResponse(esito)

    @mcp.custom_route("/admin/pagato", methods=["GET"])
    async def admin_pagato(request):
        """Attivazione a mano (per esempio un bonifico): /admin/pagato?chiave=...&email=...  oppure &c=...
        Prova gratuita: aggiungi &mesi=6&omaggio=1 (da 1 a 24 mesi)."""
        import avvisi
        q = request.query_params
        if not avvisi._ammin_ok(q.get("chiave", "")):
            return HTMLResponse("<p>Chiave non valida.</p>", status_code=403)
        try:
            mesi = int(q.get("mesi") or 12)
        except ValueError:
            mesi = 12
        omaggio = q.get("omaggio") in ("1", "si", "sì", "true")   # attivazione gratuita (prova): importo 0
        esito = await asyncio.to_thread(segna_pagato, q.get("c", ""), q.get("email", ""), "omaggio" if omaggio else "manuale",
                                        0.0 if omaggio else PREZZO, "", mesi)
        import html as _h
        return HTMLResponse("<!doctype html><meta charset=utf-8><body style='font:16px system-ui;padding:24px'>"
                            + ("<p>✓ Attivato fino al " + _h.escape(esito.get("fino_al", "")) + " per " + _h.escape(esito.get("email") or esito.get("c") or "")
                               + (". Report inviato." if esito.get("report_inviato") else ".") + "</p>" if esito.get("ok") else
                               "<p>Non attivato: " + _h.escape(esito.get("errore", "")) + "</p>"))
