# BTC/EUR, régression microstructure à 30 secondes

Exploration hors ligne, pas une stratégie déployée. Sources: fichiers
Tardis Kraken Spot trades et quotes du premier jour UTC des mois d'août à
décembre 2026. Identifiant de téléchargement BTC-EUR, champ CSV BTC/EUR.
Les dix gzip ont été comparés aux MD5 du fournisseur; les SHA-256 sont dans
le rapport. Les données brutes ne sont pas redistribuées ici.

Combiner l'OFI du meilleur bid/ask et les trades des 10 secondes précédentes
avec l'OBI et le microprice. Disponibilité mesurée sur l'horloge de réception du
fournisseur; événements de même microseconde que la décision exclus.
Décisions alignées toutes les 30 s; le mid à t+30 s est le dernier état
reçu strictement avant cet horizon. Écarter les cotations périmées, les
cotations invalides et les intervalles traversant un silence de quotes de
plus de 10 s. Un silence peut être un carnet inchangé plutôt qu'une panne;
les CSV ne contiennent pas de marqueurs de déconnexion. Les résultats
portent sur les fenêtres retenues, pas sur l'ensemble des régimes.

Ridge linéaire et standardisation calculées uniquement sur les jours
précédents, au moins deux dates. Pénalité fixée à 10 sur les entrées
standardisées. Pour reproduire:

    python -m research.microstructure.ridge_experiment chemin/echantillons rapport.json

Nommer les fichiers YYYY-MM-01-quotes.csv.gz et YYYY-MM-01-trades.csv.gz
dans le répertoire d'entrée. Documentation source:
https://docs.tardis.dev/downloadable-csv-files/api.md
