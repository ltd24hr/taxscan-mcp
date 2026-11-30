"""Pagina pubblica /quanto-fatturare: «Quanto devo fatturare per avere X euro netti?» per chi e' nel regime forfettario.
Calcolo dal vivo con i numeri di dati_fisco: dal netto che si vuole in tasca in un anno ricava quanto incassare, con imposta
e contributi (gestione separata, artigiani, commercianti) e, in piu', quanto resta di ogni 1.000 euro fatturati in piu'.
Idea presa da FlexTax (calcolo del lordo da fatturare), fatta sui valori aggiornati e con le soglie del forfettario.
"""
import json

import dati_fisco as D
import privacy


def pagina() -> str:
    P = D.ARTIGIANI_COMMERCIANTI
    G = D.GESTIONE_SEPARATA
    cfg = {"minimale": P["minimale_reddito"], "soglia": P["soglia_aliquota_maggiorata"],
           "massimale": P["massimale_post_1996"], "mat": P["maternita_mensile"] * 12, "rid": P["riduzione_forfettari"],
           "nonivs": P["aliquota_non_ivs"],
           "art": {"fisso": P["artigiani"]["fisso_annuo"], "al": P["artigiani"]["aliquota"], "al2": P["artigiani"]["aliquota_oltre_soglia"]},
           "com": {"fisso": P["commercianti"]["fisso_annuo"], "al": P["commercianti"]["aliquota"], "al2": P["commercianti"]["aliquota_oltre_soglia"]},
           "gs": G["aliquota_senza_altra_copertura"], "gs2": G["aliquota_pensionati_o_altra_cassa"], "gsmax": G["massimale"]}
    gruppi = [(round(c * 100), g) for _, c, g in D.GRUPPI_COEFFICIENTE] + [(round(D.COEFFICIENTE_RESIDUALE[0] * 100), D.COEFFICIENTE_RESIDUALE[1])]
    opz = "".join(f'<option value="{c}"{" selected" if c == 78 else ""}>{c}% · {g}</option>' for c, g in gruppi)
    base = privacy.pagina()
    head = base.split("</style>", 1)[0]
    stile = """
.f{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:12px;margin:12px 0}.f label{min-width:0}.f select,.f input{width:100%;max-width:100%;box-sizing:border-box}
.f label{display:flex;flex-direction:column;gap:5px;font-weight:600;font-size:14.5px}
.f input,.f select{font:inherit;font-size:16px;padding:11px 13px;border-radius:10px;border:1px solid var(--line);background:var(--card);color:var(--ink);min-width:0}
.f .chk{flex-direction:row;align-items:center;gap:8px;font-weight:500}.f .chk input{width:auto;flex:none}.f [hidden]{display:none!important}
@media(max-width:560px){.f{grid-template-columns:minmax(0,1fr)}}
table{width:100%;border-collapse:collapse;font-size:15px;margin-top:6px}
th,td{padding:10px 8px;border-top:1px solid var(--line);text-align:left}
td.n{text-align:right;white-space:nowrap}
tr.tot td{font-weight:800}
.big{margin:14px 0 6px;padding:14px 16px;border-radius:12px;background:#e9f7ef;color:#14532d;font-size:17px;line-height:1.45}
.warn{margin:10px 0;padding:12px 14px;border-radius:12px;background:#fdecec;color:#8f1d1d;font-size:15px;line-height:1.45}
.box{border-left:4px solid var(--accent);padding:10px 14px;background:var(--bg);border-radius:8px;margin:12px 0;font-size:14.5px;line-height:1.5}
.cta{display:inline-block;margin-top:10px;font-weight:700;padding:12px 18px;border-radius:12px;background:var(--accent);color:#fff;text-decoration:none}
"""
    corpo = f"""</style>
<meta name="description" content="Regime forfettario: quanto devi fatturare in un anno per avere in tasca il netto che vuoi? Calcolo con imposta sostitutiva e contributi INPS aggiornati al {D.ANNO}.">
</head><body><main>
<a href="/" style="text-decoration:none"><div class="logo">Tax<span>Scan</span></div></a>
<h1>Quanto devo fatturare per avere il netto che voglio?</h1>
<p class="s">Nel regime forfettario: scrivi quanto vuoi avere <b>in tasca in un anno</b>, dopo imposta e contributi. Ti dico quanto devi incassare e quanto resta di ogni fattura in più.</p>
<div class="card">
<h2>Calcola</h2>
<div class="f">
<label>Netto che vuoi in un anno (€)<input id="net" inputmode="decimal" value="30.000" autocomplete="off"></label>
<label>Contributi<select id="tipo"><option value="gs">Gestione separata INPS</option><option value="gs2">Gestione separata, se hai già un'altra pensione o cassa</option><option value="art">Artigiani</option><option value="com">Commercianti</option></select></label>
<label>Coefficiente della tua attività<select id="cf">{opz}</select></label>
<label>Imposta sostitutiva<select id="al"><option value="15">15%</option><option value="5">5% (primi 5 anni, se ne hai i requisiti)</option></select></label>
<label class="chk" id="ridw" hidden><input type="checkbox" id="rid"> Ho la riduzione del 35% dei contributi</label>
</div>
<div class="big" id="ris" aria-live="polite"></div>
<div class="warn" id="warn" hidden></div>
<table><tbody id="t"></tbody></table>
<div class="box">Le spese della tua attività qui non contano: nel forfettario non si scaricano, si paga su una parte fissa degli incassi (il coefficiente). Le casse dei professionisti (per esempio Inarcassa o ENPAP) hanno regole loro e non sono comprese.</div>
</div>
<div class="card">
<h2>E su ogni fattura?</h2>
<p class="s">In TaxScan, quando prepari una fattura, vedi subito quanto ti resta in tasca e, se vuoi un netto preciso, quanto scrivere in fattura. E ti dico se dividendo meglio il lavoro tra le attività puoi pagare meno, in regola.</p>
<a class="cta" href="/#simula">Scopri quanto puoi pagare in meno</a>
</div>
<p class="s">Calcolo indicativo con i valori {D.ANNO}: imposta sostitutiva sul reddito (incassi per coefficiente, meno i contributi versati), contributi INPS a percentuale per la gestione separata, contributi fissi sul minimale più percentuale oltre il minimale per artigiani e commercianti (iscritti dal 1996). Informazioni generali, aggiornate a novembre 2026: non sostituiscono il parere di un professionista.</p>
</main>
<script>
(function(){{var K={json.dumps(cfg)};
function $(i){{return document.getElementById(i)}}
function eur(v){{return Math.round(v).toString().replace(/\\B(?=(\\d{{3}})+(?!\\d))/g,'.')+' €'}}
function num(s){{s=String(s||'').trim();if(/,/.test(s))s=s.replace(/\\./g,'').replace(',','.');else s=s.replace(/\\.(?=\\d{{3}}(\\D|$))/g,'');return parseFloat(s.replace(/[^\\d.]/g,''))||0}}
function contrAC(t,red,rid){{var c=K[t],nonivs=K.nonivs[t==='art'?'artigiani':'commercianti'],r=Math.min(red,K.massimale);
  var ecc=Math.max(0,r-K.minimale),fs=Math.min(ecc,Math.max(0,K.soglia-K.minimale)),os=Math.max(0,ecc-fs),vari=fs*c.al+os*c.al2;
  var fisso=c.fisso;if(!rid)return fisso+vari;
  var nonF=K.mat+K.minimale*nonivs,nonV=ecc*nonivs;return nonF+(fisso-nonF)*(1-K.rid)+nonV+(vari-nonV)*(1-K.rid)}}
function conti(ric){{var t=$('tipo').value,cf=+$('cf').value/100,al=+$('al').value/100,red=ric*cf,c;
  if(t==='gs'||t==='gs2')c=Math.min(red,K.gsmax)*(t==='gs'?K.gs:K.gs2);else c=contrAC(t,red,$('rid').checked);
  var i=Math.max(0,red-c)*al;return {{ric:ric,red:red,c:c,i:i,net:ric-c-i}}}}
function calc(){{var t=$('tipo').value;$('ridw').hidden=!(t==='art'||t==='com');
  var n=num($('net').value);if(!(n>0)){{$('ris').innerHTML='Scrivi quanto vuoi avere in tasca in un anno.';$('t').innerHTML='';$('warn').hidden=true;return}}
  var lo=0,hi=1000000;for(var k=0;k<60;k++){{var m=(lo+hi)/2;if(conti(m).net<n)lo=m;else hi=m}}
  var R=conti(hi),R2=conti(hi+1000),marg=R2.net-R.net;
  var row=function(l,v,k){{return '<tr'+(k?' class="tot"':'')+'><td>'+l+'</td><td class="n">'+eur(v)+'</td></tr>'}};
  $('t').innerHTML=row('Incassi in un anno',R.ric)+row('Reddito su cui paghi (incassi × '+$('cf').value+'%)',R.red)+row('Contributi INPS',R.c)+row('Imposta sostitutiva ('+$('al').value+'%)',R.i)+row('Ti resta in tasca',R.net,1);
  $('ris').innerHTML='Per avere <b>'+eur(n)+'</b> netti devi incassare circa <b>'+eur(R.ric)+' in un anno</b>, cioè circa <b>'+eur(R.ric/12)+' al mese</b>. Di ogni 1.000 € che fatturi in più, te ne restano circa <b>'+eur(marg)+'</b>.';
  var w='';if(R.ric>100000)w='Sopra i 100.000 € di incassi si esce dal forfettario <b>subito</b>, già nell\\'anno: questo netto con il forfettario non si raggiunge.';
  else if(R.ric>85000)w='Sopra gli 85.000 € di incassi resti nel forfettario fino a fine anno, ma <b>dall\\'anno dopo</b> passi al regime ordinario.';
  else if(n>0&&R.net<=0)w='Con questi dati i contributi fissi superano quello che resta: controlla i valori.';
  $('warn').innerHTML=w;$('warn').hidden=!w}}
['net','tipo','cf','al','rid'].forEach(function(k){{$(k).addEventListener('input',calc);$(k).addEventListener('change',calc)}});calc()}})();
</script>
</body></html>"""
    return head.replace("<title>Privacy - TaxScan</title>",
                        "<title>Quanto fatturare per avere il netto che vuoi nel forfettario - TaxScan</title>") + stile + corpo
