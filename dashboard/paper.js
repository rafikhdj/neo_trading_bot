const mode=location.pathname==='/live'?'live':'paper';
const selected=new URLSearchParams(location.search).get('session');
const labels={launch:'Démarrer désactivé',activate:'Activer / reprendre',pause:'Pause',stop:'Arrêter',kill:'Kill switch'};
let loading=false;
function controls(id,s){return mode==='paper'?Object.entries(labels).map(([a,label])=>{const disabled=(a==='activate'&&(s.status!=='paused'||!s.connected||s.warming||!s.has_live_bar))||(a==='launch'&&['running','paused','starting'].includes(s.status));return '<button class="secondary control" data-id="'+esc(id)+'" data-action="'+a+'" '+(disabled?'disabled':'')+'>'+esc(label)+'</button>'}).join(''):''}
async function load(){
 if(loading)return;loading=true;
 try{
 const all=await getJSON('/api/'+mode+(selected?'?id='+encodeURIComponent(selected):'')),name=new URLSearchParams(location.search).get('name');
 if(window.Plotly)document.querySelectorAll('.js-plotly-plot').forEach(div=>Plotly.purge(div));
 const entries=Object.entries(all).filter(([id,s])=>(!selected||selected===id)&&(!name||s.config?.strategy===name));
 if(!selected){
  $('#content').innerHTML='<section class="panel strategy-list"><div class="table-wrap"><table class="responsive-table"><thead><tr><th>Configuration</th><th>Actif / cadence</th><th>État réel</th><th>Amorce</th><th>Actions</th></tr></thead><tbody>'+entries.map(([id,s])=>'<tr><td class="name" data-label="Configuration">'+esc(s.config?.strategy||id)+'<small>'+esc(JSON.stringify(s.config?.parameters||{}))+'</small></td><td data-label="Actif">'+esc(s.config?.instrument_id)+' · '+esc(s.config?.minutes)+' min</td><td data-label="État">'+esc(s.status)+'<small>'+esc(s.reason||'')+'</small></td><td data-label="Amorce">'+esc(s.warmup_bars??0)+'</td><td data-label="Actions"><div class="actions"><a class="secondary" target="_blank" rel="noopener noreferrer" href="/'+mode+'?session='+encodeURIComponent(id)+'">Détails</a>'+(mode==='paper'?'<details class="context-menu"><summary aria-label="Actions">⋯</summary><div class="menu-items">'+controls(id,s)+'</div></details>':'')+'</div></td></tr>').join('')+'</tbody></table></div></section>';
  if(!entries.length)$('#content').innerHTML='<section class="panel empty">Aucune configuration '+mode+' enregistrée. Préparer une configuration depuis Strategy Lab ou la CLI.</section>';
 }else{
  const [id,s]=entries[0]||[];
  if(!s){$('#content').textContent='Session introuvable.';return}
  $('#content').innerHTML='<section class="panel"><div class="section-title"><h2>'+esc(s.config?.strategy||id)+'</h2><span class="badge">'+esc(s.status)+'</span></div><p>'+esc(s.config?.instrument_id)+' · '+esc(s.config?.minutes)+' min · '+esc(JSON.stringify(s.config?.parameters||{}))+'</p><p class="sub">Connexion : '+(s.connected?'établie':'non confirmée')+' · Réconciliation : '+(s.reconciled?'validée':'non confirmée')+' · Amorce : '+esc(s.warmup_bars??0)+' bougies</p><p class="notice">'+esc(s.reason||'')+'</p>'+
   '<p class="sub">Incident précédent conservé : '+esc(s.previous_incident?.reason||'aucun enregistré')+'</p>'+
   (mode==='paper'?'<div class="actions">'+controls(id,s)+'</div><p class="sub">L’activation attend la première bougie complète et la fin de l’amorçage ; elle vérifie ensuite réconciliation et risques.</p>':'<p class="sub">Activation live par confirmation explicite en CLI uniquement. Aucun bouton d’ordre réel.</p>')+
   '<p class="sub">Session '+esc(id)+' · Dernier état '+esc(s.updated_at||'non reçu')+'</p>'+
   Object.entries(s.reports||{}).filter(([key])=>key.startsWith('account_')).map(([key,rows])=>'<h3>Compte natif · '+esc(key)+'</h3>'+reportTable(rows)).join('')+
   '<div id="session-charts"></div></section>';
  await showExperiment($('#session-charts'),{...s,id:null,config:{venues:[{starting_balances:[String(s.config?.capital??0)+' '+(s.config?.quote_currency||'EUR')]}]},metric_conventions:'Observations des soldes natifs. Les statistiques de fin de backtest ne sont pas inventées pour un node temps réel.'});
 }
 document.querySelectorAll('.control').forEach(b=>b.onclick=async()=>{try{await postJSON('/api/paper/'+b.dataset.action,{id:b.dataset.id});$('#message').textContent='Commande demandée ; attendre la confirmation du moteur.';await load()}catch(e){$('#message').textContent=e.message}});
 if(typeof wireMenus==='function')wireMenus();
 }finally{loading=false}
}
load().catch(e=>$('#message').textContent=e.message);
setInterval(()=>load().catch(e=>$('#message').textContent=e.message+' — activité non confirmée'),3000);
