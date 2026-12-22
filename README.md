# Ebusd — Audit de registres eBUS (chaudière Vaillant/Mira)

Outils de découverte des registres eBUS d'une chaudière via [ebusd](https://github.com/john30/ebusd),
dump massif multi-formats vers SQLite/CSV, et visionneuse web locale d'analyse.

## Vue d'ensemble

```
ebusd (IP:port) ──► dump_registres.bat (Python) ──► data\dump_registres.sqlite + logs\dump_*.csv
                                              │
                                              ▼
                    viewer.py (HTTP localhost) ──► navigateur : filtres, graphes, live
```

## Contenu

| Fichier | Rôle |
|---|---|
| `ebusd.conf.yaml` | **Configuration centrale** : IP/port ebusd, port viewer, plages d'audit, chemins CSV (ignoré par git : contient l'IP locale) |
| `ebusd.conf.example.yaml` | Modèle de configuration à copier en `ebusd.conf.yaml` (IP masquée, commitable) |
| `dump_registres.bat` (`dump_registres.py`) | Dump en boucle de tous les registres connus, décodage multi-formats, écriture SQLite + CSV |
| `viewer.bat` / `viewer.py` | Visionneuse : serveur HTTP local (Python 3 stdlib, aucune dépendance) |
| `viewer/index.html` | Page unique de la visionneuse (filtres, vue registres, graphes Chart.js, mode live) |
| `archive/powershell/viewer.ps1` | Ancien viewer PowerShell archivé (Python obligatoire désormais) |
| `archive/powershell/sweep*.ps1`, `resweep.ps1`, `sweep_compteurs.ps1`, `sweep-ano.ps1` | Balayages historiques de découverte de registres vivants |
| `correlate_unknowns.py` | Analyse de corrélation des registres inconnus |
| `test_decode.bat` / `test_decode.py` | Suite de tests du décodage (vecteurs tirés des tests officiels ebusd `test_data.cpp`) |
| `mira_master_20260307/` | Définitions CSV ebusd : `mira_c_green_custom.csv` (registres) + `_templates.csv` (templates onoff, boiler_status...) |
| `tools/sqlite3.exe` | Binaire SQLite pour le dump (le viewer Python utilise le module stdlib) |
| `data/` | Base SQLite (`dump_registres.sqlite`), listes de registres vivants (`sweep*.csv`), dumps CSV |
| `logs/` | Dumps horodatés (`dump_registres_*.csv`, `dump_erreurs_*.csv`) et journal de la visionneuse (`viewer.log`) |

## Configuration (`ebusd.conf.yaml`)

```yaml
ebusd:            # passerelle ebusd (adresse de Home Assistant / hôte ebusd)
  ip: 192.168.x.x   # votre IP locale (reelle valeur dans ebusd.conf.yaml, ignore par git)
  port: 8888
viewer:
  port: 8787      # premier port libre pris entre 8787 et 8791
csv:              # définitions de registres et de templates
  file: mira_master_20260307\mira_c_green_custom.csv
  templates: mira_master_20260307\_templates.csv
audit:            # plages hexadécimales balayées intégralement par le dump
  ranges: 0000-0fff, 4000-4fff, 5000-5fff, 6000-6fff, 7000-7fff
```

## Utilisation

### 1. Dumper les registres
```
dump_registres.bat                 # 90 minutes par défaut (Python)
dump_registres.bat 240             # durée personnalisée
dump_registres.bat 240 --exclude-errors
dump_csv.bat                       # uniquement les registres du CSV de config (--csv-only)
dump_list.bat                      # liste explicite de ebusd.conf.yaml (section dump: registers:)
dump_errors.bat [min] [heures]      # uniquement les registres en erreur (--errors-only, fenetre 24 h par defaut)
dump_live.bat                       # intersection plages d'audit x registres reels (--live-only)
```
Chaque cycle (~12-15 min pour ~5000 registres, quelques secondes en `--csv-only` sur ~80 registres) écrit dans SQLite (batchs de 100)
et dans `logs\dump_registres_AAAA-MM-JJ-HHMMSS.csv` (+ `dump_erreurs_*.csv` pour les échecs).

### 2. Lancer la visionneuse
```
viewer.bat    # nécessite Python 3 (https://www.python.org/, cocher "Add to PATH")
```
Puis ouvrir `http://localhost:8787/` (ouvrage automatiquement). Ctrl+C pour arrêter.

Optionnel, vérifier le décodage :
```
test_decode.bat    # 54 tests issus de test_data.cpp (ebusd officiel), 0 echec attendu
```

### 3. Explorer
- **Mesures** : tableau paginé (1000/page), filtres : registres (`6847`, `4b*`, `6847,42d9`),
  csv_id, plage de dates (fin vide = toujours les dernières), valeur ± tolérance,
  colonne vide/non vide, format d'affichage.
- **Registres** : une ligne par registre : nombre de mesures, bouge/invariant,
  dernière valeur brute **et** décodée (formats du CSV + libellés de templates), unité, format, date.
- **Détail** (clic) : toutes les définitions CSV du registre avec décodage multi-champs
  des télégrammes complexes (ex. `6475`), valeurs par champ, unités, puis les 20 dernières mesures.
- **Graphe** : double-clic sur des lignes pour les sélectionner, puis "Tracer la sélection".
- **Live** : lecture temps réel d'un registre via ebusd (`/poll`), polling 0,5 s à 60 s.
- Auto-rafraîchissement toutes les 30 s pendant que le dump tourne.

## Base de données (`data/dump_registres.sqlite`)

Table `mesures` — une ligne par lecture de registre :
`register, timestamp, reply (hexa), csv_id, enum, nn, ign, uch, uch_signed, bcd,
uin_le, uin_le_div10, sin_le, sin_le_div10, uin_be, uin_be_div10, uin3_le, uin3_le_div10, erreur`

Toutes les colonnes décodées sont conservées : le bon format est tranché à l'affichage
(une définition CSV n'est parfois connue qu'après coup).

## Architecture de la visionneuse

`viewer.py` sert une page statique et une API JSON :
- `GET /data?view=stats|mesures|registres|detail|serie&...` — requêtes SQLite **paramétrées**
  (jamais de SQL concaténé avec des données utilisateur), pagination `LIMIT/OFFSET`,
  filtres validés par regex (dates `YYYY-MM-DDTHH:MM`, motifs hexa, nombres culture-invariants) ;
- `GET /poll?reg=XXXX` — lecture live via TCP ebusd (`hex 3c200002XXXX`) ;
- assets Chart.js servis localement (`viewer_assets/`), aucun CDN ni réseau externe ;
- base ouverte en mode **WAL** (lectures du viewer concurrentes des écritures du dump),
  index `mesures(register, timestamp)` et `mesures(timestamp)` créés au démarrage ;
- journalisation console + `logs/viewer.log` : chaque trace de graphe et lecture live.

Serveur accessible **depuis localhost uniquement** : il ne doit jamais être exposé.

## Prérequis

- **ebusd** joignable sur le réseau (configuration dans `ebusd.conf.yaml`) ;
- **Python 3** pour la visionneuse (stdlib uniquement) ; PowerShell 5.1+ pour le dump ;
- Aucune autre dépendance. `viewer_assets/` est téléchargé à la première exécution
  (Chart.js) ; `tools/sqlite3.exe` est fourni pour le dump.
