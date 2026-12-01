const params=new URLSearchParams(location.search),name=params.get('name');
(async()=>{try{
 const state=await getJSON('/api/results'),row=state.strategies[name];
 if(row)$('#definition').innerHTML=strategyOverview(row);
 const id=params.get('experiment');
 const experiment=id||row?.result?.id;
 const result=experiment?await getJSON('/api/experiment?id='+encodeURIComponent(experiment)):null;
 if(!result){$('#detail').textContent='Aucun résultat natif. Configurer une expérience dans Strategy Lab.';return}
 $('#context').textContent='Expérience '+result.id+' · NautilusTrader · '+JSON.stringify(result.config.engine?.strategies?.map(s=>s.config));
 await showExperiment($('#detail'),result);
}catch(e){$('#detail').textContent=e.message}})();
