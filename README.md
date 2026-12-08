# Surveillance de disponibilité ARO, ARO-CEP, ARP et IFS

Les séries sont suivies séparément sur leurs sources publiques :

| Modèle | Réseaux UTC | Jalons | Source |
| --- | --- | --- | --- |
| ARO (AROME 0,01°) | 00, 03, 06, 09, 12, 18 | H+1, H+24, H+51 | API ciblée Météo-France |
| ARO-CEP (AROME-IFS 0,025°) | 00, 03, 06, 09, 12, 18 | H+1, H+24, H+51 | API ciblée Météo-France |
| ARP (ARPEGE 0,05°) | **00, 06, 12, 18** | H+1, H+48, **maximum du réseau** | WCS ARPEGE EURAT |
| IFS-0.1 | **00, 06, 12, 18** | H+3, H+96, **maximum du réseau** | ECMWF Open Data 0,1° |
| IFS-0.25 | **00, 06, 12, 18** | H+3, H+96, **maximum du réseau** | ECMWF Open Data 0,25° |

IFS ne diffuse pas H+1 dans ce flux. Ses deux grilles sont observées séparément,
sans bascule automatique de source ou de résolution. Cela permet de mesurer le
décalage de publication du 0,1° par rapport au 0,25°.
Les réseaux et jalons ARO / ARO-CEP ainsi que leur historique sont conservés.

Pour IFS, le maximum est **H+360 pour 00/12 UTC** et **H+144 pour 06/18 UTC**.
Pour ARP, il est lu dans `DescribeCoverage` pour chaque réseau, en priorité
sur le champ de température qui décrit toute la prévision. Il ne s’agit pas
du dernier fichier trouvé par hasard dans une publication en cours.
Le maximum est réexaminé à chaque cycle. Si le service étend la plage annoncée,
la première détection d’un ancien maximum n’est jamais réutilisée pour le nouveau.
Les anciens jalons intermédiaires restent dans l’historique brut mais ne sont
plus présentés comme la mesure du maximum actuel. Un échec de découverte ne
fabrique pas de maximum et ne remplace pas un maximum déjà confirmé.
Le rapport marque le jalon final `H+... (max)` ; les CSV gardent une échéance numérique.

Le petit domaine de validation reste proche de Foix. Il est légèrement élargi
pour IFS afin de contenir des points de la grille 0,25°. Pour IFS, le serveur
ne réalise pas de découpe géographique : un seul message `tp` est téléchargé
par HTTP Range, validé localement puis supprimé de la mémoire, jamais stocké.
Le fichier global multi-paramètres n’est jamais téléchargé en entier ; une
réponse ne respectant pas Range reste INDETERMINE.

Le suivi mesure ces services publics et ces seuls jalons, pas la disponibilité
de toutes les variables, des outils internes ou d’autres sites météo.

## Installation sur GitHub (sans terminal)

1. Créer un nouveau dépôt **public**, par exemple `disponibilite-modeles`, initialisé avec un README.
   Un dépôt public évite de consommer le quota de minutes des dépôts privés pour ces exécutions fréquentes.
2. Décompresser l'archive. Ajouter à la racine du dépôt `surveiller_modeles.py`, `monitoring_sources.py`, le dossier `tests/`, `config.json`, `requirements.txt`, `.gitignore` et ce README, via **Add file → Upload files**.
   Ne pas déposer le dossier englobant : ces fichiers doivent être directement à la racine.
