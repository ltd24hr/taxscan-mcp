"""Pagina pubblica /riduzione-inps: «Riduzione del 35% dei contributi INPS per artigiani e commercianti in forfettario:
quanto risparmi?». Calcolo dal vivo con i numeri di dati_fisco (minimale, contributi fissi, aliquote, soglia, massimale):
contributi senza e con riduzione, l'imposta che sale un po' (i contributi si deducono) e il risparmio netto.
La riduzione vale sulla quota per la pensione (IVS), non sulla maternita' ne' sull'indennizzo di cessazione dei commercianti.
"""
import json

import dati_fisco as D
import privacy


def pagina() -> str:
    P = D.ARTIGIANI_COMMERCIANTI
    cfg = {"minimale": P["minimale_reddito"], "soglia": P["soglia_aliquota_maggiorata"],
           "massimale": P["massimale_post_1996"], "mat": P["maternita_mensile"] * 12, "rid": P["riduzione_forfettari"],
           "nonivs": P["aliquota_non_ivs"],
           "art": {"fisso": P["artigiani"]["fisso_annuo"], "al": P["artigiani"]["aliquota"], "al2": P["artigiani"]["aliquota_oltre_soglia"]},
           "com": {"fisso": P["commercianti"]["fisso_annuo"], "al": P["commercianti"]["aliquota"], "al2": P["commercianti"]["aliquota_oltre_soglia"]}}
    gruppi = [(round(c * 100), g) for _, c, g in D.GRUPPI_COEFFICIENTE] + [(round(D.COEFFICIENTE_RESIDUALE[0] * 100), D.COEFFICIENTE_RESIDUALE[1])]
    opz = "".join(f'<option value="{c}"{" selected" if c == 67 else ""}>{c}% · {g}</option>' for c, g in gruppi)
    base = privacy.pagina()
    head = base.split("</style>", 1)[0]
    stile = """
.f{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:12px;margin:12px 0}.f label{min-width:0}.f select,.f input{width:100%;max-width:100%;box-sizing:border-box}
.f label{display:flex;flex-direction:column;gap:5px;font-weight:600;font-size:14.5px}
.f input,.f select{font:inherit;font-size:16px;padding:11px 13px;border-radius:10px;border:1px solid var(--line);background:var(--card);color:var(--ink);min-width:0}
@media(max-width:560px){.f{grid-template-columns:minmax(0,1fr)}}
table{width:100%;border-collapse:collapse;font-size:15px;margin-top:6px}
th,td{padding:10px 8px;border-top:1px solid var(--line);text-align:left}
th{font-size:13px;color:var(--mute);font-weight:600}td.n,th.n{text-align:right;white-space:nowrap}
tr.tot td{font-weight:800}
.big{margin:14px 0 6px;padding:14px 16px;border-radius:12px;background:#e9f7ef;color:#14532d;font-size:17px;line-height:1.45}
.box{border-left:4px solid var(--accent);padding:10px 14px;background:var(--bg);border-radius:8px;margin:12px 0;font-size:14.5px;line-height:1.5}
.cta{display:inline-block;margin-top:10px;font-weight:700;padding:12px 18px;border-radius:12px;background:var(--accent);color:#fff;text-decoration:none}
"""
    corpo = f"""</style>
<meta name="description" content="Artigiani e commercianti in regime forfettario possono pagare il 35% in meno di contributi INPS. Calcola quanto risparmi davvero, quanta imposta in più paghi e cosa cambia per la pensione.">
</head><body><main>
<a href="/" style="text-decoration:none"><div class="logo">Tax<span>Scan</span></div></a>
<h1>Riduzione del 35% dei contributi INPS: quanto risparmi?</h1>
<p class="s">Se sei <b>artigiano o commerciante</b> nel regime forfettario puoi chiedere all'INPS di pagare il <b>35% in meno di contributi</b>. Non arriva da solo: va chiesto. Ecco quanto vale per te.</p>
<div class="card">
<h2>Calcola il tuo risparmio</h2>
<div class="f">
<label>Sei iscritto all'INPS come<select id="tipo"><option value="art">Artigiano</option><option value="com">Commerciante</option></select></label>
<label>Incassi in un anno (€)<input id="inc" inputmode="decimal" value="40.000" autocomplete="off"></label>
<label>Coefficiente della tua attività<select id="cf">{opz}</select></label>
<label>Imposta sostitutiva<select id="al"><option value="15">15%</option><option value="5">5% (primi 5 anni, se ne hai i requisiti)</option></select></label>
</div>
<table><thead><tr><th></th><th class="n">Senza riduzione</th><th class="n">Con riduzione</th></tr></thead><tbody id="t"></tbody></table>
<div class="big" id="ris" aria-live="polite"></div>
<div class="box"><b>Cosa cambia per la pensione:</b> versi meno contributi, quindi la pensione futura sarà più bassa, perché si calcola su quanto versi. Se ti interessa, chiedi all'INPS o a un patronato come cambia nel tuo caso. Molti preferiscono il risparmio subito, altri tengono i contributi pieni: valuta cosa conta di più per te.</div>
<h2 style="margin-top:18px">Come si chiede</h2>
<ul>
<li>Sul sito dell'INPS, con SPID, CIE o CNS: «Domanda di adesione al regime agevolato» per i forfettari, nel Cassetto previdenziale per artigiani e commercianti.</li>
<li>Se sei già nel forfettario: <b>entro il 28 febbraio</b>, per avere lo sconto da quell'anno. Se apri adesso: appena hai la partita IVA.</li>
<li>Resta attiva negli anni successivi finché sei nel forfettario e non ci rinunci.</li>
<li>Non si somma alla riduzione del 50% per chi si è iscritto per la prima volta nel 2025: si sceglie una delle due.</li>
</ul>
</div>
<div class="card">
<h2>Non è l'unico modo per pagare meno</h2>
<p class="s">Se fai lavori diversi dal tuo codice principale, alcuni possono avere un <b>coefficiente più basso</b>: dividendoli bene in fattura paghi meno tasse e contributi, in regola. TaxScan te lo calcola sulle tue fatture.</p>
<a class="cta" href="/#simula">Scopri quanto puoi pagare in meno</a>
</div>
<p class="s">Calcolo indicativo con i valori INPS {D.ANNO}: contributi fissi sul minimale di {D.ARTIGIANI_COMMERCIANTI['minimale_reddito']:,} € (maternità compresa, che non si riduce), contributi a percentuale sulla parte di reddito oltre il minimale, iscritti dal 1996. Per l'anno di apertura i contributi fissi si riducono in proporzione ai mesi. Informazioni generali, aggiornate a novembre 2026: non sostituiscono il parere di un professionista.</p>
</main>
<script>
(function(){{var K={json.dumps(cfg)};
function $(i){{return document.getElementById(i)}}
function eur(v){{return Math.round(v).toString().replace(/\\B(?=(\\d{{3}})+(?!\\d))/g,'.')+' €'}}
function num(s){{s=String(s||'').trim();if(/,/.test(s))s=s.replace(/\\./g,'').replace(',','.');else s=s.replace(/\\.(?=\\d{{3}}(\\D|$))/g,'');return parseFloat(s.replace(/[^\\d.]/g,''))||0}}
function contr(t,red,rid){{var c=K[t],nonivs=K.nonivs[t==='art'?'artigiani':'commercianti'],r=Math.min(red,K.massimale);
  var ecc=Math.max(0,r-K.minimale),fs=Math.min(ecc,Math.max(0,K.soglia-K.minimale)),os=Math.max(0,ecc-fs),vari=fs*c.al+os*c.al2;
  var fisso=c.fisso;if(!rid)return fisso+vari;
  var nonF=K.mat+K.minimale*nonivs,nonV=ecc*nonivs;return nonF+(fisso-nonF)*(1-K.rid)+nonV+(vari-nonV)*(1-K.rid)}}
function calc(){{var t=$('tipo').value,inc=num($('inc').value),cf=+$('cf').value/100,al=+$('al').value/100,red=inc*cf;
  var c0=contr(t,red,false),c1=contr(t,red,true),i0=Math.max(0,red-c0)*al,i1=Math.max(0,red-c1)*al,n=(c0+i0)-(c1+i1);
  var row=function(l,a,b,k){{return '<tr'+(k?' class="tot"':'')+'><td>'+l+'</td><td class="n">'+eur(a)+'</td><td class="n">'+eur(b)+'</td></tr>'}};
  $('t').innerHTML=row('Reddito su cui paghi',red,red)+row('Contributi INPS',c0,c1)+row('Imposta sostitutiva ('+Math.round(al*100)+'%)',i0,i1)+row('Totale',c0+i0,c1+i1,1);
  $('ris').innerHTML=inc>0?'Con la riduzione paghi circa <b>'+eur(n)+' in meno all\\'anno</b>, cioè <b>'+eur(n/12)+' al mese</b>. I contributi scendono di '+eur(c0-c1)+'; l\\'imposta sale di '+eur(i1-i0)+' perché i contributi si scalano dal reddito.':'Scrivi quanto incassi in un anno.'}}
['tipo','inc','cf','al'].forEach(function(k){{$(k).addEventListener('input',calc);$(k).addEventListener('change',calc)}});calc()}})();
</script>
</body></html>"""
    return head.replace("<title>Privacy - TaxScan</title>",
                        "<title>Riduzione 35% contributi INPS forfettari: quanto risparmi - TaxScan</title>") + stile + corpo
