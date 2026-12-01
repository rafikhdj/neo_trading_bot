> Document historique des phases 1–2. Pour l’architecture et les commandes actuelles, voir [la migration complète](migration.md). Le code ancien reste dans Git.

# Architecture cible et migration progressive

## Ce qui existe dans cette PR

`Parquet OHLCV Neo → validation et sélection explicite → Bar/QuoteTick natifs
→ BacktestEngine CASH → MovingAveragePOC → RiskEngine et SimulatedExchange
→ rapports natifs + comparison.json`.

La couche `nautilus_poc/` contient seulement conversion, callbacks de la MA,
comparaison et CLI. Aucun nouveau gestionnaire d'ordres, broker générique,
portefeuille simulé ou ordonnanceur maison. Le calcul de métriques communes
et le relevé d'equity servent à comparer les conventions ; les soldes et
exécutions viennent du moteur natif. L'ancien moteur est appelé séparément
sur les mêmes données, jamais utilisé pour remplir les ordres Nautilus.

Les bars sont disponibles à leur clôture. Les quotes synthétiques au prochain
open imposent la même hypothèse d'exécution que Neo : clôture de la bougie
précédente traitée avant l'open suivant à timestamp égal. L'ordre est garanti
par le tri stable de `add_data` dans la version figée et couvert par tests.
Les fills viennent de la simulation native, jamais d'un remplissage manuel.

## Cible après validation, sans implémentation anticipée

Conserver les stratégies et le dashboard ; adopter les objets instruments,
comptes, positions, événements et rapports Nautilus comme formats centraux.
Utiliser ses adaptateurs par venue plutôt qu'une abstraction multi-brokers
Neo supplémentaire. Chaque stratégie portée doit exprimer explicitement
ses actifs, cadence et paramètres : les stratégies implicitement 5 minutes
ne deviennent pas multi-actifs par un simple changement de configuration.

### Validation de la phase 2 par le propriétaire

Examiner la comparaison, surtout l'arrondi monétaire pour le petit capital.
Décider de la convention de simulation des frais EUR avant d'accepter un
remplacement général. Conserver les deux moteurs tant que cette décision,
la précision des instruments et des cas de référence supplémentaires ne
sont pas validés. Aucun résultat de performance ne constitue une validation
de la stratégie ou une autorisation live.

### Phase 3 : données publiques et paper natif — validation requise

Utiliser le client de données Kraken et le
[SandboxExecutionClient natif](https://github.com/nautechsystems/nautilus_trader/blob/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/nautilus_trader/adapters/sandbox/execution.py)
dans le même node, avec compte CASH et fonds virtuels. Ne pas enregistrer de
factory d'exécution Kraken réelle. Public data sans clé quand le canal le
permet ; pas de L3 authentifié nécessaire au MVP. Aucune connexion ouverte
par la présente PR.

Le futur flux réel ne dispose pas des quotes synthétiques exactes de l'open.
Il faudra tester latence des bars, premier prix disponible après décision,
agrégation native des trades si retenue, instrument provider avec vrais
ticks/minimums, ordres/fills et limites. Pas de promesse de P&L identique
entre OHLCV et marché réel.

Critères avant remplacement du paper : signaux de bougies clôturées,
absence de doublons et de rattrapage après interruption, fonds/positions
cohérents, incidents persistants, pause obligatoire au redémarrage ou
changement de code, récupération après crash et divergence bloquante.
Tester la persistance effective du sandbox/cache : repartir silencieusement
des fonds initiaux est interdit si cela perd un portefeuille existant.

### Phase 4 : dashboard — validation requise

Ajouter une lecture limitée des sorties natives au serveur existant ;
`Strategy Lab`, `Paper Trading` et `Live Trading` afficheront uniquement
des expériences et états réellement disponibles, avec moteur et conventions
de métriques identifiés. Ne pas déduire « live » d'un simple backtest.

Réutiliser les rapports DataFrame et les outils natifs de visualisation
(extra Plotly) avant d'ajouter une bibliothèque. Prévoir actif/timeframe,
recherche et filtres compacts, OHLCV, indicateurs, marqueurs d'exécution,
equity/drawdown, volatilité réalisée, ordres et positions, explication
mathématique et historique d'expériences. Chaque métrique doit annoncer
sa fréquence et sa formule. Aucun nouveau frontend dans cette PR.

### Live et Interactive Brokers : étapes ultérieures distinctes

Faire d'abord accepter sandbox et réconciliation. Ensuite seulement examiner
l'adaptateur Kraken d'exécution, activation manuelle désactivée par défaut,
permissions dédiées, journal natif, statuts incertains, reprise et politiques
de risque encore nécessaires. Ne jamais exploiter simultanément notre
ancien exécuteur et le natif sur un même compte. Aucun accès de trading réel
n'est autorisé par cette migration.

L'[adaptateur IB officiel](https://github.com/nautechsystems/nautilus_trader/blob/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/docs/integrations/ib.md)
est une piste future : extra `ib`, TWS/IB Gateway, abonnements et permissions,
contraintes de sessions, UTC et pacing propres à IB. Il n'est ni installé,
ni connecté, ni testé ici. La cible multi-actifs découle des instruments
et adaptateurs natifs, pas d'un moteur multi-exchange supplémentaire.
