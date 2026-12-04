"""«Spiegami questa lettera»: la persona carica una lettera ricevuta (Agenzia delle Entrate, INPS, Comune,
Agenzia Riscossione...) e TaxScan la spiega in parole semplici: chi scrive, cosa chiede, entro quando,
cosa fare e cosa succede se non si fa nulla. La lettera non viene salvata: si legge e si risponde."""

import base64
import json
import re

import ai
import db

MAX_BYTE = 8_000_000
_USO: dict = {}  # c -> letture nelle ultime 24 ore (limite per non consumare l'IA all'infinito)
MAX_GIORNO = 10

_SYS = (
    "Sei l'assistente di TaxScan per chi ha la partita IVA in regime forfettario in Italia. "
    "Ti arriva una lettera ricevuta dalla persona (Agenzia delle Entrate, INPS, Comune, Agenzia delle Entrate-Riscossione, "
    "Camera di Commercio, Guardia di Finanza o altro). Spiegala a chi di tasse non sa quasi nulla: frasi brevi, niente gergo, "
    "e se un termine tecnico serve spiegalo tra parentesi. Non inventare: se un dato non c'e' scrivi null. "
    "Rispondi con un oggetto JSON con queste chiavi:\n"
    "\"e_lettera\": true se e' davvero una lettera o un atto di un ente, false se e' altro (fattura, F24, foto qualsiasi);\n"
    "\"mittente\": chi la manda (es. \"Agenzia delle Entrate\");\n"
    "\"tipo\": che cos'e' in 2-5 parole (es. \"avviso bonario\", \"cartella di pagamento\", \"lettera di compliance\", "
    "\"avviso di accertamento\", \"sollecito INPS\", \"avviso IMU\", \"comunicazione informativa\");\n"
    "\"in_breve\": 2-3 frasi su cosa dice e perche' e' arrivata;\n"
    "\"importo\": numero in euro da pagare (totale richiesto), o null se non chiede soldi;\n"
    "\"scadenza\": data entro cui agire in formato AAAA-MM-GG se scritta, altrimenti null;\n"
    "\"giorni\": numero di giorni per rispondere o pagare dalla notifica/ricezione, se indicato, altrimenti null;\n"
    "\"urgenza\": \"alta\" (soldi o termini stretti, rischio sanzioni o pignoramenti), \"media\" o \"bassa\" (solo informativa);\n"
    "\"cosa_fare\": lista di 2-5 passi concreti e semplici, in ordine, ognuno di al massimo 2 frasi brevi;\n"
    "\"se_non_fai_nulla\": 1-2 frasi su cosa succede se la persona la ignora;\n"
    "\"riduzioni\": 1 frase se pagando o rispondendo in tempo si paga meno (es. sanzioni ridotte), altrimenti null;\n"
    "\"serve_professionista\": true se conviene farla vedere a un commercialista (accertamento, importi alti, "
    "contestazioni, dubbi sul merito), false se la persona puo' gestirla da sola;\n"
    "\"perche_professionista\": 1 frase sul perche'.\n"
    "Non riportare nomi, codici fiscali, indirizzi o numeri di protocollo della persona."
)


def _num(v):
    try:
        if v is None or v == "":
            return None
        if isinstance(v, str):
            v = v.replace("€", "").strip()
            if "," in v:
                v = v.replace(".", "").replace(",", ".")
        n = round(float(v), 2)
        return n if n >= 0 else None
    except Exception:
        return None


