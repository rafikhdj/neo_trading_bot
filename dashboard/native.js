/* Native report presentation only. No order/portfolio reconstruction. */
async function getJSON(url){const r=await fetch(url);if(!r.ok)throw Error('Source indisponible ('+r.status+')');return r.json()}
async function postJSON(url,options){const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(options)});const body=await r.json();if(!r.ok)throw Error(body.error||'Action refusée');return body}
function experimentMetrics(result){
 const curve=result?.equity_curve||[],first=curve[0]?.equity,last=curve.at(-1)?.equity;
 return {pnl:first!==undefined&&last!==undefined?last-first:null,drawdown:result?.chart_statistics?.max_drawdown??null,currency:result?.config?.venues?.[0]?.starting_balances?.[0]?.split(' ').at(-1)||'EUR'};
}
function reportTable(rows){
 if(!rows.length)return '<p class="empty">Aucune donnée native enregistrée.</p>';
 const columns=[...new Set(rows.flatMap(r=>Object.keys(r)))],shown=rows.slice(-100);
 return '<p class="sub">'+rows.length+' ligne(s) natives ; '+shown.length+' affichées.</p><div class="table-wrap trades"><table><thead><tr>'+columns.map(k=>'<th>'+esc(k)+'</th>').join('')+'</tr></thead><tbody>'+shown.map(row=>'<tr>'+columns.map(k=>'<td>'+esc(typeof row[k]==='object'?JSON.stringify(row[k]):row[k]??'—')+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
}
let plotlyReady;
function loadPlotly(){if(window.Plotly)return Promise.resolve();return plotlyReady??=new Promise((resolve,reject)=>{const s=document.createElement('script');s.src='/plotly.js';s.onload=resolve;s.onerror=()=>reject(Error('Bibliothèque Plotly indisponible'));document.head.append(s)})}
const plotLayout={paper_bgcolor:'#191e21',plot_bgcolor:'#191e21',font:{color:'#a3aeac'},margin:{l:65,r:55,t:35,b:40},legend:{orientation:'h'},xaxis:{gridcolor:'#30383b',rangeslider:{visible:false}},yaxis:{gridcolor:'#30383b'},autosize:true};
async function showExperiment(element,r){
 if(r.status==='error'){element.textContent=r.error?.message||'Expérience native en erreur.';return}
 const m=experimentMetrics(r),stats=r.chart_statistics||{};
 element.innerHTML='<div class="section-title"><h2>Résultats natifs</h2>'+(r.id?'<a class="secondary" target="_blank" rel="noopener noreferrer" href="/reports/'+encodeURIComponent(r.id)+'/tearsheet.html">Tearsheet native ↗</a>':'')+'</div><div class="stats"><div class="stat"><label>P&amp;L valorisé</label><strong>'+money(m.pnl,m.currency)+'</strong></div><div class="stat"><label>Drawdown observé</label><strong>'+(stats.max_drawdown==null?'—':pct(stats.max_drawdown))+'</strong></div><div class="stat"><label>Sharpe natif · bins journaliers / 365 j</label><strong>'+(stats.sharpe_ratio==null?'—':Number(stats.sharpe_ratio).toFixed(3))+'</strong></div><div class="stat"><label>Exécutions</label><strong>'+(r.reports?.fills?.length??0)+'</strong></div></div><p class="sub">'+esc(r.metric_conventions)+'</p><label>Actif affiché<select id="chart-instrument"></select></label><div id="candles" class="native-chart"></div><div id="volume" class="native-chart small-chart"></div><div id="volatility" class="native-chart small-chart"></div><div id="equity" class="native-chart"></div><p class="sub">SMA20 : indicateur natif de visualisation, distinct des règles de stratégie. Volatilité réalisée : écart-type des 20 log-rendements (ddof=1), annualisé sur 365 jours, réamorcé après un trou. Aucun indicateur futur.</p><h3>Statistiques natives du moteur (conventions distinctes)</h3><pre>'+esc(JSON.stringify(r.native_statistics,null,2))+'</pre><h3>Positions</h3>'+reportTable(r.reports?.positions||[])+'<h3>Ordres</h3>'+reportTable(r.reports?.orders||[])+'<h3>Transactions / fills confirmés</h3>'+reportTable(r.reports?.fills||[]);
 await loadPlotly();
 const kinds=[...new Set((r.bars||[]).map(b=>b.instrument_id))],select=element.querySelector('#chart-instrument');
 kinds.forEach(key=>select.add(new Option(key,key)));
 function draw(){
  const bars=(r.bars||[]).filter(b=>b.instrument_id===select.value),x=bars.map(b=>b.timestamp);
  const fills=(r.reports?.fills||[]).filter(f=>f.instrument_id===select.value);
  const traces=[{type:'candlestick',name:'OHLCV',x,open:bars.map(b=>b.open),high:bars.map(b=>b.high),low:bars.map(b=>b.low),close:bars.map(b=>b.close)},
   {type:'scatter',mode:'lines',name:'SMA20 native (visuel)',x,y:bars.map(b=>b.sma20),line:{color:'#d2f879',width:1}}];
  for(const side of ['BUY','SELL']){const f=fills.filter(f=>f.order_side===side);traces.push({type:'scatter',mode:'markers',name:side,x:f.map(f=>f.ts_event),y:f.map(f=>Number(f.last_px)),marker:{symbol:side==='BUY'?'triangle-up':'triangle-down',color:side==='BUY'?'#d2f879':'#f99e91',size:11}})}
  Plotly.react(element.querySelector('#candles'),traces,{...plotLayout,title:{text:select.value||'Aucune bougie disponible'}},{responsive:true});
  Plotly.react(element.querySelector('#volume'),[{type:'bar',name:'Volume',x,y:bars.map(b=>b.volume),marker:{color:'#718765'}}],{...plotLayout,title:{text:'Volume'}},{responsive:true});
  Plotly.react(element.querySelector('#volatility'),[{type:'scatter',name:'Volatilité réalisée 20',x,y:bars.map(b=>b.realized_volatility20)}],{...plotLayout,title:{text:'Volatilité réalisée annualisée'},yaxis:{tickformat:'.0%'}},{responsive:true});
 }
 select.onchange=draw;draw();
 const curve=r.equity_curve||[],eq=curve.map(p=>p.equity);let peak=0;const dd=eq.map(v=>{peak=Math.max(peak,v);return peak>0?v/peak-1:null});
 Plotly.react(element.querySelector('#equity'),[{type:'scatter',name:'Equity observée',x:curve.map(p=>p.timestamp),y:eq,line:{color:'#d2f879'}},{type:'scatter',name:'Drawdown',x:curve.map(p=>p.timestamp),y:dd,yaxis:'y2',line:{color:'#f99e91'}}],{...plotLayout,title:{text:'Soldes natifs valorisés et drawdown'},yaxis2:{overlaying:'y',side:'right',tickformat:'.0%'}},{responsive:true});
}
