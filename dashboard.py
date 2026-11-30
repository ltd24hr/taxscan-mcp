"""
TaxScan - dashboard: la situazione dell'utente in un colpo d'occhio, in una pagina.

Il connettore (crea_dashboard) calcola quadro e piano dalla scheda, ne salva
un'ISTANTANEA (solo cifre e scadenze: niente nome ne' email) dietro un id casuale
di 12 caratteri, e restituisce il link. La pagina (/d/<id>) legge l'istantanea da
/api/dashboard/<id> e la disegna: prossima scadenza, quanto mettere da parte,
avvicinamento alla soglia degli 85.000 euro, piano mese per mese, avvisi, cose da fare.

E' una fotografia: se i ricavi cambiano, si rigenera (stesso strumento, nuovo link).
Il link e' privato come quello del colloquio: chi lo ha lo vede, quindi non va girato.
"""

import os
import re
import secrets
import string
import time
from datetime import date
from urllib.parse import quote_plus

import assistente
import auth
import agevolazioni
import calendario
import db
import fic
import scheda as S

STRUMENTI_FATTURE = {"fatture_in_cloud": "Fatture in Cloud", "aruba": "Aruba Fatturazione",
                     "facile_fattura": "Facile Fattura", "portale_ade": "Portale gratuito dell'Agenzia delle Entrate",
                     "altro": "Un altro programma", "commercialista": "Se ne occupa il mio commercialista"}

PUBLIC_URL = os.environ.get("PUBLIC_URL", "https://taxscan-mcp.onrender.com").rstrip("/")
_ALFABETO = string.ascii_letters + string.digits


def _nuovo_id() -> str:
    return "".join(secrets.choice(_ALFABETO) for _ in range(12))


def _avviso(a) -> dict:
    if isinstance(a, dict):
        return {"livello": a.get("livello", "informativo"), "titolo": a.get("titolo", ""),
                "testo": a.get("testo", "")}
    return {"livello": "informativo", "titolo": "", "testo": str(a)}


def scadenze_coperte_da_f24(scheda_utente: dict, date_scadenze) -> set:
    """Le scadenze che risultano pagate dagli F24 caricati (la quietanza): un F24 con imposta o contributi versati
    tra 45 giorni prima e 150 giorni dopo la data copre quella scadenza (dopo, di solito, con il ravvedimento)."""
    from datetime import timedelta
    import scheda as _S
    out = set()
    try:
        f24 = scheda_utente.get("f24_pagati") or []
        if not f24:
            return out
        versamenti = []
        for r in _S.interpreta_f24(f24)["righe"]:
            if r.get("categoria") in ("imposta_sostitutiva", "inps_separata", "inps_artigiani", "inps_commercianti") and r.get("data_versamento"):
                try:
                    versamenti.append(date.fromisoformat(str(r["data_versamento"])[:10]))
                except Exception:
                    pass
        for d in date_scadenze or []:
            try:
                dd = date.fromisoformat(str(d)[:10])
            except Exception:
                continue
            if any(dd - timedelta(days=45) <= v <= dd + timedelta(days=150) for v in versamenti):
                out.add(dd.isoformat())
    except Exception as e:
        print(f"dashboard: scadenze coperte da F24 {e}")
    return out


def costruisci(scheda_utente: dict, accantonamento_attuale: float = 0.0) -> dict:
    """Dati della dashboard dalla scheda. Restituisce {'errore': ...} se la scheda e' incompleta."""
    quadro = S.genera_quadro(scheda_utente)
    if "errore" in quadro:
        return quadro
    piano = S.piano_pagamenti(scheda_utente, "", accantonamento_attuale)
    if "errore" in piano:
        return piano

    prof = quadro.get("profilo", {})
    corr = quadro.get("anno_corrente", {})
    stima = corr.get("stima_a_oggi", {}) or {}
    soglia = corr.get("soglia", {}) or {}
    prec = quadro.get("anno_precedente", {}) or {}
    scadenze = piano.get("scadenze", []) or []
    # le scadenze che la persona ha gia' segnato come pagate (anche prima della data) non sono piu' da pagare
    _pagate = set(str(x) for x in (scheda_utente.get("scadenze_pagate") or [])) | scadenze_coperte_da_f24(scheda_utente, [x.get("data") for x in scadenze])
    if _pagate:
        scadenze = [x for x in scadenze if str(x.get("data") or "") not in _pagate]
    mensile = piano.get("piano_mensile", []) or []

    avvisi = [_avviso(a) for a in (quadro.get("avvisi") or [])]
    avvisi += [_avviso(a) for a in (piano.get("avvisi") or [])]

    if scheda_utente.get("codice_ateco_stimato"):
        avvisi.append({"livello": "attenzione", "titolo": "Settore indicato a grandi linee",
                       "testo": "Non conoscevi il codice ATECO, quindi ho scelto un codice vicino al tuo settore: "
                                "da esso dipende il coefficiente di redditività e quindi le tasse. Controlla il "
                                "codice esatto sul certificato di attribuzione della partita IVA o chiedilo a "
                                "chi ti segue."})

    ordine = {"importante": 0, "attenzione": 1, "informativo": 2}
    avvisi.sort(key=lambda a: ordine.get(a["livello"], 3))

    def _norm_sc(s):
        return {"data": s.get("data"), "etichetta": s.get("etichetta"), "importo": s.get("importo"),
                "dettaglio": s.get("dettaglio", []), "giorni": s.get("giorni_mancanti"), "f24": bool(s.get("righe"))}

    cose, link_prof = [], None
    for voce in (quadro.get("cose_da_fare") or []):
        voce = str(voce)
        if voce.startswith("Da ogni fattura incassata") or voce.startswith("Prossima scadenza:"):
            continue  # gia' in evidenza sopra (quota e scadenza)
        m = re.search(r"https?://\S+", voce)
        if m:
            link_prof = link_prof or m.group(0)
            voce = voce.replace(m.group(0), "").rstrip(" :-")
        cose.append(voce)

    rischio_soglia = soglia.get("livello_rischio", "OK") != "OK"
    da_controllare = rischio_soglia or any(a["livello"] in ("importante", "attenzione") for a in avvisi)

    anno_ingresso = prof.get("anno_ingresso_forfettario")
    aliquota = prof.get("aliquota")
    fine_5 = None
    if str(aliquota).startswith("5") and isinstance(anno_ingresso, int):
        fine_5 = anno_ingresso + 5  # dal quale si applica il 15%

    ag = agevolazioni.piano_ricerca(scheda_utente)
    agev = {
        "luogo": ag["luogo"],
        "curati": ag["incentivi_curati"],
        "fonti": ag["fonti_ufficiali"],
        "ricerche": [{"testo": q, "url": "https://www.google.com/search?q=" + quote_plus(q)}
                     for q in ag["ricerche_web"][:5]],
        "regioni": sorted(agevolazioni._PROVINCE),
        "disclaimer": ag["disclaimer"],
    }

    return {
        "_scheda": dict(scheda_utente),
        "nome": S.pulisci_nome(scheda_utente.get("nome")) or None,
        "strumento_fatture": (scheda_utente.get("strumento_fatturazione")
                              if scheda_utente.get("strumento_fatturazione") in STRUMENTI_FATTURE else None),
        "numeri": {"ricavi_anno_corrente": scheda_utente.get("ricavi_anno_corrente"),
                   "ricavi_anno_precedente": scheda_utente.get("ricavi_anno_precedente")},
        "agevolazioni": agev,
        "in_breve": [str(x) for x in (quadro.get("situazione_maturata") or [])],
        "aggiornato_il": date.today().isoformat(),
        "stato": "da_controllare" if da_controllare else "in_ordine",
        "prossima_scadenza": _norm_sc(scadenze[0]) if scadenze else None,
        "quota_per_fattura": piano.get("quota_per_ogni_fattura") or corr.get("quota_da_accantonare"),
        "da_accantonare_questo_mese": (mensile[0].get("da_accantonare") if mensile else None),
        "fondo_a_fine_mese": (mensile[0].get("fondo_a_fine_mese") if mensile else None),
        "totale_da_versare": piano.get("totale_da_versare"),
        "periodo": piano.get("periodo"),
        "anno": stima.get("anno") or prec.get("anno"),
        "anno_corrente": {
            "ricavi_finora": corr.get("ricavi_finora"),
            "imposta": stima.get("imposta_sostitutiva"),
            "contributi": (stima.get("contributi_previdenziali") or {}).get("totale_contributi"),
            "netto": stima.get("netto_stimato"),
            "pressione": stima.get("pressione_fiscale_su_incassato"),
        },
        "soglia": {
            "ricavi": soglia.get("ricavi_ytd"),
            "previsione": soglia.get("previsione_fine_anno"),
            "limite": soglia.get("soglia_85k"),
            "limite_uscita": soglia.get("soglia_uscita_immediata"),
            "margine": soglia.get("margine_residuo"),
            "livello": soglia.get("livello_rischio", "OK"),
            "messaggio": soglia.get("messaggio", ""),
            "mese_superamento": soglia.get("mese_stimato_superamento"),
        },
        "profilo": {
            "aliquota": aliquota,
            "anni_nel_regime": prof.get("anni_nel_regime"),
            "dal_anno_15": fine_5,
            "codice_ateco": prof.get("codice_ateco"),
            "coefficiente": prof.get("coefficiente"),
            "gestione": prof.get("gestione_previdenziale"),
            "nome_cassa": prof.get("nome_cassa"),
        },
        "scadenze": [_norm_sc(s) for s in scadenze],
        "anno_precedente": ({
            "anno": prec.get("anno"), "ricavi": prec.get("ricavi_incassati"),
            "reddito": prec.get("reddito_forfettario_lordo"), "coefficiente": prec.get("coefficiente_applicato"),
            "imposta": prec.get("imposta_sostitutiva"), "aliquota": prec.get("aliquota_imposta"),
            "contributi": (prec.get("contributi_previdenziali") or {}).get("totale_contributi"),
        } if prec.get("ricavi_incassati") else None),
        "acconti_imposta": ((quadro.get("acconti_anno_corrente") or {}).get("rate") or []),
        "mensile": [{"mese": m.get("mese"), "fondo": m.get("fondo_a_fine_mese"),
                     "da_accantonare": m.get("da_accantonare"), "in_uscita": m.get("in_uscita"),
                     "scoperto": m.get("scoperto")} for m in mensile],
        "avvisi": avvisi,
        "cose_da_fare": cose,
        "link_professionista": link_prof,
        "disclaimer": quadro.get("disclaimer", ""),
    }


def crea_dashboard(scheda_utente: dict, accantonamento_attuale: float = 0.0,
                   id_dashboard: str | None = None) -> dict:
    """Crea (o, con id_dashboard, aggiorna) la dashboard. Dal colloquio web l'id e' quello del colloquio."""
    dati = costruisci(scheda_utente, accantonamento_attuale)
    if "errore" in dati:
        return dati
    id_dashboard = id_dashboard or _nuovo_id()
    db.salva_dashboard(id_dashboard, dati)
    return {"id_dashboard": id_dashboard, "link_dashboard": f"{PUBLIC_URL}/d/{id_dashboard}",
            "stato": dati["stato"]}


def dati_dashboard(id_dashboard: str) -> dict | None:
    return db.carica_dashboard(id_dashboard)


def dati_pubblici(id_dashboard: str) -> dict | None:
    """Quello che la pagina puo' vedere: tutto tranne i campi interni (che iniziano con '_')."""
    dati = db.carica_dashboard(id_dashboard)
    if dati is None:
        return None
    pubblici = {k: v for k, v in dati.items() if not k.startswith("_")}
    try:  # i bandi si aggiornano ogni settimana: l'elenco si legge ogni volta, non dalla foto fatta alla creazione
        ag = dict(pubblici.get("agevolazioni") or {})
        reg = ((ag.get("luogo") or {}).get("regione")) or ""
        elenco = db.incentivi_per_profilo(str((dati.get("_scheda") or {}).get("codice_ateco") or ""), reg)
        if any(x.get("tema") == "assunzioni" for x in elenco):  # i bandi sulle assunzioni solo a chi vuole assumere
            prog = []
            try:
                prog = (db.approfondimento_di(dati.get("_email") or "") or {}).get("progetti") or []
            except Exception:
                pass
            elenco = [x for x in elenco if x.get("tema") != "assunzioni" or "assumere" in prog]
        ag["curati"] = elenco
        pubblici["agevolazioni"] = ag
    except Exception:
        pass
    pubblici["registrato"] = bool(dati.get("_email"))
    pubblici["scheda_vista"] = {k: (dati.get("_scheda") or {}).get(k) for k in ("data_apertura", "tipo_attivita")}
    try:
        import attivita
        pubblici["check_attivita"] = attivita.riepilogo(dati.get("_scheda") or {})
    except Exception as e:
        print(f"check attivita non letto: {e}")
    try:  # sezione "Ottimizzazione fiscale": spunti sui numeri veri e, se c'e', sul questionario
        import ottimizzazione  # import qui: ottimizzazione -> approfondimento -> dashboard (evita il giro)
        risp = None
        if dati.get("_email"):
            try:
                risp = db.approfondimento_di(dati["_email"])
            except Exception:
                risp = None
        pubblici["ottimizzazione"] = ottimizzazione.spunti(pubblici, dati.get("_scheda") or {}, risp, id_dashboard, bool(dati.get("_email")))
    except Exception as e:
        print(f"ottimizzazione non calcolata: {e}")
    try:
        import percorso
        pubblici["percorso"] = percorso.costruisci(pubblici, id_dashboard)
    except Exception as e:
        print(f"percorso non calcolato: {e}")
    pubblici["fic_collegata"] = False
    if dati.get("_email"):
        try:
            pubblici["fic_collegata"] = bool(db.carica_fic_token(dati["_email"]))
        except Exception:
            pass
    pubblici["chat_attiva"] = assistente.attiva()
    pubblici["chat_limite"] = assistente.LIMITE_UTENTE
    return pubblici


def _ricostruisci(id_dashboard: str, dati_vecchi: dict, scheda_utente: dict) -> dict:
    """Rifa' la dashboard dalla scheda aggiornata, tenendo l'email di chi l'ha gia' salvata."""
    nuovi = costruisci(scheda_utente, 0.0)
    if "errore" in nuovi:
        return nuovi
    if dati_vecchi.get("_email"):
        nuovi["_email"] = dati_vecchi["_email"]
    db.salva_dashboard(id_dashboard, nuovi)
    return nuovi


# ---------------------------------------------------------------- azioni dalla pagina

_ULTIMO_INVIO: dict[str, float] = {}


def manda_codice(id_dashboard: str, email: str) -> dict:
    """Primo passo del 'salva e ricevi avvisi': manda il codice a 6 cifre all'email indicata."""
    if db.carica_dashboard(id_dashboard) is None:
        return {"ok": False, "errore": "Pagina non trovata."}
    ora = time.time()
    if ora - _ULTIMO_INVIO.get(id_dashboard, 0) < 30:
        return {"ok": False, "errore": "Aspetta qualche secondo prima di chiedere un altro codice."}
    _ULTIMO_INVIO[id_dashboard] = ora
    try:
        auth.manda_codice(email)
    except ValueError:
        return {"ok": False, "errore": "Questa email non sembra valida."}
    except Exception:
        return {"ok": False, "errore": "Non riesco a mandare l'email in questo momento. Riprova tra poco."}
    return {"ok": True}


def conferma_codice(id_dashboard: str, email: str, codice: str) -> dict:
    """Secondo passo: verifica il codice e salva la scheda sotto quell'email. Restituisce anche
    'nuovo' (primo salvataggio) e la scheda, perche' chi chiama possa tracciare e avvisare."""
    dati = db.carica_dashboard(id_dashboard)
    if dati is None:
        return {"ok": False, "errore": "Pagina non trovata."}
    try:
        auth.verifica_codice(email, codice)
    except ValueError:
        return {"ok": False, "errore": "Codice sbagliato o scaduto. Controlla anche lo spam o chiedine uno nuovo."}
    scheda_utente = dati.get("_scheda") or {}
    email = email.strip().lower()
    try:
        nuovo = db.salva_scheda(email, scheda_utente)
        db.imposta_dashboard_utente(email, id_dashboard)
        dati["_email"] = email
        db.salva_dashboard(id_dashboard, dati)
    except Exception:
        return {"ok": False, "errore": "Non riesco a salvare in questo momento. Riprova tra poco."}
    return {"ok": True, "nuovo": bool(nuovo), "scheda": scheda_utente, "email": email}


