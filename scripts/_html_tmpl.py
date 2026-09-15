"""HTML template for the leaderboard page. Kept separate so leaderboard.py stays
readable and the markup can be edited without touching the data logic."""

PAGE = """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>EU4 All-Time Leaderboard</title>
<style>
:root{
  --bg:#f4f1ea; --panel:#fffdf8; --ink:#241f17; --muted:#6c6155; --line:#ddd4c4;
  --accent:#8a6d2f; --bar:#c9a227; --bar2:#7a6a4a; --shadow:0 1px 2px rgba(0,0,0,.06);
}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){
  --bg:#16140f; --panel:#1f1c16; --ink:#ece5d8; --muted:#9b9184; --line:#332e24;
  --accent:#d8b65a; --bar:#c9a227; --bar2:#6b5e42; --shadow:0 1px 2px rgba(0,0,0,.4);
}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
  font:15px/1.5 "Segoe UI",system-ui,-apple-system,sans-serif}
.wrap{max-width:980px;margin:0 auto;padding:32px 20px 64px}
h1{font-size:26px;margin:0 0 4px;letter-spacing:.2px}
.sub{color:var(--muted);font-size:13px;margin-bottom:24px}
.tabs{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:18px}
.tab{padding:7px 14px;border:1px solid var(--line);border-radius:999px;background:var(--panel);
  color:var(--muted);cursor:pointer;font-size:13px;box-shadow:var(--shadow)}
.tab[aria-selected=true]{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:600}
.meta{display:flex;gap:22px;flex-wrap:wrap;margin-bottom:18px;color:var(--muted);font-size:13px}
.meta b{color:var(--ink);font-weight:600}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;
  box-shadow:var(--shadow);margin-bottom:22px;overflow-x:auto}
/* Scroll the table on a narrow window instead of letting the columns crush each
   other - without a min-width the bar column collapses to a sliver and the whole
   point of the chart is lost. */
table{width:100%;min-width:660px;border-collapse:collapse}
caption{text-align:left;padding:14px 16px 0;font-size:13px;color:var(--muted)}
th,td{padding:9px 12px;text-align:right;border-bottom:1px solid var(--line);
  font-variant-numeric:tabular-nums}
th{font-size:11px;text-transform:uppercase;letter-spacing:.7px;color:var(--muted);font-weight:600}
th:nth-child(2),td:nth-child(2){text-align:left}
tbody tr:last-child td{border-bottom:none}
tbody tr:hover{background:rgba(127,127,127,.06)}
.rank{color:var(--muted);width:44px}
.rank.top{color:var(--accent);font-weight:700}
.tag{font-weight:600}
.nm{color:var(--muted);font-weight:400;margin-left:6px;font-size:13px}
.barcell{width:34%;padding-right:16px}
.bar{height:8px;border-radius:4px;background:var(--bar);min-width:2px}
.bar.sub{background:var(--bar2)}
.barwrap{display:flex;height:8px;border-radius:4px;overflow:hidden;background:rgba(127,127,127,.12)}
.empty{padding:34px 16px;text-align:center;color:var(--muted)}
.legend{font-size:12px;color:var(--muted);padding:10px 16px 14px;border-top:1px solid var(--line)}
.sw{display:inline-block;width:10px;height:10px;border-radius:2px;vertical-align:-1px;margin:0 4px 0 12px}
.sw.a{background:var(--bar)}.sw.b{background:var(--bar2)}
h2{font-size:14px;margin:0;padding:14px 16px;border-bottom:1px solid var(--line);
  text-transform:uppercase;letter-spacing:.7px;color:var(--muted)}
</style></head><body><div class="wrap">
<h1>EU4 All-Time Leaderboard</h1>
<div class="sub">Development summed across every recorded run &middot; generated __STAMP__</div>
<div class="tabs" id="tabs" role="tablist"></div>
<div id="view"></div>
</div>
<script type="application/json" id="data">__DATA__</script>
<script>
const DB = JSON.parse(document.getElementById('data').textContent);
const fmt = n => n.toLocaleString(undefined,{maximumFractionDigits:0});
let current = 0;

function board(p){
  const rows = p.rows;
  if(!rows.length) return `<div class="card"><div class="empty">No runs recorded yet for this setup.<br>
    A run is added automatically when it reaches ${p.end_date}.</div></div>`;
  const max = rows[0].total || 1;
  const body = rows.map((r,i)=>{
    const ownPct = 100*(r.total-r.subject_dev)/max, subPct = 100*r.subject_dev/max;
    return `<tr>
      <td class="rank ${i<3?'top':''}">${i+1}</td>
      <td><span class="tag">${r.tag}</span>${r.name&&r.name!==r.tag?`<span class="nm">${r.name}</span>`:''}</td>
      <td class="barcell"><div class="barwrap">
        <div class="bar" style="width:${ownPct}%"></div><div class="bar sub" style="width:${subPct}%"></div>
      </div></td>
      <td><b>${fmt(r.total)}</b></td><td>${r.runs}</td>
      <td>${fmt(r.best)}</td><td>${fmt(r.total/r.runs)}</td>
      <td>${r.total?Math.round(100*r.subject_dev/r.total)+'%':'&mdash;'}</td></tr>`;
  }).join('');
  const runs = p.runs.map(r=>`<tr><td class="rank">${r.n}</td><td>${r.date}</td>
      <td style="text-align:left">${r.winner}</td><td>${fmt(r.winner_dev)}</td>
      <td>${r.nations}</td><td>${fmt(r.total)}</td></tr>`).join('');
  return `<div class="card"><table>
    <thead><tr><th class="rank">#</th><th>Nation</th><th></th><th>Score</th>
      <th>Runs</th><th>Best</th><th>Avg</th><th>Subj</th></tr></thead>
    <tbody>${body}</tbody></table>
    <div class="legend"><span class="sw a"></span>own development
      <span class="sw b"></span>colonial nations &mdash; credited to their overlord;
      vassals and unions stand alone</div></div>
  <div class="card"><h2>Runs</h2><table>
    <thead><tr><th class="rank">#</th><th style="text-align:right">Ended</th>
      <th style="text-align:left">Winner</th><th>Dev</th><th>Nations</th><th>Total dev</th></tr></thead>
    <tbody>${runs}</tbody></table></div>`;
}

function render(){
  const p = DB.profiles[current];
  document.getElementById('tabs').innerHTML = DB.profiles.map((q,i)=>
    `<button class="tab" role="tab" aria-selected="${i===current}" onclick="current=${i};render()">
      ${q.slug} <span style="opacity:.7">(${q.runs.length})</span></button>`).join('');
  document.getElementById('view').innerHTML =
    `<div class="meta"><span>mods <b>${p.mods.length?p.mods.join(', '):'none (vanilla)'}</b></span>
     <span>end date <b>${p.end_date}</b></span>
     <span>runs recorded <b>${p.runs.length}</b></span></div>` + board(p);
}
render();
</script></body></html>
"""
