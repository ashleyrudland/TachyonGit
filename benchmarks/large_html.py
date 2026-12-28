"""Render the measured GitHub comparison as a self-contained offline HTML file."""
from html import escape
import json
import re


def render(data) -> str:
    """All ratios and completion states come from the independent verifier."""
    for row in data["rows"]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", row["repo"]):
            raise ValueError("Invalid GitHub repository name")
    payload = json.dumps({"rows": data["rows"], "as_of": data["as_of"],
                          "window": data.get("popularity_window", "21–27 December 2026")},
                         allow_nan=False, separators=(",", ":"))
    # A status may contain arbitrary Git diagnostics, including HTML markup.
    payload = payload.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    return (_HTML.replace("@@AS_OF@@", escape(data["as_of"]))
            .replace("@@COUNT@@", str(len(data["rows"]))).replace("@@DATA@@", payload))


_HTML = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>GitHub clone benchmarks · TachyonGit</title>
<style>
:root{--ink:#142b3b;--muted:#52697a;--faint:#e2e9ed;--stock:#526c89;--ready:#007561;--worker:#c2dfd9;--paper:#fff;--wash:#f1f6f7}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1440px;margin:auto;padding:26px clamp(18px,4.5vw,78px) 52px}
a{color:var(--ready);text-underline-offset:3px}
a:hover{text-decoration-thickness:2px}
button,select,input{font:inherit;color:inherit;background:var(--paper)}
button,select{cursor:pointer}
button{border:none;padding:0;transition:scale 120ms ease-out,color 120ms ease-out}
button:active{scale:.96}
:focus-visible{outline:3px solid #2884ce;outline-offset:3px}
header,nav,.bar,.toolbar,.legend,.controls,.item,.mast{display:flex;align-items:center;gap:16px}
header,.bar,.toolbar,.mast{justify-content:space-between;flex-wrap:wrap}
header{padding-bottom:18px;border-bottom:1px solid var(--faint)}
.brand{display:inline-flex;gap:10px;align-items:center;font-size:18px;font-weight:750;letter-spacing:-.4px}
.brand svg{width:31px;height:26px;color:var(--ready)}
nav{font-size:14px;gap:22px}
nav a{text-decoration:none;font-weight:560}
nav a:hover{text-decoration:underline}
.mast{padding:30px 0 25px;gap:22px}
h1,h2,p{margin:0}
h1{font-size:clamp(29px,3.2vw,45px);letter-spacing:-.045em;line-height:1.12;font-weight:730}
.kicker{font-size:12px;font-weight:700;letter-spacing:.09em;text-transform:uppercase;color:var(--ready);margin-bottom:10px}
.mast p{font-size:16px;color:var(--muted);margin-top:12px;max-width:65ch}
.summary{display:flex;align-items:flex-start;gap:28px}
.summary>div{border-left:1px solid #cedce1;padding-left:22px}
.summary strong{display:block;font-size:30px;letter-spacing:-.04em;line-height:1.25}
.summary>div>span{font-size:13px;color:var(--muted)}
.summary .accent{color:var(--ready)}
.controls{gap:9px;flex-wrap:wrap}
.toolbar{gap:12px;padding-bottom:16px}
.switch{display:inline-flex;background:var(--wash);border-radius:10px;padding:4px;gap:3px}
.switch button{background:transparent;color:var(--muted);padding:8px 15px;font-weight:610;font-size:14px;border-radius:6px}
.switch button[aria-pressed="true"]{background:white;color:var(--ink);box-shadow:0 1px 3px #122c3918,0 0 0 1px #122c390a}
.switch button:hover{color:var(--ready)}
select,input{height:40px;border:1px solid #ccd9df;border-radius:7px;font-size:14px;padding:0 10px}
select{max-width:100%}
.search{display:flex;position:relative;align-items:center}
.search svg{width:17px;position:absolute;pointer-events:none;color:var(--muted);left:11px}
input{padding-left:35px;width:188px}
input::placeholder{color:var(--muted)}
.bar{padding:12px 0 14px;gap:7px;font-size:13px;color:var(--muted);border-top:1px solid var(--faint)}
.legend{gap:19px;flex-wrap:wrap}
.item{gap:7px}
.swatch{display:inline-block;width:17px;height:9px;border-radius:2px;background:var(--stock)}
.teal{background:var(--ready)}
.tail{background:var(--worker)}
.explain{color:var(--muted);font-size:14px;margin:0 0 16px}
#results{overflow:auto;scrollbar-color:#b8c8d0 transparent}
table{border-spacing:0;width:100%;font-size:14px;text-align:right;white-space:nowrap}
th,td{padding:12px 10px;border-bottom:1px solid var(--faint);vertical-align:middle}
th{background:var(--wash);height:48px;font-weight:620;color:#405765;font-size:13px}
th button{color:inherit;background:transparent;font-weight:inherit;min-height:28px;white-space:nowrap}
th button:hover,th[aria-sort]{color:var(--ready)}
th[aria-sort=ascending] button:after{content:" ↑"}
th[aria-sort=descending] button:after{content:" ↓"}
td:first-child,th:first-child{text-align:left;padding-left:14px}
td:last-child,th:last-child{padding-right:14px}
td:first-child a{display:inline-block;color:var(--ink);font-weight:650;text-decoration:none;font-size:15px}
td:first-child a:hover{color:var(--ready);text-decoration:underline}
td small{display:block;color:var(--muted);font-size:12px;line-height:1.4;margin-top:2px}
tr:hover td{background:#f5faf9}
.timeline{table-layout:fixed;min-width:840px}
.timeline th:first-child{width:230px}
.timeline th:nth-child(2){width:105px}
.timeline th:nth-last-child(-n+3){width:116px}
.timeline td{height:68px}
.timeline td small{white-space:normal;overflow-wrap:anywhere}
.timeline td:nth-last-child(2){font-weight:640;color:var(--ready)}
.timeline td:last-child{font-size:16px;font-weight:690}
.missing{color:#718694;font-size:14px;font-weight:400}
.good{color:var(--ready)}
.slow{color:#9a510c}
.plot{position:relative;padding:0 17px;height:100%}
.tracks,.scale{position:relative;width:100%;height:100%;min-height:44px}
.tracks{display:grid;align-content:center;gap:6px;background:repeating-linear-gradient(90deg,#e4ebef 0,#e4ebef 1px,transparent 1px,transparent 25%);border-right:1px solid #e4ebef}
.track{height:10px;display:flex;position:relative}
.track span{display:block;height:100%}
.stock{background:var(--stock)}
.scale{display:flex;justify-content:space-between;align-items:center;color:var(--muted);font-weight:500;font-size:12px}
.scale span{position:absolute;translate:-50% 0}
.data{min-width:1230px}
.data th,.data td{font-size:13px}
.data td:first-child,.data th:first-child{position:sticky;left:0;z-index:2;border-right:1px solid var(--faint)}
.data td:first-child{background:white}
.data th:last-child,.data td:last-child{text-align:left}
.data tbody tr:hover td:first-child{background:#f5faf9}
.data caption,.screen{position:absolute;overflow:hidden;width:1px;height:1px;clip-path:inset(50%)}
.empty{text-align:center;padding:52px 0;background:var(--wash);border-radius:8px}
.empty button{margin-top:10px;color:var(--ready);font-weight:650;background:transparent;text-decoration:underline}
.methods{display:grid;grid-template-columns:1fr 1fr;gap:14px 36px;padding:24px 0 20px;font-size:14px;color:var(--muted)}
.methods h2{font-size:15px;color:var(--ink);margin-bottom:6px}
.methods strong{font-weight:630;color:var(--ink)}
footer{display:flex;gap:18px;align-items:center;flex-wrap:wrap;border-top:1px solid var(--faint);padding-top:16px;color:var(--muted);font-size:13px}
footer time{margin-right:auto}
@media(max-width:1070px){.mast{align-items:flex-start}.summary>div:first-child{border:none;padding-left:0}.summary strong{font-size:25px}.summary{gap:20px}.timeline th:first-child{width:206px}.timeline th:nth-last-child(-n+3){width:105px}}
@media(max-width:740px){
 main{padding-top:18px}header{gap:10px}nav{gap:13px;font-size:13px}.mast{padding:24px 0;gap:16px}.mast p{font-size:15px}
 .summary>div{padding-left:14px;min-width:0}.summary{gap:14px;max-width:100%;overflow-wrap:anywhere}.summary strong{font-size:24px}.summary>div>span{font-size:12px}
 .switch{width:100%;justify-content:stretch}.switch button{flex:1;padding:9px 3px;font-size:13px}
 .controls{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));width:100%}.search{grid-column:1/-1}.search input,select{width:100%;min-width:0}
 .legend{gap:6px 15px}.bar{gap:10px}.methods{grid-template-columns:1fr}
 .timeline,.timeline tbody,.timeline tr{display:block;min-width:0;width:100%}
 .timeline thead{display:none}.timeline tr{display:grid;grid-template-columns:repeat(3,1fr);padding:13px 0;border-top:1px solid var(--faint);gap:7px}
 .timeline td,.timeline td:first-child,.timeline td:last-child{display:block;height:auto;text-align:left;border:0;padding:0}
 .timeline td:first-child{grid-column:1/3;grid-row:1;overflow-wrap:anywhere;white-space:normal}
 .timeline td:nth-child(2){grid-column:3;grid-row:1;text-align:right;color:var(--muted)}
 .timeline td:nth-child(2):after{content:" files";font-size:12px}
 .timeline td.plot{grid-row:2;grid-column:1/-1}
 .timeline td:nth-last-child(-n+3):before{content:attr(data-label);display:block;font-size:12px;color:var(--muted);font-weight:500}
 .timeline td:nth-last-child(-n+3){font-size:15px}
 .timeline td small{white-space:normal}.data td:first-child a{font-size:13px}
 .tracks{min-height:34px}.methods{border-top:1px solid var(--faint)}
}
@media(prefers-reduced-motion:reduce){button{transition:none}button:active{scale:1}}
@media print{main{padding:0}.controls,.switch,nav{display:none}tr{break-inside:avoid}*{print-color-adjust:exact;-webkit-print-color-adjust:exact}#results{overflow:visible}.timeline{min-width:0}body{zoom:.76}}
</style>
</head>
<body>
<main>
<header>
 <div class="brand"><svg viewBox="0 0 32 26" fill="none" aria-hidden="true"><path d="M1 22 14 4h6L7 22zm10 0L24 4h6L17 22z" fill="currentColor"/><path d="m22 22 8-11v11z" fill="currentColor"/></svg>TachyonGit</div>
 <nav aria-label="Related reports"><a href="LARGE.md">Method &amp; results</a><a href="POPULARITY.md">Popularity data</a></nav>
</header>
<section class="mast">
 <div><div class="kicker">Apple M2 Pro &nbsp; / &nbsp; @@COUNT@@ public projects</div>
 <h1>GitHub clone benchmarks</h1>
 <p>How soon can you edit the files, and when is the full history available?</p></div>
 <div class="summary" id="summary"></div>
</section>
<section aria-label="Benchmark explorer">
 <div class="toolbar">
  <div class="switch" role="group" aria-label="View">
   <button data-view="files" aria-pressed="true">Time to files</button>
   <button data-view="history" aria-pressed="false">Full history</button>
   <button data-view="metrics" aria-pressed="false">All metrics</button>
  </div>
  <div class="controls">
   <label class="search"><svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><circle cx="8" cy="8" r="6"/><path d="m12.5 12.5 5.5 5.5"/></svg><input id="query" type="search" aria-label="Search repositories" placeholder="Find a repository"></label>
   <select id="filter" aria-label="Filter trials"><option value="all">All projects</option><option value="matched">Matched snapshots</option><option value="unpaired">Without a ratio</option><option value="stopped">Stock stopped</option><option value="interrupted">Check interrupted</option><option value="unrun">Stock not run</option><option value="new">Case-sensitive APFS</option><option value="earlier">Standard APFS</option></select>
   <select id="sort" aria-label="Sort results"></select>
  </div>
 </div>
 <div class="bar"><div class="legend" id="legend"></div><span id="count" role="status"></span></div>
 <p class="explain" id="explain"></p>
 <div id="results"></div>
 <noscript>Enable JavaScript to explore these measurements, or <a href="LARGE.md">read the static results</a>.</noscript>
</section>
<section class="methods" aria-label="Trial conditions">
 <div><h2>What each time includes</h2>
 <p>Stock Git fetches history and checks out the files before returning. TachyonGit can return an editable, shallow checkout first. <strong>The time-to-files ratio compares these different milestones.</strong> Only verified matching snapshots have a ratio. A dash means no comparable value was recorded.</p></div>
 <div><h2>How the trials ran</h2>
 <p>One sample per mode on fresh directories, with no repository cache. Some downloads overlapped and shared bandwidth. Git, Go and curl used standard APFS with a background worker. The other projects used case-sensitive APFS and deferred history until requested. Separate worker trials appear under Full history.</p></div>
 <div><h2>What popularity measures</h2><p id="popularity"></p></div>
 <div><h2>How to read the sizes</h2><p>Pack sizes are files on disk, in MiB. They exclude checkout files, indexes and HTTP overhead. A background download may already have written data when the first measurement was taken.</p></div>
 <div><h2>Excluded stock timings</h2><p>Linux and Chromium stopped before completion. The ≥ values show their last observed elapsed times. Ruby’s clone finished but the independent Git integrity check was interrupted. These observations are excluded from the bars and ratios. Other missing stock trials were not run.</p></div>
</section>
<footer><time id="asof" datetime="@@AS_OF@@">Captured @@AS_OF@@</time><a href="LARGE.md">Benchmark notes</a><a href="POPULARITY.md">Data sources</a></footer>
</main>
<script id="measurement-data" type="application/json">@@DATA@@</script>
<script>
"use strict";
const data=JSON.parse(document.getElementById("measurement-data").textContent), all=data.rows;
const $=id=>document.getElementById(id), valid=n=>Number.isFinite(n)&&n>=0;
const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const count=n=>n.toLocaleString("en-US"), missing='<span class="missing">—</span>';
const format=(value,kind)=>!valid(value)?missing:kind==="s"?value.toFixed(2)+" s":kind==="x"?value.toFixed(2)+"×":kind==="mb"?(value/1048576).toFixed(1):count(value);
const verified=r=>valid(r.speedup)&&valid(r.stock_seconds)&&valid(r.ready_seconds);
const stopped=r=>valid(r.stock_lower_bound_seconds);
const interrupted=r=>valid(r.unverified_stock_seconds);
function stockCell(r){
 if(stopped(r))return '<span class="slow">≥ '+(Math.floor(r.stock_lower_bound_seconds*100)/100).toFixed(2)+' s</span><small>STOPPED</small>';
 if(interrupted(r))return '<span class="slow">'+r.unverified_stock_seconds.toFixed(3)+' s</span><small>Unverified</small>';
 return format(r.stock_seconds,"s");
}
const project=r=>'<a href="https://github.com/'+esc(r.repo)+'" target="_blank" rel="noopener noreferrer">'+esc(r.repo)+'</a>';
const ratio=r=>verified(r)?'<span class="'+(r.speedup<1?'slow':'good')+'">'+format(r.speedup,"x")+'</span>':missing;
const background=r=>valid(r.worker_total)||valid(r.worker_ready);
const fields={
 repo:['Project','Project name'],speedup:['To files','Files ratio'],files:['Files','File count'],
 stock_seconds:['Stock full','Stock time'],ready_seconds:['Files ready','Files ready time'],
 weekly_stars:['Stars / wk','Weekly stars'],npm_downloads:['npm / wk','npm downloads'],
 stock_bytes:['Stock MiB','Stock pack size'],ready_bytes:['Ready MiB','Ready pack size'],
 worker_ready:['Worker ready','Worker ready time'],worker_total:['Worker total','Worker total time']
};
let view="files",key="speedup",asc=false;
function summary(){
 const matched=all.filter(verified), best=matched.slice().sort((a,b)=>b.speedup-a.speedup)[0];
 $("summary").innerHTML='<div><strong>'+matched.length+' / '+all.length+'</strong><span>Matched snapshots</span></div>'+
  (best?'<div><strong class="accent">'+ratio(best)+'</strong><span>Top ratio to files · '+esc(best.repo)+'</span></div>':'');
 const d=new Date(data.as_of);
 if(!isNaN(d))$("asof").textContent="Captured "+d.toLocaleString("en-GB",{dateStyle:"medium",timeStyle:"short",timeZone:"UTC"})+" UTC";
 $("popularity").textContent="Weekly counts cover "+data.window+". GitHub reports stars created and npm reports downloads across all versions of five associated packages. Neither counts Git clones.";
}
function sorted(){
 const q=$("query").value.toLowerCase().trim(),f=$("filter").value;
 const results=all.filter(r=>(view!=="history"||background(r))&&r.repo.toLowerCase().includes(q)&&
   (f==="all"||f===r.source||(f==="stopped"&&stopped(r))||(f==="interrupted"&&interrupted(r))||
    (f==="unrun"&&r.status==="Stock not run")||(f==="matched"&&verified(r))||(f==="unpaired"&&!verified(r))));
 return results.sort((a,b)=>{
   const x=a[key],y=b[key];
   if(x==null||y==null)return (x==null)-(y==null)||a.repo.localeCompare(b.repo);
   return (asc?1:-1)*(typeof x==="string"?x.localeCompare(y):x-y)||a.repo.localeCompare(b.repo);
 });
}
function orderMenu(){
 const keys=view==="metrics"?Object.keys(fields):view==="files"?["speedup","files","repo","stock_seconds","ready_seconds","weekly_stars"]:["worker_total","worker_ready","stock_seconds","repo","files"];
 $("sort").innerHTML=keys.map(k=>'<option value="'+k+'">'+fields[k][1]+(k===key?(asc?" ↑":" ↓"):"")+'</option>').join("");
 $("sort").value=key;
}
function heading(k,title){
 return '<th scope="col"'+(key===k?' aria-sort="'+(asc?'ascending':'descending')+'"':'')+'><button data-sort="'+k+'">'+(title||fields[k][0])+'</button></th>';
}
function metrics(rows){
 const keys=["repo","files","weekly_stars","npm_downloads","stock_seconds","ready_seconds","speedup","stock_bytes","ready_bytes","worker_ready","worker_total"];
 const body=rows.map(r=>'<tr>'+keys.map(k=>'<td>'+(k==="repo"?project(r)+'<small>'+(r.source==="earlier"?"Standard APFS":"Case-sensitive APFS")+'</small>':
   k==="speedup"?ratio(r):k==="stock_seconds"?stockCell(r):format(r[k],k.endsWith("bytes")?"mb":k.endsWith("seconds")||k.startsWith("worker")?"s":"n"))+'</td>').join("")+'<td>'+esc(r.status)+'</td></tr>').join("");
 return '<table class="data"><caption>All clone measurements</caption><thead><tr>'+keys.map(k=>heading(k)).join("")+'<th scope="col">Status</th></tr></thead><tbody>'+body+'</tbody></table>';
}
function chart(rows){
 const history=view==="history",ready=history?"worker_ready":"ready_seconds";
 const max=Math.max(1,...rows.flatMap(r=>[r.stock_seconds,r[ready],history?r.worker_total:null]).filter(valid));
 const step=10**Math.floor(Math.log10(max/4)), limit=4*step*Math.ceil(max/4/step);
 const scale=[0,1,2,3,4].map(i=>'<span style="left:'+25*i+'%">'+Number((i*limit/4).toPrecision(4))+'</span>').join("");
 const bar=(seconds,cls)=>valid(seconds)?'<span class="'+cls+'" style="width:'+seconds/limit*100+'%"></span>':"";
 const body=rows.map(r=>{
  const tail=history&&valid(r.worker_ready)&&valid(r.worker_total)&&r.worker_total>=r.worker_ready?bar(r.worker_total-r.worker_ready,"tail"):"";
  const note=(history?"Background worker":esc(r.status))+" · "+format(r.weekly_stars)+" stars/wk";
  return '<tr><td>'+project(r)+'<small>'+note+'</small></td><td>'+format(r.files)+'</td>'+
    '<td class="plot" aria-hidden="true"><div class="tracks"><div class="track">'+bar(r.stock_seconds,"stock")+'</div><div class="track">'+bar(r[ready],"teal")+tail+'</div></div></td>'+
    '<td data-label="Stock full">'+stockCell(r)+'</td><td data-label="Files ready">'+format(r[ready],"s")+'</td>'+
    '<td data-label="'+(history?"Worker total":"To files")+'">'+(history?format(r.worker_total,"s"):ratio(r))+'</td></tr>';
 }).join("");
 return '<table class="timeline" aria-label="Clone timings in seconds"><thead><tr>'+heading("repo")+heading("files")+
  '<th scope="col" class="plot"><div class="scale" aria-label="Elapsed seconds">'+scale+'</div></th>'+heading("stock_seconds")+heading(ready,"Files ready")+
  heading(history?"worker_total":"speedup",history?"Worker total":"To files")+'</tr></thead><tbody>'+body+'</tbody></table>';
}
function show(){
 const rows=sorted(),history=view==="history",table=view==="metrics";
 orderMenu();
 $("legend").innerHTML=table?'Measured values · select a column to sort':
  '<span class="item"><i class="swatch"></i>Stock Git · complete</span><span class="item"><i class="swatch teal"></i>TachyonGit · files ready</span>'+
  (history?'<span class="item"><i class="swatch tail"></i>Remaining history</span>':'')+'<span>Seconds</span>';
 $("count").textContent=rows.length+" of "+(history?all.filter(background).length:all.length)+" projects";
 $("explain").textContent=table?"Sizes are on-disk packs in MiB. Worker measurements cover files ready and full history in the same trial. Scroll horizontally for more columns.":
  history?"Only background-worker trials are shown. The light segment runs from the editable checkout to complete history. The total includes both phases.":
  "The ratio divides stock Git’s complete clone time by TachyonGit’s time to editable files. History can still be missing at that point.";
 $("results").innerHTML=rows.length?(table?metrics(rows):chart(rows)):
  '<div class="empty">No results for this selection.<br><button id="clear">Reset view</button></div>';
 document.querySelectorAll("[data-view]").forEach(b=>b.setAttribute("aria-pressed",String(view===b.dataset.view)));
}
function change(next){
 view=next; key=view==="history"?"worker_total":"speedup";asc=false;show();
}
document.querySelectorAll("[data-view]").forEach(b=>b.addEventListener("click",()=>change(b.dataset.view)));
$("query").addEventListener("input",show);
$("filter").addEventListener("change",show);
$("sort").addEventListener("change",e=>{key=e.target.value;asc=key==="repo";show()});
$("results").addEventListener("click",e=>{
 if(e.target.id==="clear"){$("query").value="";$("filter").value="all";change("files");$("query").focus();return}
 const b=e.target.closest("[data-sort]");if(!b)return;
 const k=b.dataset.sort;asc=key===k?!asc:k==="repo";key=k;show();
 $("results").querySelector('[data-sort="'+key+'"]').focus({preventScroll:true});
});
summary();show();
</script>
</body></html>
'''
