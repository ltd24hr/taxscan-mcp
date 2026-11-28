"""TaxScan - invio delle fatture allo SDI (Sistema di Interscambio dell'Agenzia delle Entrate) tramite Openapi.

Servizio aggiuntivo: chi lo attiva manda le fatture emesse in TaxScan allo SDI con un clic e vede l'esito
(consegnata, nel cassetto fiscale del cliente, scartata con il motivo). Le fatture inviate vanno anche in
conservazione a norma per 10 anni. Chi non lo attiva continua a scaricare l'XML e a caricarlo sul portale
gratuito «Fatture e corrispettivi».

Intermediario: Openapi (https://console.openapi.com/it/apis/sdi). Variabili d'ambiente (solo su Render):
- OPENAPI_SDI_TOKEN   token Bearer con gli scope dello SDI
- OPENAPI_SDI_URL     https://test.sdi.openapi.it (prova, predefinito) oppure https://sdi.openapi.it
- SDI_WEBHOOK_SECRET  segreto che Openapi rimanda nell'header Authorization delle notifiche
- SDI_PROVA_C         durante la prova: id delle situazioni abilitate, separati da virgola
- TAXSCAN_URL         indirizzo pubblico per le notifiche (predefinito https://taxscan.it)

Archivio (tabella prova_doc):
- sdi/<c>          {conf: {piva, nome, email, il, conservazione}, abbonato: bool, invii: {<id fattura>: {...}}}
- sdiuuid/<uuid>   {c, id, tipo}: per ritrovare la fattura quando arriva una notifica
"""
from __future__ import annotations

import datetime
import hmac
import os
import re
import time

import db

_ID = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
_UUID = re.compile(r"^[A-Za-z0-9-]{8,64}$")
STATI = {
    "inviata": "Inviata allo SDI, in attesa dell'esito",
    "consegnata": "Consegnata al cliente",
    "cassetto": "Valida: il cliente la trova nel suo cassetto fiscale",
    "scartata": "Scartata dallo SDI",
    "accettata": "Accettata dalla pubblica amministrazione",
    "rifiutata": "Rifiutata dalla pubblica amministrazione",
    "errore": "Non partita",
}
# codici delle notifiche SDI -> stato
PREZZO = 59           # servizio aggiuntivo, 12 mesi, pagato per intero insieme a TaxScan
FATTURE_INCLUSE = 100
_NOTIFICHE = {"RC": "consegnata", "MC": "cassetto", "NS": "scartata", "AT": "cassetto", "DT": "consegnata"}
_USO: dict = {}


def _base() -> str:
    return (os.environ.get("OPENAPI_SDI_URL") or "https://test.sdi.openapi.it").rstrip("/")


def in_prova() -> bool:
    return "test." in _base()


def configurato() -> bool:
    return bool(os.environ.get("OPENAPI_SDI_TOKEN"))


def _chiama(metodo: str, percorso: str, json_body=None, xml: str | None = None, timeout=25):
    import requests
    h = {"Authorization": "Bearer " + os.environ.get("OPENAPI_SDI_TOKEN", ""), "Accept": "application/json"}
    kw = {"headers": h, "timeout": timeout}
    if xml is not None:
        h["Content-Type"] = "application/xml"
        kw["data"] = xml.encode("utf-8")
    elif json_body is not None:
        kw["json"] = json_body
    r = requests.request(metodo, _base() + percorso, **kw)
    try:
        j = r.json()
    except ValueError:
        j = {}
    return r.status_code, j if isinstance(j, dict) else {"data": j}


def _messaggio(j: dict) -> str:
    for k in ("message", "error", "detail", "title"):
        v = j.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()[:300]
        if isinstance(v, dict) and v.get("message"):
            return str(v["message"])[:300]
    return ""


# ------------------------------------------------------------------ archivio

def _get(p):
    import pagamenti
    return pagamenti._get(p)


def _set(p, d):
    import pagamenti
    pagamenti._set(p, d)


def _stato(c: str) -> dict:
    s = _get("sdi/" + c)
    if not isinstance(s, dict):
        s = {}
    s.setdefault("conf", {})
    s.setdefault("invii", {})
    s.setdefault("abbonato", False)
    return s


