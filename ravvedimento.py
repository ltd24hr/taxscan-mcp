"""Pagina pubblica /ravvedimento: «ho pagato in ritardo, quanto mi costa?». Calcolatore del ravvedimento operoso
per l'imposta sostitutiva del forfettario (saldo e acconti), con la tabella a 1, 3, 6 e 12 mesi e le righe dell'F24.

Regole per le violazioni dal 1° settembre 2024 (art. 13 D.Lgs. 471/97 e art. 13 D.Lgs. 472/97 come modificati dal
D.Lgs. 87/2024): sanzione 25%, dimezzata entro 90 giorni; ravvedimento a 1/10 entro 30 giorni (entro 14 giorni
un quindicesimo per giorno), 1/9 entro 90 giorni, 1/8 entro il termine della dichiarazione dell'anno della
violazione, 1/7 oltre. Interessi al tasso legale, giorno per giorno (2,5% nel 2024, 2% nel 2025, 1,6% nel 2026).
Codici F24: imposta 1790/1791/1792, sanzione 8944, interessi 1944.
I contributi INPS non seguono il ravvedimento: la pagina lo dice e rimanda all'INPS.
"""
import json

import privacy

TASSI = {2023: 5.0, 2024: 2.5, 2025: 2.0, 2026: 1.6}   # interesse legale annuo, %


