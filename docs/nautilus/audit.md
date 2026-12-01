> Document historique des phases 1–2. Pour l’architecture et les commandes actuelles, voir [la migration complète](migration.md). Le code ancien reste dans Git.

# Audit de migration

Audit finalisé le 1er décembre 2026, base Neo `19fa5c3` sur `main`. Le code
Python suivi par Git, tests, configuration, données publiques et documentation
ont été inventoriés et inspectés. `.env`, journaux de compte et états privés
ne font pas partie de cette inspection. La PR dashboard #6 est indépendante,
encore ouverte à la date de l'audit ; elle n'est pas embarquée ici.

## Sort des composants Neo

- **`strategies/` : conserver.** Douze fonctions de signaux LONG/FLAT,
  sans accès broker. MA, RSI et momentum paramétrables ; plusieurs autres
  stratégies dépendent implicitement de bougies 5 minutes. Porter leur
  événementiel progressivement, sans modifier les règles quantitatives.
  Le POC appelle directement `strategies.moving_average.strategy`.
- **`data/kraken.py`, `data/history.py` et `market_data/` : conserver pour
  la transition.** Collecte publique REST, suppression de la bougie courante,
  historique Trades reconstruit en OHLCV, stockage Parquet. Les caches sont
  utiles ; l'ingestion et l'identification des instruments pourront ensuite
  passer à l'adaptateur et au catalogue Nautilus. Pas d'interpolation des
  trous. Le snapshot des règles n'est ni historique ni une description
  complète de l'instrument.
- **`backtest/engine.py` : remplacer après validation.** Exécution au prochain
  open, dimensionnement fractionnel frais compris, arrondi de quantité,
  minimums et portefeuille flottant sont actuellement faits maison.
  Nautilus prend en charge les événements, ordres, positions, comptes et
  simulation. Garder l'ancien moteur comme oracle pendant la migration.
- **`backtest/experiment.py`, `report.py`, `validation.py`, `metrics.py` :
  conserver la politique de recherche, remplacer les calculs redondants
  progressivement.** L'expérience individuelle structurée et les seuils
  backtest/hors-échantillon restent utiles aux futurs agents. Identifier
  explicitement les conventions de métriques ; ne pas substituer un Sharpe
  natif de définition différente. Les 10 erreurs historiques de validation
  des equity non finies/négatives restent à traiter séparément.
- **`paper_trading/engine.py`, `manager.py`, CLI : remplacer plus tard par
  le sandbox natif.** Préserver les exigences vérifiées : démarrage en pause,
  incidents persistants, état indépendant, absence de rattrapage des signaux
  et arrêt si code modifié. Les JSON existants sont des archives, pas une
  preuve de positions dans Nautilus. Ne pas lancer deux moteurs pour une
  même stratégie pendant la bascule.
- **`live_trading/` : conserver intégralement aujourd'hui.** Client de trading
  distinct du read-only, journal SQLite, intentions durables, statuts
  incertains, réconciliation et limites de risque ne sont pas à supprimer
  avant d'avoir validé les équivalents natifs avec l'adaptateur Kraken.
  Ensuite, éviter deux journaux concurrents faisant autorité sur les mêmes
  ordres. La vérification privée réelle de l'issue #3 reste une étape
  distincte ; le POC n'établit aucune connexion authentifiée.
- **`data/kraken_private.py` et diagnostic read-only : conserver.** Utiles
  pour un contrôle indépendant et leurs protections de consultation.
  Aucun affaiblissement des permissions ou changement de credentials.
- **`dashboard/` : conserver.** Serveur local, assets sombres et API existantes
  `/api/results`, `/api/paper`, `/api/run`, actions paper. Ajouter plus tard
  une lecture des rapports natifs avec provenance et conventions visibles,
  sans refaire le frontend. Aucune modification du dashboard dans cette PR.
- **`test/` et documentation : conserver.** Réutiliser les scénarios métiers
  pour accepter chaque remplacement. Déprécier seulement après parité
  vérifiée : boucles d'exécution maison, portfolio paper, transport de
  trading Kraken et calculs de rapports devenus strictement redondants.
  Aucun composant n'est supprimé dans cette première étape.

## Fonctions natives et limites à garder en tête