def abilitato(c: str) -> tuple[bool, str]:
    """(si puo' usare, perche' no). Serve TaxScan attivo e il servizio aggiuntivo (in prova: l'elenco SDI_PROVA_C)."""
    import pagamenti
    if not configurato():
        return False, "in_arrivo"
    if in_prova():   # in prova vale solo l'elenco delle situazioni scelte, anche senza TaxScan attivo
        ok = c in [x.strip() for x in (os.environ.get("SDI_PROVA_C") or "").split(",") if x.strip()]
        return (True, "") if ok else (False, "in_arrivo")
    if pagamenti.attivo() and not pagamenti.pagato(c):
        return False, "serve_attivo"
    ab = _stato(c).get("abbonato")
    if not ab:
        return False, "serve_servizio"
    if isinstance(ab, dict) and str(ab.get("fino_al") or "9999") < datetime.date.today().isoformat():
        return False, "scaduto"
    return True, ""


def abbona(c: str, fino_al: str = "", rif: str = "") -> bool:
    """Il servizio aggiuntivo e' stato pagato: 100 fatture per 12 mesi (fino alla scadenza di TaxScan, se c'e')."""
    if not c or not _ID.match(c):
        return False
    s = _stato(c)
    oggi = datetime.date.today()
    if not fino_al:
        try:
            fino_al = oggi.replace(year=oggi.year + 1).isoformat()
        except ValueError:
            fino_al = oggi.replace(year=oggi.year + 1, day=28).isoformat()
    s["abbonato"] = {"dal": oggi.isoformat(), "fino_al": fino_al, "incluse": FATTURE_INCLUSE, "usate": 0, "rif": (rif or "")[:80]}
    _set("sdi/" + c, s)
    try:
        db.registra_evento("sdi_acquistato", c, {"fino_al": fino_al})
    except Exception:
        pass
    return True


def _residue(s: dict):
    ab = s.get("abbonato")
    if not isinstance(ab, dict):
        return None   # in prova o attivato a mano: nessun tetto
    return max(0, int(ab.get("incluse") or FATTURE_INCLUSE) - int(ab.get("usate") or 0))


# ------------------------------------------------------------------ attivazione

def attiva(c: str, conferma: bool) -> dict:
    """Registra la partita IVA presso l'intermediario e le notifiche verso TaxScan. Si fa una volta."""
    import azioni
    import fatturazione as F
    ok, perche = abilitato(c)
    if not ok:
        return {"ok": False, "errore": "Il servizio non è ancora attivo per te.", "perche": perche}
    if not conferma:
        return {"ok": False, "errore": "Per attivarlo serve la tua conferma."}
    s = _stato(c)
    if s["conf"].get("il"):
        return {"ok": True, "stato": per_pagina(c)}
    io = F.carica(c).get("io") or {}
    if not F.piva_valida(io.get("piva")):
        return {"ok": False, "errore": "Prima completa «I tuoi dati in fattura» con la partita IVA."}
    nome = " ".join(x for x in (io.get("nome"), io.get("cognome")) if x).strip()
    if not nome:
        return {"ok": False, "errore": "Prima completa «I tuoi dati in fattura» con nome e cognome."}
    try:
        email, verif = azioni.verificata(c)
    except Exception:
        email, verif = "", False
    if not verif or not email:
        return {"ok": False, "errore": "Prima conferma la tua email nel Profilo: lì arrivano gli avvisi dello SDI e le credenziali della conservazione."}
    try:
        st, j = _chiama("POST", "/business_registry_configurations",
                        {"fiscal_id": io["piva"], "name": nome[:120], "email": email, "apply_signature": False, "apply_legal_storage": True})
        if st >= 400:
            # 409 puo' voler dire "gia' configurata da noi" (va bene) o "registrata da un altro account" (no): controllo
            st_g, _ = _chiama("GET", "/business_registry_configurations/" + io["piva"])
            if st_g != 200:
                m = _messaggio(j)
                print(f"sdi: configurazione rifiutata {st} {m}")
                if "another account" in m.lower():
                    return {"ok": False, "errore": "La tua partita IVA risulta già collegata a un altro servizio che usa lo stesso intermediario. "
                                                   "Scrivici: lo sistemiamo insieme."}
                return {"ok": False, "errore": "L'attivazione non è andata a buon fine: riprova tra poco o scrivici."}
        segreto = os.environ.get("SDI_WEBHOOK_SECRET", "")
        if segreto:
            url = (os.environ.get("TAXSCAN_URL") or os.environ.get("PUBLIC_URL") or "https://taxscan.it").rstrip("/") + "/api/sdi/notifica"
            cb = [{"event": e, "url": url, "auth_header": "Bearer " + segreto, "field": "data"}
                  for e in ("customer-notification", "customer-invoice")]
            st2, j2 = _chiama("POST", "/api_configurations", {"fiscal_id": io["piva"], "callbacks": cb})
            if st2 >= 400:
                print(f"sdi: notifiche non configurate {st2} {_messaggio(j2)}")
    except Exception as e:
        print(f"sdi: attivazione {e}")
        return {"ok": False, "errore": "L'attivazione non è andata a buon fine: riprova tra poco."}
    s["conf"] = {"piva": io["piva"], "nome": nome[:120], "email": email, "il": datetime.date.today().isoformat(), "conservazione": True}
    _set("sdi/" + c, s)
    try:
        db.registra_evento("sdi_attivato", c, {"prova": in_prova()})
    except Exception:
        pass
    return {"ok": True, "stato": per_pagina(c)}


