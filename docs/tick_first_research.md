# Recherche tick-first : pilote hors ligne

Les modules publics de replay ne démarrent aucune stratégie live ou paper.
Le nouvel outil de diagnostic utilise les trades signés, les quotes et les
deltas du carnet L2 par défaut. Les bougies sont une option explicite
(`--mode candles`). Les commandes de backtest historiques restent
inchangées. Sans carnet initial, le diagnostic tick refuse la fenêtre :
pas de reconstruction depuis les bougies ni de repli silencieux.

```bash
python -m research.microstructure.replay_probe CATALOG 'BTC/EUR.KRAKEN' START_ISO END_ISO
python -m research.microstructure.ridge_horizon_cv SAMPLE_DIRECTORY REPORT_JSON
python -m research.tick_comparison.matched SAMPLE_DIRECTORY . OUTPUT_DIRECTORY
python -m research.tick_comparison.depth_sensitivity SAMPLE_DIRECTORY . BTC_L2_GZIP REPORT_JSON
```

Le diagnostic natif est borné à 20 minutes et ne mesure aucune performance
de trading. Il distingue le volume exécuté en unités de base, le notionnel
en devise de cotation et les quantités affichées au carnet.

Le pilote apparié garde les mêmes règles et intentions pour mesurer
uniquement l'écart de simulation : proxy d'ouverture de bougie contre
bid/ask reçu 1–5 s après la décision, coûts comparables. Les anciens signaux
de la comparaison pilote sont encore calculés à cadence 5 minutes à partir
des trades. Ce n'est pas le portage des règles en signaux à chaque événement.
Les ordres appariables seuls entrent dans les rendements ; quantités L1
insuffisantes, prix manquants et trous de fichier sont documentés séparément.
La sensibilité L2 d'une journée vérifie le BBO du carnet reconstruit avant
d'utiliser sa profondeur; elle n'est pas une simulation de priorité maker.

Ridge : 1, 5, 10, 30, 60, 120 et 300 s, mêmes instants de décision valides
par horizon, jours de formation strictement antérieurs, 30 s référence
historique. Les données août–décembre déjà explorées pour la Ridge ne
participent pas à la CV élargie. Les labels de plus de 30 secondes peuvent
se chevaucher au sein d'un jour, mais pas entre plis. Ce diagnostic ne
sélectionne pas un horizon validé et n'ajoute pas encore de variables.
Pour les archives, voir le [guide Tardis](https://docs.tardis.dev/downloadable-csv-files/api.md).
