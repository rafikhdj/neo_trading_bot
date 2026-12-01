let state,paper={},live={},filter='all';
function options(){
 const f=new FormData($('#config')),o=Object.fromEntries(f);
 o.allow_gaps=f.has("allow_gaps");o.minutes=Number(o.minutes);o.capital=Number(o.capital);o.position_size=Number(o.position_size)/100;
 o.parameters=JSON.parse(o.parameters);o.slippage_probability=Number(o.slippage_probability);
 o.start=o.start?o.start+'Z':null;o.end=o.end?o.end+'Z':null;o.commission=o.commission||null;
 return o;
}
function render(){
 if(!state)return;
 const q=$('#search').value.normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
 $('#run').disabled=state.running;
 $('#rows').innerHTML=Object.entries(state.strategies).filter(([key,row])=>{
  const label=(row.name+' '+key).normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
  return label.includes(q)&&(filter==='all'||filter==='untested'&&!row.result||filter==='paper'&&Object.values(paper).some(p=>p.config?.strategy===key)||filter==='live'&&Object.values(live).some(p=>p.config?.strategy===key));
 }).map(([key,row])=>{
  const r=row.result,m=experimentMetrics(r),sessions=[...Object.values(paper),...Object.values(live)].filter(s=>s.config?.strategy===key);
  return '<tr><td class="name" data-label="Stratégie">'+esc(row.name)+'<small>'+esc(key)+'</small></td><td data-label="Backtest">'+esc(statuses[row.status]||row.status)+(row.error?'<small class="error">'+esc(row.error)+'</small>':'')+'</td><td data-label="Environnements">'+sessions.map(s=>'<span class="badge">'+esc(s.config.mode+' · '+s.status)+'</span>').join(' ')+'</td><td data-label="P&L">'+money(m.pnl,m.currency)+'</td><td data-label="Drawdown">'+(m.drawdown===null?'—':pct(m.drawdown))+'</td><td data-label="Actions"><div class="actions"><a class="secondary" target="_blank" rel="noopener noreferrer" href="/strategy?name='+encodeURIComponent(key)+(r?'&experiment='+encodeURIComponent(r.id):'')+'">Détails</a><details class="context-menu"><summary aria-label="Actions">⋯</summary><div class="menu-items"><button data-configure="'+esc(key)+'">Configurer / backtester</button><a href="/paper?name='+encodeURIComponent(key)+'">Configurations paper</a><a href="/live?name='+encodeURIComponent(key)+'">Configurations live</a></div></details></div></td></tr>';
 }).join('')||'<tr><td colspan="6" class="empty">Aucune stratégie ne correspond.</td></tr>';
 document.querySelectorAll('[data-configure]').forEach(b=>b.onclick=()=>{$('#strategy').value=b.dataset.configure;$('#config').scrollIntoView({behavior:'smooth'});$('#config [name=parameters]').focus()});
 wireMenus();
}
async function load(){
 [state,paper,live]=await Promise.all(['/api/results','/api/paper','/api/live'].map(getJSON));
 if($('#strategy').options.length===1)Object.entries(state.strategies).forEach(([key,row])=>$('#strategy').add(new Option(row.name,key)));
 render();
}
$('#search').oninput=render;
document.querySelectorAll('[data-filter]').forEach(b=>b.onclick=()=>{filter=b.dataset.filter;document.querySelectorAll('[data-filter]').forEach(x=>x.setAttribute('aria-pressed',String(x===b)));render()});
$('#config').onsubmit=async e=>{e.preventDefault();try{await postJSON('/api/run',options());await load()}catch(e){$('#message').textContent=e.message}};
$('#create-paper').onclick=async()=>{try{const o=options();if(o.strategy==='all')throw Error('Choisir une seule stratégie pour cette configuration paper.');const r=await postJSON('/api/paper/create',o);location.href='/paper?session='+r.id}catch(e){$('#message').textContent=e.message}};
(async()=>{try{const m=await getJSON('/api/markets');m.forEach(i=>$('#market').add(new Option(i.id+' · '+i.quote,i.id)));if(!m.length)$('#message').textContent='Catalogue vide : découvrir les instruments puis importer ou récupérer leurs données via la CLI.';await load()}catch(e){$('#message').textContent=e.message}})();
setInterval(()=>load().catch(e=>$('#message').textContent=e.message),3000);