def aggiorna_luogo(id_dashboard: str, regione: str) -> dict | None:
    """L'utente indica la regione (menu a tendina): si rifa' la dashboard con i bandi di quella zona."""
    dati = db.carica_dashboard(id_dashboard)
    if dati is None:
        return None
    reg = agevolazioni.regione_da_dati(regione, "")
    if not reg:
        return {"errore": "Regione non riconosciuta."}
    scheda_utente = dict(dati.get("_scheda") or {})
    scheda_utente["regione"] = reg
    nuovi = _ricostruisci(id_dashboard, dati, scheda_utente)
    if "errore" in nuovi:
        return nuovi
    return dati_pubblici(id_dashboard)


def _importo(v) -> float | None:
    try:
        n = float(str(v).replace(".", "").replace(",", ".")) if isinstance(v, str) else float(v)
    except (TypeError, ValueError):
        return None
    return n if 0 <= n <= 10_000_000 else None


def aggiorna_numeri(id_dashboard: str, ricavi_corrente=None, ricavi_precedente=None) -> dict | None:
    """L'utente aggiorna quanto ha incassato: si ricalcola tutto. Se ha gia' salvato l'email,
    si aggiorna anche la scheda salvata."""
    dati = db.carica_dashboard(id_dashboard)
    if dati is None:
        return None
    scheda_utente = dict(dati.get("_scheda") or {})
    cambiati = 0
    for chiave, valore in (("ricavi_anno_corrente", ricavi_corrente), ("ricavi_anno_precedente", ricavi_precedente)):
        if valore in (None, ""):
            continue
        n = _importo(valore)
        if n is None:
            return {"errore": "Scrivi un importo valido (solo cifre)."}
        scheda_utente[chiave] = int(round(n))
        cambiati += 1
    if not cambiati:
        return {"errore": "Scrivi almeno un importo."}
    nuovi = _ricostruisci(id_dashboard, dati, scheda_utente)
    if "errore" in nuovi:
        return nuovi
    if dati.get("_email"):
        try:
            db.salva_scheda(dati["_email"], scheda_utente)
        except Exception as e:
            print(f"scheda utente non aggiornata: {e}")
    return dati_pubblici(id_dashboard)


# ---------------------------------------------------------------- strumento di fatturazione e Fatture in Cloud

def imposta_strumento(id_dashboard: str, valore: str) -> dict | None:
    """Memorizza quale strumento usa l'utente per fatturare ('' = cancella la scelta)."""
    dati = db.carica_dashboard(id_dashboard)
    if dati is None:
        return None
    valore = (valore or "").strip()
    if valore and valore not in STRUMENTI_FATTURE:
        return {"errore": "Scelta non riconosciuta."}
    scheda_utente = dict(dati.get("_scheda") or {})
    if valore:
        scheda_utente["strumento_fatturazione"] = valore
    else:
        scheda_utente.pop("strumento_fatturazione", None)
    nuovi = _ricostruisci(id_dashboard, dati, scheda_utente)
    if "errore" in nuovi:
        return nuovi
    if dati.get("_email"):
        try:
            db.salva_scheda(dati["_email"], scheda_utente)
        except Exception as e:
            print(f"scheda utente non aggiornata: {e}")
    return dati_pubblici(id_dashboard)


def imposta_attivita(id_dashboard: str, voci, principale: str | None = None, altro: str = "", pct=None, anno=None,
                     ricavi=None, gia=None) -> dict | None:
    """Salva il 'check delle attivita'' (servizi svolti e loro peso) e rifa' tutti i calcoli. Voci vuote = toglie il check."""
    import attivita
    dati = db.carica_dashboard(id_dashboard)
    if dati is None:
        return None
    scheda_utente = dict(dati.get("_scheda") or {})
    pulite, princ = attivita.voci_valide(voci, principale)
    altro = " ".join(str(altro or "").split())[:300]
    pct = attivita.pct_valide(pct)
    if pulite:
        scheda_utente["attivita"] = {"voci": pulite, "principale": princ, "altro": altro}
        try:
            r = float(ricavi)
            if 0 < r <= 10_000_000:
                scheda_utente["attivita"]["ricavi"] = round(r)
        except (TypeError, ValueError):
            pass
        giusti = attivita._gia_validi(gia, pulite)
        if giusti:  # codici che l'utente dice di avere gia' sulla partita IVA
            scheda_utente["attivita"]["gia"] = giusti
        if pct:  # pesi presi dalle fatture (l'utente li ha confermati)
            scheda_utente["attivita"].update({"fonte": "fatture", "pct": pct})
            try:
                scheda_utente["attivita"]["anno"] = int(anno)
            except (TypeError, ValueError):
                pass
    elif altro:
        scheda_utente["attivita"] = {"voci": [], "principale": "quasi_tutto", "altro": altro}
    else:
        scheda_utente.pop("attivita", None)
    nuovi = _ricostruisci(id_dashboard, dati, scheda_utente)
    if "errore" in nuovi:
        return nuovi
    if dati.get("_email"):
        try:
            db.salva_scheda(dati["_email"], scheda_utente)
        except Exception as e:
            print(f"scheda utente non aggiornata: {e}")
    return {"ok": True, "check": attivita.riepilogo(scheda_utente)}


_ULTIMA_LETTURA_RIGHE: dict[str, float] = {}


def fic_righe(id_dashboard: str, company_id=None) -> dict:
    """Legge da Fatture in Cloud le righe delle fatture incassate e le riconduce ai servizi del check delle attivita'.
    NON salva niente: l'utente rivede le attribuzioni e conferma dalla pagina."""
    import attivita
    dati = db.carica_dashboard(id_dashboard)
    if dati is None:
        return {"ok": False, "errore": "Pagina non trovata."}
    email = dati.get("_email")
    if not email:
        return {"ok": False, "errore": "Salva prima la tua email dalla dashboard e collega Fatture in Cloud."}
    ora = time.time()
    if ora - _ULTIMA_LETTURA_RIGHE.get(id_dashboard, 0) < 20:
        return {"ok": False, "errore": "Aspetta qualche secondo prima di rileggere le fatture."}
    _ULTIMA_LETTURA_RIGHE[id_dashboard] = ora
    try:
        token = fic.token_valido(email)
        if not token:
            return {"ok": False, "errore": "Collegamento a Fatture in Cloud non trovato: collegalo dalla dashboard."}
        if company_id:
            db.imposta_azienda_fic(email, int(company_id), "")
        coll = db.carica_fic_token(email) or {}
        if not coll.get("company_id"):
            aziende = fic.lista_aziende(token)
            if len(aziende) == 1:
                db.imposta_azienda_fic(email, aziende[0]["id"], aziende[0].get("name", ""))
            elif len(aziende) > 1:
                return {"ok": False, "scegli_azienda": [{"id": a["id"], "nome": a.get("name", "")} for a in aziende]}
            else:
                return {"ok": False, "errore": "Nessuna azienda trovata su questo account Fatture in Cloud."}
            coll = db.carica_fic_token(email) or {}
        esito = attivita.analizza_fatture(token, coll["company_id"], dati.get("_scheda") or {})
    except Exception as e:
        print(f"fic_righe fallito: {e}")
        return {"ok": False, "errore": "Non riesco a leggere le fatture in questo momento. Riprova tra poco."}
    esito["ok"] = True
    return esito


_ULTIMO_CARICAMENTO: dict[str, float] = {}


def fatture_caricate(id_dashboard: str, files, consenso: bool) -> dict:
    """Analizza le fatture caricate a mano (per chi non usa Fatture in Cloud). Non salva ne' i file ne' le righe."""
    import attivita
    dati = db.carica_dashboard(id_dashboard)
    if dati is None:
        return {"ok": False, "errore": "Pagina non trovata."}
    if not consenso:
        return {"ok": False, "errore": "Per continuare spunta la casella che conferma di aver letto come trattiamo le fatture."}
    ora = time.time()
    if ora - _ULTIMO_CARICAMENTO.get(id_dashboard, 0) < 30:
        return {"ok": False, "errore": "Aspetta qualche secondo prima di caricare altre fatture."}
    _ULTIMO_CARICAMENTO[id_dashboard] = ora
    try:
        esito = attivita.analizza_file(files, dati.get("_scheda") or {})
    except ValueError as e:
        return {"ok": False, "errore": str(e)}
    except Exception as e:
        print(f"fatture_caricate fallito: {e}")
        return {"ok": False, "errore": "Non riesco a leggere le fatture in questo momento. Riprova tra poco."}
    esito["ok"] = True
    return esito


def fic_link(id_dashboard: str) -> str | None:
    """Link per autorizzare Fatture in Cloud (solo se la pagina ha un'email salvata e verificata)."""
    dati = db.carica_dashboard(id_dashboard)
    email = (dati or {}).get("_email")
    if not email:
        return None
    imposta_strumento(id_dashboard, "fatture_in_cloud")
    return fic.link_autorizzazione(email)


def fic_importa(id_dashboard: str, company_id=None) -> dict:
    """Legge gli incassi di quest'anno e dell'anno scorso da Fatture in Cloud e li restituisce SENZA
    salvarli: l'utente li controlla e conferma con 'Aggiorna' (mai sovrascrivere in silenzio)."""
    dati = db.carica_dashboard(id_dashboard)
    if dati is None:
        return {"ok": False, "errore": "Pagina non trovata."}
    email = dati.get("_email")
    if not email:
        return {"ok": False, "errore": "Salva prima la tua email."}
    try:
        token = fic.token_valido(email)
        if not token:
            return {"ok": False, "errore": "Collegamento a Fatture in Cloud non trovato: collegalo di nuovo."}
        if company_id:
            db.imposta_azienda_fic(email, int(company_id), "")
        coll = db.carica_fic_token(email) or {}
        if not coll.get("company_id"):
            aziende = fic.lista_aziende(token)
            if len(aziende) == 1:
                db.imposta_azienda_fic(email, aziende[0]["id"], aziende[0].get("name", ""))
            elif len(aziende) > 1:
                return {"ok": False, "scegli_azienda": [{"id": a["id"], "nome": a.get("name", "")} for a in aziende]}
            else:
                return {"ok": False, "errore": "Nessuna azienda trovata su questo account Fatture in Cloud."}
            coll = db.carica_fic_token(email) or {}
        anno = date.today().year
        cur = fic.fatture_incassate_anno(token, coll["company_id"], anno)
        prec = fic.fatture_incassate_anno(token, coll["company_id"], anno - 1)
    except Exception as e:
        print(f"fic_importa fallito: {e}")
        return {"ok": False, "errore": "Non riesco a leggere le fatture in questo momento. Riprova tra poco."}
    return {"ok": True, "anno": anno, "corrente": round(cur["ricavi_incassati_stimati"]),
            "precedente": round(prec["ricavi_incassati_stimati"]),
            "fatture": cur.get("fatture_esaminate", 0) + prec.get("fatture_esaminate", 0)}


# ---------------------------------------------------------------- cancellazione dei dati

_ULTIMA_CANCELLAZIONE: dict[str, float] = {}


def _maschera(email: str) -> str:
    nome, _, dominio = email.partition("@")
    return (nome[:1] + "***@" + dominio) if nome else email


def cancella_richiedi(id_dashboard: str) -> dict:
    """Primo passo. Se la pagina ha un'email salvata, manda un codice a quell'email (solo il suo
    proprietario puo' cancellare); se non ha email, basta la conferma sulla pagina."""
    dati = db.carica_dashboard(id_dashboard)
    if dati is None:
        return {"ok": False, "errore": "Pagina non trovata."}
    email = dati.get("_email")
    if not email:
        return {"ok": True, "serve_codice": False}
    ora = time.time()
    if ora - _ULTIMA_CANCELLAZIONE.get(id_dashboard, 0) < 30:
        return {"ok": False, "errore": "Aspetta qualche secondo prima di chiedere un altro codice."}
    _ULTIMA_CANCELLAZIONE[id_dashboard] = ora
    try:
        auth.manda_codice(email)
    except Exception:
        return {"ok": False, "errore": "Non riesco a mandare l'email in questo momento. Riprova tra poco."}
    return {"ok": True, "serve_codice": True, "email": _maschera(email)}


def cancella_conferma(id_dashboard: str, codice: str = "") -> dict:
    """Secondo passo: cancella davvero tutto (dashboard, scheda, email, chat, collegamenti)."""
    dati = db.carica_dashboard(id_dashboard)
    if dati is None:
        return {"ok": False, "errore": "Pagina non trovata."}
    email = dati.get("_email")
    if email:
        try:
            auth.verifica_codice(email, codice)
        except ValueError:
            return {"ok": False, "errore": "Codice sbagliato o scaduto. Controlla anche lo spam o chiedine uno nuovo."}
    try:
        db.cancella_dati(email, id_dashboard)
    except Exception as e:
        print(f"cancellazione fallita: {e}")
        return {"ok": False, "errore": "Non riesco a cancellare in questo momento. Riprova tra poco."}
    return {"ok": True}


# ---------------------------------------------------------------- rientro con l'email ("Accedi")

_ULTIMO_ACCESSO: dict[str, float] = {}


def accedi_manda_codice(email: str) -> dict:
    """Manda il codice solo se esiste un profilo con questa email, ma risponde sempre allo stesso
    modo: la pagina non deve rivelare chi e' registrato."""
    email = (email or "").strip().lower()
    if not email or "@" not in email:
        return {"ok": False, "errore": "Questa email non sembra valida."}
    ora = time.time()
    if ora - _ULTIMO_ACCESSO.get(email, 0) < 30:
        return {"ok": False, "errore": "Aspetta qualche secondo prima di chiedere un altro codice."}
    _ULTIMO_ACCESSO[email] = ora
    try:
        if db.carica_scheda(email) is not None:
            auth.manda_codice(email)
    except Exception:
        return {"ok": False, "errore": "Non riesco a mandare l'email in questo momento. Riprova tra poco."}
    return {"ok": True}


def accedi_conferma(email: str, codice: str) -> dict:
    """Verifica il codice e restituisce il percorso della dashboard dell'utente, aggiornata ad oggi
    (stessa pagina di prima se esiste, altrimenti nuova, ad esempio per chi si e' registrato dalla chat)."""
    email = (email or "").strip().lower()
    try:
        auth.verifica_codice(email, codice)
    except ValueError:
        return {"ok": False, "errore": "Codice sbagliato o scaduto. Controlla anche lo spam o chiedine uno nuovo."}
    try:
        scheda_utente = db.carica_scheda(email)
        if scheda_utente is None:
            return {"ok": False, "errore": "Non trovo un profilo con questa email: inizia da capo, ci vogliono 2 minuti."}
        id_dashboard = db.dashboard_di_utente(email) or _nuovo_id()
        nuovi = costruisci(scheda_utente, 0.0)
        if "errore" in nuovi:
            return {"ok": False, "errore": "Il profilo salvato e' incompleto: rifai il colloquio per aggiornarlo."}
        nuovi["_email"] = email
        db.salva_dashboard(id_dashboard, nuovi)
        db.imposta_dashboard_utente(email, id_dashboard)
    except Exception:
        return {"ok": False, "errore": "Non riesco ad aprire il tuo profilo in questo momento. Riprova tra poco."}
    return {"ok": True, "dashboard": f"/d/{id_dashboard}"}


def link_calendario(id_dashboard: str) -> str | None:
    """Genera al volo il file calendario (.ics) con le scadenze e restituisce il suo link breve."""
    dati = db.carica_dashboard(id_dashboard)
    if dati is None:
        return None
    piano = S.piano_pagamenti(dati.get("_scheda") or {}, "", 0.0)
    if "errore" in piano:
        return None
    eventi = calendario.eventi_dal_piano(piano, True)
    if not eventi:
        return None
    return calendario.link_calendario(eventi)["link_calendario"]


