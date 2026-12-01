> Document historique des phases 1–2. Pour l’architecture et les commandes actuelles, voir [la migration complète](migration.md). Le code ancien reste dans Git.

# Comparaison des backtesters — MA 10/30

Mesures hors ligne, finalisées le 1er décembre 2026. **Cette comparaison valide
une intégration technique, pas la rentabilité d'une stratégie.** Aucun choix
de paramètres n'a été optimisé pour améliorer le résultat.

## Données et hypothèses communes

BTC/EUR Kraken spot, 5 minutes, période UTC **2026-10-19 23:55 incluse à
2026-10-30 02:25 exclue**, 2 910 bougies continues. Le cache local complet
comporte 5 647 bougies et deux interruptions ; les 2 737 autres bougies
ne sont pas utilisées. La période est sélectionnée explicitement, sans
remplissage des trous. Elle a été vérifiée identique dans le Parquet suivi
au commit de base `19fa5c3`.

Hash des lignes OHLCV normalisées :
`9a454f9d8786c0cec7f03a8d9fd542aad705c041fbf375552521f0cf29a4340e`.

Même fonction MA existante : achat si SMA10 > SMA30, sinon sortie ; pas
uniquement sur le croisement. Amorçage de 30 clôtures, LONG/FLAT, un achat
maximum en position. Achat à 10 % du cash frais inclus, vente de la totalité,
frais fixes de 0,25 % par exécution, slippage de 0,1 % par côté. Ce taux
est une hypothèse de simulation, pas une preuve du barème réel du compte.
Signal sur clôture, exécution à l'open suivant ; aucune liquidation finale.

Règles publiques utilisées : minimum 0,00006 BTC, minimum de notional
0,45 EUR, quantité à 8 décimales. Snapshot daté du 22 novembre 2026,
appliqué à toute la période d'octobre : **pas de règles historiquement
point-in-time**, ni de garantie qu'elles soient encore valides au lancement.
Les mêmes valeurs de minimums/précision figurent dans le snapshot suivi par
Git, dont seule la date de collecte diffère. Pas de lecture API dans le POC.

## Résultats effectivement obtenus

Les valeurs exactes, versions, paramètres et trois échantillons de durée par
cas sont dans [summary.json](reference/summary.json). Les écarts ci-dessous
sont Nautilus moins Neo ; les rendements et drawdowns JSON sont des ratios.

**Capital de 1 000 EUR :**

- Equity finale : Neo **956,302560 EUR**, Nautilus **956,28 EUR**.
- P&L net : **−43,697440 EUR** contre **−43,72 EUR**, écart **−0,022560 EUR**.
- Rendement : **−4,369744 %** contre **−4,372000 %**.
- Sharpe commun : **−49,766325** contre **−49,784154**, écart **−0,017829**.
- Drawdown maximal : **4,395973 %** contre **4,398160 %**, écart
  **+0,002187 point de pourcentage**.
- **126 fills / 63 allers-retours**, aucun refus, win rate **3,174603 %**
  dans chaque moteur. Frais : **30,701353 EUR** contre **30,71 EUR**.

**Capital de 50 EUR (valeur par défaut historique) :**

- Equity finale : Neo **47,815277 EUR**, Nautilus **48,07 EUR**.
- P&L net : **−2,184723 EUR** contre **−1,93 EUR**, écart **+0,254723 EUR**.
- Rendement : **−4,369445 %** contre **−3,860000 %**.
- Sharpe commun : **−49,765535** contre **−46,045845**, écart **+3,719690**.
- Drawdown maximal : **4,395673 %** contre **3,885879 %**, écart
  **−0,509794 point de pourcentage**.
- Toujours **126 fills / 63 allers-retours**, aucun refus, win rate
  **3,174603 %**. Frais : **1,534972 EUR** contre **1,26 EUR**.

## Origine des différences

Les **126 dates et sens d'exécution correspondent**, dans les deux scénarios.
Le [détail par fill](reference/trade_comparison.csv) du cas 1 000 EUR fournit
prix, quantités, frais et écarts. La précision synthétique des prix (8 décimales)
ne laisse ici qu'un bruit numérique maximal de 2,91e−11 EUR par prix. Les
différences de cash modifient ensuite les quantités : maximum 1,5e−7 BTC
à 1 000 EUR, 3,4e−7 BTC à 50 EUR. Ce n'est pas un décalage des signaux.

