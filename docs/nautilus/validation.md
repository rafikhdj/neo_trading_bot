# Validation de la migration complète

Validation locale du 1 décembre 2026 : CPython 3.14.0, macOS 26.5.2 ARM64,
NautilusTrader 1.231.0, pandas 2.3.3, NumPy 2.3.5, Redis Server 8.12.0.
Installation et commandes : [guide actuel](migration.md).

## Tests automatisés

```sh
python -m pytest test/test_native_trading.py test/test_native_runtime.py \
  test/test_native_data.py test/test_native_dashboard.py -q
python -m pytest -q
python -m pip check
```

Tests ciblés : **56 réussis**. Suite complète : **220 réussis, aucun échec, aucun test ignoré**.
Les tests natifs utilisent des données synthétiques, des clients simulés et un
Redis temporaire avec AOF/appendfsync always, arrêté en fin de fixture. Aucun
credential réel ni connexion privée Kraken. Node vérifie la syntaxe JavaScript.

Couverture : conservation exacte des signaux des 12 fonctions, ordres natifs
Market/Limit, compte CASH sans short, MARGIN/short, plusieurs instruments,
exécutions partielles L2, sélection du dernier snapshot instrument, commissions
et equity après le dernier fill, catalogue/horodatages/erreurs, minimums et
leviers autorisés, rapports/Tearsheet, états et interfaces HTTP.

Le vrai Sandbox natif est exercé avec un flux simulé : restauration des comptes,
positions et ordres via Redis, redémarrage en pause, absence de doublon/rejeu,
interruption, changement de stratégie/clé, kill switch, limites de perte,
fraîcheur des données et stockage indisponible. Un ordre non terminal au
redémarrage bloque la reprise ; aucune retransmission automatique.

Les dix échecs historiques de métriques sont corrigés : tous les éléments d'une
courbe sont maintenant contrôlés (valeurs finies et non négatives). Les 43 tests
de métriques restent présents. Les tests attachés aux anciens moteurs et au POC
supprimés ont été remplacés par des contrats natifs ; leurs anciennes conventions
de simulation ne sont pas imposées à Nautilus. Les tests quantitatifs des
stratégies, du client privé read-only et du diagnostic read-only sont conservés.
Il ne faut pas comparer les nombres de tests comme une mesure de couverture.

## Vérifications réellement exécutées

- Import de 5 647 bougies Parquet, aller-retour natif vérifié, deux trous signalés.
  Erreur maximale prix 1,455e-11, volume 3,55e-15 ; fichier source conservé.
- Découverte publique BTC/EUR et ETH/EUR par le client Kraken natif ; complément
  public AssetPairs pour les minimums et informations de marge absents du provider.
- Récupération publique native de 24 bougies clôturées sur deux heures ; exclusion
  de la bougie en formation et normalisation open-vers-close vérifiées.
- Session Sandbox avec données publiques réelles : connexion établie, 721 bougies
  de warmup, réception d'une bougie complète INTERNAL construite par Nautilus à
  partir des trades. Session restée en pause, zéro ordre et zéro fill. Worker et
  Redis temporaires arrêtés ; historique natif archivé après arrêt propre.
- Douze backtests CASH et un contrôle MARGIN levier 2 terminés sur le même segment
  historique (19 octobre 23:55 au 30 octobre 02:25 UTC). Résultats bruts et durées :
  [référence JSON](reference/migration_validation.json). Les paramètres par défaut
  ne sont pas optimisés. Les taux de marge effectivement chargés sont 1 / 0,8.
- Chrome headless : cinq pages, largeurs 1440 et 390 px, aucune erreur JavaScript
  ni débordement horizontal. Les états paper/live affichés pour ce contrôle sont
  des fixtures identifiées comme telles, sans workers. Serveur de contrôle arrêté.
- `git diff --check`, imports inutilisés du module trading et dépendances vérifiés.

La comparaison des deux anciens moteurs reste une archive du POC dans
[comparison.md](comparison.md). Ses devises EUR à deux décimales et quotes
synthétiques ne décrivent pas le nouvel instrument natif ZEUR/XXBT. Aucun nouveau
chiffre de comparaison avec un moteur supprimé n'est inventé.

## Limites avant argent réel

Aucun ordre réel, aucun appel privé du connecteur natif ni modification des
permissions. L'intégration live est codée mais sa certification sur compte Kraken
reste à faire : réconciliation réelle, quotas, devises de frais, ordres incertains,
permissions, arrêts/reconnexions prolongés et limites par compte.

Le Sandbox ne certifie pas la liquidité réelle. Une interruption non propre
bloque la session pour inspection manuelle ; aucune récupération optimiste du
portefeuille. Redis durable est obligatoire. Le verrou live couvre ce workspace,
pas plusieurs machines. Le dashboard n'active pas le live.

Les minimums et taux courants sont des snapshots, pas des règles historiques.
La simulation de marge utilise un seuil conservateur documenté ; elle ne reproduit
pas les décisions de liquidation, frais d'emprunt/rollover ou haircuts Kraken.
IBKR, agents IA et autres plateformes ne sont pas intégrés. Voir toutes les
limitations et sources officielles dans le guide et l'audit historique.
