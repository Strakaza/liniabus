<p align="center">
  <img src="static/linia-logo.svg" alt="Linia" width="320" />
</p>

<h3 align="center">Toute l'Europe accessible en un seul bus direct.</h3>

<p align="center">
  Pas de correspondances interminables. Entrez une ville de départ et voyez tout de suite jusqu'où vous pouvez aller sans changer de bus.
</p>

<p align="center">
  <a href="https://www.liniabus.eu"><strong>Essayer sur liniabus.eu ↗</strong></a>
</p>

<p align="center">
  <a href="https://www.liniabus.eu"><img src="https://img.shields.io/badge/En_ligne-liniabus.eu-414283?style=flat-square" alt="Site web" /></a>
  <img src="https://img.shields.io/badge/Langues-31-6366F1?style=flat-square" alt="31 langues" />
  <img src="https://img.shields.io/badge/Donn%C3%A9es-Open_Data_GTFS-0D9488?style=flat-square" alt="Open Data GTFS" />
</p>

---

## Pourquoi Linia ?

Sur les comparateurs classiques, il faut déjà savoir où l'on veut aller, et les résultats mélangent trajets directs et correspondances de plusieurs heures.

**Linia prend le problème à l'envers.** À partir de votre ville, la carte affiche immédiatement l'ensemble du réseau de bus longue distance direct en Europe : régions atteignables, temps de trajet, fréquences réelles et lignes complètes.

---

## Ce que vous pouvez faire avec Linia

### Explorer par temps de trajet
Choisissez une ville (ou jusqu'à 4 villes de départ en même temps, pratique près d'une frontière) et filtrez d'un coup d'œil tout ce qui est joignable en moins de **3h**, **6h** ou **10h**, sur une carte qui colore les régions européennes et le réseau selon la durée du trajet.

### Partir au bon moment
Filtrez les destinations qui circulent à une **date précise**, sur un **week-end complet** (aller direct le vendredi, retour direct le dimanche) ou uniquement celles qui proposent un **aller-retour direct garanti**.

### Voir les vraies lignes de bout en bout
Chaque destination et chaque ligne affiche ses **jours de circulation (`L–D`)**, le nombre de départs par jour en **heure locale**, le tracé complet isolé sur la carte avec tous les arrêts intermédiaires, ainsi que les **nouvelles lignes et liaisons saisonnières** apparues depuis la dernière mise à jour.

### Trouver un point de rencontre
Vous partez de deux villes différentes ? Indiquez les deux points de départ : Linia liste toutes les villes joignables en un seul bus direct par chacun, avec les temps de trajet et les jours communs.

### Partout, dans 31 langues
Disponible en **31 langues**, avec thème jour / nuit, partage de recherche ou d'itinéraire en un clic et interface pensée aussi bien pour l'ordinateur que pour le téléphone.

---

## Données ouvertes

Linia s'appuie uniquement sur des flux **GTFS officiels** (100 % bus longue distance), mis à jour automatiquement chaque mois.

Le jeu de données unifié est librement téléchargeable au format GTFS standard directement depuis le site (`/download/gtfs_unifie`), et la configuration ouverte dans `config_data.py` permet d'intégrer facilement d'autres opérateurs européens.

---

## Lancer le projet

```bash
pip install -r requirements.txt
python3 build_gtfs.py
python3 app.py
```

Ou avec Docker (compile automatiquement les données GTFS au build) :

```bash
docker build -t linia .
docker run -p 5000:5000 linia
```

<details>
<summary>Stack technique, API et déploiement</summary>

- **Backend** : Python 3.11+, Flask, SQLite en lecture seule, pipeline ETL Python pur (`build_gtfs.py`) avec conversion des horaires vers le fuseau horaire IANA local de chaque arrêt.
- **Frontend** : Vanilla JS, Leaflet, GeoJSON couvrant 361 régions européennes, rendu multilingue (31 langues dans `translations.json`).
- **Déploiement** : Docker + Koyeb, avec redéploiement mensuel automatisé via `.github/workflows/update_gtfs.yml` (`KOYEB_API_TOKEN`, `KOYEB_SERVICE`).

| Endpoint | Description |
| :--- | :--- |
| `GET /api/search_stops?q=` | Recherche de villes et d'arrêts |
| `GET /api/stop_info/<stop_id>` | Informations d'une ville et lignes complètes |
| `GET /api/trip_details/<trip_id>` | Arrêts, horaires, jours de circulation et tracé d'une ligne |
| `GET /api/features/isochrone` | Destinations directes filtrables (durée, date, week-end, aller-retour, multi-départs) |
| `GET /api/features/meeting_point` | Destinations communes accessibles en direct depuis deux villes |
| `GET /api/line_changes` | Nouvelles lignes, saisonnières ou supprimées |
| `GET /download/gtfs_unifie` | Archive GTFS standard unifiée |

</details>

---

## Licence

Code sous licence libre. Les données GTFS restent la propriété de leurs opérateurs respectifs.