3. Créer le workflow avec **Add file → Create new file** :
   saisir exactement `.github/workflows/surveillance.yml`, puis copier le contenu du fichier homonyme fourni dans l'archive et valider avec **Commit changes**.
   Le dossier `.github` est caché sur Mac (Cmd+Maj+point permet de l'afficher).
4. Dans **Settings → Secrets and variables → Actions → New repository secret**, créer :
   - nom : `METEOFRANCE_API_KEY`
   - valeur : la clé de ton `api_key.txt`, sur une ligne, sans préfixe Bearer.
   La clé doit donner accès à l’API ciblée AROME, incluant AROME-IFS.
   Pour ARP, ajouter si nécessaire un second secret **`METEOFRANCE_ARPEGE_API_KEY`**
   contenant la clé utilisée par `download_ARP.py`, autorisée pour l’API ARPEGE.
   Si ce secret n’est pas défini, la clé AROME existante est essayée pour ARPEGE.
   Un refus 401/403 reste INDETERMINE ; il ne signifie pas que le modèle est absent.
   IFS n’a besoin d’aucune clé et continue à être sondé même sans clé Météo-France.
   Ne jamais ajouter `api_key.txt` au dépôt ni coller la clé dans le YAML.
5. Dans **Settings → Actions → General → Workflow permissions**, autoriser **Read and write permissions**, puis **Save** si l'écriture est bloquée par les réglages du dépôt.
6. Ouvrir **Actions → Disponibilite ARO ARO-CEP ARP et IFS → Run workflow** et lancer un premier test manuel.
7. Vérifier les logs de **Sonder les precipitations**, puis le dossier `data/` apparu dans le dépôt.
   Une réponse HTTP 401/403 demande de vérifier la clé et son abonnement à l'API ; 429 indique un quota atteint.
   Une réponse de catalogue non valide est marquée INDETERMINE, jamais assimilée à une absence du modèle.

Le workflow s'exécute ensuite automatiquement aux minutes 02, 07, 12…57 de chaque heure UTC.
Les fichiers doivent être présents sur la branche par défaut (en général `main`).
Un ordinateur allumé n'est pas nécessaire.

## Résultats

- `data/etat.json` : état persistant des premiers succès et derniers constats d'absence.
- `data/tests_AAAA-MM-JJ.csv` : détail de chaque test, heure réelle, HTTP, résultat.
- `data/disponibilites.csv` : une ligne par modèle, réseau et jalon.
- `data/disponibilites.html` : rapport autonome, UTC et heure de Paris, avec synthèse par réseau/jalon.

Pour consulter le rapport : ouvrir une exécution dans Actions, télécharger l'artifact
`disponibilite-modeles`, le décompresser, puis ouvrir `disponibilites.html` dans un navigateur.
On peut également télécharger directement le HTML depuis le dépôt avec le bouton de téléchargement du fichier.
Le rapport ne nécessite aucun serveur ni connexion Internet après téléchargement.

Les premières heures seront surtout des observations censurées : des réseaux antérieurs sont déjà disponibles.
Les observations réellement encadrées apparaissent lorsque les nouveaux réseaux arrivent après le démarrage.

## Interprétation et précision

Une disponibilité est comprise entre le début du dernier test d'absence valide et la fin du premier téléchargement validé.
L'intervalle est volontairement conservateur : il inclut le temps de réponse et les interruptions de sondage.
Un 200 n’est pas suffisant : le contenu GRIB doit confirmer les précipitations
au sol, le réseau, l’échéance, le type cumul, ses bornes, ses unités et au moins
un point valide dans le domaine. Pour ARO / ARO-CEP, la durée de 1 h reste obligatoire.
Pour ARP, une période annoncée PT1H ou PT3H est contrôlée ; les cumuls depuis le
réseau sont également identifiés si le service les utilise. Pour IFS, les `tp`
natifs, souvent cumulés depuis le réseau, ne sont jamais présentés comme des RR1h.
La colonne Champ / période du rapport indique la période effectivement validée.
Un index IFS présent ne suffit pas : le message `tp` correspondant est téléchargé
et validé. Un 404 d’index ou de GRIB est une absence sur ce serveur ; un 403, 429,
503, timeout, un index incorrect ou une réponse Range tronquée sont INDETERMINE.
Les zéros de RR constituent des données valides.
Un timeout, un échec serveur, un 401/403/429, une réponse inconnue ou un GRIB incorrect sont INDETERMINE.

GitHub Actions est un planificateur « best effort », pas un service temps réel : certains départs peuvent être retardés.
L'intervalle affiché reflète ces retards ; les mesures de précision supérieure à 15 minutes sont exclues de la synthèse
mais restent présentes dans le détail. Il n'y a aucune garantie permanente de précision à 10–15 minutes.

Tous les réseaux configurés sont recherchés séparément pour chaque modèle, sans supposer qu'ils sont tous produits.
Un réseau jamais annoncé est « non observé sur la fenêtre de suivi » après 36 h, et ne donne pas d'horaire inventé.
Les heures de réseaux effectivement rencontrées dans les catalogues sont indiquées en haut du rapport.

Le catalogue WCS ou l’index IFS H+0 est un jalon distinct. Sa présence ne prouve pas que toutes les échéances de précipitations sont récupérables.
Un succès au dernier jalon ne prouve pas que toutes les échéances intermédiaires sont accessibles : le suivi mesure uniquement les jalons configurés.
Une fois un jalon validé, son téléchargement n'est plus demandé ; seuls les jalons manquants restent testés.

Pour modifier le domaine, les réseaux ou les jalons, éditer `config.json`.
Chaque modèle peut définir ses propres `run_hours_utc`, `milestones_hours` et `bbox`.
Les noms de modèles et colonnes des CSV historiques sont conservés. Les nouvelles
séries ARP et IFS s’ajoutent à l’état existant, sans réinitialiser `data/`.
Conserver la même configuration pendant la campagne ; si elle change, démarrer un nouvel historique pour éviter de mélanger les mesures.

## Durée et arrêt

Laisser tourner au moins deux à trois semaines.
Pour arrêter : Actions → workflow → menu « … » → Disable workflow.
Les workflows planifiés des dépôts publics peuvent être automatiquement désactivés après 60 jours d'inactivité.
Les valeurs et dates sont conservées dans git à chaque cycle, indépendamment de la durée de rétention des artifacts.

## Test local facultatif

```bash
python3 -m pip install -r requirements.txt
export METEOFRANCE_API_KEY='votre-cle'
python3 surveiller_modeles.py
```
Ne pas partager un terminal ou une capture contenant la clé.
Pour régénérer seulement le rapport depuis l'état déjà enregistré :

```bash
python3 surveiller_modeles.py --report-only
```

## Vérifications et sources

```bash
python3 -m unittest discover -s tests -v
```

Les tests couvrent les quatre réseaux, les périodes 1/3 h et depuis le réseau,
les grilles IFS distinctes, les réponses HTTP 404 / 401 / 429 / 503, les Range
ignorés ou tronqués, les erreurs de validation et la conservation des premières
observations. Ils utilisent des GRIB synthétiques, sans clé ni accès Internet.

- ECMWF : https://www.ecmwf.int/en/forecasts/datasets/open-data
- Dépôt ECMWF sondé : https://data.ecmwf.int/forecasts/
- WCS ARPEGE : `MF-NWP-GLOBAL-ARPEGE-005-EURAT-WCS`.
