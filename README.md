<p align="center">
  <img src="static/linia-logo-purple.svg" alt="Linia Logo" width="380" />
</p>

<p align="center">
  <strong>Cartographie unifiée des lignes directes de bus longue distance en Europe.</strong>
</p>

<p align="center">
  <a href="https://www.liniabus.eu"><img src="https://img.shields.io/badge/Site_Web-liniabus.eu-414283?style=for-the-badge&logo=google-chrome&logoColor=white" alt="Website" /></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/Flask-3.1-black?style=for-the-badge&logo=flask&logoColor=white" alt="Flask" />
  <img src="https://img.shields.io/badge/Cartographie-Leaflet-199900?style=for-the-badge&logo=leaflet&logoColor=white" alt="Leaflet" />
  <img src="https://img.shields.io/badge/Donn%C3%A9es-GTFS_Standard-E85D04?style=for-the-badge&logoColor=white" alt="GTFS" />
  <img src="https://img.shields.io/badge/Langues-31_support%C3%A9es-6366F1?style=for-the-badge&logoColor=white" alt="Languages" />
</p>

---

## Fonctionnalités

- **Accueil minimaliste (`/`)** — Animation du logo SVG, recherche instantanée avec autocomplétion clavier, recherches récentes / villes suggérées et bascule jour/nuit.
- **Carte unifiée interactive (`/carte`)** :
  - **Départs directs (1 à 4 villes)** : couverture complète des régions européennes (NUTS-2 + Ukraine, Moldavie, Bosnie-Herzégovine, Andorre, Biélorussie) et réseau coloré par durée de trajet direct (`< 3h`, `3–6h`, `6–10h`, `> 10h`).
  - **Destinations & Lignes complètes** : exploration par ville accessible ou par ligne complète de bout en bout (`Origine → Terminus`), avec isolement visuel du tracé sur la carte au clic.
  - **Filtres avancés** : durée maximale, choix d'une date précise (bornée à la validité du GTFS), sélecteur de **week-end (`Ven → Dim`)** sur toute la fenêtre GTFS, **retour direct garanti** et opérateurs.
  - **Horaires locaux & jours de circulation** : conversion automatique des horaires GTFS UTC vers le fuseau horaire local de chaque ville de départ (`stop_timezone` IANA avec gestion heure d'été / heure d'hiver), fréquences journalières/hebdomadaires, jours `L–D` et détection des **lignes nouvelles ou saisonnières**.
  - **Point de rencontre direct** : destinations atteignables en un seul bus direct depuis deux villes A et B, avec jours de circulation communs.
- **Expérience mobile & mode nuit** — Bottom-sheet tactile à 3 hauteurs glissable au doigt, gestion `viewport-fit=cover` / safe-areas, partage natif (`navigator.share`) et thème **Indigo Nocturne** synchronisé sur toute l'interface et la carte.
- **Multilingue & SEO** — Rendu SSR en **31 langues** (`translations.json`), URLs localisées, `hreflang`, `sitemap.xml`, `robots.txt` et `/llms.txt`.

---

## Installation locale

### Prérequis
- **Python 3.11+** (avec `pip`)

### 1. Cloner le dépôt et installer les dépendances
```bash
git clone https://github.com/<votre-compte>/liniabus.git
cd liniabus

python3 -m venv .venv
# macOS / Linux :
source .venv/bin/activate
# Windows (PowerShell) :
# .venv\Scripts\Activate.ps1

pip install -r requirements.txt
```

### 2. Générer la base GTFS locale
Les fichiers générés (`output_gtfs/` et `static/downloads/`) ne sont pas versionnés sur GitHub. Lancez le pipeline ETL une première fois pour télécharger les flux GTFS ouverts configurés dans `config_data.py` et compiler la base SQLite :

```bash
python3 build_gtfs.py
```

*(Optionnel : vous pouvez aussi passer un ZIP local via `python3 build_gtfs.py --local-zip flixbus_eu=/chemin/vers/gtfs.zip`.)*

### 3. Lancer le serveur
```bash
python3 app.py
# Ou avec Gunicorn :
gunicorn -w 1 --threads 4 --reload -b 127.0.0.1:5000 app:app
```

