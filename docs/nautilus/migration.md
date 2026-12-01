> Recherche : [audit, historique des expériences, contrôles de données et ZIP](../research/backtest_reliability.md). Les nouveaux backtests bloquent les données manquantes par défaut ; `--allow-gaps` est une dérogation enregistrée.

# Neo Trading Bot — moteur NautilusTrader

Les chemins actifs utilisent **NautilusTrader 1.231.0** : catalogue,
backtests, sandbox, connecteur Kraken, ordres, positions, comptes et rapports.
Les anciens moteurs, simulateur d'exchange, journal SQLite d'exécution,
collecteurs REST et POC exécutable ont été retirés. Leur historique reste dans
Git ; les [résultats du POC](comparison.md) sont conservés comme référence.

## Architecture et composants

- `trading/data.py` : client HTTP public Kraken natif, conversion Parquet,
  contrôle d'intégrité et `ParquetDataCatalog`.
- `trading/backtesting.py` : configurations natives et `BacktestNode`.
  Le petit `CatalogNode` utilise le hook natif `load_catalog` pour sélectionner
  la dernière définition de chaque instrument ; sans ce filtrage, un ancien
  snapshot peut remplacer les nouveaux minimums/taux dans le moteur.
- `trading/strategy.py` : adaptateur `Strategy` des douze fonctions inchangées.
  `-1` ferme une position LONG ; il n'ouvre jamais automatiquement un SHORT.
- `trading/runtime.py` : `TradingNode`, client de données Kraken natif,
  `SandboxExecutionClient` pour le paper ou client d'exécution Kraken natif
  pour le live. Aucun calcul maison de fills, positions ou soldes.
- `trading/sessions.py` : lancement et supervision de processus, pas un moteur
  de trading. Une session paper par configuration, avec un cache natif isolé.
- `trading/reporting.py` : rapports natifs, Tearsheet, observations en lecture
  des comptes pour les graphiques. Les observations ne modifient aucun compte.
- `dashboard/` : interface sombre de la PR #6 réutilisée et adaptée.

Les fichiers JSON de session sont configuration, commandes et projections de
supervision. **Le cache Redis natif fait autorité** sur les ordres/comptes/positions,
et Kraken fait autorité en live. Aucun portefeuille JSON ou journal d'ordres
SQLite n'est maintenu en parallèle.

## Installation sur le Mac testé

