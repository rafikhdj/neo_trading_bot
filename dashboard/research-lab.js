(() => {
  'use strict';
  const by = id => document.getElementById(id);
  const el = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text !== undefined) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
  const labels = {
    trade_price: ['Transactions', '#f3bb7a', 'devise cotée'],
    bid: ['Bid', '#72c98e', 'devise cotée'],
    ask: ['Ask', '#fa928c', 'devise cotée'],
    mid: ['Mid', '#b6dce9', 'devise cotée'],
    volume: ['Volume exécuté', '#a7b9d1', 'unité de base'],
    buy_volume: ['Achats agressifs', '#91dfaa', 'unité de base'],
    sell_volume: ['Ventes agressives', '#f4a196', 'unité de base'],
    cvd: ['CVD', '#b3d97f', 'unité de base'],
    log_return: ['Log-rendement', '#8dd8b7', 'log'],
    spread: ['Spread', '#efc887', 'pb'],
    obi: ['OBI', '#9be6b3', 'ratio'],
    tfi: ['TFI', '#7ac9f5', 'ratio'],
    depth: ['Profondeur', '#a2bee5', 'unité de base'],
    microprice: ['Microprice', '#d2f879', 'devise cotée'],
    volatility: ['Volatilité réalisée', '#edbf88', 'log'],
    intensity: ['Intensité des transactions', '#b4d987', 'trades/s'],
    duration: ['Durée inter-transactions', '#d4a9f5', 's'],
  };
  // Help describes the exact fields returned by research_lab_data.py.
  const glossary = {
    trade_price: ['Prix d’une transaction réellement exécutée sur Kraken.',
      'Chaque point de cette série est le prix d’un échange enregistré, pas une cotation du carnet. L’affichage peut en échantillonner une partie.',
      'Quelqu’un achète 0,02 BTC à 43 760,10 €. La série Transactions affiche 43 760,10 € et le volume exécuté vaut 0,02 BTC.'],
    bid: ['Meilleur prix auquel quelqu’un propose d’acheter.',
      'Le bid est le prix le plus élevé parmi les ordres d’achat du carnet. Cette offre n’est pas encore une transaction.',
      'Le meilleur acheteur propose 43 760 €. Une vente agressive peut rencontrer ce prix si la quantité est encore disponible.'],
    ask: ['Meilleur prix auquel quelqu’un propose de vendre.',
      'L’ask est le prix le plus bas parmi les ordres de vente du carnet. Il peut monter si l’offre la moins chère est retirée, sans qu’aucune transaction n’ait lieu.',
      'Le meilleur vendeur propose 43 760,10 €. Si son offre est retirée et que l’offre suivante est à 43 761 €, l’ask passe à 43 761 €.'],
    mid: ['Milieu entre le meilleur bid et le meilleur ask.',
      'Mid = (bid + ask) / 2. C’est un repère de prix, pas un prix d’exécution garanti.',
      'Bid 43 760 € et ask 43 760,10 € donnent un mid de 43 760,05 €.'],
    volume: ['Quantité échangée sur cet événement, en unités de l’actif.',
      'Le volume est exprimé en BTC, ETH ou SOL, pas en euros. Un événement de cotation n’ajoute pas de volume exécuté.',
      'Un échange de 0,02 BTC à 43 760 € donne un volume de 0,02 BTC et un montant échangé de 875,20 €.'],
    buy_volume: ['Quantité échangée à l’initiative de l’acheteur.',
      'Un achat est dit agressif quand un acheteur rencontre une offre de vente déjà présente. Chaque échange a aussi un vendeur ; « acheteur » désigne ici qui a pris la liquidité.',
      'Un acheteur prend une offre de 0,02 BTC : le volume acheteur augmente de 0,02 BTC, le volume vendeur agressif de 0.'],
    sell_volume: ['Quantité échangée à l’initiative du vendeur.',
      'Une vente est dite agressive quand un vendeur rencontre une offre d’achat déjà présente. « Vendeur » désigne ici qui a pris la liquidité.',
      'Un vendeur frappe le bid pour 0,03 BTC : le volume vendeur augmente de 0,03 BTC, le volume acheteur agressif de 0.'],
    cvd: ['Cumul des volumes acheteurs agressifs moins les volumes vendeurs.',
      'CVD = somme des quantités achetées agressivement − somme des quantités vendues agressivement. Le cumul peut inclure le contexte précédant l’écran et repart à zéro à une rupture de données, pas à une heure fixe.',
      'Deux achats de 0,04 et 0,02 BTC, puis une vente de 0,03 BTC, donnent un CVD de +0,03 BTC sur ce segment.'],
    log_return: ['Variation logarithmique du mid depuis la cotation précédente.',
      'R = ln(mid actuel / mid précédent) sur le flux du carnet. Sans cotation précédente valable, le rendement manque. Une valeur de 0 indique un mid inchangé.',
      'Un mid qui passe de 100 € à 101 € donne ln(101/100) ≈ 0,00995, soit environ 0,995 % en rendement logarithmique.'],
    spread: ['Écart bid–ask rapporté au mid, en points de base.',
      'Spread (pb) = 10 000 × (ask − bid) / mid. 1 pb = 0,01 %. Le spread est un coût de marché distinct de la commission.',
      'Avec bid 99,95 € et ask 100,05 €, le mid vaut 100 € et le spread vaut 10 pb.'],
    obi: ['Déséquilibre des quantités au meilleur bid et au meilleur ask.',
      'Order Book Imbalance = (Q_bid − Q_ask) / (Q_bid + Q_ask). Il décrit la liquidité affichée au meilleur niveau. Un signe positif indique plus de quantité au bid, pas nécessairement une hausse à venir.',
      '3 BTC au meilleur bid et 1 BTC au meilleur ask donnent (3 − 1) / (3 + 1) = +0,50. Aucun de ces BTC n’a besoin d’être échangé.'],
    tfi: ['Déséquilibre du montant réellement échangé par les acheteurs et vendeurs agressifs.',
      'Trade Flow Imbalance = (V_achats − V_ventes) / (V_achats + V_ventes), sur la fenêtre indiquée. V est le montant échangé en euros, pas la quantité affichée au carnet. Sans échanges ni contexte suffisant, le TFI n’est pas calculé.',
      '7 000 € initiés par des acheteurs et 3 000 € par des vendeurs donnent (7 000 − 3 000) / 10 000 = +0,40.'],
    depth: ['Quantité disponible dans les dix premiers niveaux de chaque côté.',
      'La profondeur est la somme des quantités affichées jusqu’à dix niveaux au bid et dix à l’ask. Elle n’est affichée que lorsque le carnet est reconstructible et vérifiable. Elle n’est pas intégralement disponible à un prix unique.',
      'Si les dix niveaux acheteurs totalisent 2 BTC et les dix niveaux vendeurs 1,5 BTC, la profondeur affichée est de 3,5 BTC.'],
    microprice: ['Milieu bid–ask ajusté par les quantités au meilleur niveau.',
      'Microprice = (ask × Q_bid + bid × Q_ask) / (Q_bid + Q_ask). Une file acheteuse plus importante rapproche le microprice de l’ask. Ce n’est ni un prix exécuté ni une prévision certaine.',
      'Bid 99 €, ask 101 €, 3 unités au bid et 1 à l’ask : mid = 100 €, microprice = (101 × 3 + 99 × 1) / 4 = 100,50 €.'],
    volatility: ['Amplitude cumulée des variations du mid sur la fenêtre.',
      'Volatilité réalisée = racine carrée de la somme des log-rendements au carré sur la fenêtre affichée. Elle est non annualisée et ne donne pas la direction du mouvement.',
      'Deux log-rendements de +0,10 % et −0,20 % donnent √(0,001² + 0,002²) ≈ 0,224 %.'],
    intensity: ['Nombre moyen de transactions exécutées par seconde sur la fenêtre.',
      'Intensité = nombre de transactions sur la fenêtre / durée de la fenêtre en secondes. Elle ne compte ni les changements de cotation ni le montant échangé.',
      '13 transactions en 60 secondes donnent 13 / 60 ≈ 0,217 transaction par seconde.'],
    duration: ['Temps écoulé depuis la précédente transaction, en secondes.',
      'Le Lab soustrait les horodatages de réception de deux transactions successives du même marché, dans le même segment. La première transaction après une rupture n’a pas de durée comparable.',
      'Transactions reçues à 21:42:50,000 puis à 21:42:51,250 UTC : durée = 1,25 seconde.'],
  };
  const number = new Intl.NumberFormat('fr-FR', {maximumSignificantDigits: 8});
  const axisNum = new Intl.NumberFormat('fr-FR', {maximumSignificantDigits: 5, notation: 'compact'});
  const utc = new Intl.DateTimeFormat('fr-FR', {timeZone: 'UTC', day:'2-digit', month:'2-digit',
    year:'numeric', hour:'2-digit', minute:'2-digit', second:'2-digit', fractionalSecondDigits:3,
    hourCycle:'h23'});
  const miniUtc = new Intl.DateTimeFormat('fr-FR', {timeZone:'UTC',hour:'2-digit',minute:'2-digit',
    second:'2-digit',fractionalSecondDigits:3,hourCycle:'h23'});
  const statusLabels = {ok:'Disponible',ready:'Disponible', available:'Disponible', partial:'Partiel',
    empty:'Sans données', no_data:'Sans données', not_scanned:'Non analysé', unavailable:'Indisponible', missing:'Absent', not_configured:'Non configuré',
    unconfigured:'Non configuré',invalid:'Invalide',notice:'À vérifier', not_checked:'Non vérifié',
    unverified:'Non vérifié', verified:'Vérifié', unsupported:'Non fourni', stale:'Périmé', error:'Erreur',
    verified_in_window:'Vérifié sur la plage', partially_verified:'Vérifié en partie', anomaly:'Anomalie détectée',
    recorder_only:'Validé par le collecteur seul', not_available:'Non disponible', archive_manifest:'Inventaire seul'};
  const statusText = x => statusLabels[x] || String(x ?? 'Non renseigné');
  const epoch = x => {
    if (x == null || x === '') return NaN;
    if (typeof x === 'number') return Math.abs(x) < 1e15 ? x : NaN;
    if (/^-?\d+(?:\.\d+)?$/.test(String(x))) return epoch(Number(x));
    return Date.parse(x);
  };
  const timeStr = x => Number.isFinite(epoch(x)) ? utc.format(new Date(epoch(x))) + ' UTC' : '—';
  const finite = x => x !== null && x !== '' && x !== undefined && Number.isFinite(Number(x));
  const display = x => finite(x) ? number.format(Number(x)) : '—';
  const state = {tradeSample:false,candleMode:false,candleStyle:true,interval:0,sources:[], points:[], fields:new Set(), axis:'time', lo:0, hi:0, hover:null,
    pinned:false, drag:null, controller:null, request:0, inventoryRequest:0, native:true, frame:0,
    rangePair:'', selection:null, quality:{}, distributionRequest:0, distributionController:null, distributionKey:''};
  let overview=null, detailController=null, detailRequest=0, overviewDrag=null, overviewFrame=0;
  const priceSeries=['mid','bid','ask','trade_price'];
  const volumeSeries=['buy_volume','sell_volume','volume'];
  const signals=['spread','obi','tfi','log_return','depth','microprice','cvd','volatility','intensity','duration'];
  const allPanels=['price','volume',...signals];
  const toggles=[...priceSeries,...volumeSeries];
  const storageKey='neo.research-lab.layout.v1';
  const defaults=()=>({order:['price','volume','spread'], off:[]});
  function readLayout() {
    try {
      const saved=JSON.parse(localStorage.getItem(storageKey));
      if(Array.isArray(saved?.order) && Array.isArray(saved?.off)) {
        return {order:[...new Set(saved.order.filter(k=>allPanels.includes(k)))],
          off:[...new Set(saved.off.filter(k=>toggles.includes(k)))]};
      }
    } catch { /* The Lab still works when storage is denied or malformed. */ }
    return defaults();
  }
  let layout=readLayout();
  let activeCards=[];
  const cards=allPanels.map(id=>{
    const wrap=by('chart-template').content.firstElementChild.cloneNode(true);
    wrap.id=id+'-chart';
    const title=wrap.querySelector('h3');
    title.id=id+'-title';
    wrap.setAttribute('aria-labelledby',title.id);
    return {id,wrap,title,canvas:wrap.querySelector('canvas'),legend:wrap.querySelector('.lab-legend'),
      empty:wrap.querySelector('.lab-series-empty'), cols:[], plot:null};
  });
  const panels=new Map(cards.map(c=>[c.id,c]));
  const panelTitle=id=>id==='price'?(state.tradeSample?'Ticks · transactions indexées':state.candleMode?(state.candleStyle?'Chandeliers · transactions':'Clôtures agrégées · transactions'):(overview?'Ticks · prix et cotations':'Prix et cotations')):id==='volume'?(state.tradeSample?'Volumes des points affichés':'Volumes exécutés'):fieldLabel(id);
  function saveLayout() {
    try { localStorage.setItem(storageKey,JSON.stringify(layout)); }
    catch { /* Session-local if storage is unavailable. */ }
  }
  function changeLayout(message,focus) {
    saveLayout();
    renderPanels();
    sync();
    by('layout-status').textContent=message;
    (focus?.()||by('add-chart')).focus({preventScroll:true});
  }
  function notice(msg, level='info') {
    by('lab-status').textContent = msg;
    by('lab-status').dataset.state = level;
  }
  async function get(url, signal) {
    const response = await fetch(url, {signal,headers:{Accept:'application/json'},cache:'no-store'});
    const json = await response.json().catch(() => null);
    if (!response.ok || !json) {
      const provided = typeof json?.error === 'string' ? json.error : json?.detail;
      throw new Error(typeof provided === 'string' ? provided : 'HTTP '+response.status);
    }
    return json;
  }
  const sources = () => state.sources.find(s => s.id === by('source').value);
  const pairName = x => typeof x === 'string' ? x : x?.pair || x?.id || x?.symbol;
  const sourcePairs = s => Array.isArray(s?.pairs) ? s.pairs.map(pairName).filter(Boolean) : [];
  function sourceDays(s, pair) {
    const candidate = !Array.isArray(s?.days) && s?.days ? s.days[pair] : s?.days;
    return Array.isArray(candidate) ? candidate.filter(x => /^\d{4}-\d{2}-\d{2}$/.test(x)).sort() : [];
  }
  function defaultRange() {
    const s = sources();
    if (!s) return;
    const pair = by('pair').value;
    const sourceStart = epoch(s.start);
    const sourceEnd = epoch(s.end);
    const day = sourceDays(s,pair).at(-1);
    const midnight = day ? Date.parse(day+'T00:00:00Z') : NaN;
    // Prefer a small recent actual interval over an arbitrary query for "now".
    let start = Number.isFinite(sourceEnd) ? Math.max(sourceEnd-600000,
      Number.isFinite(sourceStart) ? sourceStart : -Infinity,
      Number.isFinite(midnight) ? midnight : -Infinity) : midnight;
    let end = Number.isFinite(sourceEnd) && sourceEnd > start ? sourceEnd :
      Number.isFinite(start) ? start+900000 : NaN;
    // datetime-local controls show UTC wall time, independent of OS timezone.
    if (Number.isFinite(start)) {
      start = Math.floor(start/1000)*1000;
      end = Math.max(start+1000, Math.ceil(end/1000)*1000);
      by('start').value = new Date(start).toISOString().slice(0,19);
      by('end').value = new Date(end).toISOString().slice(0,19);
    } else {
      by('start').value = ''; by('end').value = '';
    }
  }
  function queryStart() {
    const a=Date.parse(by('start').value+'Z'), b=Date.parse(by('end').value+'Z');
    if (!Number.isFinite(a) || !Number.isFinite(b)) throw new Error('Choisissez deux dates UTC valides.');
    if (a>=b) throw new Error('La fin doit être strictement après le début.');
    return {start:new Date(a).toISOString(),end:new Date(b).toISOString()};
  }
  function option(value,text) {
    const o=el('option',text);
    o.value=value;
    return o;
  }
  function selectPairs(keep=null, setRange=true) {
    const s=sources(), pairs=sourcePairs(s);
    by('pair').replaceChildren(...pairs.map(p=>option(p,p)));
    if (keep && pairs.includes(keep)) by('pair').value=keep;
    by('pair').disabled=!pairs.length;
    by('load').disabled=!pairs.length;
    if (setRange) defaultRange();
    refreshDays();
  }
  let dayRequest=0;
  function refreshDays(){
    const days=sourceDays(sources(),by('pair').value).reverse(), select=by('coverage-day');
    dayRequest++;
    select.replaceChildren(...days.map(d=>option(d,d)));
    by('day-coverage').hidden=!days.length;
    by('audit-day').disabled=!days.length;
    by('day-summary').textContent='Inventaire des segments archivés.';
  }
  async function dayAudit(){
    const day=by('coverage-day').value, pair=by('pair').value, source=by('source').value;
    if(!day||!pair||!source) return;
    const id=++dayRequest;
    by('audit-day').disabled=true;
    by('day-summary').textContent='Lecture de l’inventaire journalier…';
    try{
      const data=await get('/api/research-lab/quality?'+new URLSearchParams({day,pair,source}));
      if(id!==dayRequest) return;
      const q=data.quality||data;
      by('day-summary').textContent=finite(q.sealed_slots)&&finite(q.expected_slots)?
        display(q.sealed_slots)+' sur '+display(q.expected_slots)+' créneaux scellés · '+
        display(q.partial_chunks??0)+' fragment(s) partiel(s). Les événements ne sont pas audités sur ce résumé.'
        : 'État de la journée : '+statusText(q.status)+'.';
    }catch(e){if(id===dayRequest)by('day-summary').textContent='Inventaire indisponible : '+e.message;}
    finally{if(id===dayRequest)by('audit-day').disabled=false;}
  }
  function renderInventory() {
    const box=by('inventory-summary');
    box.replaceChildren();
    for (const s of state.sources) {
      const row=el('div',undefined,'lab-source'), title=el('div');
      title.append(el('strong',s.label||s.id));
      const count=sourcePairs(s).length;
      const days=Array.isArray(s.days) ? s.days.length : null;
      const detail=el('div',(count ? count+' marché'+(count===1?'':'s') : 'Aucun marché')
        +(days ? ' · '+days+' jour'+(days===1?'':'s') : ''),'sub');
      title.append(detail);
      row.append(title,el('span',statusText(s.status),'badge'));
      box.append(row);
    }
    if (!state.sources.length) box.append(el('p','Aucune source annoncée.','sub'));
  }
  async function inventory(initial=false) {
    const token=++state.inventoryRequest;
    by('refresh-inventory').disabled=true;
    if(initial) notice('Recherche des sources…');
    try {
      const json=await get('/api/research-lab/inventory');
      if(token!==state.inventoryRequest) return;
      if(json.preview===true){
        document.querySelectorAll('nav[aria-label="Espaces"] a:not([aria-current])').forEach(x=>x.hidden=true);
        const tag=document.querySelector('.lab-readonly');
        tag.replaceChildren(el('i'), document.createTextNode('Aperçu local · capture Kraken'));
      }
      const previous=by('source').value, pair=by('pair').value;
      state.sources=Array.isArray(json.sources) ? json.sources.filter(s=>typeof s.id==='string') : [];
      by('source').replaceChildren(...state.sources.map(s=>option(s.id,s.label||s.id)));
      const chosen=state.sources.find(s=>s.id===previous && sourcePairs(s).length)
        || state.sources.find(s=>['available','ok','ready','partial'].includes(s.status)&&sourcePairs(s).length)
        || state.sources.find(s=>sourcePairs(s).length) || state.sources[0];
      if(chosen) by('source').value=chosen.id;
      by('source').disabled=!state.sources.length;
      selectPairs(pair, initial || previous!==chosen?.id || !by('start').value);
      renderInventory();
      if (!state.sources.some(s=>sourcePairs(s).length && !['unavailable','missing','no_data','unconfigured','not_configured'].includes(s.status))) notice('Aucune donnée exploitable n’est disponible. Vérifiez la couverture des sources.','warning');
      else if(initial && by('start').value && by('end').value) await load();
      else notice('');
    } catch (e) {
      if(token===state.inventoryRequest) notice('Inventaire inaccessible : '+e.message,'error');
    } finally { if(token===state.inventoryRequest) by('refresh-inventory').disabled=false; }
  }
  function addKV(dl,k,val,cl=''){
    if(val===undefined || val===null || val==='') return;
    dl.append(el('dt',k),el('dd',String(val),cl));
  }
  function renderQuality(q) {
    const box=by('quality-summary'); box.replaceChildren();
    const raw=by('quality-raw');
    if (!q || !Object.keys(q).length) {
      box.append(el('p','Aucun audit disponible pour cette plage.','sub')); raw.hidden=true; return;
    }
    const dl=el('dl',undefined,'lab-kv'); box.append(dl);
    if ('status' in q) addKV(dl,'État de la plage',statusText(q.status));
    if(finite(q.indexed_chunks)) addKV(dl,'Fragments indexés',display(q.indexed_chunks)+' / '+display(q.sealed_chunks));
    if(q.display_only) box.append(el('p',q.trade_sample?'Transactions individuelles indexées ; volumes des seuls points affichés. Carnet non réaudité.':'Vue agrégée des transactions enregistrées. Continuité et carnet non réaudités.','lab-flag'));
    const native=q.events_native ?? q.native_events ?? q.scanned_events;
    const returned=q.points_returned ?? q.returned ?? q.points;
    const bytes=q.bytes_scanned ?? q.bytes_read ?? q.scanned_bytes;
    const chk=q.checksum;
    if(finite(native)) addKV(dl,'Événements natifs',display(native));
    if(finite(returned)) addKV(dl,'Points affichés',display(returned));
    if(finite(bytes)) addKV(dl,'Octets parcourus',display(bytes));
    if(typeof chk==='string') addKV(dl,'Checksum',statusText(chk));
    else if(chk && typeof chk==='object') addKV(dl,'Checksum',statusText(chk.status));
    const counts=q.counts ?? q.event_counts;
    if(counts && typeof counts==='object'){
      const types={trade:'Transactions',trades:'Transactions',book:'Carnet',updates:'Mises à jour',
        snapshot:'Snapshots',quote:'Cotations',quotes:'Cotations',chunks_scanned:'Fragments lus',raw_rows_scanned:'Lignes brutes lues',
        segment_breaks:'Ruptures de segment',raw_book_checksums_verified:'États L2 contrôlés',raw_book_checksums_failed:'Échecs du checksum L2',
        raw_verified_quotes:'Cotations recoupées',sync_markers:'Resynchronisations',
        raw_verified_trades:'Transactions recoupées',connection_interruptions:'Coupures réseau',
        corrupted_chunks:'Fragments corrompus',recording_silences:'Silences du flux',normalized_quote_mismatches:'Cotations incohérentes',
        observed_trade_id_discontinuities:'Sauts d’identifiants',recorded_interruptions_or_trade_anomalies:'Coupures ou anomalies enregistrées',duplicate_trade_ids:'Identifiants dupliqués'};
      Object.entries(counts).filter(([k,v])=>finite(v)).slice(0,10)
        .forEach(([k,v])=>addKV(dl,types[k]||k,display(v)));
    }
    const gaps=Array.isArray(q.gaps) ? q.gaps : Array.isArray(q.interruptions) ? q.interruptions : [];
    if(gaps.length || finite(q.gap_count)) addKV(dl,'Lacunes et bornes',display(q.gap_count??gaps.length),gaps.length?'lab-flag':'');
    if(gaps.length) {
      const first=gaps[0];
      const reasons={no_recorded_events_at_start:'aucun événement enregistré au début',
        no_recorded_events_at_end:'aucun événement enregistré à la fin', analysis_limit_reached:'limite d’analyse atteinte',
        corrupted_sealed_chunk:'fragment scellé illisible',missing_archive_slot:'fragment absent',
        partial_archive_slot:'fragment non scellé',wall_clock_regression:'horloge de réception inversée',
        connection_interruption:'coupure réseau',recording_silence:'silence du flux'};
      const reason=reasons[first.reason]||first.reason?.replaceAll('_',' ');
      box.append(el('p','Premier repère : '+timeStr(first.start ?? first.t)+(reason ? ' · '+reason : ''),'lab-flag'));
    }
    if(q.truncated === true || q.downsampled === true || q.limited === true || q.chart_sampled === true)
      box.append(el('p','Extrait limité : tous les événements natifs ne sont pas représentés.','lab-flag'));
    raw.hidden=false;
    raw.querySelector('pre').textContent=JSON.stringify(q,null,2).slice(0,32000);
  }
  function setPoints(ps,meta,pair) {
    // Preserve native order, using stable reception tie order from the server.
    state.points=(Array.isArray(ps)?ps:[]).filter(p=>p && Number.isFinite(epoch(p.t)))
      .map((p,j)=>({...p,t:epoch(p.t), _order:j}))
      .sort((a,b)=>a.t-b.t || a._order-b._order);
    state.native=!state.candleMode && !state.tradeSample && state.points.length > 0 && state.points.every((p,j,rows)=>finite(p.i)
      && Number.isSafeInteger(Number(p.i)) && (!j || Number(p.i)>Number(rows[j-1].i)));
    state.fields=new Set(Object.keys(labels).filter(k=>state.points.some(p=>finite(p[k]))));
    state.lo=0; state.hi=Math.max(0,state.points.length-1); state.hover=null; state.pinned=false; state.drag=null;
    state.quality=meta||{};
    state.rangePair=pair;
    state.breaks=(Array.isArray(meta?.gaps)?meta.gaps:[]).map(g=>[epoch(g.start),epoch(g.end)])
      .filter(([a,b])=>Number.isFinite(a)&&Number.isFinite(b)&&b>=a).sort((a,b)=>a[0]-b[0]);
    clearDistribution();
    by('lab-empty').hidden=state.points.length>0;
    by('chart-stack').hidden=!state.points.length;
    by('lab-empty').textContent='Aucun événement exploitable pour cette sélection.';
    const dm=by('distribution-metric'), previous=dm.value;
    const present=Object.keys(labels).filter(k=>state.fields.has(k));
    dm.replaceChildren(...present.map(k=>option(k,fieldLabel(k))));
    dm.value=present.includes(previous)?previous:layout.order.find(k=>signals.includes(k)&&present.includes(k))||present[0]||'';
    dm.disabled=!present.length;
    renderPanels();
    sync();
  }
  async function load() {
    const source=by('source').value, pair=by('pair').value;
    if(!source || !pair) return;
    let range;
    try{range=queryStart();}catch(e){notice(e.message,'error');return;}
    state.controller?.abort();
    detailController?.abort();detailRequest++;
    overview=null;overviewDrag=null;
    by('overview-chart').hidden=true;
    const controller=new AbortController(), token=++state.request;
    state.controller=controller;
    const duration=Date.parse(range.end)-Date.parse(range.start);
    const requested=by('view-mode').value;
    if(requested==='dual'){
      await loadOverview(source,pair,range,controller,token);
      if(token===state.request) by('load').disabled=!by('pair').value;
      return;
    }
    const tradeSample=requested==='ticks'&&duration>3600000;
    const candleMode=!tradeSample&&(requested==='candles'||requested==='line'||duration>3600000);
    const query=new URLSearchParams({source,pair,...range,limit:by('limit').value});
    if(candleMode) query.set('interval',by('candle-interval').value);
    const route='/api/research-lab/';
    notice(tradeSample?'Chargement des transactions indexées…':candleMode?'Chargement des chandeliers indexés…':'Chargement des événements et vérification de la couverture…');
    by('load').disabled=true;
    // Audit may involve its own scan. Use the explore audit immediately, then
    // supplement it only if the server did not include anything.
    try{
      const data=await get(route+(tradeSample?'trade-ticks?':candleMode?'candles?':'explore?')+query,controller.signal);
      if(token!==state.request) return;
      const meta={...(data.quality || {})};
      if(data.units) meta.units=data.units;
      if(data.metric_windows) meta.metric_windows=data.metric_windows;
      state.selection={source,pair,...range};
      state.tradeSample=tradeSample;state.candleMode=candleMode;
      state.candleStyle=requested!=='line';
      state.interval=data.interval_seconds||0;
      const eventAxis=document.querySelector('[data-axis="event"]');
      eventAxis.disabled=candleMode||tradeSample;
      if(candleMode||tradeSample){
        state.axis='time';
        document.querySelectorAll('[data-axis]').forEach(x=>x.setAttribute('aria-pressed',String(x.dataset.axis==='time')));
      }
      setPoints(data.points,meta,pair);
      renderQuality(meta);
      const n=state.points.length;
      const sampled=data.truncated || data.sampled || meta.truncated || meta.downsampled || meta.limited || meta.chart_sampled ||
        (finite(meta.events_native) && Number(meta.events_native)>n);
      if(tradeSample) notice(display(n)+' transactions individuelles affichées sur '+display(meta.counts?.trades||0)+' indexées · carnet indisponible sur cette échelle.', 'warning');
      else if(candleMode){
        const pending=Number(meta.index_pending||0);
        const unit=state.interval>=3600?display(state.interval/3600)+' h':state.interval>=60?display(state.interval/60)+' min':display(state.interval)+' s';
        notice(display(n)+(state.candleStyle?' chandeliers':' clôtures agrégées')+' · '+unit+' · transactions réellement enregistrées · '+display(meta.indexed_chunks||0)+' / '+display(meta.sealed_chunks||0)+' fragments indexés'+(meta.status==='partial'?' · couverture partielle':'')+
          (pending?' · indexation en cours ou fragments non valides. Rechargez ultérieurement.':'.')+
          (requested==='ticks'?' Les longues plages passent en chandeliers ; utilisez le zoom pour les ticks.':''),pending||!n||meta.status==='partial'?'warning':'info');
      }else notice(n ? display(n)+' point'+(n===1?'':'s')+' chargé'+(n===1?'':'s')+
        (sampled ? ' · résultat borné, resserrez la plage pour voir les événements fins.' : '.')
        : 'Aucun événement dans cette plage. Essayez une date couverte.',sampled || !n?'warning':'info');
      if(!Object.keys(data.quality||{}).length) {
        try {
          const qa=await get(route+'quality?'+query,controller.signal);
          if(token===state.request) renderQuality(qa.quality||qa);
        } catch(e) {
          if(e.name!=='AbortError' && token===state.request) renderQuality({status:'error',detail:e.message});
        }
      }
    } catch(e) {
      if(e.name==='AbortError' || token!==state.request) return;
      state.selection=null; state.candleMode=false;state.tradeSample=false;
      setPoints([],{},pair);
      by('lab-empty').textContent='Impossible de charger cette plage.';
      renderQuality({status:'error',detail:e.message});
      notice('Chargement impossible : '+e.message,'error');
    } finally {
      if(token===state.request) by('load').disabled=!by('pair').value;
    }
  }
  const detailWidth=()=>Number(by('detail-minutes').value)*60000;
  function paintOverview(){
    if(!overview || overviewFrame)return;
    overviewFrame=requestAnimationFrame(()=>{overviewFrame=0;drawOverview();});
  }
  async function loadOverview(source,pair,range,controller,token){
    overview={source,pair,start:Date.parse(range.start),end:Date.parse(range.end),points:[],interval:0,detail:null,quality:{}};
    state.selection=null;state.candleMode=false;state.tradeSample=false;state.interval=0;
    setPoints([],{},pair);
    by('overview-chart').hidden=false;
    by('overview-meta').textContent=pair+' · chargement…';
    by('detail-status').textContent='Chargement de la vue d’ensemble…';
    by('load').disabled=true;
    notice('Chargement des chandeliers indexés…');
    try{
      const data=await get('/api/research-lab/candles?'+new URLSearchParams({source,pair,...range,limit:by('limit').value,interval:by('candle-interval').value}),controller.signal);
      if(token!==state.request)return;
      overview.points=(data.points||[]).filter(p=>[p.t,p.open,p.high,p.low,p.close].every(finite));
      overview.interval=Number(data.interval_seconds)||0;overview.quality=data.quality||{};
      const q=overview.quality, count=Number(q.counts?.trades||0);
      by('overview-meta').textContent=pair+' · '+display(overview.points.length)+' chandeliers · '+display(overview.interval/60)+' min · '+display(count)+' transactions';
      notice(display(q.indexed_chunks||0)+' / '+display(q.sealed_chunks||0)+' fragments indexés'+(q.status==='partial'?' · couverture partielle':'')+(q.index_pending?' · indexation incomplète':''),q.status==='partial'||q.index_pending?'warning':'info');
    }catch(e){
      if(token!==state.request||e.name==='AbortError')return;
      by('overview-meta').textContent=pair+' · chandeliers indisponibles';
      notice('Vue d’ensemble indisponible : '+e.message+' · Le détail tick reste accessible.','warning');
    }
    if(!overview||token!==state.request)return;
    paintOverview();
    const last=overview.points.at(-1), lastMs=last&&finite(last.last_trade_ns)?Math.floor(Number(last.last_trade_ns)/1e6):overview.end;
    const end=Math.min(overview.end,Math.max(overview.start+1000,Math.ceil(lastMs/1000)*1000+1000));
    if(overview.end-overview.start>3600000)await loadAllTrades();
    else await loadDetail(Math.max(overview.start,end-detailWidth()),end);
  }
  async function loadAllTrades(a=overview?.start,b=overview?.end){
    const o=overview;
    if(!o||!Number.isFinite(a)||!Number.isFinite(b)||a>=b)return;
    detailController?.abort();
    const controller=new AbortController(),token=++detailRequest;
    detailController=controller;o.detail={a,b};
    state.selection=null;state.candleMode=false;state.tradeSample=true;state.interval=0;state.axis='time';
    document.querySelectorAll('[data-axis]').forEach(x=>x.setAttribute('aria-pressed',String(x.dataset.axis==='time')));
    document.querySelector('[data-axis="event"]').disabled=true;
    setPoints([],{},o.pair);renderQuality({});
    by('lab-empty').textContent='Chargement des transactions indexées…';
    by('detail-status').textContent='Chargement des ticks sur toute la période…';
    by('detail-start').value=new Date(a).toISOString().slice(0,19);
    by('detail-prev').disabled=a<=o.start;by('detail-next').disabled=b>=o.end;
    paintOverview();
    const range={source:o.source,pair:o.pair,start:new Date(a).toISOString(),end:new Date(b).toISOString()};
    try{
      const data=await get('/api/research-lab/trade-ticks?'+new URLSearchParams({...range,limit:by('limit').value}),controller.signal);
      if(token!==detailRequest||overview!==o)return;
      const meta=data.quality||{};
      state.selection=range;setPoints(data.points,meta,o.pair);renderQuality(meta);
      by('detail-status').textContent=display(state.points.length)+' transactions individuelles affichées sur '+display(meta.counts?.trades||0)+' indexées · '+(meta.downsampled?'échantillon d’affichage · ':'')+'Cliquez en haut ou chargez le zoom pour les ticks avec carnet.';
    }catch(e){
      if(token!==detailRequest||overview!==o||e.name==='AbortError')return;
      by('lab-empty').textContent='Vue tick longue indisponible. Sélectionnez une fenêtre détaillée.';
      by('detail-status').textContent='Transactions indexées indisponibles : '+e.message;
      renderQuality({status:'error',detail:e.message});
    }
    paintOverview();
  }
  async function loadDetail(a,b){
    const o=overview;
    if(!o||!Number.isFinite(a)||!Number.isFinite(b))return;
    if(b<a)[a,b]=[b,a];
    a=Math.max(o.start,Math.floor(a/1000)*1000);b=Math.min(o.end,Math.ceil(b/1000)*1000);
    if(b-a>3600000){a=b-3600000;}
    if(b<=a){a=Math.max(o.start,b-1000);b=Math.min(o.end,a+1000);}
    if(b<=a)return;
    detailController?.abort();
    const controller=new AbortController(),token=++detailRequest;
    detailController=controller;
    o.detail={a,b};
    by('detail-start').value=new Date(a).toISOString().slice(0,19);
    by('detail-prev').disabled=a<=o.start;by('detail-next').disabled=b>=o.end;
    state.selection=null;state.candleMode=false;state.tradeSample=false;state.interval=0;
    document.querySelector('[data-axis="event"]').disabled=false;
    setPoints([],{},o.pair);renderQuality({});
    by('lab-empty').textContent='Chargement du détail tick…';
    by('detail-status').textContent='Lecture des ticks : '+timeStr(a)+' → '+timeStr(b);
    paintOverview();
    const range={source:o.source,pair:o.pair,start:new Date(a).toISOString(),end:new Date(b).toISOString()};
    try{
      const data=await get('/api/research-lab/explore?'+new URLSearchParams({...range,limit:by('limit').value}),controller.signal);
      if(token!==detailRequest||overview!==o)return;
      const meta={...(data.quality||{}),units:data.units,metric_windows:data.metric_windows};
      state.selection=range;setPoints(data.points,meta,o.pair);renderQuality(meta);
      const n=state.points.length;
      const sampled=meta.downsampled||meta.truncated||meta.limited||meta.chart_sampled||(finite(meta.events_native)&&Number(meta.events_native)>n);
      by('detail-status').textContent=timeStr(a)+' → '+timeStr(b)+' · '+display(n)+' points tick affichés'+(sampled?' · extrait échantillonné, zoomez pour affiner.':'.')+(meta.status==='partial'?' · couverture partielle.':'');
    }catch(e){
      if(token!==detailRequest||overview!==o||e.name==='AbortError')return;
      by('lab-empty').textContent='Détail indisponible. Choisissez une fenêtre plus courte ou une autre heure.';
      by('detail-status').textContent='Détail tick indisponible : '+e.message;
      renderQuality({status:'error',detail:e.message});
    }
    paintOverview();
  }
  function drawOverview(){
    const o=overview,canvas=by('overview-canvas');
    if(!o||!o.points.length&&by('overview-chart').hidden)return;
    const rect=canvas.getBoundingClientRect(),w=rect.width,h=rect.height;
    if(w<1||h<1)return;
    const dpr=Math.min(window.devicePixelRatio||1,2);
    if(canvas.width!==Math.round(w*dpr)||canvas.height!==Math.round(h*dpr)){canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr);}
    const c=canvas.getContext('2d');c.setTransform(dpr,0,0,dpr,0,0);c.clearRect(0,0,w,h);
    const L=64,R=15,T=9,B=25,W=Math.max(1,w-L-R),H=Math.max(1,h-T-B);
    o.plot={left:L,width:W};
    const tx=t=>L+W*(t-o.start)/(o.end-o.start);
    c.font='10px ui-monospace, monospace';c.fillStyle='#a6b2bc';c.strokeStyle='#27343f';
    if(o.points.length){
      let min=Math.min(...o.points.map(p=>Number(p.low))),max=Math.max(...o.points.map(p=>Number(p.high)));
      const pad=Math.max((max-min)*.08,Math.abs(max)*1e-6,1e-8);min-=pad;max+=pad;
      const ty=v=>T+H*(max-v)/(max-min);
      c.textAlign='right';
      for(let i=0;i<4;i++){const y=T+H*i/3;c.beginPath();c.moveTo(L,y);c.lineTo(w-R,y);c.stroke();c.fillText(axisNum.format(max-(max-min)*i/3),L-5,y+3);}
      c.save();c.beginPath();c.rect(L,T,W,H);c.clip();
      const bar=Math.max(1,Math.min(15,Math.abs(tx(o.start+o.interval*1000)-L)*.75));
      for(const p of o.points){
        const x=tx(Number(p.t)+o.interval*500),color=p.close>=p.open?'#72c98e':'#fa928c';
        c.strokeStyle=color;c.fillStyle=color;c.beginPath();c.moveTo(x,ty(p.high));c.lineTo(x,ty(p.low));c.stroke();
        c.fillRect(x-bar/2,Math.min(ty(p.open),ty(p.close)),bar,Math.max(1,Math.abs(ty(p.open)-ty(p.close))));
      }
      const selection=overviewDrag?{a:Math.min(overviewDrag.a,overviewDrag.b),b:Math.max(overviewDrag.a,overviewDrag.b)}:o.detail;
      if(selection){
        const a=tx(selection.a),b=tx(selection.b);
        c.fillStyle='#b9e58333';c.fillRect(a,T,Math.max(2,b-a),H);
        c.strokeStyle='#b9e583';c.strokeRect(a,T,Math.max(2,b-a),H);
      }
      if(!overviewDrag&&state.points.length&&(state.lo>0||state.hi<state.points.length-1)){
        const a=tx(state.points[state.lo].t),b=tx(state.points[state.hi].t);
        c.fillStyle='#b9e58366';c.fillRect(a,T,Math.max(2,b-a),H);
        c.strokeStyle='#b9e583';c.strokeRect(a,T,Math.max(2,b-a),H);
      }
      const focus=state.points[state.hover];
      if(focus&&!state.candleMode){const x=tx(focus.t);c.strokeStyle='#f3bb7a';c.setLineDash([4,3]);c.beginPath();c.moveTo(x,T);c.lineTo(x,T+H);c.stroke();c.setLineDash([]);}
      c.restore();
    }else c.fillText('Aucun chandelier indexé sur cette plage.',L,T+20);
    const format=new Intl.DateTimeFormat('fr-FR',{timeZone:'UTC',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
    c.fillStyle='#a6b2bc';
    for(let i=0;i<5;i++){const f=i/4;c.textAlign=i===0?'left':i===4?'right':'center';c.fillText(format.format(new Date(o.start+f*(o.end-o.start))),L+f*W,h-7);}
  }
  function overviewTime(e){
    const o=overview,r=by('overview-canvas').getBoundingClientRect();
    const f=Math.max(0,Math.min(1,(e.clientX-r.left-(o.plot?.left||64))/(o.plot?.width||Math.max(1,r.width-79))));
    return o.start+f*(o.end-o.start);
  }
  function selectAround(t){
    if(!overview)return;
    const width=Math.min(detailWidth(),overview.end-overview.start);
    const a=Math.max(overview.start,Math.min(overview.end-width,t-width/2));
    loadDetail(a,a+width);
  }
  const oc=by('overview-canvas');
  oc.addEventListener('pointerdown',e=>{
    if(!overview||e.button!==0)return;
    const t=overviewTime(e);
    if(e.pointerType==='touch'){selectAround(t);return;}
    overviewDrag={a:t,b:t,x:e.clientX};oc.setPointerCapture?.(e.pointerId);paintOverview();
  });
  oc.addEventListener('pointermove',e=>{if(overviewDrag){overviewDrag.b=overviewTime(e);paintOverview();}});
  oc.addEventListener('pointerup',e=>{
    if(!overviewDrag)return;
    const d=overviewDrag,t=overviewTime(e);overviewDrag=null;
    if(Math.abs(e.clientX-d.x)>12){
      const a=Math.min(d.a,t),b=Math.max(d.a,t);
      if(b-a<=3600000)loadDetail(a,b);else selectAround((a+b)/2);
    }else selectAround(t);
  });
  oc.addEventListener('pointercancel',()=>{overviewDrag=null;paintOverview();});
  oc.addEventListener('keydown',e=>{
    if(!overview?.detail||!['ArrowLeft','ArrowRight'].includes(e.key))return;
    e.preventDefault();selectAround((overview.detail.a+overview.detail.b)/2+(e.key==='ArrowRight'?1:-1)*detailWidth());
  });
  by('detail-full').addEventListener('click',()=>loadAllTrades());
  by('detail-go').addEventListener('click',()=>{const a=Date.parse(by('detail-start').value+'Z');if(Number.isFinite(a))loadDetail(a,a+detailWidth());});
  by('detail-minutes').addEventListener('change',()=>{if(overview?.detail)selectAround((overview.detail.a+overview.detail.b)/2);});
  by('detail-prev').addEventListener('click',()=>{if(overview?.detail)selectAround(overview.detail.a-detailWidth()/2);});
  by('detail-next').addEventListener('click',()=>{if(overview?.detail)selectAround(overview.detail.b+detailWidth()/2);});
  function fieldLabel(k) {
    const attr={tfi:'tfi_seconds',intensity:'intensity_seconds',volatility:'volatility_seconds'}[k];
    const lookback=state.quality?.metric_windows?.[attr];
    return labels[k][0]+(finite(lookback) ? ' ('+display(lookback)+' s)' : '');
  }
  function unit(k) {
    const custom=state.quality?.units?.[k];
    const u=labels[k][2];
    if(u==='devise cotée') return state.rangePair.split('/')[1]||u;
    if(u==='unité de base') return state.rangePair.split('/')[0]||u;
    const canonical={decimal_log:'log',basis_points:'pb',fraction:'ratio',decimal_realized_30s:'log',trades_per_second_300s:'trades/s',trades_per_second:'trades/s',seconds:'s'};
    return typeof custom==='string' ? canonical[custom] || custom : u;
  }
  const glossaryDialog=by('indicator-glossary');
  const glossaryEntries=new Map();
  for(const [key,[short,definition,example]] of Object.entries(glossary)){
    const entry=el('details',undefined,'lab-glossary-entry');
    const summary=el('summary',labels[key][0]);
    const eg=el('p');eg.append(el('strong','Exemple : '),document.createTextNode(example));
    entry.append(summary,el('p',definition),eg);
    by('indicator-glossary-list').append(entry);
    glossaryEntries.set(key,{entry,summary});
  }
  function openGlossary(key){
    for(const [field,{entry}] of glossaryEntries) entry.open=field===key;
    glossaryDialog.showModal();
    const selected=glossaryEntries.get(key);
    if(selected){
      selected.summary.focus({preventScroll:true});
      selected.entry.scrollIntoView({block:'nearest'});
    }else{
      by('glossary-close').focus();
      glossaryDialog.scrollTop=0;
    }
  }
  by('open-indicator-glossary').addEventListener('click',()=>openGlossary());
  by('glossary-close').addEventListener('click',()=>glossaryDialog.close());
  function metricHelp(k,place){
    const wrapper=el('span',undefined,'lab-metric-help');
    const button=el('button','?','lab-metric-help-button');
    const tip=el('span',glossary[k][0],'lab-indicator-tip');
    tip.id='indicator-tip-'+place+'-'+k;
    tip.setAttribute('role','tooltip');
    button.type='button';
    button.setAttribute('aria-label','Aide : '+fieldLabel(k));
    button.setAttribute('aria-describedby',tip.id);
    button.setAttribute('aria-haspopup','dialog');
    button.addEventListener('click',()=>openGlossary(k));
    wrapper.append(button,tip);
    return wrapper;
  }
  let inspectorPoint;
  function visibleVolume(){
    const split=volumeSeries.slice(0,2).filter(k=>state.fields.has(k));
    return split.length?split:volumeSeries.slice(2).filter(k=>state.fields.has(k));
  }
  function updateSeries(card) {
    const {id,canvas,empty}=card;
    const available=state.fields;
    const panelSeries=id==='price'?((state.candleMode||state.tradeSample)?['trade_price']:priceSeries):id==='volume'?visibleVolume():[id];
    const enabled=k=>available.has(k)&&!layout.off.includes(k);
    card.cols=panelSeries.filter(enabled);
    canvas.hidden=!card.cols.length;
    empty.hidden=!!card.cols.length;
    empty.textContent=panelSeries.some(k=>available.has(k))
      ? 'Toutes les séries sont masquées. Cliquez sur leur nom pour les réafficher.'
      : state.tradeSample?'Cet indicateur nécessite les ticks détaillés avec carnet.':'Aucune donnée pour ce panneau dans cet extrait.';
    for(const button of card.legend.querySelectorAll('[data-series]')){
      const k=button.dataset.series;
      button.setAttribute('aria-pressed',String(enabled(k)));
    }
  }
  function renderPanels() {
    const container=by('chart-panels');
    activeCards=layout.order.map(k=>panels.get(k));
    for(const card of cards) if(card.wrap.parentNode===container && !layout.order.includes(card.id)) card.wrap.remove();
    activeCards.forEach((card,j)=>{
      const {id,wrap,title,canvas,legend}=card;
      if(container.children[j]!==wrap) container.insertBefore(wrap,container.children[j]||null);
      title.textContent=panelTitle(id);
      canvas.setAttribute('aria-label',panelTitle(id)+' : flèches pour naviguer, plus ou moins pour zoomer');
      const price=id==='price', volume=id==='volume';
      const series=price?((state.candleMode||state.tradeSample)?['trade_price']:priceSeries):volume?visibleVolume():[id];
      const sig=series.join(',');
      const key=String(state.tradeSample)+String(state.candleMode)+String(state.candleStyle)+sig+series.map(k=>fieldLabel(k)+unit(k)).join('|')+series.map(k=>state.fields.has(k)?'1':'0').join('');
      if(legend.dataset.key!==key){
        legend.dataset.key=key;
        legend.replaceChildren(...series.map(k=>{
          const item=el('span',undefined,'lab-legend-item');
          const sw=el('i'); sw.style.backgroundColor=labels[k][1];sw.setAttribute('aria-hidden','true');
          const label=(state.candleMode&&k==='trade_price'?(state.candleStyle?'OHLC':'Clôture'):fieldLabel(k))+' · '+unit(k);
          if(price||volume){
            const button=el('button',undefined,'lab-series-toggle');
            button.type='button';
            button.dataset.series=k;
            button.disabled=!state.fields.has(k);
            if(button.disabled) button.title='Aucune donnée dans cet extrait';
            button.append(sw,document.createTextNode(label));
            button.addEventListener('click',()=>{
              const off=layout.off.includes(k);
              if(off) layout.off=layout.off.filter(v=>v!==k);
              else layout.off.push(k);
              saveLayout();
              updateSeries(card);
              sync();
            });
            item.append(button);
          }else item.append(sw,document.createTextNode(label));
          item.append(metricHelp(k,'legend-'+id));
          return item;
        }));
      }
      const up=wrap.querySelector('[data-move="-1"]'),down=wrap.querySelector('[data-move="1"]'),remove=wrap.querySelector('[data-remove]');
      up.disabled=j===0; down.disabled=j===activeCards.length-1;
      for(const [button,action] of [[up,'Monter'],[down,'Descendre'],[remove,'Retirer']]){
        button.setAttribute('aria-label',action+' : '+panelTitle(id));
        button.title=action+' ce panneau';
      }
      updateSeries(card);
    });
    by('no-panels').hidden=!!activeCards.length;
    const add=by('add-chart'), available=allPanels.filter(k=>!layout.order.includes(k));
    const prompt=option('',available.length?'Choisir…':'Tous les panneaux sont affichés');
    add.replaceChildren(prompt,...available.map(k=>{
      const hasData=k==='price'?priceSeries.some(x=>state.fields.has(x)):
        k==='volume'?volumeSeries.some(x=>state.fields.has(x)):state.fields.has(k);
      return option(k,panelTitle(k)+(hasData?'':' · sans données'));
    }));
    add.disabled=!available.length;
  }
  const coord=(p,j)=>state.axis==='time' ? p.t : state.native ? Number(p.i) : j+1;
  function xMap(v,w) {
    if(!state.points.length) return w/2;
    const a=coord(state.points[state.lo],state.lo),b=coord(state.points[state.hi],state.hi);
    return a===b ? w/2 : w*(v-a)/(b-a);
  }
  function nearest(f) {
    const ps=state.points; if (!ps.length) return null;
    const a=coord(ps[state.lo],state.lo), b=coord(ps[state.hi],state.hi);
    const target=a+Math.max(0,Math.min(1,f))*(b-a);
    let lo=state.lo,hi=state.hi;
    while(lo<hi){const m=(lo+hi)>>1;if(coord(ps[m],m)<target)lo=m+1;else hi=m;}
    if(lo>state.lo && Math.abs(coord(ps[lo-1],lo-1)-target)<=Math.abs(coord(ps[lo],lo)-target))--lo;
    return lo;
  }
  function isBreak(a,b) {
    if(!a || !b) return true;
    if(state.candleMode&&b.t-a.t>state.interval*1000)return true;
    if(a.segment !== b.segment && (a.segment!==undefined || b.segment!==undefined)) return true;
    return (a.segment==null || b.segment==null ||
      state.breaks.some(([start,end])=>a.t<end && b.t>=start));
  }
  function draw(card) {
    const canvas=card.canvas, rect=canvas.getBoundingClientRect();
    if(canvas.hidden || rect.width<1 || rect.height<1) return;
    const dpr=Math.min(window.devicePixelRatio || 1,2), w=rect.width, h=rect.height;
    const dx=Math.round(w*dpr),dy=Math.round(h*dpr);
    if(canvas.width!==dx || canvas.height!==dy){canvas.width=dx;canvas.height=dy;}
    const cx=canvas.getContext('2d'); if(!cx) return;
    cx.setTransform(dpr,0,0,dpr,0,0);
    cx.clearRect(0,0,w,h);
    const left=64, right=15, top=8, bottom=25, gW=Math.max(1,w-left-right),gH=Math.max(1,h-top-bottom);
    card.plot={left,width:gW};
    const array=state.points, visible=array.slice(state.lo,state.hi+1);
    let min=Infinity,max=-Infinity;
    for(const p of visible) for(const key of card.cols) if(finite(p[key])) {
      const v=Number(p[key]); if(v<min)min=v;if(v>max)max=v;
      if(state.candleMode&&state.candleStyle&&card.id==='price'&&finite(p.low)&&finite(p.high)){
        min=Math.min(min,p.low); max=Math.max(max,p.high);
      }
    }
    cx.font='10px ui-monospace, monospace';
    cx.fillStyle='#a6b2bc';cx.strokeStyle='#27343f';
    if(!Number.isFinite(min) || !Number.isFinite(max)){
      cx.fillText('Aucune observation dans ce zoom',left+8,top+22);return;
    }
    if(card.id==='volume') min=Math.min(0,min);
    if(max===min) {const eps= Math.max(Math.abs(min)*1e-5,1e-8); min-=eps; max+=eps;}
    const pad=(max-min)*.09; if(card.id!=='volume') min-=pad;max+=pad;
    const tx=(p,j)=>left+xMap(coord(p,j),gW);
    const ty=v=>top+gH*(max-v)/(max-min);
    cx.lineWidth=1;
    cx.textAlign='right';
    const decimals=Math.min(9,Math.max(0,Math.ceil(-Math.log10((max-min)/3))+1));
    const yNumber=new Intl.NumberFormat('fr-FR',{maximumFractionDigits:decimals});
    for(let i=0;i<4;i++){
      const y=top+gH*i/3, v=max+(min-max)*i/3;
      cx.beginPath();cx.moveTo(left,y);cx.lineTo(w-right,y);cx.stroke();
      cx.fillText(yNumber.format(v),left-6,y+3);
    }
    // Segment boundaries are explicit. Do not invent lines through sampled rows.
    cx.save();
    cx.beginPath();cx.rect(left,top-3,gW,gH+6);cx.clip();
    for(const key of card.cols){
      let prev=null, prevX=0, prevY=0;
      cx.strokeStyle=labels[key][1];cx.fillStyle=labels[key][1];cx.lineWidth=key==='mid'?1.5:1.15;
      const isTrade=key==='trade_price', isVolume=card.id==='volume';
      const barWidth=Math.max(1,Math.min(14,(gW/Math.max(1,visible.length))*.75));
      const sparse = [];
      cx.beginPath();
      visible.forEach((p,j)=>{
        if(!finite(p[key])) return;
        const x=tx(p,state.lo+j),y=ty(Number(p[key]));
        if(state.candleMode&&state.candleStyle&&isTrade&&finite(p.open)&&finite(p.high)&&finite(p.low)&&finite(p.close)){
          const color=p.close>=p.open?'#72c98e':'#fa928c';
          cx.beginPath();cx.strokeStyle=color;cx.fillStyle=color;
          cx.moveTo(x,ty(p.high));cx.lineTo(x,ty(p.low));cx.stroke();
          cx.fillRect(x-barWidth/2,Math.min(ty(p.open),ty(p.close)),barWidth,Math.max(1,Math.abs(ty(p.open)-ty(p.close))));
        }else if(isVolume){
          cx.globalAlpha=.72;
          const width=state.candleMode?barWidth/2:1.5;
          const bump=key==='sell_volume'?0:key==='buy_volume'?-width: -width/2;
          cx.fillRect(x+bump,Math.min(y,ty(0)),width,Math.abs(y-ty(0)));
        }else if((isTrade&&!state.candleMode) || !prev || isBreak(prev,p)){
          cx.moveTo(x-1,y);cx.lineTo(x+1.5,y);
        }else if(state.native && Number(p.i) > Number(prev.i)+1){
          sparse.push([prevX,prevY,x,y]);
          cx.moveTo(x-.7,y);cx.lineTo(x+1.5,y);
        }else{cx.moveTo(prevX,prevY);cx.lineTo(x,y);}
        prev=p;prevX=x;prevY=y;
      });
      if(!isVolume&&!(state.candleMode&&state.candleStyle&&isTrade))cx.stroke();cx.globalAlpha=1;
      if(sparse.length){
        cx.globalAlpha=.6;cx.setLineDash([2,3]);cx.beginPath();
        for(const [a,b,x,y] of sparse){cx.moveTo(a,b);cx.lineTo(x,y);}
        cx.stroke();cx.setLineDash([]);cx.globalAlpha=1;
      }
    }
    if(state.drag && state.drag.a!==state.drag.b){
      const x1=tx(array[state.drag.a],state.drag.a),x2=tx(array[state.drag.b],state.drag.b);
      cx.fillStyle='#b9e58333';cx.fillRect(Math.min(x1,x2),top,Math.abs(x1-x2),gH);
    }
    const focus=state.hover;
    if(focus!==null && focus>=state.lo && focus<=state.hi){
      const p=array[focus],x=tx(p,focus);
      cx.setLineDash([4,3]);cx.strokeStyle='#bad38b';cx.beginPath();cx.moveTo(x,top);cx.lineTo(x,top+gH);cx.stroke();cx.setLineDash([]);
      for(const key of card.cols) if(finite(p[key])){
        cx.fillStyle=labels[key][1];cx.beginPath();cx.arc(x,ty(Number(p[key])),3,0,Math.PI*2);cx.fill();
      }
    }
    cx.restore();
    cx.fillStyle='#a6b2bc';cx.textAlign='center';
    const a=coord(array[state.lo],state.lo), b=coord(array[state.hi],state.hi);
    const axisDate=v=>b-a>=86400000?new Intl.DateTimeFormat('fr-FR',{timeZone:'UTC',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(v)):miniUtc.format(new Date(v));
    if(a===b){
      cx.fillText(state.axis==='time'?axisDate(a):'#'+axisNum.format(a),left+gW/2,h-7);
    }else{
      const ticks=gW<330?3:5;
      for(let j=0;j<ticks;j++){
        const f=j/(ticks-1), v=a+(b-a)*f;
        cx.textAlign=j===0?'left':j===ticks-1?'right':'center';
        cx.fillText(state.axis==='time'?axisDate(v):'#'+number.format(Math.round(v)),left+gW*f,h-7);
      }
    }
  }
  function sync() {
    paintOverview();
    const ps=state.points;
    if(ps.length){
      const a=ps[state.lo],b=ps[state.hi];
      const suffix=state.axis==='event'&&!state.native?' · ordre reçu (ordinal absent)':'';
      by('view-range').textContent=state.rangePair+' · '+display(state.hi-state.lo+1)+' points · '+timeStr(a.t)+' → '+timeStr(b.t)+suffix;
    }else by('view-range').textContent='';
    by('zoom-out').disabled=!ps.length || (state.lo===0&&state.hi===ps.length-1);
    by('reset-view').disabled=by('zoom-out').disabled;
    by('zoom-in').disabled=state.hi-state.lo<1;
    const span=ps.length?ps[state.hi].t-ps[state.lo].t+(state.candleMode?state.interval*1000:1):0;
    by('reload-zoom').disabled=!ps.length;
    by('ticks-zoom').hidden=!state.candleMode;
    by('ticks-zoom').disabled=!ps.length||span>3600000;
    const p=ps[state.hover];
    by('point-meta').textContent=p
      ? timeStr(p.t)+' · '+(state.tradeSample?'transaction '+String(p.trade_id??''):state.candleMode?'chandelier':state.native?'#'+display(p.i):'reçu #'+display(state.hover+1))+
        (p.segment!==undefined && p.segment!==null ? ' · segment '+p.segment : '')+
        (p.kind ? ' · '+({trade:'transaction',quote:'cotation'}[p.kind] || p.kind) : '')
      : 'Survolez le graphique. Cliquez pour fixer un point et ouvrir l’aide de ses indicateurs.';
    by('clear-focus').hidden=!state.pinned;
    const metric=by('distribution-metric').value;
    const key=p && state.pinned && state.native && metric ? p.i+':'+metric+':'+by('distribution-window').value : '';
    if (key!==state.distributionKey || (!key && state.distributionController)) {
      clearDistribution();
      if(key) by('distribution-status').textContent='Ancre #'+display(p.i)+' · Cliquez sur Calculer pour examiner les observations précédentes.';
    }
    if(state.tradeSample) by('distribution-status').textContent='Échantillon de transactions indexées : chargez une fenêtre native pour les distributions causales.';
    else if(state.candleMode) by('distribution-status').textContent='Pour calculer une distribution native, zoomez puis chargez les ticks. Les chandeliers ne sont pas utilisés pour ce calcul.';
    const distributionUsable=!!(key&&state.selection);
    by('load-distribution').disabled=!distributionUsable;
    if(p!==inspectorPoint){
      inspectorPoint=p;
      const dl=by('point-fields');dl.replaceChildren();
      if(p){
        if(state.candleMode){
          for(const [k,name] of [['open','Ouverture'],['high','Plus haut'],['low','Plus bas'],['close','Clôture'],['trades','Transactions']]) addKV(dl,name,display(p[k]));
        }
        for(const k of Object.keys(labels)){
          if(!finite(p[k])||(state.candleMode&&k==='trade_price')) continue;
          const term=el('dt');
          term.append(metricHelp(k,'inspector'),document.createTextNode(' '+fieldLabel(k)));
          dl.append(term,el('dd',display(p[k])+' '+unit(k)));
        }
        if(!dl.children.length) addKV(dl,'Événement','Aucun champ affichable');
      }
    }
    if(!state.frame) state.frame=requestAnimationFrame(()=>{
      state.frame=0; activeCards.forEach(draw);
    });
  }
  function clearDistribution(){
    state.distributionController?.abort();
    state.distributionController=null;
    state.distributionKey='';
    state.distributionRequest++;
    by('distribution-content').hidden=true;
    by('distribution-status').textContent='Fixez un événement sur le graphique et choisissez un signal brut. Les événements futurs sont exclus.';
  }
  const svgEl=(tag,attrs,text)=>{
    const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
    for(const [k,v] of Object.entries(attrs)) node.setAttribute(k,String(v));
    if(text!==undefined) node.textContent=text;
    return node;
  };
  function renderDistribution(json,metric,event){
    const detail=by('distribution-stats'), svg=by('distribution-chart');
    detail.replaceChildren(); svg.replaceChildren();
    for(const [k,v] of [['Observations',json.count],['Moyenne',json.mean],['Écart-type',json.std],['Médiane',json.median],['Z-score',json.z_score],
      ['Rang empirique (%)',json.percentile],['Quantile 5 %',json.quantiles?.p05],['Quantile 95 %',json.quantiles?.p95],['Minimum',json.min],['Maximum',json.max]]){
      const box=el('div'); box.append(el('span',k,'sub'),el('strong',display(v))); detail.append(box);
    }
    const bins=Array.isArray(json.bins)?json.bins.filter(b=>finite(b.lo) && finite(b.hi) && finite(b.count)):[];
    const maxCount=Math.max(1,...bins.map(b=>Number(b.count)));
    const lo=bins.length?Math.min(...bins.map(b=>Number(b.lo))):0,hi=bins.length?Math.max(...bins.map(b=>Number(b.hi))):0;
    const L=44, B=142, W=703, H=120;
    const x=v=>hi===lo ? L+W/2 : L+W*(v-lo)/(hi-lo);
    for(let i=0;i<4;i++){
      const y=B-H*i/3;
      svg.append(svgEl('line',{x1:L,x2:L+W,y1:y,y2:y,stroke:'#27343f'}));
      svg.append(svgEl('text',{x:L-6,y:y+3,'text-anchor':'end',fill:'#a6b2bc','font-size':10}, axisNum.format(maxCount*i/3)));
    }
    for(const b of bins){
      const width=hi===lo?Math.min(120,W):Math.max(1,x(Number(b.hi))-x(Number(b.lo))-1.5);
      const h=H*Number(b.count)/maxCount;
      svg.append(svgEl('rect',{x:hi===lo?x(lo)-width/2:x(Number(b.lo)),y:B-h,width,height:h,fill:'#a8d779',rx:1.6}));
    }
    const here=json.current_value;
    if(finite(here) && bins.length){
      const tx=x(Math.max(lo,Math.min(hi,Number(here))));
      svg.append(svgEl('line',{x1:tx,x2:tx,y1:B-H,y2:B,stroke:'#f3bb7a','stroke-width':2,'stroke-dasharray':'4 3'}));
    }
    if(bins.length) for(let j=0;j<(hi===lo?1:5);j++){
      const f=hi===lo?.5:j/4, value=lo+(hi-lo)*f;
      svg.append(svgEl('text',{x:L+W*f,y:161,'text-anchor':j===0&&hi!==lo?'start':j===4?'end':'middle',fill:'#a6b2bc','font-size':10},axisNum.format(value)));
    }
    svg.toggleAttribute('hidden',!bins.length);
    const observed=finite(here) ? ' · valeur à l’ancre '+display(here)+' '+unit(metric)+
      (bins.length && (Number(here)<lo || Number(here)>hi) ? ' (hors distribution)' : '') : '';
    by('distribution-status').textContent=fieldLabel(metric)+' · strictement avant #'+display(event)+
      (json.segment!==undefined ? ' · segment '+json.segment : '')+
      (json.native_stream ? ' · flux '+({trade:'transactions',quote:'cotations',all:'événements'}[json.native_stream] || json.native_stream) : '')+observed+
      (!bins.length ? ' · aucune observation dans cette fenêtre.' : '.');
    by('distribution-content').hidden=false;
  }
  async function distribution(){
    const pt=state.points[state.hover], metric=by('distribution-metric').value, window=by('distribution-window').value;
    if(!pt || !state.pinned || !state.native || !metric || !state.selection) return;
    clearDistribution();
    const controller=new AbortController(), id=++state.distributionRequest;
    state.distributionController=controller;
    state.distributionKey=pt.i+':'+metric+':'+window;
    by('distribution-status').textContent='Calcul sur les événements précédents…';
    const params=new URLSearchParams({...state.selection,metric,event:String(pt.i),window});
    try{
      const data=await get('/api/research-lab/distribution?'+params,controller.signal);
      if(id!==state.distributionRequest) return;
      if(data.past_only!==true || Number(data.anchor_i)!==Number(pt.i)) throw new Error('ancre causale non confirmée');
      renderDistribution(data,metric,pt.i);
    }catch(e){
      if(id===state.distributionRequest && e.name!=='AbortError') by('distribution-status').textContent='Distribution indisponible : '+e.message;
    }finally{
      if(id===state.distributionRequest) state.distributionController=null;
    }
  }
  function zoom(a,b) {
    const end=state.points.length-1;
    if(end<0) return;
    state.lo=Math.min(end,Math.max(0,Math.floor(Math.min(a,b))));
    state.hi=Math.min(end,Math.max(state.lo,Math.ceil(Math.max(a,b))));
    if(state.hover!==null && (state.hover<state.lo || state.hover>state.hi)){
      state.hover=null;state.pinned=false;
    }
    sync();
  }
  function scale(f) {
    const n=state.points.length;
    if(!n)return;
    const count=state.hi-state.lo+1;
    const target=Math.max(1,Math.min(n,f<1?Math.floor(count*f):Math.ceil(count*f)));
    if(target===count)return;
    const pivot=state.hover??(state.lo+state.hi)/2;
    const left=Math.max(0,Math.min(n-target,Math.round(pivot-(target-1)/2)));
    zoom(left,left+target-1);
  }
  function byPointer(card,e) {
    const rect=card.canvas.getBoundingClientRect();
    return nearest((e.clientX-rect.left-(card.plot?.left || 64))/(card.plot?.width || Math.max(1,rect.width-79)));
  }
  for(const card of cards){
    const c=card.canvas;
    for(const button of card.wrap.querySelectorAll('[data-move]')){
      button.addEventListener('click',()=>{
        const j=layout.order.indexOf(card.id),to=j+Number(button.dataset.move);
        if(j<0||to<0||to>=layout.order.length) return;
        [layout.order[j],layout.order[to]]=[layout.order[to],layout.order[j]];
        changeLayout(panelTitle(card.id)+' déplacé en position '+(to+1)+'.',()=>
          button.disabled?card.wrap.querySelector('[data-move]:not([disabled])'):button);
      });
    }
    card.wrap.querySelector('[data-remove]').addEventListener('click',()=>{
      layout.order=layout.order.filter(k=>k!==card.id);
      changeLayout(panelTitle(card.id)+' retiré.');
    });
    c.addEventListener('pointermove',e=>{
      const idx=byPointer(card,e);
      if(state.drag){state.drag.b=idx;state.hover=idx;sync();}
      else if(!state.pinned && idx!==state.hover){state.hover=idx;sync();}
    });
    c.addEventListener('pointerleave',()=>{if(!state.pinned&&!state.drag){state.hover=null;sync();}});
    c.addEventListener('pointerdown',e=>{
      if(e.button!==0 || !state.points.length)return;
      const i=byPointer(card,e);
      if(e.pointerType==='touch'){state.hover=i;state.pinned=true;sync();return;}
      state.drag={a:i,b:i,x:e.clientX};
      c.setPointerCapture?.(e.pointerId);
      sync();
    });
    c.addEventListener('pointerup',e=>{
      if(!state.drag)return;
      const drag=state.drag,i=byPointer(card,e);state.drag=null;
      if(Math.abs(e.clientX-drag.x)>12 && drag.a!==i) zoom(drag.a,i);
      else{state.hover=i;state.pinned=true;sync();}
    });
    c.addEventListener('pointercancel',()=>{state.drag=null;sync();});
    c.addEventListener('keydown',e=>{
      if(e.key==='Escape'){state.pinned=false;state.hover=null;}
      else if(e.key==='ArrowLeft'||e.key==='ArrowRight'){
        state.hover=Math.max(state.lo,Math.min(state.hi,(state.hover??state.lo)+(e.key==='ArrowRight'?1:-1)));
        state.pinned=true;
      }else if(e.key==='+'||e.key==='=') scale(.5);
      else if(e.key==='-') scale(2);
      else if(e.key==='Home') zoom(0,state.points.length-1);
      else return;
      e.preventDefault();sync();
    });
  }
  for(const b of document.querySelectorAll('[data-axis]')){
    b.addEventListener('click',()=>{
      state.axis=b.dataset.axis;
      document.querySelectorAll('[data-axis]').forEach(x=>x.setAttribute('aria-pressed',String(x===b)));
      sync();
    });
  }
  function setRange(a,b){
    by('start').value=new Date(a).toISOString().slice(0,19);
    by('end').value=new Date(b).toISOString().slice(0,19);
  }
  by('full-range').addEventListener('click',()=>{
    const s=sources(),a=epoch(s?.start),b=epoch(s?.end);
    if(!Number.isFinite(a)||!Number.isFinite(b))return;
    setRange(a,b);load();
  });
  function reloadZoom(ticks=false){
    if(!state.points.length||!state.selection)return;
    const a=state.points[state.lo].t, b=Math.min(Date.parse(state.selection.end),
      state.points[state.hi].t+(state.candleMode?state.interval*1000:1000));
    if(a>=b)return;
    if(overview){if(b-a>3600000)loadAllTrades(a,b);else loadDetail(a,b);return;}
    setRange(Math.floor(a/1000)*1000,Math.ceil(b/1000)*1000);
    by('view-mode').value=ticks||state.tradeSample?'ticks':(by('view-mode').value==='line'?'line':'auto');
    if(!ticks)by('candle-interval').value='auto';
    load();
  }
  by('reload-zoom').addEventListener('click',()=>reloadZoom());
  by('ticks-zoom').addEventListener('click',()=>reloadZoom(true));
  by('query').addEventListener('submit',e=>{e.preventDefault();load();});
  by('source').addEventListener('change',()=>selectPairs());
  by('pair').addEventListener('change',()=>{defaultRange();refreshDays();});
  by('add-chart').addEventListener('change',e=>{
    const id=e.target.value;
    if(!panels.has(id)||layout.order.includes(id)) return;
    layout.order.push(id);
    changeLayout(panelTitle(id)+' ajouté.',()=>by('add-chart').disabled?panels.get(id).wrap.querySelector('[data-remove]'):null);
  });
  by('reset-layout').addEventListener('click',()=>{
    layout=defaults();
    changeLayout('Affichage par défaut rétabli.',()=>by('reset-layout'));
  });
  by('refresh-inventory').addEventListener('click',()=>inventory());
  by('zoom-in').addEventListener('click',()=>scale(.5));
  by('zoom-out').addEventListener('click',()=>scale(2));
  by('reset-view').addEventListener('click',()=>zoom(0,state.points.length-1));
  by('clear-focus').addEventListener('click',()=>{state.pinned=false;state.hover=null;sync();});
  by('distribution-window').addEventListener('change',sync);
  by('distribution-metric').addEventListener('change',sync);
  by('coverage-day').addEventListener('change',()=>{dayRequest++;by('audit-day').disabled=false;by('day-summary').textContent='Inventaire des segments archivés.';});
  by('audit-day').addEventListener('click',dayAudit);
  by('load-distribution').addEventListener('click',distribution);
  if('ResizeObserver' in window){
    const ro=new ResizeObserver(()=>sync());
    cards.forEach(c=>ro.observe(c.canvas));ro.observe(oc);
  } else window.addEventListener('resize',()=>sync());
  inventory(true);
})();