Ouvrez ensuite **http://127.0.0.1:5000**.

---

## Architecture technique

```
Navigateur (Vanilla JS, Leaflet, thème jour/nuit, bottom-sheet mobile)
       │
       ▼  HTTP / API REST
Serveur Flask (app.py)
  ├── Rendu SSR Jinja2 (31 langues via translations.json)
  ├── Index mémoire léger (recherche, régions européennes & hubs SEO)
  ├── Sécurité CSP (Flask-Talisman) & limitation de débit (Flask-Limiter)
  └── Cache mémoire (Flask-Caching)
       │
       ▼  Requêtes SQL pré-indexées (mode lecture seule immutable)
Base SQLite (output_gtfs/unified/gtfs.sqlite)
       ▲
       │  Compilation en streaming (Python pur, sans pandas)
Pipeline ETL (build_gtfs.py)
  ├── Téléchargement des flux GTFS configurés dans config_data.py
  ├── Filtrage 100 % bus + calendrier actif + conversion fuseaux horaires IANA
  ├── Normalisation urbaine (CITY_<slug>), table direct_links & suivi des nouveautés
  └── Simplification Douglas-Peucker des shapes + export static/downloads/gtfs_unifie.zip
```

---

## API REST

| Endpoint | Méthode | Paramètres | Description |
| :--- | :---: | :--- | :--- |
| `/api/search_stops` | `GET` | `query` ou `q` | Recherche d'arrêts et villes (insensible aux accents + synonymes) |
| `/api/stop_info/<stop_id>` | `GET` | `stop_id` | Détails d'un arrêt et lignes complètes passant par cette ville |
| `/api/connected_stops/<stop_id>` | `GET` | `stop_id` | Villes reliées en direct et opérateurs disponibles |
| `/api/trip_details/<trip_id>` | `GET` | `trip_id` | Arrêts desservis, tracé (`shape_points`), opérateur et jours de circulation |
| `/api/features/isochrone` | `GET` | `stop_ids`, `max_min`, `date`, `weekend`, `roundtrip`, `operator` | Destinations directes (1 à 4 origines), régions et réseau filtré |
| `/api/features/meeting_point` | `GET` | `stop_a`, `stop_b`, `date`, `weekend`, `operator` | Points de rencontre directs communs entre deux villes |
| `/api/line_changes` | `GET` | `stop_ids` ou `stop_id` | Lignes nouvelles, saisonnières ou supprimées par rapport au snapshot précédent |
| `/download/gtfs_unifie` | `GET` | — | Téléchargement de l'archive GTFS standard unifiée (`gtfs_unifie.zip`) |

---

## Déploiement Docker & mise à jour mensuelle

### Docker
Le `Dockerfile` exécute automatiquement `python build_gtfs.py` lors du build afin d'embarquer des données GTFS à jour :

```bash
docker build -t linia .
docker run -d -p 5000:5000 --name linia-app linia
```

### GitHub Actions + Koyeb
Le workflow `.github/workflows/update_gtfs.yml` déclenche automatiquement un redéploiement mensuel sur Koyeb (le 1er de chaque mois à 06:30 UTC, ou manuellement via `workflow_dispatch`) afin de reconstruire la base GTFS et mettre à jour les dates de validité.

Secrets / variables attendus dans le dépôt GitHub :
- Secret `KOYEB_API_TOKEN` : jeton API Koyeb
- Variable `KOYEB_SERVICE` *(optionnelle)* : nom du service Koyeb (par défaut `liniabus/liniabus`)

---

## Ajouter un nouvel opérateur GTFS

1. Ajouter l'opérateur dans `OPERATORS` dans `config_data.py` (`id`, `name`, `color`, `hover`, `priority`, `prefixes`, `booking_urls`).
2. Ajouter son ou ses flux dans `GTFS_SOURCES` dans `config_data.py` (`operator`, `url`, `prefix`).
3. Reconstruire la base avec `python3 build_gtfs.py`.

---

## Licence

Projet sous licence libre. Les données GTFS sources restent la propriété de leurs opérateurs respectifs.