CPython **3.12 à 3.14** ; test effectif : Python 3.14.0, macOS 26.5.2 ARM64.
Cette publication de Nautilus fournit des wheels macOS 26+ ARM64, pas de wheel
Mac Intel identifié. Voir [les distributions officielles](https://pypi.org/project/nautilus_trader/1.231.0/#files).
Le package est une publication sans suffixe rc ; son classificateur reste Beta.

Depuis la racine du repository :

```sh
NEO_ENV="$HOME/.local/share/neo_trading_bot/nautilus-1.231"
python3.14 -m venv "$NEO_ENV"
"$NEO_ENV/bin/python" -m pip install --only-binary=:all: -r requirements-lock.txt
source "$NEO_ENV/bin/activate"
python -m pip check
```

Nautilus devient une dépendance principale. Les anciens fichiers
`requirements-nautilus*.txt` sont des alias de compatibilité. Pandas 2.3.3 et
NumPy 2.3.5 sont figés pour le wrangler Cython testé ; pandas 3.1.2 produisait
des buffers non modifiables incompatibles. Le lock est celui de l'environnement
testé, sans garantie multiplateforme ni hashes de distributions.

Pour les sessions paper/live, installer Redis (version testée : 8.12.0) :

```sh
brew install redis
NEO_REDIS_DIR="$HOME/.local/share/neo_trading_bot/redis"
mkdir -p "$NEO_REDIS_DIR"
redis-server --bind 127.0.0.1 --port 6379 --dir "$NEO_REDIS_DIR" \
  --appendonly yes --appendfsync always --save ''
```

Ce processus reste dans son terminal. L'application vérifie les écritures et
la configuration AOF ; elle refuse le trading si la persistance est indisponible.
Ne pas lancer deux Redis/superviseurs indépendants sur un même compte live.
Le backtesting n'a pas besoin de Redis.

## Market data et conservation des historiques

```sh
python -m trading market-data instruments --pairs XBTEUR ETHEUR
python -m trading market-data inventory
python -m trading market-data import --instrument BTC/EUR.KRAKEN \
  --minutes 5 --input market_data/kraken/XBTEUR_5m.parquet
python -m trading market-data fetch --instrument ETH/EUR.KRAKEN \
  --minutes 5 --start 2026-12-01T12:00:00Z --end 2026-12-01T14:00:00Z
```

Sans `--pairs`, la découverte charge les paires spot ; actifs tokenisés et
autres produits ne sont pas intégrés dans cette première application. Le
symbole REST sert seulement à la découverte ; les sélections utilisent ensuite
les identifiants natifs du catalogue. BTC/EUR n'est pas imposé par le moteur.

Le client public reçoit des credentials explicitement vides. Aucun `.env`
n'est chargé et les credentials ambiants ne sont pas utilisés. Les minimums
de montant et paliers de marge, absents de l'instrument fourni par ce connecteur,
sont complétés depuis le seul endpoint public `AssetPairs` via `requests`.
Il ne s'agit pas d'un second collecteur OHLCV ou client d'exécution.

Kraken Spot OHLC ne donne que l'historique récent limité à environ 720 bars.
`fetch` annonce les bornes réellement reçues et `complete=false` si la période
n'est pas couverte. Il ne prétend pas télécharger des années d'historique.
Les anciens Parquet sont importables ; doublons/chevauchements, valeurs non
finies et timestamps hors grille sont refusés. Les trous sont conservés et
comptés, jamais remplis artificiellement.

L'import compare les objets natifs relus aux objets écrits, vérifie les écarts
de quantification et conserve hashes/manifestes dans `runtime/imports/`.
Les 5 647 bougies locales ont été converties ; les deux interruptions et le
fichier d'origine sont conservés. Les définitions d'instruments sont des
snapshots actuels, pas des règles historiques point-in-time.

Le connecteur utilise parfois les codes de devise Kraken (`ZEUR`, `XXBT`)
dans ses objets natifs. Ils sont conservés pour correspondre aux comptes.
L'interface peut afficher `ZEUR` en EUR ; elle ne change pas la comptabilité.

## Backtesting individuel et fonctionnalités avancées

```sh
python -m backtest --strategy moving_average --instrument BTC/EUR.KRAKEN \
  --minutes 5 --params '{"short_window":10,"long_window":30}' \
  --capital 50 --position-size 0.1 \
  --start 2026-10-20T00:00:00Z --end 2026-10-30T02:25:00Z
```

Les bornes sont les bornes **natives des événements**, inclusives ; pour les
bars du catalogue, le timestamp est la clôture. Les premiers/derniers événements
effectifs, paramètres, hashes, instruments réellement utilisés, métriques,
exécutions et statut sont enregistrés dans une expérience immuable sous
`runtime/experiments/<id>/`. Un dossier existant n'est jamais écrasé. Les échecs
sont également conservés et visibles après redémarrage du dashboard.

Le modèle d'exécution est celui de Nautilus, pas l'ancien « prochain open ».
Les fonctions ne voient que les bars déjà reçus. En simulation OHLCV, le moteur
gère son parcours intrabar et les ordres soumis ; il ne possède pas un carnet
historique qui n'a pas été fourni.

Frais maker/taker de l'instrument par défaut. `--commission '0.01 ZEUR'`
sélectionne le `FixedFeeModel` natif, par fill ; `--slippage-probability 0.5`
configure la probabilité native d'un glissement **d'un tick**, pas 0,5 % du prix.
La configuration native permet d'autres modèles.

```sh
python -m backtest --native-config examples/nautilus/multi_asset.json
```

Ce fichier est un **BacktestRunConfig natif de confiance**, exécuté localement :
il peut importer des classes de stratégies Python. Le dashboard n'accepte pas
ces chemins d'import arbitraires. Les configurations natives donnent accès à
plusieurs stratégies/actifs/venues, CASH/MARGIN, NETTING/HEDGING, ordres Market,
Limit et autres types, fills partiels, liquidité, ticks, carnets et latence.
Les données doivent exister dans le catalogue. Le L2 est testé avec profondeur
limitée et exécution partielle, sans reconstituer un carnet depuis des bougies.

Le CASH n'autorise ni emprunt ni levier. Les soldes de base absents sont
initialisés à zéro pour que le contrôle natif refuse une vente spot non financée
(un solde inconnu était sinon ignoré par le risque de cette version).

Le MARGIN Kraken exige les paliers publics autorisés et des taux documentés.
Le modèle natif à levier utilise une marge initiale notionnel/levier et un seuil
de maintenance conservateur au `margin_call` public. Il ne reproduit pas la
[liquidation discrétionnaire réelle de Kraken](https://support.kraken.com/articles/203325763-margin-call-level-and-margin-liquidation-level).
Rollover/emprunt, haircuts, éligibilité du compte et règles historiques ne sont
pas reproduits automatiquement. Exemple explicite, sans ordre réel :

```sh
python -m backtest --strategy moving_average --instrument BTC/EUR.KRAKEN \
  --account-type MARGIN --leverage 2 --minutes 5
```

Les douze adaptateurs conservent leur dimensionnement de paires spot LONG/FLAT.
Ils ne sont pas transformés en stratégies futures/short. Les stratégies natives
appropriées peuvent utiliser les capacités générales du moteur ; l'API avancée
ne les limite pas à LONG/FLAT. Neuf stratégies gardent leur hypothèse de données
5 minutes et refusent une autre cadence ; MA, RSI et momentum sont paramétrables.

Pour un outil de recherche, l'interface structurée reste disponible :

```python
from backtest.experiment import run_experiment
result = run_experiment("moving_average", {"short_window": 10, "long_window": 30},
                        instrument_id="BTC/EUR.KRAKEN", minutes=5)
```

Le schéma est désormais 2 ; aucune dépendance d'agent IA n'est ajoutée.

## Paper natif et supervision

Créer `paper-config.json` localement, par exemple :

```json
{"strategy":"moving_average","instrument_id":"BTC/EUR.KRAKEN",
 "mode":"paper","minutes":5,"parameters":{"short_window":10,"long_window":30},
 "capital":50,"position_size":0.1,"max_capital":50,"max_order_notional":10,
 "max_daily_loss":5,"max_drawdown":0.15}
```

```sh
python -m trading session create --config paper-config.json
python -m trading session launch --id <id>
python -m trading session status
python -m trading session activate --id <id>
python -m trading session pause --id <id>
python -m trading session stop --id <id>
python -m trading session kill --id <id>
```

`launch` démarre **désactivé**, sans réutiliser une ancienne commande d'activation.
L'activation attend données fraîches, première bougie complète, fin du chargement
historique, réconciliation et contrôles de risque. Elle n'exécute pas un signal
passé. Les longues stratégies peuvent attendre plus que les 720 bars accessibles
par OHLC REST. Une pause conserve la position ; un kill switch ne liquide pas.
Après retrait manuel du fichier `kill`, une nouvelle activation explicite reste
nécessaire et les contrôles ne sont pas contournés.

Le temps réel utilise **les trades publics Kraken et l'agrégateur interne natif**,
sur intervalles [ouverture, clôture), avec première bougie partielle ignorée.
L'historique REST, dont les timestamps sont des ouvertures dans cette version,
est normalisé uniquement pour amorcer les indicateurs ; la bougie courante est
exclue. Aucun constructeur de bougies ou poller de trading maison n'est conservé.

Une interruption/gap suspend la stratégie et renouvelle l'amorçage sans rejouer
ses signaux. Une reconnexion n'autorise pas une réactivation automatique.
Les incidents et les baselines de risque sont conservés dans le cache natif.
Un changement de fichier de stratégie impose une revalidation.

Après arrêt propre, les soldes et positions natifs sont restaurés. La petite
factory sandbox adapte seulement les fonds initiaux à l'état déjà chargé :
le sandbox 1.231 les réinitialiserait autrement. Un ordre non terminal bloque
la reprise plutôt que d'être resoumis. Le cache/stream ne constituent pas une
transaction atomique avec un SIGKILL : un arrêt non propre laisse le marqueur
`unclean` et bloque le paper. Examiner le cache Redis et les streams avant toute
suppression manuelle de ce marqueur ; ne jamais supprimer les données pour
simuler une réconciliation. Aucun reset automatique des fonds.

Les streams Arrow natifs restent dans la session ; après arrêt propre, la
conversion native les exporte dans son catalogue `history/` (bars, quotes,
trades). Ce catalogue peut être réutilisé avec `--catalog`. Les sessions ne
fusionnent pas silencieusement des flux qui se chevauchent.

Le sandbox utilise les modèles natifs exposés par sa configuration. Il n'est
pas un compte de démo Kraken Spot (qui n'existe pas). Ses réglages de liquidité
ne couvrent pas tous ceux de BacktestVenueConfig ; pas de promesse de P&L/fills
identiques entre OHLCV, L1 réel et carnet historique.

## Live natif — désactivé

Même création de profil, avec `mode: "live"`. Les commandes `launch` et
`status` n'activent pas la stratégie. Des variables **distinctes**
`KRAKEN_LIVE_API_KEY` / `KRAKEN_LIVE_API_SECRET` exportées seront nécessaires ;
les clés read-only et le fichier `.env` ne sont pas chargés par ce moteur.
Le capital du profil ne verse rien sur le compte réel.

L'activation future exige `session activate --id <id> --confirm-live
'ENABLE LIVE <id>'`, données disponibles et réconciliation native réussie.
**Cette commande n'a pas été exécutée pendant la migration.** Le dashboard
ne propose aucune route HTTP d'activation ou d'ordre live.

Le node consulte nativement soldes, ordres, fills et positions au démarrage,
puis réconcilie périodiquement. Les ordres incertains/non terminaux bloquent
les nouvelles opérations ; aucun renvoi aveugle avec un nouvel identifiant.
Une session live est liée à sa clé dans le cache natif et refuse un changement
de clé/compte sur un cache existant. Un wallet non attribué à la stratégie
ne peut pas être adopté/liquidé implicitement. Une seule session live par
workspace ; pas de coordination garantie entre plusieurs déploiements.

Risque natif actif : précision, minimums, soldes CASH, taille maximale d'ordre,
fréquence. Les politiques complémentaires sont capital engagé, pertes
journalières UTC, drawdown, fraîcheur des quotes/bars, disponibilité des écritures
Redis, intégrité, code/configuration et kill switch. Elles ne calculent aucun
fill. Un arrêt ne garantit pas l'annulation d'un ordre déjà chez Kraken.

Avant argent réel : validation dédiée avec le compte/permissions, frais en base
ou quote, rejets/timeouts, réconciliation réelle, quotas et surveillance. Le code
est intégré, **pas certifié sur un compte live**. La marge live et IBKR ne sont
pas intégrés ; le live et le paper de cette application restent spot CASH.

## Dashboard et métriques

```sh
python -m dashboard
```

Ouvrir http://127.0.0.1:8000. Strategy Lab, Backtesting/historique, Paper et Live
sont séparés. Recherche/filtres et menus de la PR #6 sont réutilisés ; Détails
s'ouvre dans un onglet. Les actifs viennent du catalogue, les paramètres sont
enregistrés par expérience/configuration. Bougies, volumes, SMA20 visuelle,
volatilité réalisée, fills, equity/drawdown et rapports natifs utilisent Plotly
et les données réellement disponibles. Les formules des 12 stratégies restent
liées au hash de leurs sources.

Les listes ne téléchargent pas toutes les courbes et transactions. Les détails
et les CSV/Tearsheet natifs sont chargés séparément. Les workers continuent si
le navigateur/dashboard ferme ; utiliser les commandes d'arrêt. Un heartbeat
absent indique « activité non confirmée », jamais « en cours » inventé.

Le Sharpe de l'equity utilise la fonction native, ses bins journaliers et 365
jours ; il est indéfini avec moins de deux jours. Les statistiques natives du
moteur (souvent 252 jours/rendements de positions sur compte multi-devises)
restent séparées. Pas de conversion FX imaginaire ni de métriques live fabriquées.

## Validation et limites

Les tests utilisent des données synthétiques, faux flux Kraken et Redis local
temporaire ; aucun compte ni credential réel. Les [résultats de validation](validation.md)
décrivent commandes, nombres réels et essais publics effectués. Les dix anciens
tests de métriques sont corrigés et conservés. Les tests spécifiques aux moteurs
retirés sont remplacés, pas marqués xfail/ignorés.

Les brokers/adaptateurs, types d'instruments et données supportés dépendent du
framework. Kraken crypto spot est intégré ; L3 public authentifié, tokenized
stocks, financement/marge réelle, IBKR et déploiement distribué ne sont pas
annoncés comme validés. Le moteur générique natif permet les extensions futures
sans une couche multi-brokers Neo supplémentaire. Aucun agent IA n'est développé.

Références : [sources stables](https://github.com/nautechsystems/nautilus_trader/tree/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317),
[backtests](https://github.com/nautechsystems/nautilus_trader/blob/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/nautilus_trader/backtest/node.py),
[sandbox](https://github.com/nautechsystems/nautilus_trader/blob/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/nautilus_trader/adapters/sandbox/execution.py),
[API Python Kraken](https://github.com/nautechsystems/nautilus_trader/tree/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/nautilus_trader/adapters/kraken),
[licence LGPL-3.0-or-later](https://github.com/nautechsystems/nautilus_trader/blob/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/LICENSE).
La dépendance n'est pas modifiée. Aucune licence n'est choisie pour le code Neo
dans cette migration ; le statut public du repository ne vaut pas licence.
