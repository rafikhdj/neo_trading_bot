/* Mathematical notes and accessible menus from PR 6. */
function strategyOverview(row){
 const d=row.definition,n=d?.notes;
 return `<section class="panel"><div class="section-title"><h2>La stratégie</h2><span class="badge">${esc(n?.cadence||'Documentation à vérifier')}</span></div>
 <p>${esc(d?.description||row.description||'Description non disponible pour cette version.')}</p>
 ${n?`<div class="logic-grid"><div><h3>Entrée LONG</h3><p>${esc(n.entry)}</p></div><div><h3>Sortie / FLAT</h3><p>${esc(n.exit)}</p></div></div><h3>Formules</h3><div class="formulas">${n.formulas.map(f=>`<code>${esc(f)}</code>`).join('')}</div><p class="sub">C : clôture · H/L : plus haut / plus bas · V : volume · indices sur bougies entièrement connues.</p>`:'<p class="notice">Documentation mathématique non validée pour cette version du code. Aucune formule déduite ou inventée.</p>'}
 <h3>Paramètres de la version actuelle</h3><dl class="parameters">${Object.entries({...d?.constants,...d?.defaults}).map(([k,v])=>`<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('')||'<p class="sub">Aucun paramètre numérique exposé.</p>'}</dl><p class="sub">Valeurs par défaut du code actuel, non éditables ici. Elles ne remplacent pas la configuration enregistrée d’un portefeuille paper ou d’un journal live.</p>
 <h3>Limites</h3><p>${esc(n?.limits||'Consulter et vérifier la version actuelle du module.')}</p><p class="sub">Signaux sur clôtures. Exécution, frais, liquidité et ordres gérés par les modèles natifs sélectionnés ; un backtest OHLCV ne constitue pas un carnet réel. Les résultats passés ne garantissent aucune performance.</p></section>`;
}
function wireMenus(){
 document.querySelectorAll('.context-menu').forEach(menu=>{
  menu.addEventListener('toggle',()=>{if(menu.open){document.querySelectorAll('.context-menu').forEach(other=>{if(other!==menu)other.open=false});menu.classList.remove('menu-below');if(menu.querySelector('.menu-items').getBoundingClientRect().top<8)menu.classList.add('menu-below')}});
  menu.addEventListener('keydown',event=>{if(event.key==='Escape'){menu.open=false;menu.querySelector('summary').focus()}});
 });
}
