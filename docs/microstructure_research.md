# Recherche microstructure Kraken : collecte et replay

Périmètre public, Kraken Spot BTC/EUR, ETH/EUR, SOL/EUR. Aucun compte privé, ordre,
passage en paper/live ni changement aux backtests OHLCV existants.

## Collecte et historique

NautilusTrader est épinglé à 1.231.0. Son adaptateur Kraken sait recevoir les
trades, les quotes et le L2 MBP publics; le L3 ne fait pas partie de cette
phase. Le collecteur public indépendant garde les messages du WebSocket v2
et leur ordre de réception pour contrôler les sommes Kraken et pouvoir
auditer le catalogue natif. On reconstruit le vrai top 10 à partir des
snapshots, puis des mises à jour; les cotations correspondent au meilleur
bid/ask observé dans ce carnet, non à des valeurs synthétiques.
Les données sont séparées des bougies existantes.

L'horloge exchange est conservée lorsque fournie. L'heure de réception et
l'horloge monotone sont conservées séparément; le numéro de trame est local.
Kraken publie un CRC32 top 10, pas un numéro de séquence L2. Un CRC valide
ne prouve donc pas à lui seul l'absence de tout message perdu. Un saut de
trade_id est une anomalie, pas un droit d'inventer une transaction. Ne pas
enchaîner un calcul qui franchit un trou, une reconnexion, une horloge
régressive ou un état non synchronisé. La qualité d'un jour doit tenir
compte de la couverture, pas seulement de l'absence d'erreurs observées.

- [Kraken Time & Sales](https://support.kraken.com/articles/360047543791-downloadable-historical-market-data-time-and-sales-) fournit transactions, côté et identifiant, mais pas de BBO/L2 synchronisés.
- [Tardis Kraken](https://docs.tardis.dev/historical-data-details/kraken) documente trades, quotes et L2 historiques; aucune période continue couvrant les trois paires n'est validée ici. Pas d'abonnement engagé.
- [Checksum Kraken Spot v2](https://docs.kraken.com/api/docs/guides/spot-ws-book-v2/).
- [Adaptateur Kraken NautilusTrader](https://nautilustrader.io/docs/latest/integrations/kraken/) : consulter le code de la version épinglée avant d'utiliser une API de la documentation « latest ».

Le mode complet est requis pour la recherche et la simulation d'exécution.
Les fragments scellés restent sur disque, même après redémarrage; les fichiers
partiels sont conservés et isolés. Le service arrête la collecte sous 3 GiB
libres ou au plafond de 24 GiB plutôt que purger des données. Mesurer la taille,
la charge et les périodes sans données après 24 h avant d'estimer l'autonomie.
Ne déplacer aucun fragment sans conserver un index de boot et ses empreintes.

## Import expérimental

Exécuter le replay strict sur un échantillon scellé séparé, puis:

    python -m research.microstructure.catalog /tmp/audited-events.jsonl       runtime/catalog runtime/microstructure-sample

Les données dérivées sont publiées atomiquement dans un nouveau catalogue,
sans écraser de catalogue. Types vérifiés : QuoteTick, TradeTick, OrderBookDelta.
Le catalogue de production n'est pas alimenté par cette commande en continu.
Le paramètre ts_init représente la réception; si un message est sans
horodatage exchange, ts_event prend la réception pour cette projection
uniquement. Le JSON d'audit d'origine conserve l'absence. Les lots n'ayant
aucun changement de profondeur n'émettent pas de delta, mais leurs cotations
validées sont présentes. Les callbacks natifs Strategy on_bar, on_trade_tick,
on_quote_tick, on_order_book_deltas sont présents en 1.231.0.

## Variables calculables à la décision

- Le mid vaut (bid + ask)/2; spread = ask − bid, spread relatif = spread/mid.
- Le TFI = (notionnel acheteur agressif − notionnel vendeur agressif) / leur
  somme. Exemple 30/70 EUR : TFI = −0,40. Si aucun volume ou côté inconnu,
  le TFI est indéfini, pas égal à 0.
- L'OBI est (somme des quantités bid − somme ask) / leur somme aux 1 ou 5
  meilleurs niveaux. Rejeter une profondeur incomplète au lieu de supposer zéro.
- L'OFI au meilleur prix = ajouts bid − retraits bid − ajouts ask + retraits ask.
  À prix inchangé, on prend la variation de quantité; à un meilleur prix, on
  ajoute la taille du niveau entrant; à un prix détérioré, on retire la taille
  du niveau sortant. Garder les indicateurs de déplacement du prix. Ce n'est
  ni un stock de liquidité (OBI) ni un flux signé de transactions (TFI).
- Microprice = (ask × taille bid + bid × taille ask) / (taille bid + taille ask).
  Bid/ask 99/101, tailles 3/1 : microprice 100,50, mid 100.
- La profondeur est la somme des quantités affichées par côté et niveau.
  Les variations OFI décrivent le renouvellement affiché; elles ne permettent
  pas seules de distinguer ordres, annulations et exécutions.
- La pression est le volume notionnel signé par côté. L'intensité est le
  nombre de trades divisé par la durée de la fenêtre complète. L'impact
  observé est mid final / mid initial − 1, sans prétendre attribuer une
  causalité individuelle. La volatilité réalisée est la racine de la somme
  des carrés de log-rendements de mid, sur une grille prédéfinie.
- L'absorption est un proxy : choc de prix suivi d'un flux vendeur et d'un
  mid stable. Les deux contrôles conservent le choc, le volume, le spread et
  enlèvent respectivement le TFI ou la stabilisation.

Les horizons 1 s, 5 s, 30 s, 1, 5, 15, 30, 60 et 120 min sont définis
pour les rendements de mid, 120 min principal pour l'absorption. Les
labels utilisent le dernier état reçu avant l'horizon, avec seuil explicite
de péremption, sans traverser un segment interrompu. Il s'agit de labels
statistiques distincts de l'exécution taker, qui traverse la profondeur
et applique le glissement puis la commission. Aucun remplissage maker
n'est supposé. Le branchement de cette recherche au moteur de stratégie,
les métriques de portefeuille et les exports d'expérience viendront après
qualification du flux. Pas de résultat de rentabilité sur un échantillon
de quelques secondes.