def pagina() -> str:
    base = privacy.pagina()
    head = base.split("</style>", 1)[0]
    stile = """
.f{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin:12px 0}
.f label{display:flex;flex-direction:column;gap:5px;font-weight:600;font-size:14.5px}
.f input,.f select{font:inherit;font-size:16px;padding:11px 13px;border-radius:10px;border:1px solid var(--line);background:var(--card);color:var(--ink);min-width:0}
@media(max-width:560px){.f{grid-template-columns:1fr}}
.ris{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin:14px 0 6px}
.ris div{border:1px solid var(--line);border-radius:12px;padding:12px}
.ris span{display:block;font-size:13px;color:var(--mute)}.ris b{font-size:22px}
.ris .tot{background:var(--bg)}
@media(max-width:560px){.ris{grid-template-columns:1fr}}
#nota{font-size:14.5px;line-height:1.5}
table{width:100%;border-collapse:collapse;font-size:15px;margin-top:6px}
th,td{padding:10px 8px;border-top:1px solid var(--line);text-align:left}
th{font-size:13px;color:var(--mute);font-weight:600}
td.n,th.n{text-align:right;white-space:nowrap}
.cta{display:inline-block;margin-top:10px;font-weight:700;padding:12px 18px;border-radius:12px;background:var(--accent);color:#fff;text-decoration:none}
.box{border-left:4px solid var(--accent);padding:10px 14px;background:var(--bg);border-radius:8px;margin:12px 0;font-size:14.5px;line-height:1.5}
"""
    corpo = f"""</style>
<meta name="description" content="Hai pagato in ritardo le tasse del forfettario? Calcola subito sanzione e interessi del ravvedimento operoso, con le righe dell'F24 e quanto costa aspettare 1, 3, 6 o 12 mesi.">
</head><body><main>
<a href="/" style="text-decoration:none"><div class="logo">Tax<span>Scan</span></div></a>
<h1>Ho pagato in ritardo: quanto mi costa?</h1>
<p class="s">Se hai saltato una scadenza delle tasse del forfettario puoi rimediare da solo con il <b>ravvedimento operoso</b>: paghi l'imposta, una piccola sanzione e gli interessi. Prima lo fai, meno paghi.</p>
<div class="card">
<h2>Calcola il ravvedimento</h2>
<div class="f">
<label>Cosa non hai pagato<select id="tipo"><option value="1792">Saldo dell'imposta sostitutiva (giugno)</option><option value="1790">1° acconto (giugno)</option><option value="1791" selected>2° acconto (novembre)</option></select></label>
<label>Importo non pagato (€)<input id="imp" inputmode="decimal" placeholder="es. 1.200" autocomplete="off"></label>
<label>Scadenza saltata<input id="sc" type="date"></label>
<label>Giorno in cui paghi<input id="pg" type="date"></label>
</div>
<div class="ris" aria-live="polite"><div><span>Sanzione ridotta</span><b id="rs">–</b><span id="rsp"></span></div><div><span>Interessi</span><b id="ri">–</b><span id="rip"></span></div><div class="tot"><span>Totale da pagare</span><b id="rt">–</b><span>imposta + sanzione + interessi</span></div></div>
<p id="nota" class="s"></p>
<h2 style="margin-top:18px">Quanto costa aspettare</h2>
<p class="s">Sanzione e interessi sullo stesso importo, se paghi dopo…</p>
<table><thead><tr><th>Ritardo</th><th class="n">Sanzione</th><th class="n">Interessi</th><th class="n">Totale in più</th></tr></thead><tbody id="tab"></tbody></table>
<h2 style="margin-top:18px">Come si paga</h2>
<p class="s">Con un solo modello F24, sezione Erario, tre righe con lo stesso anno di riferimento:</p>
<table><thead><tr><th>Codice tributo</th><th>Cosa</th><th class="n">Importo</th></tr></thead><tbody id="f24"></tbody></table>
<div class="box"><b>Contributi INPS:</b> per i contributi (gestione separata, artigiani, commercianti) il ravvedimento operoso non vale. L'INPS applica le sue <b>sanzioni civili</b>, che si calcolano nel Cassetto previdenziale o con la sede INPS: questo calcolatore riguarda solo l'imposta sostitutiva.</div>
</div>
<div class="card">
<h2>La prossima volta, niente ritardi (e paghi meno)</h2>
<p class="s">TaxScan ti avvisa prima di ogni scadenza con l'importo e l'F24 già pronto, e ti dice quanto mettere da parte a ogni incasso. Soprattutto, con l'<b>Ottimizzazione fiscale</b> controlla se stai pagando più del dovuto: attività con coefficienti diversi, riduzioni dei contributi, acconti giusti.</p>
<a class="cta" href="/#simula">Scopri quanto puoi pagare in meno</a>
</div>
<p class="s">Calcolo indicativo per violazioni dal 1° settembre 2024 (D.Lgs. 87/2024): sanzione del 25%, ridotta con il ravvedimento; interessi al tasso legale (1,6% nel 2026). Non vale se ti è già arrivato un avviso o un controllo. Informazioni generali, aggiornate a novembre 2026: non sostituiscono il parere di un professionista.</p>
</main>
<script>
(function(){{var T={json.dumps(TASSI)};
function $(i){{return document.getElementById(i)}}
function eur(v){{return (Math.round(v*100)/100).toFixed(2).replace('.',',').replace(/\\B(?=(\\d{{3}})+(?!\\d))/g,'.')+' €'}}
function num(s){{s=String(s||'').trim();if(/,/.test(s))s=s.replace(/\\./g,'').replace(',','.');return parseFloat(s.replace(/[^\\d.]/g,''))||0}}
function iso(d){{return d.toISOString().slice(0,10)}}
function gg(a,b){{return Math.round((b-a)/864e5)}}
function tasso(y){{if(T[y]!=null)return T[y];var k=Object.keys(T).map(Number).sort();return y<k[0]?T[k[0]]:T[k[k.length-1]]}}
function interessi(imp,a,b){{var tot=0,d=new Date(a);while(d<b){{var y=d.getUTCFullYear(),fine=new Date(Date.UTC(y+1,0,1)),f=fine<b?fine:b,n=gg(d,f);tot+=imp*tasso(y)/100*n/365;d=f}}return tot}}
function sanz(imp,sc,pg){{var n=gg(sc,pg);if(n<=0)return [0,0,''];var p,t;
  if(n<=14){{p=0.25/2/15*n/10;t='entro 14 giorni: 1/10 di un quindicesimo per ogni giorno'}}
  else if(n<=30){{p=0.25/2/10;t='entro 30 giorni: 1/10 della sanzione ridotta'}}
  else if(n<=90){{p=0.25/2/9;t='entro 90 giorni: 1/9 della sanzione ridotta'}}
  else if(pg<=new Date(Date.UTC(sc.getUTCFullYear()+1,9,31))){{p=0.25/8;t='entro il 31 ottobre dell\\'anno dopo: 1/8'}}
  else{{p=0.25/7;t='oltre: 1/7'}}
  return [imp*p,p,t]}}
function d0(v){{var p=(v||'').split('-');return p.length===3?new Date(Date.UTC(+p[0],+p[1]-1,+p[2])):null}}
function prossima(oggi){{var y=oggi.getUTCFullYear(),c=[[y,5,30],[y,10,30],[y-1,10,30]].map(function(x){{return new Date(Date.UTC(x[0],x[1],x[2]))}}).filter(function(d){{return d<oggi}});c.sort(function(a,b){{return b-a}});return c[0]}}
var oggi=new Date();oggi=new Date(Date.UTC(oggi.getFullYear(),oggi.getMonth(),oggi.getDate()));
var ls=prossima(oggi);$('sc').value=iso(ls);$('pg').value=iso(oggi);$('tipo').value=ls.getUTCMonth()===10?'1791':'1792';
function calc(){{var imp=num($('imp').value),sc=d0($('sc').value),pg=d0($('pg').value),tab='',f='';
  if(!sc||!pg){{return}}
  var n=gg(sc,pg);
  if(!imp||n<=0){{$('rs').textContent=$('ri').textContent=$('rt').textContent='–';$('rsp').textContent=$('rip').textContent='';
    $('nota').textContent=n<=0&&imp?'Se paghi entro la scadenza non ci sono sanzioni né interessi.':'Scrivi l\\'importo che non hai pagato.';$('tab').innerHTML='';$('f24').innerHTML='';return}}
  var s=sanz(imp,sc,pg),i=interessi(imp,sc,pg);
  $('rs').textContent=eur(s[0]);$('rsp').textContent=(s[1]*100).toFixed(2).replace('.',',')+'% · '+s[2];
  $('ri').textContent=eur(i);$('rip').textContent=n+' giorni al tasso legale';$('rt').textContent=eur(imp+s[0]+i);
  $('nota').innerHTML='Ritardo di <b>'+n+' giorni</b>. Senza ravvedimento, se arriva un controllo, la sanzione sarebbe del 25%: <b>'+eur(imp*0.25)+'</b>.';
  [[1,'1 mese'],[3,'3 mesi'],[6,'6 mesi'],[12,'12 mesi']].forEach(function(m){{var d=new Date(sc);d.setUTCMonth(d.getUTCMonth()+m[0]);var a=sanz(imp,sc,d)[0],b=interessi(imp,sc,d);
    tab+='<tr><td>'+m[1]+'</td><td class="n">'+eur(a)+'</td><td class="n">'+eur(b)+'</td><td class="n"><b>'+eur(a+b)+'</b></td></tr>'}});
  $('tab').innerHTML=tab;
  var cod=$('tipo').value,anno=cod==='1792'?sc.getUTCFullYear()-1:sc.getUTCFullYear(),
      nome={{'1792':'Saldo imposta sostitutiva','1790':'1° acconto imposta sostitutiva','1791':'2° acconto imposta sostitutiva'}}[cod];
  f='<tr><td><b>'+cod+'</b></td><td>'+nome+' (anno '+anno+')</td><td class="n">'+eur(imp)+'</td></tr>'+
    '<tr><td><b>8944</b></td><td>Sanzione per ravvedimento (anno '+anno+')</td><td class="n">'+eur(s[0])+'</td></tr>'+
    '<tr><td><b>1944</b></td><td>Interessi per ravvedimento (anno '+anno+')</td><td class="n">'+eur(i)+'</td></tr>';
  $('f24').innerHTML=f}}
['imp','sc','pg','tipo'].forEach(function(k){{$(k).addEventListener('input',calc);$(k).addEventListener('change',calc)}});
$('sc').addEventListener('change',function(){{var d=d0($('sc').value);if(!d)return;if(d.getUTCMonth()===10)$('tipo').value='1791';else if($('tipo').value==='1791')$('tipo').value='1792';calc()}});
$('tipo').addEventListener('change',function(){{var y=d0($('sc').value).getUTCFullYear(),m=$('tipo').value==='1791'?'-11-30':'-06-30';$('sc').value=y+m;calc()}});
calc()}})();
</script>
</body></html>"""
    return head.replace("<title>Privacy - TaxScan</title>",
                        "<title>Ravvedimento operoso: quanto costa pagare in ritardo - TaxScan</title>") + stile + corpo