Le [modèle de frais natif](https://github.com/nautechsystems/nautilus_trader/blob/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/nautilus_trader/backtest/models/fee.pyx)
produit des `Money` EUR au centime ; les comptes natifs arrondissent aussi
les mouvements monétaires. Neo conserve les flottants sans arrondi au
centime. Nous n'avons changé ni cette convention Neo ni la devise native.
Sur de petits ordres proches de 5 EUR, un arrondi répété de commission devient
matériel. **Le gain apparent du résultat Nautilus à 50 EUR n'est pas une
amélioration de la stratégie**, et ne valide pas les frais effectivement
prélevés par Kraken.

L'attribution comptable exportée explique entièrement le delta de P&L :

- À 1 000 EUR : notional des exécutions **+0,000589**, frais **−0,008647**,
  arrondis monétaires du compte **−0,014502 EUR** ; total **−0,022560 EUR**.
- À 50 EUR : notional **−0,001283**, frais **+0,274972**, arrondis du compte
  **−0,018967 EUR** ; total **+0,254723 EUR**.

Les deux positions finales sont nulles. Le résidu inexpliqué est inférieur
à 2e−14 EUR ; les résidus flottants Neo sont exposés dans le JSON. Les
écarts de Sharpe et drawdown viennent de ces courbes monétaires différentes.

Le **Sharpe commun** est calculé sur les 2 909 rendements successifs de la
même grille d'equity 5 minutes, amorçage inclus, rf=0, écart-type `ddof=1`,
annualisation `sqrt(365 × 24 × 12)`. La première valeur est le capital initial,
comme dans Neo ; pas de mark additionnel au close de la première bougie.
Le drawdown utilise les mêmes pics successifs ; win rate sur allers-retours
à partir des fills et frais, pas sur les ordres acceptés.

Le **Sharpe natif** de **−20,637057** (identique aux deux capitaux ici) figure
séparément dans `native_statistics`. L'[analyseur versionné](https://github.com/nautechsystems/nautilus_trader/blob/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317/nautilus_trader/analysis/analyzer.py)
retombe sur les rendements des positions pour ce compte EUR/BTC ; sa
statistique porte une annualisation de 252 jours. Ce nombre n'est donc
pas le Sharpe de notre equity 5 minutes et ne doit pas servir à annoncer
une amélioration ou une régression par rapport au chiffre Neo.

## Durées mesurées

Trois répétitions séquentielles par moteur, Mac ARM64 / Python 3.14.0 :

- Cas 1 000 EUR, médiane Neo moteur + résumé **0,170310 s** ; Nautilus
  exécution **0,296051 s**, préparation/conversion **0,008203 s** ; export
  natif + catalogue effectué une fois **0,047098 s**.
- Cas 50 EUR : **0,172658 s**, **0,302101 s**, **0,008293 s**,
  export une fois **0,033206 s**, respectivement.

Le moteur natif est **plus lent dans ce petit POC**. Il traite les bars et
quotes synthétiques, ses événements d'ordres/comptes/risque et nos callbacks
réutilisant pandas. Les périmètres ne sont pas strictement identiques : la
mesure native d'exécution exclut préparation et export, la mesure Neo inclut
son résumé. Les lectures disque initiales sont exclues des deux mesures.
Ces échantillons locaux ne sont pas un benchmark contrôlé, n'évaluent pas
les possibilités d'optimisation natives et ne justifient aucun gain de vitesse.

## Rapports natifs et limites du POC

Rapports natifs du cas 1 000 EUR, générés directement par Nautilus :
[ordres](reference/nautilus_orders.csv),
[order fills](reference/nautilus_order_fills.csv),
[fills](reference/nautilus_fills.csv),
[positions](reference/nautilus_positions.csv),
[compte](reference/nautilus_account.csv).
Le catalogue natif et la copie des données sont générés par la CLI et exclus
de Git ; ils ne sont pas nécessaires pour lire les résultats de cette PR.

La liquidité est une quote synthétique de taille très grande à chaque open,
avec bid/ask décalés pour reproduire le slippage. Pas de carnet historique,
latence réseau, impact de marché, fills partiels ou profondeur réelle.
Les bars n'alimentent pas l'exécution intrabar. La précision de prix 8 et
le tick 1e−8 sont **synthétiques** : le snapshot local n'a pas le vrai tick
Kraken. Les minimums de quantité et de montant sont contrôlés, mais cet
instrument manuel ne doit pas servir à envoyer un ordre réel. Le MARKET
IOC est propre à cette simulation, pas un modèle d'ordre Spot Kraken.

Un seul actif, timeframe et stratégie sont portés ; ce n'est pas encore
une plateforme multi-brokers. Ni connexion adaptateur Kraken, ni sandbox
temps réel, ni reprise après interruption, ni dashboard natif validés.
Ces étapes attendent l'accord du propriétaire.

## Validation

Commandes exécutées dans l'environnement Nautilus isolé :

```sh
python -m pip check
python -m pytest test/test_nautilus_poc.py -q
python -m pytest -q
```

Résultats : **pip check OK ; 30 tests POC réussis ; 398 tests réussis et
10 échecs dans la suite complète**. Une archive propre du commit de base
`19fa5c3`, testée dans le même environnement, reproduit les 10 échecs
(368 réussites). Dans l'environnement historique sans Nautilus :
**368 réussites, 10 échecs et 1 module ignoré**. Aucune nouvelle régression.

Les 10 échecs sont exclusivement
`test/test_metrics.py::test_invalid_equity_raises_value_error`, cas :

- `negative-intermediate-equity`, `negative-equity-after-zero` ;
- `nan-initial-equity`, `nan-intermediate-equity`, `nan-final-equity` ;
- `positive-infinite-initial-equity`, `positive-infinite-intermediate-equity`,
  `negative-infinite-intermediate-equity`, `positive-infinite-final-equity`,
  `negative-infinite-final-equity`.

Ils attendent un `ValueError` que l'ancien calcul ne lève pas. Aucun test
existant n'est exclu par nos commandes. Le POC vérifie explicitement les
equity finies/positives dans ses métriques communes sans modifier ce module.
Les tests ajoutés couvrent ordre temporel et prochain open, fills et frais,
minimums, risque natif actif, position finale, amorçage du Sharpe, défauts
de données, paramètres, version, absence de réseau, rapports/catalogue,
CLI et protection contre l'écrasement d'une expérience.