# ------------------------------------------------------------------ invio ed esiti

def invia(c: str, fid: str, tipo: str = "fattura") -> dict:
    import fatturazione as F
    ok, perche = abilitato(c)
    if not ok:
        return {"ok": False, "errore": "Il servizio non è ancora attivo per te.", "perche": perche}
    s = _stato(c)
    if not s["conf"].get("il"):
        return {"ok": False, "errore": "Prima attiva l'invio allo SDI."}
    ora = time.time()
    uso = [t for t in _USO.get(c, []) if ora - t < 3600]
    if len(uso) >= 60:
        return {"ok": False, "errore": "Troppi invii in poco tempo: riprova tra un po'."}
    d = F.carica(c)
    io = d.get("io") or {}
    if io.get("piva") != s["conf"].get("piva"):
        return {"ok": False, "errore": "La partita IVA nei tuoi dati in fattura è cambiata: scrivici per aggiornare l'invio allo SDI."}
    fid = str(fid or "")[:40]
    if tipo == "acquisto":
        a = F._cerca(d.get("acquisti") or [], fid)
        if not a:
            return {"ok": False, "errore": "Documento non trovato."}
        testo, nome = F.xml_acquisto(a, io)
    else:
        f = F._cerca(d.get("fatture") or [], fid)
        if not f:
            return {"ok": False, "errore": "Fattura non trovata."}
        if f.get("stato") != "emessa":
            return {"ok": False, "errore": "Prima emetti la fattura: le bozze non si mandano."}
        prob = F.controlla(f, io)
        if prob:
            return {"ok": False, "errore": prob[0]}
        testo, nome = F.xml(f, io)
    prima = s["invii"].get(fid) or {}
    if prima.get("stato") in ("inviata", "consegnata", "cassetto", "accettata"):
        return {"ok": False, "errore": "Questa fattura è già stata inviata."}
    res = _residue(s)
    if res is not None and res <= 0:
        return {"ok": False, "errore": f"Hai usato tutte le {FATTURE_INCLUSE} fatture incluse quest'anno. Intanto puoi scaricare l'XML "
                                       "e caricarlo gratis su «Fatture e corrispettivi»; scrivici per averne altre."}
    _USO[c] = uso + [ora]
    try:
        st, j = _chiama("POST", "/invoices_legal_storage" if s["conf"].get("conservazione") else "/invoices", xml=testo, timeout=40)
    except Exception as e:
        print(f"sdi: invio {e}")
        return {"ok": False, "errore": "Lo SDI non risponde adesso: riprova tra qualche minuto. La fattura non è partita."}
    u = ((j.get("data") or {}) if isinstance(j.get("data"), dict) else {}).get("uuid")
    if st >= 400 or not u or not _UUID.match(str(u)):
        m = _messaggio(j) or "Errore sconosciuto"
        s["invii"][fid] = {"tipo": tipo, "stato": "errore", "msg": m, "il": int(ora), "tentativi": prima.get("tentativi", 0) + 1}
        _set("sdi/" + c, s)
        print(f"sdi: invio rifiutato {st} {m}")
        return {"ok": False, "errore": "Non è partita: " + m, "stato": per_pagina(c)}
    s["invii"][fid] = {"tipo": tipo, "uuid": u, "stato": "inviata", "msg": "", "il": int(ora), "file": nome,
                       "tentativi": prima.get("tentativi", 0) + 1, "storia": (prima.get("storia") or [])[-5:] + [["inviata", int(ora)]]}
    if isinstance(s.get("abbonato"), dict):
        s["abbonato"]["usate"] = int(s["abbonato"].get("usate") or 0) + 1
    _set("sdi/" + c, s)
    _set("sdiuuid/" + u, {"c": c, "id": fid, "tipo": tipo})
    try:
        db.registra_evento("sdi_inviata", c, {"tipo": tipo, "prova": in_prova()})
    except Exception:
        pass
    return {"ok": True, "stato": per_pagina(c)}