def _testo(v, n=400):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def leggi(contenuto: bytes, nome: str = "", dichiarato: str = "") -> dict:
    import fatture_file
    contenuto, media = fatture_file.prepara(nome, dichiarato or "", contenuto)
    if media not in ("application/pdf", "image/jpeg", "image/png", "image/webp", "image/gif"):
        raise ValueError("usa un PDF o una foto (JPG o PNG)")
    if not ai.attiva():
        raise ValueError("la lettura non è disponibile in questo momento")
    testo = ""
    if media == "application/pdf":
        try:
            import colloquio_web
            testo = colloquio_web._estrai_testo_pdf(contenuto) or ""
        except Exception:
            testo = ""
    if len(testo.strip()) > 300:
        r, _ = ai.genera_json_ottimizza(_SYS, testo[:30000], 2500)
        if isinstance(r, dict) and r.get("in_breve"):
            return r
    b64 = base64.b64encode(contenuto).decode("ascii")
    blocco = ({"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": b64}}
              if media == "application/pdf" else
              {"type": "image", "source": {"type": "base64", "media_type": media, "data": b64}})
    t = fatture_file.guarda(blocco, "Spiegami questa lettera.", 2500,
                            _SYS + "\nRispondi SOLO con un oggetto JSON valido, senza testo prima o dopo.")
    m = re.search(r"\{.*\}", t or "", re.S)
    if not m:
        raise ValueError("non sono riuscito a leggerla")
    return json.loads(m.group(0))


def pulisci(r: dict) -> dict:
    passi = [_testo(x, 400) for x in (r.get("cosa_fare") or []) if _testo(x)][:5]
    scad = str(r.get("scadenza") or "")
    urg = str(r.get("urgenza") or "media").lower()
    giorni = r.get("giorni")
    try:
        giorni = int(giorni) if giorni not in (None, "") else None
    except Exception:
        giorni = None
    return {
        "e_lettera": r.get("e_lettera") is not False,
        "mittente": _testo(r.get("mittente"), 80),
        "tipo": _testo(r.get("tipo"), 60),
        "in_breve": _testo(r.get("in_breve"), 600),
        "importo": _num(r.get("importo")),
        "scadenza": scad if re.fullmatch(r"\d{4}-\d{2}-\d{2}", scad) else None,
        "giorni": giorni if giorni and 0 < giorni < 400 else None,
        "urgenza": urg if urg in ("alta", "media", "bassa") else "media",
        "cosa_fare": passi,
        "se_non_fai_nulla": _testo(r.get("se_non_fai_nulla"), 300),
        "riduzioni": _testo(r.get("riduzioni"), 240) or None,
        "serve_professionista": r.get("serve_professionista") is True,
        "perche_professionista": _testo(r.get("perche_professionista"), 240),
    }


def spiega(c: str, files: list) -> dict:
    c = re.sub(r"[^A-Za-z0-9_-]", "", c or "")[:64]
    if not c or not db.carica_dashboard(c):
        return {"ok": False, "errore": "Non trovo la tua situazione."}
    import time
    ora = time.time()
    uso = [t for t in _USO.get(c, []) if ora - t < 86400]
    if len(uso) >= MAX_GIORNO:
        return {"ok": False, "errore": "Per oggi hai già fatto spiegare parecchie lettere: riprova domani."}
    f = next((x for x in (files or []) if isinstance(x, dict)), None)
    if not f:
        return {"ok": False, "errore": "Non è arrivato nessun file."}
    nome = str(f.get("nome") or "lettera")[:80]
    try:
        contenuto = base64.b64decode(str(f.get("dati") or ""), validate=False)
        if not contenuto:
            raise ValueError("file vuoto")
        if len(contenuto) > MAX_BYTE:
            raise ValueError("file troppo grande (massimo 8 MB)")
        _USO[c] = uso + [ora]
        r = pulisci(leggi(contenuto, nome, str(f.get("tipo") or "")))
    except ValueError as e:
        return {"ok": False, "errore": f"Non sono riuscito a leggerla: {e}."}
    except Exception as e:
        print(f"lettere: {e}")
        return {"ok": False, "errore": "Non sono riuscito a leggerla: riprova con una foto più nitida o con il PDF."}
    if not r["e_lettera"]:
        return {"ok": False, "errore": "Questa non sembra una lettera di un ente. Per F24, dichiarazioni o estratti INPS usa «Carica un documento»."}
    try:
        db.registra_evento("lettera_spiegata", c, {"tipo": r["tipo"], "urgenza": r["urgenza"]})
    except Exception:
        pass
    return {"ok": True, "lettera": r}