Le [code du BacktestEngine sélectionné](https://github.com/nautechsystems/nautilus_trader/blob/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/nautilus_trader/backtest/engine.pyx)
fournit événements ordonnés, venues simulées, comptes CASH/MARGIN,
instruments, données bars/ticks/carnets, modèles de frais et fills,
cache d'ordres/positions et résultats d'analyse. Nous utilisons son API
Python Cython explicite, effectivement testée avec le wheel 1.231.0 ; ne pas
recopier sans vérification les nouveaux imports racine des exemples v2.
Le POC configure CASH, NETTING, sans emprunt et sans exécution intrabar.

Le [catalogue](https://github.com/nautechsystems/nautilus_trader/tree/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/nautilus_trader/persistence)
et les wranglers couvrent la persistance native et la conversion des données.
Les adaptateurs fournissent instrument providers, historique et flux de
marché ; leurs capacités et quotas dépendent du broker. Les historiques
de carnets manquants ne sont pas reconstruits par le framework.

Le [sandbox](https://github.com/nautechsystems/nautilus_trader/blob/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/nautilus_trader/adapters/sandbox/execution.py)
utilise la simulation native avec des données temps réel : c'est la piste
retenue pour le paper futur, sans réécrire un moteur. Sa configuration
par défaut est MARGIN ; il faudra imposer CASH. Sa présence ne garantit
pas une reprise persistante identique à nos JSON après crash.

Le [RiskEngine](https://github.com/nautechsystems/nautilus_trader/blob/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/nautilus_trader/risk/engine.pyx)
vérifie notamment précision, minimums, notional, solde cash, fréquence de
soumission/modification et états d'arrêt/réduction. Le bypass est désactivé.
Nos limites de capital, perte journalière, drawdown, fraîcheur et kill switch
ne doivent pas être supposées présentes à l'identique : les rattacher plus
tard aux contrôles natifs avec de petites politiques explicites. Le POC
conserve la garde exacte de notional Neo avant arrondi EUR et teste aussi
un refus émis par le RiskEngine natif.

Les [rapports Trader](https://github.com/nautechsystems/nautilus_trader/blob/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/nautilus_trader/trading/trader.py)
couvrent ordres, fills, positions et comptes en DataFrames. L'analyseur
fournit P&L et statistiques. Son [traitement des rendements](https://github.com/nautechsystems/nautilus_trader/blob/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/nautilus_trader/analysis/analyzer.py)
ne calcule pas un portefeuille multi-devises EUR/BTC en mark-to-market
comme notre courbe : il retombe ici sur les rendements de positions.
Le Sharpe natif 252 jours est donc conservé séparément. L'extra officiel
`visualization` apporte des outils Plotly/tearsheets ; pas besoin de créer
une bibliothèque de graphiques dans ce POC.

## Connecteur Kraken : limites vérifiées dans la documentation

Selon le [guide Kraken versionné](https://github.com/nautechsystems/nautilus_trader/blob/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/docs/integrations/kraken.md) :

- Spot et Futures, un type de produit par client ; identifiant normalisé
  `BTC/EUR.KRAKEN` plutôt que le symbole REST `XBTEUR`.
- Pas de démo/testnet Spot ; la démo Futures ne valide pas notre spot.
- Les bars Spot externes clôturés attendent un message du prochain intervalle,
  avec latence documentée ; envisager l'agrégation native des trades en phase 3.
- Pas d'order lists/OCO/brackets natifs du connecteur, malgré les capacités
  générales du framework ; les ordres conditionnels sont distincts.
- Les ordres MARKET Kraken n'acceptent pas de time-in-force ; le MARKET IOC
  du POC est une convention du simulateur, pas un modèle à envoyer au broker.
- L'annulation globale Spot peut toucher tous les symboles ; ne pas
  la réutiliser aveuglément avec plusieurs stratégies.
- Positions du wallet spot optionnelles, filtre de devise USDT par défaut :
  sélectionner EUR explicitement lors d'une future intégration.
- Quotas et réconciliation restent contraints par le compte ; une réponse
  incertaine exige réconciliation, jamais un renvoi aveugle.

Ces capacités sont documentaires, pas une certification pratique : cette PR
teste la venue Kraken **simulée**, pas l'adaptateur de production.

## Compatibilité et licences

Les [métadonnées officielles](https://github.com/nautechsystems/nautilus_trader/blob/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/pyproject.toml)
déclarent CPython `>=3.12,<3.15`, LGPL-3.0-or-later et statut Beta.
Une version publiée sans suffixe rc ne signifie donc pas « certifiée ».
Le projet historique annonce Python 3.10+ : son environnement reste séparé.
Nautilus impose notamment pandas >=2.3.3 et pyarrow >=25.0.0, avec composants
binaires Rust/Cython/PyO3. L'installation wheel ne nécessite pas de compiler
Rust ; une compilation source sur une plateforme non couverte est hors POC.

Les dépendances résolues sont figées dans le lock, et `pip check` vérifie
leurs contraintes. Le test natif sur Mac ARM64 est concluant. Python 3.12,
3.13, Linux, Windows et Mac Intel ne sont pas validés localement. Les
distributions de cette release sont référencées dans le guide d'installation.

La [licence Nautilus](https://github.com/nautechsystems/nautilus_trader/blob/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/LICENSE)
est LGPLv3 avec les termes GPL incorporés. Le POC utilise la dépendance sans
la modifier ni recopier ses sources. Une redistribution doit préserver les
notices et examiner les obligations applicables, y compris les composants
embarqués. Aucune licence racine n'est actuellement suivie dans Neo : le
caractère public du repository ne lui attribue pas automatiquement une
licence. Rien dans cette PR ne choisit une nouvelle licence pour Neo.

## Outils officiels pour la recherche et les futurs agents

Réutiliser les API Python du moteur, `BacktestNode` pour les séries de runs,
`ParquetDataCatalog`, rapports DataFrame, exemples de stratégies/indicateurs,
Rust crates si nécessaire, et éventuellement images Docker/Jupyter officielles
référencées dans le [README du tag](https://github.com/nautechsystems/nautilus_trader/blob/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/README.md).
Le JSON de comparaison constitue déjà une sortie exploitable par un outil
de recherche ; cela ne justifie aucun framework d'agents maintenant.

La recherche dans ce tag n'a identifié ni serveur MCP, ni `SKILL.md`, ni SDK
officiel dédié aux agents IA. Ce constat est limité à la version auditée,
pas une affirmation d'absence universelle. Aucun outil tiers n'est présenté
comme officiel et aucun agent n'est développé ici.