def _applica(c: str, fid: str, codice: str, messaggio: str = "") -> bool:
    """Aggiorna lo stato di un invio con una notifica SDI. Vero se e' cambiato qualcosa."""
    codice = (codice or "").upper()[:2]
    nuovo = _NOTIFICHE.get(codice)
    if codice == "NE":
        nuovo = "rifiutata" if "EC02" in (messaggio or "").upper() else "accettata"
    if codice == "EC":
        nuovo = "rifiutata" if "EC02" in (messaggio or "").upper() else "accettata"
    if not nuovo:
        return False
    s = _stato(c)
    x = s["invii"].get(fid)
    if not x or x.get("stato") == nuovo:
        return False
    x["stato"] = nuovo
    x["msg"] = (messaggio or "")[:500] if nuovo in ("scartata", "rifiutata") else ""
    x["agg"] = int(time.time())
    x["storia"] = (x.get("storia") or [])[-5:] + [[nuovo, x["agg"]]]
    _set("sdi/" + c, s)
    if nuovo == "scartata":
        _avvisa_scarto(c, fid, x["msg"])
    return True


def _avvisa_scarto(c: str, fid: str, msg: str) -> None:
    """Una fattura scartata va corretta e rimandata entro 5 giorni: lo diciamo subito per email."""
    try:
        import auth
        import azioni
        import fatturazione as F
        email, ok = azioni.verificata(c)
        if not ok:
            return
        f = F._cerca(F.carica(c).get("fatture") or [], fid) or {}
        n = f"n. {f.get('numero')}/{f.get('anno')}" if f.get("numero") else ""
        import html as H
        auth.manda_email(email, "TaxScan: lo SDI ha scartato una fattura",
                         f"<p>Ciao, lo SDI ha scartato la fattura {H.escape(n)}.</p><p><b>Motivo:</b> {H.escape(msg or 'non indicato')}</p>"
                         "<p>Una fattura scartata è come non emessa: correggila e rimandala entro 5 giorni, con lo stesso numero e la stessa data. "
                         "In TaxScan la trovi in Fatture, con il motivo dello scarto e il pulsante per rimandarla.</p><p>Il team di TaxScan</p>")
    except Exception as e:
        print(f"sdi: email scarto non inviata {e}")


def _trova(o, chiavi):
    """Cerca nel JSON della notifica il primo valore di una delle chiavi, a qualsiasi profondita'."""
    if isinstance(o, dict):
        for k in chiavi:
            if k in o and isinstance(o[k], (str, int)):
                return str(o[k])
        for v in o.values():
            r = _trova(v, chiavi)
            if r:
                return r
    elif isinstance(o, list):
        for v in o:
            r = _trova(v, chiavi)
            if r:
                return r
    return ""


def notifica(intestazione: str, corpo: dict) -> bool:
    """Arriva da Openapi. Controlla il segreto, ritrova la fattura e aggiorna lo stato."""
    segreto = os.environ.get("SDI_WEBHOOK_SECRET", "")
    if not segreto or not hmac.compare_digest((intestazione or "").encode(), ("Bearer " + segreto).encode()):
        return False
    ev = str(corpo.get("event") or "")
    if ev not in ("customer-notification", "notifica-cliente"):
        return True
    u = _trova(corpo, ("invoice_uuid", "invoiceUuid"))
    codice = _trova(corpo, ("type", "tipo"))
    msg = _trova(corpo, ("message", "messaggio", "description"))
    if not _UUID.match(u or ""):
        return True
    rif = _get("sdiuuid/" + u)
    if isinstance(rif, dict) and rif.get("c"):
        _applica(rif["c"], rif["id"], codice, msg)
    return True


def aggiorna(c: str, fid: str) -> dict:
    """Chiede all'intermediario le notifiche di una fattura (se la notifica automatica non e' arrivata)."""
    s = _stato(c)
    x = s["invii"].get(str(fid or "")[:40])
    if not x or not x.get("uuid"):
        return {"ok": False, "errore": "Fattura non inviata."}
    if x.get("stato") == "inviata":
        try:
            st, j = _chiama("GET", "/invoices_notifications/" + x["uuid"])
            lst = j.get("data") if isinstance(j.get("data"), list) else (j.get("data") or {}).get("notifications") or []
            lst = sorted([n for n in lst if isinstance(n, dict)], key=lambda n: str(n.get("created_at") or ""))
            for n in lst:
                _applica(c, fid, str(n.get("type") or ""), str(n.get("message") or ""))
            if not lst:   # senza notifiche guardo lo stato riassunto dall'intermediario
                st2, j2 = _chiama("GET", "/invoices/" + x["uuid"])
                d2 = j2.get("data") if isinstance(j2.get("data"), dict) else {}
                m = str(d2.get("marking") or "").lower()
                cod = {"delivered": "RC", "not_delivered": "MC", "rejected": "NS", "discarded": "NS"}.get(m)
                if cod:
                    _applica(c, fid, cod, str(d2.get("notice") or ""))
        except Exception as e:
            print(f"sdi: aggiorna {e}")
    return {"ok": True, "stato": per_pagina(c)}


