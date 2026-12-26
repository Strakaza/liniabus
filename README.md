<p align="center">
  <img src="static/linia-logo-purple.svg" alt="Liniabus Logo" width="380" />
</p>

<p align="center">
  <strong>Cartographie unifiée et exploration des lignes directes de bus longue distance en Europe.</strong>
</p>

<p align="center">
  <a href="https://www.liniabus.eu"><img src="https://img.shields.io/badge/Site_Web-liniabus.eu-0D9488?style=for-the-badge&logo=google-chrome&logoColor=white" alt="Website" /></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/Flask-3.1-black?style=for-the-badge&logo=flask&logoColor=white" alt="Flask" />
  <img src="https://img.shields.io/badge/Cartographie-Leaflet-199900?style=for-the-badge&logo=leaflet&logoColor=white" alt="Leaflet" />
  <img src="https://img.shields.io/badge/Donn%C3%A9es-GTFS_Standard-E85D04?style=for-the-badge&logoColor=white" alt="GTFS" />
  <img src="https://img.shields.io/badge/Langues-31_support%C3%A9es-6366F1?style=for-the-badge&logoColor=white" alt="Languages" />
</p>

---

## Sommaire
- [Description du Projet](#description-du-projet)
- [Fonctionnalités](#fonctionnalités)
- [Architecture Technique](#architecture-technique)
- [Pipeline de Traitement GTFS](#pipeline-de-traitement-gtfs)
- [API REST](#api-rest)
- [Installation et Déploiement](#installation-et-déploiement)
- [Configuration et Extensibilité](#configuration-et-extensibilité)
- [Sources des Données](#sources-des-données)
- [Licence](#licence)

---

## Description du Projet

Liniabus agrège, normalise et cartographie les lignes d'autocars longue distance en Europe à partir de flux ouverts au format **GTFS** (100 % bus). L'application est conçue autour des **liaisons directes sans correspondance** : à partir d'une ou plusieurs villes, elle calcule les destinations accessibles, les régions européennes couvertes et le détail de chaque ligne.

### Principes de conception
- **Consolidation urbaine (`CITY_<slug>`)** : regroupement géographique des arrêts physiques d'une même agglomération (gares routières, aéroports, arrêts périphériques) sous un identifiant déterministe, tout en conservant les liaisons orientées réelles.
- **Pré-calcul orienté au build (`direct_links`)** : durées minimales, fréquences, horaires convertis en heure locale (IANA), masques calendaires et disponibilité du retour direct sont compilés lors de l'ETL pour garder des temps de réponse API très bas.
- **Empreinte légère** : pipeline ETL en Python pur en streaming (sans Pandas ni NumPy), base SQLite ouverte en lecture seule (`immutable=1`) et frontend en Vanilla JS / CSS sans framework lourd.
- **Distribution Open Data** : génération automatique d'une archive GTFS standard unifiée téléchargeable depuis l'application.

---

## Fonctionnalités

- **Carte interactive unifiée (Leaflet Canvas)** : rendu des 361 régions européennes (NUTS-2 + pays hors UE couverts par le réseau) et du graphe de liaisons coloré par tranche de temps de trajet (`< 3h`, `3–6h`, `6–10h`, `> 10h`).
- **Départs directs multi-origines** : exploration depuis 1 à 4 villes de départ simultanées avec filtres combinables (durée maximale, date précise bornée à la fenêtre GTFS, sélecteur de week-ends `Ven → Dim`, retour direct garanti, opérateurs).
- **Destinations et lignes complètes** : consultation par ville accessible ou par ligne réelle de bout en bout (`Origine → Terminus`), isolement du tracé sélectionné sur la carte, frise d'arrêts avec durées relatives, jours de circulation (`L–D`) et horaires en heure locale de départ.
- **Suivi des évolutions du réseau** : comparaison automatique avec le snapshot précédent lors du build pour repérer les lignes nouvelles, saisonnières ou supprimées.
- **Point de rencontre direct** : intersection des destinations joignables en un seul bus direct depuis deux villes A et B, avec jours de circulation communs.
- **Moteur de recherche d'arrêts** : autocomplétion tolérante aux accents, synonymes multilingues (*Praha / Prague*, *München / Munich*, *Wien / Vienne*…) et historique local.
- **Internationalisation SSR (31 langues) et SEO** : traductions centralisées dans `translations.json`, URLs localisées par langue, balises `hreflang`, Open Graph, JSON-LD, `sitemap.xml` et `/llms.txt`.
- **Thème clair / nuit et interface responsive** : palette adaptative jour/nuit (y compris tuiles et calques cartographiques) et panneau mobile rétractable à 3 niveaux avec support des gestes tactiles et du partage natif.

---

## Architecture Technique

```
Navigateur (Vanilla JS, Leaflet Canvas, GeoJSON 361 régions)
       │
       ▼  HTTP / API REST
Serveur Flask (app.py)
  ├── Rendu SSR Jinja2 (31 langues)
  ├── Index mémoire au démarrage (villes, régions, hubs SEO)
  ├── Sécurité CSP (Flask-Talisman) & rate limiting (Flask-Limiter)
  └── Cache mémoire (Flask-Caching)
       │
       ▼  Requêtes SQL pré-indexées (SQLite immutable=1)
Base SQLite (output_gtfs/unified/gtfs.sqlite)
  ├── stops, routes, trips, stop_times, shapes (WITHOUT ROWID)
  ├── direct_links (agrégation orientée + bitmaps calendaires)
  └── metadata, line_changes, edge_shapes (tracés routiers encodés par tronçon)
       ▲
       │  Compilation périodique (Python pur en streaming)
Pipeline ETL (build_gtfs.py)
  ├── Téléchargement des flux configurés dans config_data.py
  ├── Filtrage 100 % bus + conversion fuseaux horaires IANA (zoneinfo)
  ├── Clustering urbain, pré-calcul direct_links & diff snapshots
  └── Simplification Douglas-Peucker + export static/downloads/gtfs_unifie.zip
```

### Composants
| Composant | Technologie | Rôle |
| :--- | :--- | :--- |
| **Backend** | Python 3.11+, Flask 3.1 | Routage SSR multilingue, API REST, SEO dynamique |
| **Base de données** | SQLite3 (`immutable=1`) | Stockage pré-indexé en lecture seule, tables `direct_links` et `shapes` |
| **Pipeline ETL** | Python standard (`csv`, `zipfile`, `zoneinfo` + `tzdata`) | Streaming GTFS sans Pandas/NumPy, normalisation, calcul calendaire et export ZIP |
| **Frontend** | HTML5, CSS3, Vanilla JS | Interface réactive, gestion d'état URL, thème jour/nuit, bottom-sheet tactile |
| **Cartographie** | Leaflet 1.9 (Canvas) | Rendu performant du réseau, régions GeoJSON, tracés et étiquettes anti-collision |
| **Sécurité & Cache** | Flask-Talisman, Flask-Limiter, Flask-Caching | En-têtes CSP, limitation de débit et mise en cache des requêtes API |
| **Production & CI** | Gunicorn, Docker, GitHub Actions, Koyeb | Conteneurisation et redéploiement hebdomadaire automatisé des données GTFS |

---

## Pipeline de Traitement GTFS

Le script `build_gtfs.py` compile les données à la demande ou automatiquement lors du build Docker (déclenché chaque lundi matin par `.github/workflows/update_gtfs.yml` sur Koyeb) :

```mermaid
flowchart LR
    A["Flux GTFS (config_data.py)"] --> B["Filtrage 100 % bus & calendrier actif"]
    B --> C["Conversion UTC → stop_timezone IANA (DST)"]
    C --> D["Clustering urbain (CITY_slug)"]
    D --> E["Calcul direct_links & diff line_changes"]
    E --> F["Douglas-Peucker shapes"]
    F --> G["output_gtfs/unified/gtfs.sqlite"]
    F --> H["static/downloads/gtfs_unifie.zip"]
```

1. **Téléchargement & préfixage** des flux déclarés dans `GTFS_SOURCES` (`config_data.py`) avec préfixe par opérateur pour éviter toute collision d'identifiants.
2. **Filtrage strict bus** : conservation uniquement des lignes d'autocars/bus actives sur la fenêtre de validité du flux.
3. **Conversion des horaires locaux** : traduction des horaires UTC vers le fuseau horaire IANA de chaque arrêt de départ (`stop_timezone`, gestion heure d'été / heure d'hiver) tout en conservant des durées de trajet exactes.
4. **Agrégation urbaine** : regroupement des arrêts proches en entités urbaines déterministes (`CITY_<slug>`).
5. **Pré-calcul orienté (`direct_links`) et diff (`line_changes`)** : calcul par paire orientée `(origine → destination)` de la durée minimale, des fréquences, des plages horaires, du masque des jours actifs, des bitmaps de dates, de l'existence d'un retour direct, et comparaison avec le snapshot précédent.
6. **Simplification géométrique et export** : simplification Douglas-Peucker des `shapes`, pré-calcul d'un tracé routier simplifié et encodé par tronçon unique (`edge_shapes`), création des index SQLite (`gtfs.sqlite`) et génération de l'archive GTFS standard (`static/downloads/gtfs_unifie.zip`).

---

## API REST

| Endpoint | Méthode | Paramètres principaux | Description |
| :--- | :---: | :--- | :--- |
| `/api/search_stops` | `GET` | `query` ou `q` | Recherche de villes et d'arrêts (insensible aux accents + synonymes) |
| `/api/stop_info/<stop_id>` | `GET` | `stop_id` | Détails d'un arrêt et lignes complètes passant par cette ville |
| `/api/connected_stops/<stop_id>` | `GET` | `stop_id` | Liste des villes accessibles en direct et opérateurs disponibles |
| `/api/trip_details/<trip_id>` | `GET` | `trip_id` | Arrêts ordonnés, durées relatives, jours de circulation et tracé (`shape_points`) |
| `/api/features/isochrone` | `GET` | `stop_ids`, `max_min`, `date`, `weekend`, `roundtrip`, `operator` | Destinations directes (1 à 4 origines), statistiques régionales et arêtes du réseau |
| `/api/features/meeting_point` | `GET` | `stop_a`, `stop_b`, `date`, `weekend`, `operator` | Villes atteignables en direct depuis deux origines distinctes |
| `/api/line_changes` | `GET` | `stop_ids` ou `stop_id` | Lignes nouvelles, saisonnières ou supprimées depuis le dernier snapshot |
| `/download/gtfs_unifie` | `GET` | — | Téléchargement de l'archive GTFS standard unifiée |

---

## Installation et Déploiement

### Local (Python 3.11+)
```bash
git clone https://github.com/Strakaza/liniabus.git
cd liniabus
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 build_gtfs.py
python3 app.py
```

*(Pour tester un flux sans téléchargement distant : `python3 build_gtfs.py --local-zip flixbus_eu=/chemin/vers/flux.zip`.)*

### Docker & Koyeb
Le `Dockerfile` exécute automatiquement `python build_gtfs.py` au moment du build afin d'embarquer une base fraîchement compilée :

```bash
docker build -t liniabus .
docker run -d -p 5000:5000 --name liniabus-app liniabus
```

Le workflow `.github/workflows/update_gtfs.yml` redéploie le service Koyeb chaque lundi à 06h30 UTC (variables/secrets GitHub : `KOYEB_API_TOKEN`, `KOYEB_SERVICE`).

---

## Configuration et Extensibilité

- **`config_data.py`** : registre central des opérateurs (`OPERATORS`), flux GTFS (`GTFS_SOURCES`), pôles SEO (`TOP_HUBS`), slugs traduits (`URL_SLUGS`), synonymes (`SEARCH_SYNONYMS`) et langues supportées.
  - Pour ajouter un opérateur : déclarer son entrée dans `OPERATORS`, ajouter son flux dans `GTFS_SOURCES`, puis relancer `python3 build_gtfs.py`.
- **`translations.json`** : fichier unique des chaînes d'interface et métadonnées SEO pour les 31 langues supportées.
- **`static/europe_regions.geojson`** : 361 polygones régionaux simplifiés utilisés pour le découpage géographique sur la carte.

---

## Sources des Données

- **Opérateurs GTFS** : flux ouverts configurés dans `config_data.py` (FlixBus Europe via data.gouv.fr, FlixBus Turquie, PACO via data.gouv.fr, Sindbad via Voyager.com, RegioJet via CIS JŘ / [JrUtil](https://data.jr.ggu.cz/) — géolocalisation d'arrêts enrichie © OpenStreetMap contributors, ODbL — Lux Express + Ecolines via [Pieturas](https://pieturas.lv) / [gsvalbe.id.lv](https://gsvalbe.id.lv/pieturas/avoti.html), et Vy bus4you via Trafiklab / [Mobility Database](https://mobilitydatabase.org/), licence CC0).
- **Limites régionales** : découpages NUTS-2 Eurostat complétés par geoBoundaries (Ukraine, Moldavie, Bosnie-Herzégovine, Andorre, Biélorussie).
- **Fond cartographique** : tuiles et données OpenStreetMap.

---

## Licence

Projet sous licence libre. Les données GTFS sources restent la propriété de leurs opérateurs respectifs.