PAGINA_HTML = r"""<!doctype html>
<html lang="it">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex,nofollow">
<title>La tua situazione - TaxScan</title><link rel="icon" href="/favicon.ico?v=2" sizes="any"><link rel="icon" type="image/png" sizes="48x48" href="/favicon-48.png?v=2"><link rel="apple-touch-icon" href="/apple-touch-icon.png?v=2">
<style>
@font-face{font-family:"Poppins";font-weight:400;font-display:swap;src:url(/font/Poppins-Regular.ttf) format("truetype")}
@font-face{font-family:"Poppins";font-weight:500;font-display:swap;src:url(/font/Poppins-Medium.ttf) format("truetype")}
@font-face{font-family:"Poppins";font-weight:700;font-display:swap;src:url(/font/Poppins-Bold.ttf) format("truetype")}
@font-face{font-family:"Rethink Sans";font-weight:400 800;font-display:swap;src:url(/font/RethinkSans-VariableFont_wght.ttf) format("truetype")}
:root{
  color-scheme:light;
  --bg:#eef2f8; --surface:#ffffff; --line:#d8e2ed; --track:#d8e2ed;
  --ink:#122452; --ink2:#3d4a73; --ink3:#6b7599;
  --accent:#4355cc; --accent-ink:#4355cc; --accent-soft:#e8ebfa;
  --good:#0ca30c; --good-ink:#087308; --warn:#efac35; --warn-ink:#8a5a00; --serious:#ec835a; --crit:#d03b3b;
  --hl-bg:#122452; --hl-ink:#ffffff; --hl-ink2:#c9d3ec; --hl-btn:#05d5c8; --hl-btn-ink:#122452; --hl-line:#2c3f77;
  --f-tit:"Rethink Sans","Poppins",system-ui,sans-serif; --f-txt:"Poppins",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
}
@media (prefers-color-scheme:dark){
  :root:not([data-theme="light"]){
    color-scheme:dark;
    --bg:#0a1330; --surface:#122452; --line:#25397a; --track:#25397a;
    --ink:#ffffff; --ink2:#c9d3ec; --ink3:#93a1cc;
    --accent:#5566dd; --accent-ink:#a6b4ff; --accent-soft:#1c3070;
    --good-ink:#5bd65b; --warn-ink:#efac35;
    --hl-bg:#05d5c8; --hl-ink:#122452; --hl-ink2:#1d3a5c; --hl-btn:#122452; --hl-btn-ink:#ffffff; --hl-line:#0aa89e;
  }
}
:root[data-theme="dark"]{
  color-scheme:dark;
  --bg:#0a1330; --surface:#122452; --line:#25397a; --track:#25397a;
  --ink:#ffffff; --ink2:#c9d3ec; --ink3:#93a1cc;
  --accent:#5566dd; --accent-ink:#a6b4ff; --accent-soft:#1c3070;
  --good-ink:#5bd65b; --warn-ink:#efac35;
  --hl-bg:#05d5c8; --hl-ink:#122452; --hl-ink2:#1d3a5c; --hl-btn:#122452; --hl-btn-ink:#ffffff; --hl-line:#0aa89e;
}
*{box-sizing:border-box;margin:0}
html{-webkit-text-size-adjust:100%}
body{background:var(--bg);color:var(--ink);font:15px/1.5 var(--f-txt);
  padding:16px 16px 40px;max-width:640px;margin:0 auto}
header{display:flex;align-items:flex-start;justify-content:space-between;gap:10px;margin:4px 0 16px}
header>div{min-width:0}
h1{font-family:var(--f-tit);font-size:21px;white-space:nowrap;line-height:1.2;font-weight:700}
.sub{color:var(--ink2);font-size:14px;margin-top:2px}
.chip{flex:none;display:inline-flex;align-items:center;gap:6px;font-size:13px;font-weight:600;padding:6px 10px;border-radius:999px;
  border:1px solid var(--line);background:var(--surface);white-space:nowrap}
.chip svg{width:14px;height:14px;flex:none}
.chip.ok{color:var(--good-ink)} .chip.ok svg{color:var(--good)}
.chip.chk{color:var(--warn-ink)} .chip.chk svg{color:var(--warn)}
.card{background:var(--surface);border:1px solid var(--line);border-radius:16px;padding:18px;margin-bottom:12px}
.eyebrow{font-size:13px;color:var(--ink2);font-weight:600}
.hero .valore{font-family:var(--f-tit);font-size:52px;line-height:1.05;font-weight:700;letter-spacing:-.02em;margin:6px 0 2px}
.hero .quando{font-size:16px;color:var(--ink)}
.hero .quando b{font-weight:700}
.hero .det{margin-top:12px;border-top:1px solid var(--line);padding-top:10px;color:var(--ink2);font-size:14px}
.hero .det div{display:flex;justify-content:space-between;gap:12px;padding:2px 0}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:12px}
.grid .card{margin:0;padding:16px}
.tile .valore{font-family:var(--f-tit);font-size:28px;font-weight:700;line-height:1.1;margin:6px 0 2px;letter-spacing:-.01em}
.tile .nota{font-size:13px;color:var(--ink2)}
h2{font-family:var(--f-tit);font-size:17px;font-weight:700;margin-bottom:2px}
.lead{font-size:14px;color:var(--ink2);margin-bottom:14px}
/* misuratore soglia */
.meter{position:relative;height:14px;border-radius:7px;background:var(--track);margin:30px 0 30px}
.meter .fill{position:absolute;left:0;top:0;bottom:0;border-radius:7px;background:var(--accent);min-width:4px}
.meter .fill.warn{background:var(--warn)} .meter .fill.crit{background:var(--crit)}
.tick{position:absolute;top:-6px;bottom:-6px;width:2px;background:var(--ink)}
.tick span{position:absolute;white-space:nowrap;font-size:12px;color:var(--ink2);left:50%;transform:translateX(-50%)}
.tick.top span{bottom:100%;margin-bottom:3px} .tick.bot span{top:100%;margin-top:3px}
.tick.right span{left:auto;right:0;transform:none}
.tick.fc{background:var(--ink3);width:0;border-left:2px dashed var(--ink3)}
.stato{display:flex;gap:8px;align-items:flex-start;font-size:14px;margin-top:4px}
.stato svg{width:18px;height:18px;flex:none;margin-top:1px}
.stato.ok svg{color:var(--good)} .stato.warn svg{color:var(--warn)} .stato.crit svg{color:var(--crit)}
.kv{display:flex;justify-content:space-between;gap:12px;font-size:14px;color:var(--ink2);padding-top:10px;margin-top:10px;border-top:1px solid var(--line)}
.kv b{color:var(--ink);font-weight:600}
/* barre mensili */
.bars{display:flex;align-items:flex-end;gap:4px;height:150px;margin:8px 0 0}
.bar{flex:1;display:flex;flex-direction:column;justify-content:flex-end;align-items:stretch;height:100%;cursor:pointer;
  background:none;border:0;padding:0;font:inherit;color:inherit;-webkit-tap-highlight-color:transparent}
.bar i{display:block;background:var(--accent);border-radius:4px 4px 0 0;min-height:2px}
.bar.sel i{outline:2px solid var(--ink);outline-offset:1px}
.bar.out i{background:var(--accent-ink)}
.bar em{font-style:normal;font-size:10px;color:var(--ink2);text-align:center;margin-top:4px;height:12px;overflow:hidden}
.legenda{display:flex;gap:14px;font-size:12px;color:var(--ink2);margin-top:8px;flex-wrap:wrap}
.legenda span::before{content:"";display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;vertical-align:-1px}
.legenda .a::before{background:var(--accent)} .legenda .b::before{background:var(--accent-ink)}
.dettaglio{margin-top:12px;padding:12px;border-radius:12px;background:var(--accent-soft);font-size:14px;min-height:64px}
.dettaglio b{font-weight:700}
details{margin-top:10px;font-size:14px;color:var(--ink2)}
details summary{cursor:pointer;color:var(--accent-ink);font-weight:600}
table{width:100%;border-collapse:collapse;margin-top:8px;font-size:13px}
th,td{padding:6px 4px;border-bottom:1px solid var(--line);text-align:right;font-variant-numeric:tabular-nums}
th:first-child,td:first-child{text-align:left}
/* scadenze */
.sc{display:flex;gap:12px;padding:12px 0;border-top:1px solid var(--line)}
.sc:first-of-type{border-top:0;padding-top:4px}
.data{flex:none;width:52px;text-align:center;border-radius:10px;background:var(--accent-soft);padding:6px 0;color:var(--accent-ink)}
.data b{display:block;font-size:20px;line-height:1.1}
.data span{font-size:11px;text-transform:uppercase;letter-spacing:.04em}
.sc .t{font-weight:600}
.sc .imp{margin-left:auto;font-weight:700;white-space:nowrap}
.sc .d{font-size:13px;color:var(--ink2)}
.sc .g{font-size:13px;color:var(--ink3)}
/* avvisi e cose da fare */
.av{display:flex;gap:10px;padding:10px 0;border-top:1px solid var(--line);font-size:14px}
.av:first-of-type{border-top:0;padding-top:2px}
.av svg{width:18px;height:18px;flex:none;margin-top:2px}
.av .l{font-size:12px;font-weight:700}
.av.importante svg,.av.importante .l{color:var(--crit)}
.av.attenzione svg,.av.attenzione .l{color:var(--warn-ink)}
.av.informativo svg,.av.informativo .l{color:var(--accent-ink)}
.av .tt{font-weight:600}
.av .tx{color:var(--ink2)}
ul.todo{list-style:none;padding:0}
ul.todo li{display:flex;gap:10px;padding:8px 0;border-top:1px solid var(--line);font-size:14px}
ul.todo li:first-child{border-top:0}
ul.todo li::before{content:"";flex:none;width:18px;height:18px;border:2px solid var(--ink3);border-radius:5px;margin-top:1px}
.btn{display:block;text-align:center;margin-top:12px;padding:12px;border-radius:12px;background:var(--accent);color:#fff;font-weight:600;text-decoration:none}
.campo{width:100%;padding:12px;border-radius:12px;border:1px solid var(--line);background:var(--bg);color:var(--ink);font:inherit;margin-bottom:8px}
.btn.sec{background:var(--accent-soft);color:var(--accent-ink)}
.ratel{display:inline-block;margin:6px 0 0 14px;font-size:13px;font-weight:700;color:#122452;background:#efac35;padding:3px 10px;text-decoration:none}
.vrb{display:inline-block;margin:6px 0 0 14px;font:inherit;font-size:13px;font-weight:700;color:var(--accent-ink);background:var(--accent-soft);border:0;padding:3px 10px;cursor:pointer}
.vrp{margin-top:8px;padding:10px 12px;border:1px solid var(--line);border-radius:10px;font-size:13px;line-height:1.45}
.vrp .vq{padding:6px 0;border-top:1px solid var(--line)}
.vrp .vq span{display:block;font-weight:600;margin-bottom:2px}
.vrp label{display:inline-block;margin-right:14px;font-weight:400}
.vrp .vre{margin-top:8px;font-weight:600}
.f24l{display:inline-block;margin-top:6px;font-size:13px;font-weight:700;color:var(--accent-ink)}
.card.hl{background:var(--hl-bg);color:var(--hl-ink);border-color:var(--hl-bg);border-radius:0;padding:22px 20px;
  clip-path:polygon(0 0,calc(100% - 34px) 0,100% 34px,100% 100%,0 100%)}
.card.hl h2{color:var(--hl-ink);font-size:20px}
.card.hl .lead,.card.hl .stato,.card.hl p{color:var(--hl-ink2)}
.card.hl b{color:var(--hl-ink)}
.card.hl a{color:var(--hl-ink);text-decoration:underline}
.card.hl .campo{background:#fff;color:#122452;border-color:transparent}
.card.hl .btn{background:var(--hl-btn);color:var(--hl-btn-ink)}
.card.hl .stato.ok svg{color:var(--hl-btn)}
.card.hl .msg{color:var(--hl-ink)}
.card.hl .mq{margin:-22px -20px 16px;overflow:hidden;background:var(--hl-btn);color:var(--hl-btn-ink);white-space:nowrap;padding:8px 0;
  font-family:var(--f-tit);font-weight:800;font-size:12px;letter-spacing:.1em;text-transform:uppercase}
.card.hl .mq .tr{display:flex;width:max-content;animation:mq 26s linear infinite}
.card.hl .mq .tr span{flex:none}
@keyframes mq{from{transform:translateX(0)}to{transform:translateX(-50%)}}
@media (prefers-reduced-motion:reduce){.card.hl .mq .tr{animation:none;width:auto}.card.hl .mq .tr span+span{display:none}}
.ev{font-weight:700;color:var(--ink)}
.card.hl .lbl{display:inline-block;font-size:11px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;padding:3px 8px;background:var(--hl-btn);color:var(--hl-btn-ink);margin-bottom:8px}
button.btn{width:100%;border:0;font:inherit;font-weight:600;cursor:pointer}
.msg{font-size:13px;color:var(--ink2);margin-top:8px;min-height:18px}
.chk{display:flex;gap:9px;align-items:flex-start;font-size:13px;line-height:1.4;margin:2px 0 10px;cursor:pointer}
.chk input{flex:none;width:18px;height:18px;margin-top:1px;accent-color:var(--hl-btn)}
.pop-bg{position:fixed;inset:0;z-index:60;background:rgba(10,19,48,.62);display:flex;align-items:center;justify-content:center;padding:16px;overflow:auto}
.pop-bg .card.hl{width:100%;max-width:440px;margin:0;animation:popin .28s ease-out}
.pop-bg .btn.nonora{background:transparent;color:var(--hl-ink);border:1px solid var(--hl-line);margin-top:8px}
@keyframes popin{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
@media (prefers-reduced-motion:reduce){.pop-bg .card.hl{animation:none}}
.msg.err{color:var(--crit)}
.lk{display:block;padding:10px 0;border-top:1px solid var(--line);font-size:14px;color:var(--accent-ink);text-decoration:none;font-weight:600}
.lk small{display:block;color:var(--ink2);font-weight:400;font-size:12px}
.sub2{font-size:13px;font-weight:700;color:var(--ink2);margin:14px 0 2px}
.cur{padding:10px 0;border-top:1px solid var(--line);font-size:14px}
.cur b{display:block}
.perc{list-style:none;margin:6px 0 0;padding:0}
.perc li{position:relative;display:flex;gap:12px;padding:0 0 18px}
.perc li:last-child{padding-bottom:0}
.perc li:not(:last-child)::before{content:"";position:absolute;left:15px;top:32px;bottom:2px;width:2px;background:var(--line)}
.perc .pn{flex:none;width:32px;height:32px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-weight:800;font-size:14px;background:var(--bg);border:2px solid var(--line);color:var(--ink2);z-index:1}
.perc li.fatto .pn{background:var(--ok,#0f8f6a);border-color:var(--ok,#0f8f6a);color:#fff}
.perc li.adesso .pn{border-color:var(--accent);color:var(--accent-ink);box-shadow:0 0 0 4px rgba(67,85,204,.18)}
.perc li.qui .pn{border-color:var(--ink2)}
.perc .pt2{flex:1;min-width:0}
.perc .pt2 b{display:block;font-size:15px}
.perc .pt2 p{font-size:14px;color:var(--ink2);margin:2px 0 4px}
.perc .pt2 a{font-size:14px;font-weight:700;color:var(--accent-ink);text-decoration:none}
.perc li.adesso .pt2 a{display:inline-block;background:var(--accent);color:#fff;padding:7px 14px;margin-top:2px}
.perc .tag{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.04em;color:var(--accent-ink);margin-left:6px}
.risp-box{display:flex;gap:10px;margin-top:12px}
.risp-box div{flex:1;border:1px solid var(--line);padding:10px;text-align:center;font-size:12px;color:var(--ink2)}
.risp-box big{display:block;font-size:22px;font-weight:800;color:var(--ink);margin:2px 0}
.risp-box .att big{color:var(--ok,#0f8f6a)}
.by{font-size:12px;color:var(--ink3);margin-top:14px;display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.by a{display:inline-flex;align-items:center;color:var(--ink2);font-weight:700;text-decoration:none}
.by img{height:20px;width:auto}
.by{padding-bottom:84px}
.board{display:flex;flex-direction:column}
.colL,.colR{display:contents}
@media (min-width:900px){
  body{max-width:1120px;padding:24px 28px 56px}
  .board{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(0,1fr);gap:0 20px;align-items:start}
  .colL,.colR{display:block;min-width:0}
  h1{font-size:26px}
  .hero .valore{font-size:64px}
}
.tabs{position:sticky;top:0;z-index:15;display:flex;gap:6px;overflow-x:auto;scrollbar-width:none;background:var(--bg);padding:8px 0 10px;margin:0 0 14px;border-bottom:1px solid var(--line)}
.tabs::-webkit-scrollbar{display:none}
.tabs a{flex:none;padding:9px 15px;border-radius:999px;font-weight:700;font-size:14px;color:var(--ink2);text-decoration:none;white-space:nowrap}
.tabs a:hover{background:var(--accent-soft);color:var(--accent-ink)}
.tabs a[aria-selected=true]{background:var(--accent);color:#fff}
.tabs a:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.tab{display:none}
.tab.on{display:block}
.tab.uno .board{display:block}
.gr{display:grid;grid-template-columns:minmax(0,1fr);gap:0 28px}
@media (min-width:900px){.gr{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (min-width:1280px){
  body{max-width:1500px;padding:28px 48px 64px}
  .gr{grid-template-columns:repeat(3,minmax(0,1fr))}
  .board{grid-template-columns:minmax(0,1.5fr) minmax(0,1fr);gap:0 28px}
}
.fab{position:fixed;right:16px;bottom:calc(16px + env(safe-area-inset-bottom));z-index:20;border:0;border-radius:999px;padding:14px 18px;background:var(--accent);color:#fff;font:inherit;font-weight:700;box-shadow:0 6px 20px rgba(0,0,0,.25);cursor:pointer;display:flex;gap:8px;align-items:center}
.fab svg{width:18px;height:18px}

/* tour guidato "Come lavora TaxScan" */
.nome{display:flex;align-items:center;gap:6px 10px;flex-wrap:wrap}
.nome h1{margin:0}
.tourchip{position:relative;border:1px solid var(--line);background:var(--surface);color:var(--accent-ink);cursor:pointer;font-family:inherit;border-radius:12px;padding:8px 11px}
.tourchip svg{width:17px;height:17px;transform-origin:50% 3px;color:var(--accent)}
.tourchip .tc{display:none}
@media (max-width:560px){.tourchip .tl{display:none}.tourchip .tc{display:inline}header{position:relative}.tourchip{position:absolute;top:-40px;right:0;padding:6px 10px}.nome h1{font-size:20px}}
.tourchip.nuovo::after{content:"";position:absolute;top:-4px;right:-4px;width:11px;height:11px;border-radius:50%;background:#e5484d;border:2px solid var(--bg)}
@media (prefers-reduced-motion:no-preference){.tourchip.trilla{animation:tsglow 1.6s ease-in-out 8}.tourchip.trilla svg{animation:tsring 1.6s ease-in-out 8}}
@keyframes tsglow{0%,100%{box-shadow:0 0 0 0 rgba(67,85,204,0)}50%{box-shadow:0 0 0 7px rgba(67,85,204,.22)}}
@keyframes tsring{0%,100%{transform:rotate(0)}15%{transform:rotate(18deg)}30%{transform:rotate(-16deg)}45%{transform:rotate(12deg)}60%{transform:rotate(-8deg)}75%{transform:rotate(4deg)}}
#tour-bd{position:fixed;inset:0;z-index:100;background:transparent}
#tour-spot{position:fixed;z-index:101;border-radius:14px;box-shadow:0 0 0 9999px rgba(8,14,40,.66);pointer-events:none;outline:2px solid #fff}
@media (prefers-reduced-motion:no-preference){#tour-spot{transition:left .25s,top .25s,width .25s,height .25s}}
#tour-pop{position:fixed;z-index:102;background:var(--surface);color:var(--ink);border:1px solid var(--line);border-radius:16px;padding:16px 16px 14px;box-shadow:0 14px 40px rgba(0,0,0,.4);font-size:15px;line-height:1.45}
#tour-pop .n{font-size:12px;color:var(--ink2);letter-spacing:.04em}
#tour-pop h3{font-size:18px;margin:2px 0 6px}
#tour-pop p{color:var(--ink2);font-size:14.5px}
#tour-pop .az{display:flex;gap:8px;margin-top:14px;flex-wrap:wrap}
#tour-pop button{font:inherit;font-weight:600;border-radius:10px;padding:9px 14px;cursor:pointer;border:1px solid var(--accent);background:var(--accent);color:#fff}
#tour-pop button.sec{background:transparent;color:var(--accent-ink);border-color:var(--line)}
#tour-pop .xx{position:absolute;top:8px;right:8px;width:34px;height:34px;padding:0;border-radius:50%;border:0;background:transparent;color:var(--ink2);font-size:26px;line-height:1;display:flex;align-items:center;justify-content:center}
#tour-pop .xx:hover{background:var(--accent-soft)}
#tour-pop h3{padding-right:34px}
#tour-pop b{color:var(--ink)}
#tour-pop .fr{position:absolute;width:16px;height:16px;background:var(--surface);transform:rotate(45deg)}
#tour-pop .fr.su{top:-9px;border-left:1px solid var(--line);border-top:1px solid var(--line)}
#tour-pop .fr.giu{bottom:-9px;border-right:1px solid var(--line);border-bottom:1px solid var(--line)}
.chat{position:fixed;left:0;right:0;bottom:0;z-index:30;margin:0 auto;max-width:640px;height:min(82vh,640px);background:var(--surface);border:1px solid var(--line);border-bottom:0;border-radius:18px 18px 0 0;box-shadow:0 -8px 30px rgba(0,0,0,.25);display:flex;flex-direction:column}
.chat.nascosto{display:none}
.chat header{display:flex;justify-content:space-between;align-items:center;margin:0;padding:14px 16px;border-bottom:1px solid var(--line)}
.chat header b{font-size:16px}.chat header small{display:block;color:var(--ink2);font-size:12px;font-weight:400}
.chat header button{border:0;background:none;color:var(--ink2);font-size:26px;line-height:1;cursor:pointer;padding:0 4px}
.msgs{flex:1;overflow-y:auto;padding:14px 16px;display:flex;flex-direction:column;gap:10px}
.m{max-width:88%;padding:10px 13px;border-radius:14px;font-size:15px;line-height:1.45;word-wrap:break-word}
.m.u{align-self:flex-end;background:var(--accent);color:#fff;border-bottom-right-radius:4px}
.m.a{align-self:flex-start;background:var(--accent-soft);border-bottom-left-radius:4px}
.m.a a{color:var(--accent-ink);word-break:break-all}
.m.a .fonti{margin-top:8px;font-size:12px;color:var(--ink2)}
.m.pensa{color:var(--ink2);font-style:italic}
.chips{display:flex;flex-wrap:wrap;gap:8px;padding:0 16px 8px}
.chips button{border:1px solid var(--line);background:var(--bg);color:var(--ink);border-radius:999px;padding:8px 12px;font:inherit;font-size:13px;cursor:pointer}
.chat form{display:flex;gap:8px;padding:10px 16px 6px}
.chat form input{flex:1;padding:12px;border-radius:12px;border:1px solid var(--line);background:var(--bg);color:var(--ink);font:inherit;min-width:0}
.chat form button{border:0;border-radius:12px;padding:0 16px;background:var(--accent);color:#fff;font:inherit;font-weight:700;cursor:pointer}
.chat .nota{font-size:11px;color:var(--ink3);padding:0 16px calc(10px + env(safe-area-inset-bottom));line-height:1.4}
.foot{font-size:12px;color:var(--ink3);margin-top:18px;line-height:1.5}
.foot b{color:var(--ink2)}
.err{padding:40px 8px;text-align:center;color:var(--ink2)}
@media (max-width:360px){.hero .valore{font-size:44px}.grid{grid-template-columns:1fr}}
/* ---- grafica: logo, icone delle schede, calendario della scadenza, anello della quota, movimenti (SVG + CSS dentro la pagina) ---- */
.logo{font-family:var(--f-tit);font-weight:800;font-size:15px;letter-spacing:-.01em;margin:2px 0 10px}.logo span{color:#05d5c8}
h2.ti{display:flex;align-items:center;gap:10px;margin-bottom:8px}
.bar.out i{background:#efac35}.legenda .b::before{background:#efac35}
.hi{flex:none;width:32px;height:32px;border-radius:10px;background:var(--accent-soft);color:var(--accent-ink);display:grid;place-items:center}
.hi svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.hi .ha{stroke:#05d5c8}
.hi .hf{fill:currentColor;stroke:none}
.card.hl .hi{background:var(--hl-line);color:var(--hl-ink)}
.card.hl .hi .ha{stroke:var(--hl-btn)}
.hero{position:relative}
.cal{position:absolute;top:16px;right:16px;width:58px;height:62px}
.cal svg{display:block;width:100%;height:100%;overflow:visible}
.cal .c-corpo{fill:var(--accent-soft)} .cal .c-testa{fill:var(--accent)} .cal .c-anelli{fill:var(--ink)}
.cal text{font-family:var(--f-tit);font-weight:800;text-anchor:middle}
.cal .cm{font-size:10px;letter-spacing:.08em;fill:#fff} .cal .cg{font-size:25px;fill:var(--ink)}
.cal .cb{fill:#efac35;stroke:var(--surface);stroke-width:2.5;transform-box:fill-box;transform-origin:50% 50%}
.hero .eyebrow{padding-right:70px}
@media (max-width:480px){.hero.lungo .cal{display:none}.hero.lungo .eyebrow{padding-right:0}}
.tile .tico{display:block;width:36px;height:36px;margin-bottom:8px}
.tico .an-b{fill:none;stroke:var(--track);stroke-width:6}
.tico .an-q{fill:none;stroke:#05d5c8;stroke-width:6;stroke-linecap:round}
.tico .an-c{fill:#efac35}
.pronto{display:flex;gap:12px;justify-content:center;margin:0 0 16px}
.pronto svg{width:54px;height:54px;padding:9px;border-radius:15px;background:var(--accent-soft)}
.pronto text{font-family:var(--f-txt)}
@media (prefers-reduced-motion:no-preference){
  .meter .fill{transform-origin:0 50%;animation:d-larg .9s cubic-bezier(.2,.8,.2,1) .15s both}
  .meter .tick{animation:d-fade .4s ease-out .7s both}
  .bar i{transform-origin:50% 100%;animation:d-alt .6s cubic-bezier(.2,.8,.2,1) both;animation-delay:calc(var(--i,0)*35ms)}
  .cal{animation:d-pop .5s cubic-bezier(.2,.9,.3,1.4) .1s both}
  .cal.vicina .cb{animation:d-puls 1.4s ease-in-out .9s 3}
  .tico .an-q{animation:d-anello 1s cubic-bezier(.2,.8,.2,1) .3s backwards}
  .tico .mon{transform-box:fill-box;animation:d-cade .5s cubic-bezier(.3,.7,.4,1.3) .35s both}
  .m.pensa{animation:d-pensa 1.2s ease-in-out infinite}
}
@keyframes d-larg{from{transform:scaleX(0)}to{transform:scaleX(1)}}
@keyframes d-alt{from{transform:scaleY(0)}to{transform:scaleY(1)}}
@keyframes d-anello{from{stroke-dasharray:0 100}}
@keyframes d-fade{from{opacity:0}to{opacity:1}}
@keyframes d-pop{from{opacity:0;transform:scale(.7) rotate(6deg)}to{opacity:1;transform:none}}
@keyframes d-puls{0%,100%{transform:scale(1)}50%{transform:scale(1.35)}}
@keyframes d-cade{from{transform:translateY(-10px);opacity:0}to{transform:none;opacity:1}}
@keyframes d-pensa{0%,100%{opacity:1}50%{opacity:.45}}
</style>
</head>
<body>
<div id="app"><div class="err"><div class="pronto" aria-hidden="true"><svg viewBox="0 0 36 36"><path d="M5 25v4.5a13 5.5 0 0 0 26 0V25Z" fill="#c98a1b"/><ellipse cx="18" cy="25" rx="13" ry="5.5" fill="#efac35"/><path d="M5 18.5v4.5a13 5.5 0 0 0 26 0v-4.5Z" fill="#c98a1b"/><ellipse cx="18" cy="18.5" rx="13" ry="5.5" fill="#efac35"/><path d="M5 12v4.5a13 5.5 0 0 0 26 0V12Z" fill="#c98a1b"/><ellipse cx="18" cy="12" rx="13" ry="5.5" fill="#f6c25a"/></svg><svg viewBox="0 0 36 36"><rect x="3" y="5" width="30" height="28" rx="6" fill="#e8ebfa"/><path d="M3 11a6 6 0 0 1 6-6h18a6 6 0 0 1 6 6v3H3Z" fill="#4355cc"/><rect x="10" y="2" width="3" height="7" rx="1.5" fill="#122452"/><rect x="23" y="2" width="3" height="7" rx="1.5" fill="#122452"/><text x="18" y="28.5" text-anchor="middle" font-size="12" font-weight="700" fill="#122452">30</text></svg><svg viewBox="0 0 36 36"><path d="M9 13h18v2c3 1.5 4 4 4 7v8a4 4 0 0 1-4 4H9a4 4 0 0 1-4-4v-8c0-3 1-5.5 4-7Z" fill="#e8ebfa"/><path d="M5.5 22h25v8a4 4 0 0 1-4 4h-17a4 4 0 0 1-4-4Z" fill="#05d5c8"/><path d="M9 13h18v2c3 1.5 4 4 4 7v8a4 4 0 0 1-4 4H9a4 4 0 0 1-4-4v-8c0-3 1-5.5 4-7Z" fill="none" stroke="#122452" stroke-width="2"/><rect x="7" y="7" width="22" height="6" rx="2.5" fill="#122452"/><circle cx="14.5" cy="27.5" r="3.4" fill="#efac35"/><circle cx="21.5" cy="29" r="3.4" fill="#f6c25a"/></svg></div>Carico la tua situazione…</div></div>
<script>
const ID = "{{ID}}";
const MESI = ["gen","feb","mar","apr","mag","giu","lug","ago","set","ott","nov","dic"];
const MESI_LUNGHI = ["gennaio","febbraio","marzo","aprile","maggio","giugno","luglio","agosto","settembre","ottobre","novembre","dicembre"];
const ICONE = {
  ok:'<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="10" cy="10" r="8"/><path d="M6.5 10.5l2.4 2.4 4.6-5"/></svg>',
  warn:'<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 2.5l8 14H2z"/><path d="M10 8v4M10 14.3v.2"/></svg>',
  info:'<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="10" cy="10" r="8"/><path d="M10 9v5M10 6.2v.2"/></svg>',
  crit:'<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="10" cy="10" r="8"/><path d="M7 7l6 6M13 7l-6 6"/></svg>'
};
const RE_EV=/(\d{1,3}(?:\.\d{3})*(?:,\d+)?\s?€|\d+(?:,\d+)?\s?%|\b\d{1,2}°?\s(?:gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre)(?:\s\d{4})?|\b(?:gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre)\b|\b(?:acconti?|saldo|credito|soglia)\b)/gi;
function ev(t){return h(t).replace(RE_EV,'<b class="ev">$1</b>')}
function h(s){return String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))}
function eur(n,dec){if(n==null||isNaN(n))return "–";const t=Number(n).toFixed(dec||0).split(".");return t[0].replace(/\B(?=(\d{3})+(?!\d))/g,".")+(t[1]?","+t[1]:"")+"\u00a0€"}
function dataIt(iso){const [y,m,d]=iso.split("-").map(Number);return {g:d,m:MESI[m-1],mm:MESI_LUNGHI[m-1],a:y}}
function giorni(n){if(n==null)return "";if(n<=0)return "oggi";if(n===1)return "domani";if(n<45)return "tra "+n+" giorni";const m=Math.round(n/30);return "tra circa "+m+" mesi"}

// ---- grafica: icone delle schede e piccole illustrazioni costruite coi dati veri (giorno della scadenza, quota da mettere da parte)
const SEZ = {
  parole:'<path d="M3.5 4.5h13v9h-7l-3.5 3v-3h-2.5Z"/><path class="ha" d="M6.5 8h7"/><path d="M6.5 10.8h4.5"/>',
  soglia:'<path d="M3 14a7 7 0 0 1 14 0"/><path class="ha" d="M10 14l3.6-4.2"/><circle class="hf" cx="10" cy="14" r="1.3"/>',
  piano:'<path d="M4.5 16v-4M8.2 16V9M15.6 16v-5.5"/><path class="ha" d="M11.9 16V5.5"/>',
  scadenze:'<rect x="3" y="4.5" width="14" height="12" rx="2.5"/><path d="M3 8.5h14M7 3v3M13 3v3"/><path class="ha" d="M7.3 12.4l1.8 1.8 3.4-3.7"/>',
  salva:'<rect x="2.5" y="4.5" width="15" height="11" rx="2.5"/><path class="ha" d="M3.2 6.2L10 11.5l6.8-5.3"/>',
  numeri:'<path d="M16 10a6 6 0 0 1-10.4 4.1M4 10a6 6 0 0 1 10.4-4.1"/><path class="ha" d="M14.7 2.8v3.3h-3.3M5.3 17.2v-3.3h3.3"/>',
  fatture:'<path d="M5 3h10v14l-2.5-1.5L10 17l-2.5-1.5L5 17Z"/><path class="ha" d="M7.6 7.2h4.8"/><path d="M7.6 10.4h4.8"/>',
  regime:'<circle cx="10" cy="10" r="7.5"/><path class="ha" d="M7.4 12.6l5.2-5.2"/><circle class="hf" cx="7.5" cy="7.5" r="1.1"/><circle class="hf" cx="12.5" cy="12.5" r="1.1"/>',
  avvisi:'<path d="M2 10s3-5.5 8-5.5S18 10 18 10s-3 5.5-8 5.5S2 10 2 10Z"/><circle class="ha" cx="10" cy="10" r="2.4"/>',
  ott:'<circle cx="10" cy="10" r="7.5"/><path class="ha" d="M12.6 7.6c-.5-.9-1.5-1.3-2.6-1.3-1.5 0-2.6.8-2.6 2s1.1 1.6 2.6 2 2.6.8 2.6 2-1.1 2-2.6 2c-1.1 0-2.1-.4-2.6-1.3M10 4.8v1.5M10 13.7v1.5"/>',
  todo:'<path class="ha" d="M3.2 6.2l1.6 1.6 2.6-2.8M3.2 12.7l1.6 1.6 2.6-2.8"/><path d="M10.5 6.5h6.2M10.5 13h6.2"/>',
  bandi:'<rect x="3.5" y="9" width="13" height="8" rx="1.5"/><rect x="2.5" y="5.8" width="15" height="3.2" rx="1"/><path class="ha" d="M10 5.8V17M10 5.8C9 2.6 5.4 3 6.4 5.8M10 5.8c1-3.2 4.6-2.8 3.6 0"/>',
  dati:'<rect x="4" y="9" width="12" height="8" rx="2.5"/><path d="M6.5 9V6.5a3.5 3.5 0 0 1 7 0V9"/><path class="ha" d="M10 12.2v1.9"/>'
};
function T(k,t){return '<h2 class="ti"><span class="hi"><svg viewBox="0 0 20 20" aria-hidden="true">'+(SEZ[k]||'')+'</svg></span><span>'+t+'</span></h2>'}
function CAL(dt,g){return '<div class="cal'+(g!=null&&g<=30?' vicina':'')+'" aria-hidden="true"><svg viewBox="0 0 58 62">'
  +'<rect class="c-corpo" x="1" y="6" width="56" height="55" rx="11"/><path class="c-testa" d="M1 17A11 11 0 0 1 12 6h34a11 11 0 0 1 11 11v8H1Z"/>'
  +'<rect class="c-anelli" x="15" y="1" width="5" height="11" rx="2.5"/><rect class="c-anelli" x="38" y="1" width="5" height="11" rx="2.5"/>'
  +'<text class="cm" x="29" y="21.5">'+h(String(dt.m||'').toUpperCase())+'</text><text class="cg" x="29" y="50">'+h(dt.g)+'</text>'
  +(g!=null&&g<=30?'<circle class="cb" cx="52" cy="9" r="6"/>':'')+'</svg></div>'}
function VASO(q){let p=parseFloat(String(q==null?'':q).replace(',','.'));if(!(p>0))p=0;if(p>100)p=100;
  return '<svg class="tico" viewBox="0 0 36 36" aria-hidden="true"><circle class="an-b" cx="18" cy="18" r="14"/>'
  +(p>0?'<circle class="an-q" cx="18" cy="18" r="14" pathLength="100" transform="rotate(-90 18 18)" style="stroke-dasharray:'+p.toFixed(1)+' 100"/>':'')
  +'<circle class="an-c" cx="18" cy="18" r="4.2"/></svg>'}
const MONETE='<svg class="tico" viewBox="0 0 36 36" aria-hidden="true"><path d="M5 25v4.5a13 5.5 0 0 0 26 0V25Z" fill="#c98a1b"/><ellipse cx="18" cy="25" rx="13" ry="5.5" fill="#efac35"/><path d="M5 18.5v4.5a13 5.5 0 0 0 26 0v-4.5Z" fill="#c98a1b"/><ellipse cx="18" cy="18.5" rx="13" ry="5.5" fill="#efac35"/><g class="mon"><path d="M5 12v4.5a13 5.5 0 0 0 26 0V12Z" fill="#c98a1b"/><ellipse cx="18" cy="12" rx="13" ry="5.5" fill="#f6c25a"/></g></svg>';
// l'importo della prossima scadenza "sale" fino alla cifra vera (se le animazioni non sono ridotte); il testo finale e' sempre quello calcolato
function conta(app){const e=app.querySelector('.hero .valore[data-n]');if(!e||!window.requestAnimationFrame||(window.matchMedia&&matchMedia('(prefers-reduced-motion:reduce)').matches))return;
  const n=Number(e.dataset.n),fine=e.textContent,t0=performance.now(),D=700;if(!(n>0))return;
  const passo=t=>{const k=Math.min(1,(t-t0)/D);if(k>=1){e.textContent=fine;return}e.textContent=eur(Math.round(n*(1-Math.pow(1-k,3))),0);requestAnimationFrame(passo)};requestAnimationFrame(passo)}

function render(d){
  const app=document.getElementById("app");
  const ok=d.stato==="in_ordine";
  const agg=dataIt(d.aggiornato_il);
  let html='';
  const parts=[]; let colo='h'; let schC='s';
  const begin=(c,t)=>{if(html)parts.push([colo,html,schC]);html='';colo=c;if(t)schC=t};
  html+='<div class="logo">Tax<span>Scan</span></div><header><div><div class="nome"><h1>'+(d.nome?'Ciao '+h(d.nome):'La tua situazione')+'</h1>'
    +'<span class="chip '+(ok?'ok':'chk')+'">'+(ok?ICONE.ok:ICONE.warn)+(ok?'Tutto in ordine':'Da controllare')+'</span></div>'
    +'<div class="sub">'+(d.nome?'Ecco la tua situazione · ':'')+agg.g+' '+agg.mm+' '+agg.a+' · stime</div></div>'
    +'<button type="button" class="chip tourchip" id="tour-chip" aria-label="Come lavora TaxScan: inizia il tour guidato" title="Come lavora TaxScan"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.9 1.9 0 0 0 3.4 0"/></svg><span class="tl">Come lavora TaxScan</span><span class="tc">Tour</span></button></header>';

  begin('l');
  // eroe: prossima scadenza
  const p=d.prossima_scadenza;
  if(p){
    const dt=dataIt(p.data);
    html+='<section class="card hero'+(eur(p.importo,0).length>8?' lungo':'')+'">'+CAL(dt,p.giorni)+'<div class="eyebrow">Prossima scadenza</div>'
      +'<div class="valore" data-n="'+(Number(p.importo)||0)+'">'+eur(p.importo,0)+'</div>'
      +'<div class="quando"><b>'+dt.g+' '+dt.mm+' '+dt.a+'</b> · '+giorni(p.giorni)+' — '+h(p.etichetta)+'</div>';
    if(p.dettaglio&&p.dettaglio.length){html+='<div class="det">'+p.dettaglio.map(x=>'<div><span>'+h(x)+'</span></div>').join('')+'</div>'}
    html+='</section>';
  } else {
    html+='<section class="card hero"><div class="eyebrow">Prossima scadenza</div><div class="valore" style="font-size:30px">Nessuna a breve</div></section>';
  }

  // due tessere
  const ac=d.anno_corrente||{};
  html+='<div class="grid">'
    +'<div class="card tile">'+VASO(d.quota_per_fattura)+'<div class="eyebrow">Da ogni fattura incassata</div><div class="valore">'+h(d.quota_per_fattura||"–")+'</div><div class="nota">metti da parte questa quota</div></div>'
    +'<div class="card tile">'+MONETE+'<div class="eyebrow">Netto stimato '+h(d.anno||"")+'</div><div class="valore">'+eur(ac.netto,0)+'</div><div class="nota">su '+eur(ac.ricavi_finora,0)+' incassati finora</div></div>'
    +'</div>';

  // il tuo percorso: tappe dall'alto verso il basso, come un gioco da tavolo
  const pc=d.percorso;
  if(pc&&(pc.passi||[]).length){
    html+='<section class="card" id="percorso">'+T('ott','Il tuo percorso')+'<div class="lead">Segui le tappe, una alla volta: <b>'+pc.fatti+' su '+pc.totale+'</b> completate. Ogni tappa porta a pagare meglio, non a leggere di più.</div><ol class="perc">'
      +pc.passi.map((x,i)=>{const cl=x.stato==='fatto'?'fatto':(x.id===pc.adesso?'adesso':(x.stato==='qui'?'qui':''));
        return '<li class="'+cl+'"><span class="pn" aria-hidden="true">'+(x.stato==='fatto'?'✓':(i+1))+'</span><div class="pt2"><b>'+h(x.titolo)+(x.id===pc.adesso?'<span class="tag">Prossimo passo</span>':'')+'</b><p>'+h(x.testo)+'</p>'
          +(x.link?'<a href="'+h(x.link)+'">'+h(x.link_testo||'Apri')+(x.id===pc.adesso?'':' →')+'</a>':'')+'</div></li>'}).join('')+'</ol>';
    const rs=pc.risparmio||{};
    if(rs.fatto&&rs.affidabile&&!rs.costa_di_piu&&rs.potenziale>0){
      html+='<div class="risp-box"><div>Risparmio potenziale<big>'+eur(rs.potenziale,0)+'</big>all\'anno, stima</div><div class="att">Già attivato<big>'+eur(rs.attivato||0,0)+'</big>codici sulla partita IVA</div></div>'
        +'<p class="foot" style="margin-top:8px">Stime sul fatturato indicato, non promesse. Il risparmio è reale solo per servizi davvero distinti e con il loro codice sulla partita IVA.</p>';
    }
    html+='</section>';
  }

  // in parole semplici
  if((d.in_breve||[]).length){
    html+='<section class="card">'+T('parole','In parole semplici')+d.in_breve.map(x=>'<p style="font-size:14px;color:var(--ink2);margin-top:8px">'+ev(x)+'</p>').join('')+'</section>';
  }

  // soglia
  const s=d.soglia||{};
  const lim=s.limite||85000, max=(s.limite_uscita||100000);
  const pct=v=>Math.max(0,Math.min(100,(v/max)*100));
  let sev='ok', ico=ICONE.ok, lab='In regola';
  if(s.livello==="RISCHIO_MEDIO"){sev='warn';ico=ICONE.warn;lab='Attenzione'}
  else if(s.livello==="RISCHIO_ALTO"||s.livello==="SUPERATA_85K"||s.livello==="SUPERATA_USCITA_IMMEDIATA"){sev='crit';ico=ICONE.crit;lab='Rischio'}
  const fillCls=sev==='warn'?'warn':(sev==='crit'?'crit':'');
  html+='<section class="card" id="soglia">'+T('soglia','Quanto sei lontano dagli '+eur(lim,0))
    +'<div class="lead">Oltre questa soglia di ricavi si esce dal forfettario.</div>'
    +'<div class="meter" role="img" aria-label="Ricavi '+eur(s.ricavi,0)+' su '+eur(lim,0)+'">'
    +'<div class="fill '+fillCls+'" style="width:'+pct(s.ricavi||0)+'%"></div>'
    +'<div class="tick top'+(pct(lim)>70?' right':'')+'" style="left:'+pct(lim)+'%"><span>'+eur(lim,0)+'</span></div>'
    +((s.previsione!=null&&s.previsione>0)?'<div class="tick fc bot'+(pct(s.previsione)>70?' right':'')+'" style="left:'+pct(s.previsione)+'%"><span>previsione '+eur(s.previsione,0)+'</span></div>':'')
    +'</div>'
    +'<div class="stato '+sev+'">'+ico+'<div><b>'+lab+'.</b> '+h(s.messaggio)+'</div></div>'
    +'<div class="kv"><span>Incassato finora</span><b>'+eur(s.ricavi,0)+'</b></div>'
    +'<div class="kv" style="border:0;margin-top:0;padding-top:4px"><span>Margine residuo</span><b>'+eur(s.margine,0)+'</b></div>'
    +'</section>';

  // piano mensile
  const mm=d.mensile||[];
  if(mm.length){
    const mx=Math.max(...mm.map(m=>m.fondo||0),1);
    html+='<section class="card">'+T('piano','Quanto mettere da parte, mese per mese')
      +'<div class="lead">L\'altezza è il fondo che avrai accumulato a fine mese. Tocca una barra per il dettaglio.</div>'
      +'<div class="bars" id="bars">'+mm.map((m,i)=>{
        const nome=(m.mese||"").split(" ")[0].slice(0,3);
        const usc=(m.in_uscita||0)>0;
        return '<button class="bar'+(usc?' out':'')+'" data-i="'+i+'" style="--i:'+i+'" aria-label="'+h(m.mese)+': fondo '+eur(m.fondo,0)+'">'
          +'<i style="height:'+Math.max(2,((m.fondo||0)/mx)*118)+'px"></i><em>'+h(nome)+'</em></button>'}).join('')+'</div>'
      +'<div class="legenda"><span class="a">Mese di accantonamento</span><span class="b">Mese con un pagamento</span></div>'
      +'<div class="dettaglio" id="dett"></div>'
      +'<details><summary>Vedi come tabella</summary><table><thead><tr><th>Mese</th><th>Da mettere da parte</th><th>Da pagare</th><th>Fondo</th></tr></thead><tbody>'
      +mm.map(m=>'<tr><td>'+h(m.mese)+'</td><td>'+eur(m.da_accantonare,0)+'</td><td>'+eur(m.in_uscita,0)+'</td><td>'+eur(m.fondo,0)+'</td></tr>').join('')
      +'</tbody></table></details></section>';
  }

  begin('r');
  // scadenze
  const sc=d.scadenze||[];
  if(sc.length){
    html+='<section class="card">'+T('scadenze','Le prossime scadenze')+'<div class="lead">Totale da versare: '+eur(d.totale_da_versare,0)+(d.periodo?' · '+h(d.periodo):'')+'</div>'
      +sc.map(x=>{const dt=dataIt(x.data);
        return '<div class="sc"><div class="data"><b>'+dt.g+'</b><span>'+dt.m+'</span></div><div style="flex:1"><div style="display:flex;gap:8px"><div class="t">'+h(x.etichetta)+'</div><div class="imp">'+eur(x.importo,0)+'</div></div>'
          +(x.dettaglio||[]).map(r=>'<div class="d">'+h(r)+'</div>').join('')+'<div class="g">'+giorni(x.giorni)+'</div>'+(x.f24?'<a class="f24l" href="/d/'+encodeURIComponent(ID)+'/f24?data='+encodeURIComponent(x.data)+'" target="_blank" rel="noopener">Vedi le righe dell\'F24</a>':'')+(x.f24&&/^\d{4}-0[67]-/.test(x.data||'')?'<a class="ratel" href="/d/'+encodeURIComponent(ID)+'/rate?data='+encodeURIComponent(x.data)+'" target="_blank" rel="noopener">Voglio rateizzare: scopri come</a>':'')+'</div></div>'}).join('')
      +'<a class="btn sec" href="/d/'+encodeURIComponent(ID)+'/calendario">Metti le scadenze nel calendario del telefono</a></section>';
  }

  begin('l','d');
  // salva (nella sezione I tuoi dati)
  const rientro='Per rientrare quando vuoi vai su <b>'+h(location.host)+'</b>, tocca <b>Accedi</b> e scrivi la tua email: ti arriva un codice, niente password da ricordare. Puoi anche salvare questa pagina tra i preferiti.';
  const CHK=id=>'<label class="chk" for="'+id+'"><input type="checkbox" id="'+id+'"><span>Voglio ricevere ogni settimana spunti di <b>ottimizzazione fiscale</b>, <b>risparmio fiscale</b>, <b>bandi</b>, <b>agevolazioni</b> e <b>finanziamenti</b> per la mia situazione (facoltativo).</span></label>';
  let novScelta=false;
  const MQ='IMPORTANTE &nbsp;◆&nbsp; Salva la tua situazione con la tua email &nbsp;◆&nbsp; Ricevi promemoria delle scadenze e novità che ti riguardano &nbsp;◆&nbsp; Niente password &nbsp;◆&nbsp; ';
  html+='<section class="card hl" id="salva">'+(d.registrato?'<span class="lbl">Tutto salvato</span>':'<div class="mq" aria-hidden="true"><div class="tr"><span>'+MQ+'</span><span>'+MQ+'</span></div></div>')+T('salva','Ritrova tutto quando vuoi')
    +(d.registrato
      ? '<div class="stato ok">'+ICONE.ok+'<div><b>La tua situazione è salvata.</b> '+rientro+'</div></div>'
      : '<div class="lead">Salva la tua situazione con la tua email: la ritrovi quando vuoi, aggiorni i numeri e ti scriviamo se cambia una norma che ti riguarda. Niente password: ti mandiamo un codice.</div>'
        +'<p class="lead" style="font-size:13px;margin-top:0">Ti scriveremo promemoria sulle tue scadenze (un riepilogo ogni settimana) e una domanda veloce per sapere com\'è andata; puoi disiscriverti con un clic. Scrivendo la tua email accetti l\'<a href="/privacy" target="_blank" rel="noopener">informativa privacy</a>.</p>'
        +'<div id="salva-box"><input class="campo" id="em" type="email" inputmode="email" autocomplete="email" placeholder="La tua email">'+CHK('nov')+'<button class="btn" id="em-ok" style="margin-top:0">Ricevi il codice</button><p class="msg" id="em-msg"></p></div>')
    +'</section>';

  begin('l','d');
  // la tua partita IVA (dati che abbiamo di te)
  const pr=d.profilo||{}, sv=d.scheda_vista||{}, lgi=(d.agevolazioni||{}).luogo||{};
  const kvr=(a,b)=>'<div class="kv" style="border:0;margin-top:0;padding-top:4px"><span>'+h(a)+'</span><b>'+h(b)+'</b></div>';
  const fdIt=x=>x?String(x).slice(0,10).split('-').reverse().join('/'):'';
  const GEST={separata:'Gestione separata INPS',artigiani:'INPS artigiani',commercianti:'INPS commercianti',cassa:pr.nome_cassa||'Cassa professionale'};
  html+='<section class="card" id="partitaiva">'+T('regime','La tua partita IVA')
    +'<div class="lead">Questi sono i dati su cui facciamo i conti. Se qualcosa non torna, dillo a un professionista o scrivici.</div>'
    +kvr('Regime','Forfettario · aliquota '+(pr.aliquota||'–'))
    +(pr.dal_anno_15?kvr('Il 5% vale fino al',String(pr.dal_anno_15-1)):'')
    +(sv.data_apertura?kvr('Partita IVA aperta il',fdIt(sv.data_apertura)):'')
    +kvr('Codice ATECO',pr.codice_ateco||'–')+kvr('Coefficiente di redditività',pr.coefficiente||'–')
    +kvr('Contributi',GEST[pr.gestione]||pr.gestione||'–')
    +kvr('Regione',lgi.regione||'non indicata (scegli la zona nella sezione Bandi)')
    +(/^https:\/\//.test(d.link_professionista||'')?'<a class="btn sec" href="'+h(d.link_professionista)+'" target="_blank" rel="noopener">Parla con un professionista</a>':'')
    +'</section>';

  // aggiorna i numeri
  const nu=d.numeri||{};
  html+='<section class="card" id="numeri">'+T('numeri','Aggiorna i tuoi numeri')+'<div class="lead">Hai incassato altro dall\'ultima volta? Aggiorna e rifaccio i conti.</div>'
    +'<div class="sub2" style="margin-top:0">Incassato quest\'anno (€)</div><input class="campo" id="n-corr" inputmode="numeric" value="'+h(nu.ricavi_anno_corrente==null?'':nu.ricavi_anno_corrente)+'">'
    +'<div class="sub2" style="margin-top:0">Incassato l\'anno scorso (€)</div><input class="campo" id="n-prec" inputmode="numeric" value="'+h(nu.ricavi_anno_precedente==null?'':nu.ricavi_anno_precedente)+'">'
    +'<button class="btn sec" id="n-ok" style="margin-top:0">Aggiorna</button><p class="msg" id="n-msg"></p></section>';

  // come emetti le fatture
  begin('r');
  const SF=[['fatture_in_cloud','Fatture in Cloud'],['aruba','Aruba Fatturazione'],['facile_fattura','Facile Fattura'],['portale_ade','Portale gratuito dell\'Agenzia delle Entrate'],['altro','Un altro programma'],['commercialista','Se ne occupa il mio commercialista']];
  const sf=d.strumento_fatture, sfNome=(SF.find(x=>x[0]===sf)||[])[1];
  html+='<section class="card" id="fatture">'+T('fatture','Come emetti le fatture?');
  if(!sf){
    html+='<div class="lead">Dimmi che strumento usi: se posso, lo collego e leggo gli incassi da solo. Altrimenti ti avviso quando sarà pronto.</div>'
      +SF.map(x=>'<button class="btn sec sf" data-v="'+x[0]+'" style="margin-top:8px">'+h(x[1])+'</button>').join('')+'<p class="msg" id="sf-msg"></p>';
  } else if(sf==='fatture_in_cloud'){
    if(!d.registrato){
      html+='<div class="lead">Hai scelto <b>Fatture in Cloud</b>. Per collegarlo salva prima la tua email, qui sopra in «Ritrova tutto quando vuoi».</div><a class="btn sec" href="#salva">Salva la mia email</a>';
    } else if(!d.fic_collegata){
      html+='<div class="lead">Autorizzi TaxScan a <b>leggere</b> le tue fatture emesse. Niente password: lo fai direttamente su Fatture in Cloud.</div><a class="btn" href="/d/'+encodeURIComponent(ID)+'/fic/collega">Collega Fatture in Cloud</a>';
    } else {
      html+='<div class="stato ok">'+ICONE.ok+'<div><b>Fatture in Cloud è collegato.</b> Posso leggere gli incassi al posto tuo.</div></div>'
        +'<button class="btn" id="fic-leggi" style="margin-top:12px">Leggi i miei incassi</button><div id="fic-az"></div><p class="msg" id="fic-msg"></p>';
    }
  } else {
    html+='<div class="lead">Hai scelto: <b>'+h(sfNome||'')+'</b>. Per ora non posso collegarlo: aggiorna i numeri a mano qui sopra. Ti avvisiamo quando sarà pronto.</div>';
  }
  if(sf)html+='<p class="foot" style="margin-top:12px"><a href="#" id="sf-cambia">Cambia scelta</a></p>';
  html+='</section>';

  begin('l','s');
  // (avvisi restano a sinistra)
  // avvisi
  const av=d.avvisi||[];
  if(av.length){
    const L={importante:["Importante",ICONE.crit],attenzione:["Attenzione",ICONE.warn],informativo:["Da sapere",ICONE.info]};
    html+='<section class="card">'+T('avvisi','Da tenere d\'occhio')
      +av.map(a=>{const l=L[a.livello]||L.informativo;
        return '<div class="av '+h(a.livello)+'">'+l[1]+'<div><div class="l">'+l[0]+'</div>'+(a.titolo?'<div class="tt">'+h(a.titolo)+'</div>':'')+'<div class="tx">'+h(a.testo)+'</div></div></div>'}).join('')
      +'</section>';
  }

  begin('r');
  // cose da fare
  const td=d.cose_da_fare||[];
  if(td.length){
    html+='<section class="card">'+T('todo','Cosa fare adesso')+'<ul class="todo">'+td.map(x=>'<li><span>'+ev(x)+'</span></li>').join('')+'</ul>'
      +(/^https:\/\//.test(d.link_professionista||'')?'<a class="btn" href="'+h(d.link_professionista)+'" target="_blank" rel="noopener">Parla con un professionista</a>':'')+'</section>';
  }

  begin('l','o');
  // ottimizzazione fiscale
  const ot=d.ottimizzazione||{voci:[]};
  html+='<section class="card" id="ottimizza">'+T('ott','Ottimizzazione fiscale')+'<div class="lead">Idee legali per pagare meno o pagare meglio, calcolate sulla tua situazione. Cifre e regole sono stime da verificare sul caso tuo (se vuoi, con un professionista).</div><div class="gr">'
    +(ot.voci||[]).map(v=>'<div class="cur"><b>'+h(v.titolo)+'</b>'+h(v.testo)
      +(v.tag?'<br><small>'+h(v.tag)+'</small>':'')
      +(v.link&&(/^\/d\//.test(v.link)||/^#/.test(v.link))?'<br><a href="'+h(v.link)+'" style="color:var(--accent-ink);font-weight:700">'+h(v.link_testo||'Apri')+'</a>':'')+'</div>').join('');
  if(!ot.questionario_fatto){
    html+='<div class="cur"><b>Spunti su misura (5 minuti)</b>Rispondi a 5 domande su immobili, altri redditi, fondo pensione e progetti: aggiungiamo qui IMU, affitti e pensione per la tua situazione.'
      +(ot.link_questionario?'<br><a class="btn sec" href="'+h(ot.link_questionario)+'" style="margin-top:8px">Completa la mia situazione</a>'
        :'<br><small>Salva la tua email (sezione I tuoi dati): ti mandiamo il questionario.</small>')+'</div>';
  }else if(!(ot.voci||[]).length){
    html+='<div class="cur">Per ora, dai tuoi dati e dalle tue risposte, non vediamo spunti particolari. Se la tua situazione cambia, rifai il questionario dal link che ti abbiamo mandato.</div>';
  }
  html+='</div></section>';
  begin('l','b');
  // bandi
  const ag=d.agevolazioni||{}, lg=ag.luogo||{};
  html+='<section class="card" id="bandi">'+T('bandi','Bandi e agevolazioni da verificare')+'<div class="lead">'
    +(lg.regione?'Per '+h(lg.regione)+' e il tuo settore. ':'')
    +'Sono spunti, non diritti: requisiti e scadenze vanno controllati sul testo ufficiale del bando (e, se vuoi, con un professionista).</div>';
  if(!lg.regione){
    html+='<div class="sub2">In che regione hai la sede?</div><select class="campo" id="reg"><option value="">Scegli la regione</option>'
      +(ag.regioni||[]).map(r=>'<option>'+h(r)+'</option>').join('')+'</select><button class="btn sec" id="reg-ok" style="margin-top:0">Cerca per la mia zona</button><p class="msg" id="reg-msg"></p>';
  }
  const fd=x=>x?String(x).slice(0,10).split('-').reverse().join('/'):'';
  const schedaBando=(c,arrivo)=>'<div class="cur"><b>'+h(c.titolo)+'</b>'+h(c.descrizione)
      +(arrivo?'<br><small>Apertura prevista: '+h(fd(c.apre_il))+' (da confermare sul sito ufficiale)</small>'
        :(c.sportello?'<br><small>A sportello, fino a esaurimento fondi: controlla sul sito se è ancora aperto</small>':(c.scadenza?'<br><small>Scadenza: '+h(fd(c.scadenza))+'</small>':'')))
      +(c.verificato_il?'<br><small>Verificato da TaxScan il '+h(fd(c.verificato_il))+'</small>':'')
      +(/^https:\/\//.test(c.url_fonte||'')?'<br><a href="'+h(c.url_fonte)+'" target="_blank" rel="noopener" style="color:var(--accent-ink)">Fonte ufficiale</a>':'')
      +((c.criteri||[]).length?'<button type="button" class="vrb" data-b="'+h(String(c.id))+'" aria-expanded="false">Verifica se hai i requisiti</button><div class="vrp" id="vr-'+h(String(c.id))+'" hidden></div>':'')+'</div>';
  const aperti=(ag.curati||[]).filter(c=>!c.in_arrivo), arrivo=(ag.curati||[]).filter(c=>c.in_arrivo);
  if(aperti.length){
    html+='<div class="sub2">Selezionati da TaxScan</div><div class="gr">'+aperti.map(c=>schedaBando(c,false)).join('')+'</div>';
  }
  if(arrivo.length){
    html+='<div class="sub2">In arrivo: preparati prima che aprano</div><div class="lead" style="font-size:13px">Sono bandi annunciati ma non ancora aperti: le date possono cambiare. Se hai accettato le email con spunti, ti avvisiamo quando aprono.</div>'+'<div class="gr">'+arrivo.map(c=>schedaBando(c,true)).join('')+'</div>';
  }
  if((ag.ricerche||[]).length){
    html+='<div class="sub2">Ricerche già pronte per te</div><div class="gr">'+ag.ricerche.map(r=>'<a class="lk" href="'+h(r.url)+'" target="_blank" rel="noopener">'+h(r.testo)+'</a>').join('')+'</div>';
  }
  if((ag.fonti||[]).length){
    html+='<div class="sub2">Dove si pubblicano i bandi ufficiali</div><div class="gr">'+ag.fonti.map(f=>'<a class="lk" href="'+h(f.url)+'" target="_blank" rel="noopener">'+h(f.nome)+'<small>'+h(f.cosa)+'</small></a>').join('')+'</div>';
  }
  html+='</section>';

  begin('r','d');
  // il tuo questionario (immobili, altri redditi, fondo pensione, progetti)
  const otq=d.ottimizzazione||{};
  html+='<section class="card" id="situazione-q">'+T('parole','La tua situazione')+'<div class="lead">Immobili, altri redditi, fondo pensione, progetti dei prossimi mesi: sono le cose che non possiamo sapere dai tuoi numeri e che ci servono per i consigli su misura.</div>'
    +(otq.link_questionario?'<a class="btn sec" href="'+h(otq.link_questionario)+'">Completa la mia situazione (5 minuti)</a>'
      :(otq.questionario_fatto?'<p class="lead" style="font-size:13px;margin:0">Hai già risposto: i consigli sono nella sezione Ottimizzazione fiscale. Puoi rifare il questionario dal link nell\'email che ti abbiamo mandato.</p>'
        :'<p class="lead" style="font-size:13px;margin:0">Salva prima la tua email (qui sopra, «Ritrova tutto quando vuoi»): ti mandiamo il questionario.</p>'))+'</section>';
  html+='<section class="card" id="dati">'+T('dati','I tuoi dati')+'<div class="lead">Se vuoi, puoi far dimenticare tutto a TaxScan: cancelliamo i tuoi numeri, la tua email e le conversazioni con l\'assistente. Dopo non si può più tornare indietro.</div><p class="lead" style="font-size:13px;margin:0 0 4px"><a href="/privacy">Leggi come trattiamo i tuoi dati</a></p>'
    +'<div id="canc-box"><button class="btn" id="canc-ok" style="margin-top:0;background:transparent;color:var(--ink2);border:1px solid var(--line)">Cancella i miei dati</button><p class="msg" id="canc-msg"></p></div></section>';

  begin('f');
  html+='<p class="foot"><b>Sono stime, non una dichiarazione.</b> TaxScan prepara e spiega: la responsabilità di ciò che dichiari e paghi è tua. Se vuoi, puoi far controllare le cifre a un commercialista. '
    +h(d.disclaimer||"")+'</p>'
    +'<p class="by">TaxScan è un servizio offerto da <a href="https://ltd24.co.uk" target="_blank" rel="noopener"><picture><source srcset="/logo-ltd24-scuro.png" media="(prefers-color-scheme: dark)"><img src="/logo-ltd24.png" alt="LTD24" onerror="this.replaceWith(document.createTextNode(\'LTD24\'))"></picture></a> · <a href="/privacy">Privacy</a></p>';
  begin('x');
  const TABS=[['s','Situazione','situazione'],['o','Ottimizzazione fiscale','ottimizzazione'],['b','Bandi e agevolazioni','bandi'],['d','I tuoi dati','dati']];
  let hh='',FF='';const LL={s:'',o:'',b:'',d:''},RR={s:'',o:'',b:'',d:''};
  parts.forEach(([c,t,tb],i)=>{const w='<div class="pt" style="order:'+i+'">'+t+'</div>';
    if(c==='h')hh+=t;else if(c==='l')LL[tb||'s']+=w;else if(c==='r')RR[tb||'s']+=w;else FF+=t});
  const nav='<nav class="tabs" role="tablist" aria-label="Sezioni">'+TABS.map(x=>'<a href="#'+x[2]+'" role="tab" id="tb-'+x[0]+'" data-t="'+x[0]+'" aria-selected="false">'+h(x[1])+'</a>').join('')+'</nav>';
  const pann=TABS.map(x=>'<div class="tab'+(x[0]==='o'||x[0]==='b'?' uno':'')+'" id="tab-'+x[0]+'" role="tabpanel" aria-labelledby="tb-'+x[0]+'"><div class="board"><div class="colL">'+LL[x[0]]+'</div><div class="colR">'+RR[x[0]]+'</div></div></div>').join('');
  app.innerHTML=hh+nav+pann+FF;
  const mostraTab=k=>{window.__tab=k;try{document.getElementById('tb-'+k).scrollIntoView({inline:'center',block:'nearest'})}catch(_){};TABS.forEach(x=>{const on=x[0]===k;document.getElementById('tab-'+x[0]).classList.toggle('on',on);document.getElementById('tb-'+x[0]).setAttribute('aria-selected',on?'true':'false')})};
  const vai=hash=>{hash=String(hash||'').replace(/^#/,'');const t=TABS.find(x=>x[2]===hash);let el=null,k=t?t[0]:null;
    if(!k&&hash){el=document.getElementById(hash);const tp=el&&el.closest?el.closest('.tab'):null;if(tp)k=tp.id.slice(4)}
    const cambia=!!k&&k!==window.__tab;mostraTab(k||window.__tab||'s');
    if(el)el.scrollIntoView();else if(cambia){const n=document.querySelector('.tabs');if(n&&n.getBoundingClientRect().top<0)n.scrollIntoView()}};
  document.querySelectorAll('.tabs a').forEach(a=>{a.onclick=e=>{e.preventDefault();const x=TABS.find(y=>y[0]===a.dataset.t);mostraTab(a.dataset.t);try{history.replaceState(null,'','#'+x[2])}catch(_){}
    const n=document.querySelector('.tabs');if(n&&n.getBoundingClientRect().top<0)n.scrollIntoView()}});
  window.onhashchange=()=>vai(location.hash);
  if(window.__tab)mostraTab(window.__tab);else vai(location.hash);
  conta(app);
  const post=async(p,b)=>{const r=await fetch('/api/dashboard/'+encodeURIComponent(ID)+p,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)});let j={};try{j=await r.json()}catch(e){}return j};
  const msg=(id,t,err)=>{const e=document.getElementById(id);if(e){e.textContent=t;e.className='msg'+(err?' err':'')}};
  iniziaChat(d);
  iniziaTour(d,mostraTab,vai);
  const bmap={};((d.agevolazioni||{}).curati||[]).forEach(c=>{bmap[String(c.id)]=c});
  document.querySelectorAll('.vrb').forEach(bt=>{bt.onclick=()=>{
    const id=bt.dataset.b,c=bmap[id],pn=document.getElementById('vr-'+id);if(!c||!pn)return;
    if(!pn.hidden){pn.hidden=true;bt.setAttribute('aria-expanded','false');return}
    pn.innerHTML='<div><b>Cosa chiede il bando:</b> '+h(c.requisiti||'guarda il testo ufficiale')+'</div>'
      +'<div style="margin:4px 0 6px">Regione e settore sono già compatibili con la tua scheda. Rispondi a queste domande:</div>'
      +(c.criteri||[]).map((q,i)=>'<div class="vq"><span>'+h(q.domanda)+'</span>'
        +['si:Sì','no:No','boh:Non so'].map(o=>{const p=o.split(':');return '<label><input type="radio" name="q'+h(id)+'_'+i+'" value="'+p[0]+'"> '+p[1]+'</label>'}).join('')+'</div>').join('')
      +'<button type="button" class="vrb" style="margin-left:0;margin-top:8px">Vedi l\'esito</button><div class="vre" aria-live="polite"></div>';
    pn.hidden=false;bt.setAttribute('aria-expanded','true');
    pn.querySelector('.vrb').onclick=()=>{
      const contro=[],dubbi=[];
      (c.criteri||[]).forEach((q,i)=>{const r=pn.querySelector('input[name="q'+id+'_'+i+'"]:checked'),v=r?r.value:'boh';
        if(v==='boh')dubbi.push(q.domanda);else if((v==='si')!==q.richiesto)contro.push(q.domanda)});
      const ex=pn.querySelector('.vre');
      ex.textContent=(contro.length?'Probabilmente non rientri: '+contro.join(' · ')+' Ricontrolla sul bando: potresti aver capito male o esserci eccezioni.'
        :dubbi.length?'Non possiamo dirlo ancora: da verificare sul bando '+dubbi.join(' · ')
        :'Dalle tue risposte sembri rientrare nei requisiti principali. Leggi comunque il testo ufficiale: ci sono condizioni che qui non possiamo controllare.')
        +' È una stima: decide l\'ente che pubblica il bando.'}}});
  const nOk=document.getElementById('n-ok');
  if(nOk)nOk.onclick=async()=>{const c=document.getElementById('n-corr').value.trim(),pr=document.getElementById('n-prec').value.trim();
    msg('n-msg','Rifaccio i conti…');const j=await post('/numeri',{ricavi_corrente:c,ricavi_precedente:pr});
    if(j&&j.agevolazioni){render(j);window.scrollTo({top:0})}else msg('n-msg',(j&&j.errore)||'Non ci sono riuscito, riprova.',true)};
  const regOk=document.getElementById('reg-ok');
  if(regOk)regOk.onclick=async()=>{const v=document.getElementById('reg').value;if(!v)return msg('reg-msg','Scegli una regione.',true);
    msg('reg-msg','Cerco…');const j=await post('/luogo',{regione:v});if(j&&j.agevolazioni){render(j);const bb=document.getElementById('bandi');if(bb)bb.scrollIntoView()}else msg('reg-msg',(j&&j.errore)||'Non ci sono riuscito, riprova.',true)};
  const emOk=document.getElementById('em-ok');
  if(emOk)emOk.onclick=async()=>{const email=document.getElementById('em').value.trim();
    if(!/^\S+@\S+\.\S+$/.test(email))return msg('em-msg','Scrivi un\'email valida.',true);
    novScelta=!!(document.getElementById('nov')&&document.getElementById('nov').checked);
    msg('em-msg','Ti mando il codice…');const j=await post('/email',{email});
    if(!j.ok)return msg('em-msg',j.errore||'Non ci sono riuscito.',true);
    document.getElementById('salva-box').innerHTML='<p class="lead" style="margin-bottom:8px">Ti ho scritto a <b>'+h(email)+'</b>. Inserisci il codice di 6 cifre (guarda anche nello spam).</p>'
      +'<input class="campo" id="cod" inputmode="numeric" maxlength="6" placeholder="Codice" autocomplete="one-time-code"><button class="btn" id="cod-ok" style="margin-top:0">Conferma</button><p class="msg" id="cod-msg"></p>';
    document.getElementById('cod-ok').onclick=async()=>{const codice=document.getElementById('cod').value.trim();
      msg('cod-msg','Controllo…');const r=await post('/codice',{email,codice,novita:novScelta});
      if(r.ok)document.getElementById('salva-box').innerHTML='<div class="stato ok">'+ICONE.ok+'<div><b>Fatto.</b> La tua situazione è salvata con '+h(email)+'. '+rientro+'</div></div>';
      else msg('cod-msg',r.errore||'Codice non valido.',true)}};

  // finestra con la richiesta dell'email, 30 secondi dopo l'apertura: una sola volta per pagina, mai se l'email e' gia'
  // salvata (o in corso), e se la chiudi non ricompare per 7 giorni
  if(!d.registrato&&!window._popArmato){window._popArmato=true;
    let chiusaDa=false;try{chiusaDa=Date.now()-(+localStorage.getItem('ts_pop_chiusa')||0)<7*864e5}catch(e){}
    if(!chiusaDa){
      const apri=()=>{
        const prec=document.activeElement;
        const bg=document.createElement('div');bg.className='pop-bg';
        bg.innerHTML='<div class="card hl" role="dialog" aria-modal="true" aria-labelledby="pop-t" tabindex="-1"><span class="lbl">Ti conviene</span><h2 id="pop-t">Salva la tua situazione</h2>'
          +'<div id="pop-box"><p class="lead">Lascia la tua email: ritrovi tutto quando vuoi, senza password, e ogni settimana ricevi le tue scadenze, quanto mettere da parte e spunti di <b>ottimizzazione fiscale</b>, <b>risparmio fiscale</b>, <b>bandi</b>, <b>agevolazioni</b> e <b>finanziamenti</b> per la tua situazione.</p>'
          +'<input class="campo" id="pe" type="email" inputmode="email" autocomplete="email" placeholder="La tua email" aria-label="La tua email">'+CHK('pnov')
          +'<button class="btn" id="pe-ok" style="margin-top:0">Ricevi il codice</button><p class="msg" id="pe-msg"></p>'
          +'<p class="lead" style="font-size:12px;margin-top:0">Scrivendo la tua email accetti l\'<a href="/privacy" target="_blank" rel="noopener">informativa privacy</a>. Puoi disiscriverti con un clic.</p></div>'
          +'<button class="btn nonora" id="pop-no">Non ora</button></div>';
        document.body.appendChild(bg);
        const box=bg.firstChild;
        const tasto=e=>{
          if(e.key==='Escape'){chiudi(false);return}
          if(e.key==='Tab'){const f=[...box.querySelectorAll('input,button,a[href]')].filter(x=>!x.disabled&&x.offsetParent!==null);
            if(!f.length)return;const p=f[0],u=f[f.length-1];
            if(e.shiftKey&&(document.activeElement===p||document.activeElement===box)){e.preventDefault();u.focus()}
            else if(!e.shiftKey&&document.activeElement===u){e.preventDefault();p.focus()}}};
        const chiudi=salvato=>{
          if(!salvato){try{localStorage.setItem('ts_pop_chiusa',String(Date.now()))}catch(e){}}
          document.removeEventListener('keydown',tasto);bg.remove();
          if(prec&&prec.focus){try{prec.focus()}catch(e){}}};
        document.addEventListener('keydown',tasto);
        bg.addEventListener('click',e=>{if(e.target===bg)chiudi(false)});
        document.getElementById('pop-no').onclick=()=>chiudi(!!bg.dataset.salvato);
        box.focus();
        document.getElementById('pe-ok').onclick=async()=>{
          const email=document.getElementById('pe').value.trim();
          if(!/^\S+@\S+\.\S+$/.test(email))return msg('pe-msg','Scrivi un\'email valida.',true);
          const nov=!!document.getElementById('pnov').checked;
          msg('pe-msg','Ti mando il codice…');const j=await post('/email',{email});
          if(!j.ok)return msg('pe-msg',j.errore||'Non ci sono riuscito.',true);
          document.getElementById('pop-box').innerHTML='<p class="lead" style="margin-bottom:8px">Ti ho scritto a <b>'+h(email)+'</b>. Inserisci il codice di 6 cifre (guarda anche nello spam).</p>'
            +'<input class="campo" id="pc" inputmode="numeric" maxlength="6" placeholder="Codice" autocomplete="one-time-code" aria-label="Codice di 6 cifre"><button class="btn" id="pc-ok" style="margin-top:0">Conferma</button><p class="msg" id="pc-msg"></p>';
          document.getElementById('pc').focus();
          document.getElementById('pc-ok').onclick=async()=>{
            const codice=document.getElementById('pc').value.trim();
            msg('pc-msg','Controllo…');const r=await post('/codice',{email,codice,novita:nov});
            if(!r.ok)return msg('pc-msg',r.errore||'Codice non valido.',true);
            const ok='<div class="stato ok">'+ICONE.ok+'<div><b>Fatto.</b> La tua situazione è salvata con '+h(email)+'. '+rientro+'</div></div>';
            document.getElementById('pop-box').innerHTML=ok;
            const sb=document.getElementById('salva-box');if(sb)sb.innerHTML=ok;
            bg.dataset.salvato='1';document.getElementById('pop-no').textContent='Chiudi'}};
      };
      const tenta=n=>{
        if(!document.getElementById('em'))return;               // email gia' salvata o codice in corso nel blocco della pagina
        const a=document.activeElement,scrive=a&&/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName);
        if(document.hidden||scrive||document.querySelector('.pop-bg')){if(n<6)setTimeout(()=>tenta(n+1),10000);return}
        apri()};
      setTimeout(()=>tenta(0),30000);
    }}

  const cancOk=document.getElementById('canc-ok');
  if(cancOk)cancOk.onclick=()=>{
    document.getElementById('canc-box').innerHTML='<p class="lead" style="margin-bottom:8px"><b>Sei sicuro?</b> Cancelliamo la tua situazione, l\'email, le conversazioni con l\'assistente e i promemoria. Non si può annullare.</p>'
      +'<button class="btn" id="canc-si" style="margin-top:0;background:var(--crit)">Sì, cancella tutto</button><button class="btn" id="canc-no" style="background:transparent;color:var(--ink2);border:1px solid var(--line)">Annulla</button><p class="msg" id="canc-msg"></p>';
    document.getElementById('canc-no').onclick=()=>render(d);
    document.getElementById('canc-si').onclick=async()=>{
      msg('canc-msg','Un attimo…');const j=await post('/cancella/richiedi',{});
      if(!j.ok)return msg('canc-msg',j.errore||'Non ci sono riuscito, riprova.',true);
      const fine=()=>{app.innerHTML='<section class="card" style="margin-top:24px"><h2>Fatto</h2><div class="lead">Abbiamo cancellato i tuoi dati. Se vuoi ricominciare, <a href="/">torna alla home</a>.</div></section>';window.scrollTo({top:0})};
      if(!j.serve_codice){const r=await post('/cancella/conferma',{});return r.ok?fine():msg('canc-msg',r.errore||'Non ci sono riuscito.',true)}
      document.getElementById('canc-box').innerHTML='<p class="lead" style="margin-bottom:8px">Per sicurezza ti ho scritto un codice a <b>'+h(j.email)+'</b>. Inseriscilo per confermare la cancellazione.</p>'
        +'<input class="campo" id="canc-cod" inputmode="numeric" maxlength="6" placeholder="Codice" autocomplete="one-time-code"><button class="btn" id="canc-cod-ok" style="margin-top:0;background:var(--crit)">Cancella tutto</button><p class="msg" id="canc-msg"></p>';
      document.getElementById('canc-cod-ok').onclick=async()=>{msg('canc-msg','Controllo…');
        const r=await post('/cancella/conferma',{codice:document.getElementById('canc-cod').value.trim()});
        r.ok?fine():msg('canc-msg',r.errore||'Codice non valido.',true)}}};

  document.querySelectorAll('.sf').forEach(b=>b.onclick=async()=>{msg('sf-msg','Un attimo…');const j=await post('/strumento',{valore:b.dataset.v});
    if(j&&j.agevolazioni){render(j);const f=document.getElementById('fatture');if(f)f.scrollIntoView({block:'center'})}else msg('sf-msg',(j&&j.errore)||'Non ci sono riuscito, riprova.',true)});
  const sfc=document.getElementById('sf-cambia');
  if(sfc)sfc.onclick=async e=>{e.preventDefault();const j=await post('/strumento',{valore:''});if(j&&j.agevolazioni)render(j)};
  async function leggiFic(az){
    msg('fic-msg','Leggo le tue fatture…');
    const j=await post('/fic/importa',az?{company_id:az}:{});
    if(j.scegli_azienda){document.getElementById('fic-az').innerHTML='<div class="lead" style="margin-top:10px">Quale azienda?</div>'+j.scegli_azienda.map(a=>'<button class="btn sec az" data-id="'+h(a.id)+'" style="margin-top:6px">'+h(a.nome||('Azienda '+a.id))+'</button>').join('');
      document.querySelectorAll('.az').forEach(b=>b.onclick=()=>leggiFic(b.dataset.id));return msg('fic-msg','')}
    if(!j.ok)return msg('fic-msg',j.errore||'Non ci sono riuscito, riprova.',true);
    document.getElementById('fic-az').innerHTML='';
    document.getElementById('n-corr').value=j.corrente;document.getElementById('n-prec').value=j.precedente;
    msg('fic-msg','Letti da Fatture in Cloud ('+j.fatture+' fatture): '+j.corrente.toLocaleString('it-IT')+' € nel '+j.anno+' e '+j.precedente.toLocaleString('it-IT')+' € l\'anno prima.');
    msg('n-msg','Cifre lette da Fatture in Cloud: controllale e premi «Aggiorna» per confermare.');
    document.getElementById('n-corr').scrollIntoView({block:'center'})}
  const fl=document.getElementById('fic-leggi');if(fl)fl.onclick=()=>leggiFic();
  if(location.search.indexOf('fic=collegato')>=0){history.replaceState(null,'',location.pathname);mostraTab('d');if(fl)leggiFic()}

  // interazione barre
  const bars=[...document.querySelectorAll(".bar")];
  function sel(i){
    bars.forEach((b,k)=>b.classList.toggle("sel",k===i));
    const m=mm[i]; if(!m)return;
    let t='<b>'+h(m.mese)+'</b><br>Metti da parte <b>'+eur(m.da_accantonare,0)+'</b>';
    if(m.in_uscita>0)t+=' · si paga <b>'+eur(m.in_uscita,0)+'</b>';
    t+='<br>Fondo a fine mese: <b>'+eur(m.fondo,0)+'</b>';
    if(m.scoperto>0)t+='<br>Mancano <b>'+eur(m.scoperto,0)+'</b> per coprire i pagamenti.';
    document.getElementById("dett").innerHTML=t;
  }
  bars.forEach((b,i)=>b.addEventListener("click",()=>sel(i)));
  if(bars.length)sel(0);
}

let chatPronta=false, storia=[], rimaste=null;

// ---------------------------------------------------------------- tour guidato "Come lavora TaxScan"
const TS_CHIAVE='ts_tour';
function tourGiaVisto(){try{return localStorage.getItem(TS_CHIAVE)==='1'}catch(e){return false}}
function tourSegna(){try{localStorage.setItem(TS_CHIAVE,'1')}catch(e){}}
let tourAperto=false;
function iniziaTour(d,mostraTab,vai){
  const chip=document.getElementById('tour-chip'); if(!chip)return;
  chip.onclick=()=>{chip.classList.remove('trilla','nuovo');if(!tourAperto)apriTour(d,mostraTab,vai)};
  // primo accesso (e non ancora iscritto): il chip oscilla per qualche secondo e porta un puntino rosso; poi resta un chip normale
  if(!d.registrato&&!tourGiaVisto()){tourSegna();chip.classList.add('trilla','nuovo');setTimeout(()=>chip.classList.remove('trilla'),14000)}
}
function apriTour(d,mostraTab,vai){
  tourAperto=true; tourSegna();
  const chipT=document.getElementById('tour-chip'); if(chipT)chipT.classList.remove('trilla','nuovo');
  const tabIniziale=window.__tab||'s', apriDa=document.activeElement;
  const fermoMovimento=window.matchMedia&&matchMedia('(prefers-reduced-motion:reduce)').matches;
  const passi=[
    {titolo:'Prima di iniziare',testo:'Questo tour è **molto importante**: in un minuto ti mostra dove trovare tutto e, soprattutto, come **ottimizzare la tua situazione fiscale** e **sfruttare al meglio** TaxScan per **pagare il giusto**, in modo legale. Più informazioni ci dai, più i calcoli diventano precisi.'},
    {tab:'s',sel:'.tabs',titolo:'Quattro sezioni',testo:'In alto scegli tra **Situazione**, **Ottimizzazione fiscale**, **Bandi e agevolazioni** e **I tuoi dati**. Le giriamo insieme.'},
    {tab:'s',sel:'.hero',titolo:'La prossima scadenza',testo:'Quanto devi **versare** e **quando**, in grande. Per molte scadenze puoi vedere anche le **righe dell\'F24** da copiare in banca.'},
    {tab:'s',sel:'.grid',titolo:'Da ogni fattura, una quota',testo:'Ogni volta che incassi **metti da parte questa quota**: quando arriva la scadenza i soldi ci sono già. Accanto, il **netto** che ti resta.'},
    {tab:'s',sel:'#percorso',titolo:'Il tuo percorso',testo:'Le tappe, **dall\'alto verso il basso**: dove sei, quanto metti da parte, **check delle attività**, analisi delle fatture e **confronto prima/dopo**. Segui il **prossimo passo** evidenziato e vedi quanto puoi **risparmiare**.'},
    {tab:'s',sel:'#soglia',titolo:'La soglia degli 85.000 €',testo:'Per restare nel forfettario contano i **ricavi di tutte le attività sommati**. Qui vedi quanto manca e la **previsione a fine anno**.'},
    {tab:'o',sel:'#ottimizza .cur',titolo:'Qui si ottimizza davvero',testo:'È la sezione che può farti **pagare meno**, in modo legale. Il passo che pesa di più è il **check delle attività**: ogni attività ha il suo **coefficiente**, quindi più **informazioni** ci dai su cosa fai **davvero** per i clienti, più il calcolo è giusto e, spesso, più si **risparmia**.'},
    {tab:'b',sel:'#bandi',titolo:'Bandi e agevolazioni',testo:'**Bandi aperti e in arrivo** per la tua zona e il tuo settore, ricontrollati ogni settimana. Con **«Verifica se hai i requisiti»** capisci in pochi clic se fanno per te.'},
    {tab:'d',sel:'#partitaiva',titolo:'La tua partita IVA',testo:'I dati su cui facciamo i conti: **regime**, **codice ATECO**, **coefficiente**, **contributi**. Se qualcosa non torna, correggilo: i calcoli dipendono da questi dati.'},
    {tab:'d',sel:'#numeri',titolo:'Aggiorna i tuoi numeri',testo:'Quando incassi altro, **aggiorna qui** e rifacciamo i conti. Con **Fatture in Cloud** collegato può farlo TaxScan da solo.'}
  ];
  if(document.getElementById('fab'))passi.push({tab:'d',sel:'#fab',titolo:'Hai un dubbio?',testo:'Chiedilo all\'**assistente**: spiega scadenze, quote da mettere da parte e cerca **bandi** per te. Risposte indicative, non una consulenza.'});
  passi.push({titolo:'TaxScan lavora anche dentro Claude',testo:'Il **connettore TaxScan** ti permette di raccontare la tua situazione **a parole**: calcola, ricorda le scadenze, cerca bandi e ti guida nel **check delle attività**. Quello che salvi qui lo ritrovi lì, e viceversa.'});
  if(d.registrato){
    passi.push({titolo:'Tutto qui',testo:'La tua situazione è già **salvata**. Puoi rifare questo tour quando vuoi dal pulsante **«Come lavora TaxScan»** in alto a destra.',fine:'Fine'});
  }else{
    passi.push({tab:'d',sel:'#salva',titolo:'Ultimo passo: salva la tua situazione',testo:'Con la tua **email** ritrovi tutto quando vuoi, **aggiorni i numeri** e ricevi i **promemoria** delle scadenze. **Niente password**: ti mandiamo un codice.',fine:'Salva la mia situazione',salva:true});
  }
  let i=0, ultimoEl=null;
  const bd=document.createElement('div'); bd.id='tour-bd';
  const spot=document.createElement('div'); spot.id='tour-spot';
  const pop=document.createElement('div'); pop.id='tour-pop'; pop.setAttribute('role','dialog'); pop.setAttribute('aria-modal','true'); pop.setAttribute('aria-labelledby','tour-t'); pop.setAttribute('aria-describedby','tour-x');
  document.body.appendChild(bd); document.body.appendChild(spot); document.body.appendChild(pop);
  const visibile=el=>{if(!el)return false;const r=el.getBoundingClientRect();return r.width>0&&r.height>0};
  function disegna(){
    const p=passi[i], ultimo=i===passi.length-1;
    const fmt=s=>h(s).replace(/\*\*(.+?)\*\*/g,'<b>$1</b>');
    pop.innerHTML='<span class="fr" id="tour-fr" hidden></span><button type="button" class="xx" id="tour-chiudi" aria-label="Chiudi il tour">×</button><div class="n">Passo '+(i+1)+' di '+passi.length+'</div><h3 id="tour-t">'+h(p.titolo)+'</h3><p id="tour-x">'+fmt(p.testo)+'</p>'
      +'<div class="az">'+(i>0?'<button type="button" class="sec" id="tour-ind">Indietro</button>':'')
      +'<button type="button" id="tour-av">'+h(ultimo?(p.fine||'Fine'):'Avanti')+'</button></div>';
    const g=id=>document.getElementById(id);
    g('tour-av').onclick=()=>{if(ultimo)chiudi(p.salva?'salva':'fine');else{i++;disegna()}};
    if(g('tour-ind'))g('tour-ind').onclick=()=>{i--;disegna()};
    g('tour-chiudi').onclick=()=>chiudi('salta');
    if(p.tab)mostraTab(p.tab);
    ultimoEl=p.sel?document.querySelector(p.sel):null;
    if(!visibile(ultimoEl))ultimoEl=null;
    if(ultimoEl){
      // si scorre solo se serve: elemento non tutto visibile, oppure niente spazio per il fumetto sopra o sotto
      const r=ultimoEl.getBoundingClientRect(), H=window.innerHeight, ph=pop.offsetHeight+30;
      const interoVisibile=r.top>=76&&r.bottom<=H-8, spazio=(H-r.bottom>=ph)||(r.top-76>=ph);
      if(!(interoVisibile&&spazio)&&ultimoEl.id!=='fab'){
        try{ultimoEl.scrollIntoView({block:'start',inline:'nearest',behavior:'auto'})}catch(e){}
        window.scrollBy(0,-84);
      }
    }
    posiziona();
    g('tour-av').focus({preventScroll:true});
  }
  function posiziona(){
    const fr=document.getElementById('tour-fr'); if(!fr)return;
    const W=window.innerWidth, H=window.innerHeight, pw=Math.min(360,W-24);
    pop.style.width=pw+'px';
    if(!ultimoEl){
      spot.style.cssText='left:50%;top:50%;width:0;height:0;outline:none';
      fr.hidden=true; pop.style.left=Math.max(12,(W-pw)/2)+'px'; pop.style.top=Math.max(12,(H-pop.offsetHeight)/2)+'px'; return;
    }
    const r=ultimoEl.getBoundingClientRect(), pad=6, ph=pop.offsetHeight, margine=16;
    const t0=Math.max(r.top,0), b0=Math.min(r.bottom,H), tall=r.height>H*0.6;
    const sx=r.left-pad, sy=(tall?Math.max(r.top,8):r.top)-pad, sw=r.width+pad*2, sh=(tall?Math.min(r.height,H*0.45):r.height)+pad*2;
    spot.style.cssText='left:'+sx+'px;top:'+sy+'px;width:'+sw+'px;height:'+sh+'px';
    const sotto=H-(sy+sh), sopra=sy;
    let top, dir;
    if(sotto>=ph+margine+10){top=sy+sh+margine;dir='su'}
    else if(sopra>=ph+margine+10){top=sy-ph-margine;dir='giu'}
    else{top=Math.max(12,H-ph-12);dir=null}
    const cx=r.left+r.width/2;
    let left=Math.min(Math.max(cx-pw/2,12),W-pw-12);
    pop.style.left=left+'px'; pop.style.top=top+'px';
    if(!dir){spot.style.height=Math.max(48,Math.min(sh,top-sy-12))+'px'}  // il fumetto sta sopra l'elemento: si illumina solo la parte che resta visibile
    if(dir){fr.hidden=false;fr.className='fr '+dir;fr.style.left=Math.min(Math.max(cx-left-8,18),pw-34)+'px'}else fr.hidden=true;
  }
  let rp=0; const ripos=()=>{cancelAnimationFrame(rp);rp=requestAnimationFrame(()=>{if(ultimoEl&&!visibile(ultimoEl)){ultimoEl=null}posiziona()})};
  window.addEventListener('resize',ripos); window.addEventListener('scroll',ripos,true);
  const tasti=e=>{
    if(e.key==='Escape'){e.preventDefault();chiudi('salta')}
    else if(e.key==='ArrowRight'&&i<passi.length-1){i++;disegna()}
    else if(e.key==='ArrowLeft'&&i>0){i--;disegna()}
    else if(e.key==='Tab'){const bt=[...pop.querySelectorAll('button')];if(!bt.length)return;const k=bt.indexOf(document.activeElement);
      if(e.shiftKey&&k<=0){e.preventDefault();bt[bt.length-1].focus()}else if(!e.shiftKey&&k===bt.length-1){e.preventDefault();bt[0].focus()}}
  };
  document.addEventListener('keydown',tasti);
  function chiudi(modo){
    document.removeEventListener('keydown',tasti); window.removeEventListener('resize',ripos); window.removeEventListener('scroll',ripos,true);
    bd.remove(); spot.remove(); pop.remove(); tourAperto=false;
    if(modo==='salva'){
      vai('#salva');
      setTimeout(()=>{const em=document.getElementById('em');if(em){try{em.focus()}catch(e){}}},60);
    }else{
      mostraTab(tabIniziale);
      try{if(apriDa&&apriDa.focus)apriDa.focus({preventScroll:true})}catch(e){}
    }
  }
  disegna();
}

function iniziaChat(d){
  if(chatPronta||!d.chat_attiva)return; chatPronta=true; rimaste=d.chat_limite;
  const w=document.createElement('div');
  w.innerHTML='<button class="fab" id="fab" aria-label="Fai una domanda a TaxScan"><svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 4h14v9H8l-4 3.5V13H3z"/></svg>Chiedi a TaxScan</button>'
   +'<div class="chat nascosto" id="chat" role="dialog" aria-label="Assistente TaxScan"><header><div><b>Assistente TaxScan</b><small>Assistente virtuale basato su intelligenza artificiale</small></div><button id="chiudi" aria-label="Chiudi">×</button></header>'
   +'<div class="msgs" id="msgs"></div><div class="chips" id="chips"></div>'
   +'<form id="cf"><input id="ci" maxlength="600" placeholder="Scrivi la tua domanda" autocomplete="off"><button type="submit">Invia</button></form>'
   +'<p class="nota" id="cnota"></p></div>';
  document.body.appendChild(w);
  const $=i=>document.getElementById(i);
  const nota=()=>{$('cnota').textContent='Risposte indicative, non sono una consulenza. Le domande vengono salvate per migliorare il servizio.'+(rimaste!=null?' Domande rimaste oggi: '+rimaste+'.':'')};
  const lk=t=>h(t).replace(/(https?:\/\/[^\s<)]+)/g,'<a href="$1" target="_blank" rel="noopener">$1</a>').replace(/\n/g,'<br>');
  const agg=(cl,html)=>{const m=document.createElement('div');m.className='m '+cl;m.innerHTML=html;$('msgs').appendChild(m);$('msgs').scrollTop=$('msgs').scrollHeight;return m};
  const apri=()=>{$('chat').classList.remove('nascosto');$('fab').style.display='none';
    if(!$('msgs').children.length){agg('a','Ciao! Sono l\'assistente virtuale di TaxScan. Posso spiegarti le tue scadenze, quanto mettere da parte e cercare bandi per la tua zona. Cosa vuoi sapere? (Non scrivere dati personali o sensibili: le conversazioni vengono salvate. Informativa su /privacy)');
      $('chips').innerHTML=['Cosa pago a novembre?','Quanto metto da parte?','Rischio di superare gli 85.000 €?','Che bandi ci sono per me?'].map(x=>'<button type="button">'+h(x)+'</button>').join('');
      $('chips').querySelectorAll('button').forEach(b=>b.onclick=()=>invia(b.textContent))}
    nota();$('ci').focus()};
  const chiudi=()=>{$('chat').classList.add('nascosto');$('fab').style.display=''};
  $('fab').onclick=apri;$('chiudi').onclick=chiudi;
  let occupato=false;
  async function invia(testo){
    testo=(testo||'').trim();if(!testo||occupato)return;occupato=true;$('chips').innerHTML='';$('ci').value='';
    agg('u',h(testo));const att=agg('a pensa','Ci penso…');
    try{
      const r=await fetch('/api/dashboard/'+encodeURIComponent(ID)+'/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({domanda:testo,storia:storia})});
      const j=await r.json(); att.remove();
      if(j.ok){storia.push({ruolo:'utente',testo:testo},{ruolo:'assistente',testo:j.risposta});storia=storia.slice(-6);rimaste=j.rimaste;
        agg('a',lk(j.risposta)+((j.fonti||[]).length?'<div class="fonti">Fonti: '+j.fonti.map(f=>'<a href="'+h(f.url)+'" target="_blank" rel="noopener">'+h(f.titolo)+'</a>').join(' · ')+'</div>':''))}
      else{if(j.limite)rimaste=0;agg('a',h(j.errore||'Non riesco a rispondere ora.'))}
    }catch(e){att.remove();agg('a','Connessione persa: riprova tra un momento.')}
    nota();occupato=false;
  }
  $('cf').onsubmit=e=>{e.preventDefault();invia($('ci').value)};
}

fetch("/api/dashboard/"+encodeURIComponent(ID)).then(r=>{
  if(!r.ok)throw new Error("nf");return r.json()
}).then(render).catch(()=>{
  document.getElementById("app").innerHTML='<div class="err"><b>Questa pagina non c\'è più.</b><br>Torna su TaxScan e chiedi di nuovo "la mia situazione": ne genero una aggiornata.</div>';
});
</script>
</body>
</html>
"""


def pagina(id_dashboard: str) -> str:
    id_pulito = "".join(c for c in id_dashboard if c.isalnum())[:32]  # l'id finisce dentro uno script
    return PAGINA_HTML.replace("{{ID}}", id_pulito)