def bloccata(c: str, fid: str) -> bool:
    """Una fattura arrivata allo SDI (o in attesa dell'esito) non si modifica e non si elimina: si fa una nota di credito."""
    x = _stato(c)["invii"].get(str(fid or "")[:40]) or {}
    return x.get("stato") in ("inviata", "consegnata", "cassetto", "accettata", "rifiutata")


def per_pagina(c: str) -> dict:
    ok, perche = abilitato(c)
    s = _stato(c)
    inv = {k: {"stato": v.get("stato"), "testo": STATI.get(v.get("stato"), ""), "msg": v.get("msg", ""), "il": v.get("il"),
               "agg": v.get("agg"), "tipo": v.get("tipo", "fattura")} for k, v in s["invii"].items()}
    ab = s.get("abbonato") if isinstance(s.get("abbonato"), dict) else {}
    link = ""
    if not ok and perche in ("serve_servizio", "scaduto"):
        base = (os.environ.get("ACQUISTA_LINK_SOLO_SDI") or "").strip()
        if base.startswith("https://"):
            link = base + ("&" if "?" in base else "?") + "client_reference_id=" + c
    return {"abilitato": ok, "perche": perche, "attivo": bool(s["conf"].get("il")), "prova": in_prova(),
            "dal": s["conf"].get("il"), "invii": inv, "residue": _residue(s), "incluse": ab.get("incluse"), "fino": ab.get("fino_al"),
            "prezzo": PREZZO, "fatture_incluse": FATTURE_INCLUSE, "link": link}


def pdf_sdi(c: str, fid: str):
    """La fattura come la mostra lo SDI (PDF), una volta inviata."""
    s = _stato(c)
    x = s["invii"].get(str(fid or "")[:40])
    if not x or not x.get("uuid"):
        return None
    import requests
    try:
        r = requests.get(_base() + "/invoices_download/" + x["uuid"], timeout=25,
                         headers={"Authorization": "Bearer " + os.environ.get("OPENAPI_SDI_TOKEN", ""), "Accept": "application/pdf"})
        return r.content if r.status_code == 200 and r.content[:4] == b"%PDF" else None
    except Exception:
        return None


def registra(mcp) -> None:
    import asyncio
    from starlette.responses import JSONResponse, Response

    @mcp.custom_route("/api/prova/sdi", methods=["POST"])
    async def prova_sdi(request):
        try:
            q = await request.json()
            c, op = str(q.get("c", "")), q.get("op")
            if not _ID.match(c) or not await asyncio.to_thread(db.carica_dashboard, c):
                return JSONResponse({"ok": False}, status_code=404)
            if op == "attiva":
                e = await asyncio.to_thread(attiva, c, bool(q.get("conferma")))
            elif op == "invia":
                e = await asyncio.to_thread(invia, c, str(q.get("id") or ""), "acquisto" if q.get("tipo") == "acquisto" else "fattura")
            elif op == "aggiorna":
                e = await asyncio.to_thread(aggiorna, c, str(q.get("id") or ""))
            else:
                e = {"ok": True, "stato": await asyncio.to_thread(per_pagina, c)}
        except Exception as ex:
            print(f"sdi: {ex}")
            return JSONResponse({"ok": False, "errore": "Qualcosa non ha funzionato: riprova."}, status_code=500)
        return JSONResponse(e)

    @mcp.custom_route("/api/sdi/notifica", methods=["POST"])
    async def sdi_notifica(request):
        try:
            corpo = await request.json()
        except Exception:
            return JSONResponse({"ok": False}, status_code=400)
        ok = await asyncio.to_thread(notifica, request.headers.get("authorization", ""), corpo if isinstance(corpo, dict) else {})
        return JSONResponse({"ok": ok}, status_code=200 if ok else 401)

    @mcp.custom_route("/api/prova/sdi.pdf", methods=["GET"])
    async def sdi_pdf(request):
        c = request.query_params.get("c", "")
        if not _ID.match(c):
            return JSONResponse({"ok": False}, status_code=404)
        b = await asyncio.to_thread(pdf_sdi, c, request.query_params.get("id", ""))
        if not b:
            return JSONResponse({"ok": False}, status_code=404)
        return Response(b, media_type="application/pdf", headers={"Content-Disposition": 'inline; filename="fattura-sdi.pdf"'})
