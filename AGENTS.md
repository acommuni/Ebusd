# AGENTS.md — Guide pour agents travaillant sur ce dépôt

Projet d'audit de registres eBUS (chaudière Vaillant/Mira) : dump massif vers SQLite,
visionneuse web locale. Lire le `README.md` avant toute modification.

## Architecture (à respecter)

```
ebusd.conf.yaml (config unique) ─► dump_registres.py ─► data/dump_registres.sqlite (WAL)
                                      │                        │
                                      └──► logs/*.csv          └─► viewer.py (API JSON) ─► viewer/index.html
```

- **viewer.py** : serveur HTTP (stdlib pure, `ThreadingHTTPServer`), lié à 127.0.0.1 uniquement.
- **viewer/index.html** : page unique, appelle `/data` et `/poll`. Pas de framework.
- **dump_registres.py** (Python) : boucle de lecture via TCP ebusd, décodage multi-formats, écriture par batchs. Options : `--minutes N`, `--csv-only` (registres du CSV uniquement), `--exclude-errors`. BAT : `dump_registres.bat`, `dump_csv.bat`. Le PS1 historique reste en référence.
- Le viewer PowerShell (`archive/powershell/viewer.ps1`) est archivé : tout évolue en Python, ne plus y investir.

## Règles impératives

1. **Sécurité SQL** : toute requête utilise des placeholders `?` + tuple de paramètres.
   Jamais de f-string interpolant une valeur utilisateur dans le SQL. Les filtres sont
   validés par regex côté serveur (dates, motifs hexa, nombres) — colonnes sur liste blanche.
2. **Nombres** : formater avec culture invariante (point décimal) dans tout SQL construit.
   (Piège PowerShell : la culture fr produit des virgules.)
3. **Sécurité réseau** : le serveur reste sur localhost. Ne jamais ajouter de tunnel,
   de binding 0.0.0.0 ou d'exposition publique.
4. **Base vivante** : le dump écrit en continu. Le viewer ouvre la base en mode WAL,
   avec `timeout`, et ne la modifie pas (sauf PRAGMA/index au démarrage).
   Ne pas servir de copies "à chaud" du fichier vers le navigateur.
5. **Config** : tout réglage (IP, ports, plages, chemins CSV) passe par `ebusd.conf.yaml`.
   Les mini-parseurs (PS et Python) doivent gérer les mêmes sections : `ebusd`, `viewer`, `csv` (`file`, `templates`), `audit`.
6. **Compatibilité API** : la page `viewer/index.html` et `viewer.py` évoluent ensemble.
   Toute modification de `/data` doit rester rétro-compatible ou inclure la page.

## Schéma des données

Table `mesures` (toutes colonnes TEXT) :
`register, timestamp, reply, csv_id, enum, nn, ign, uch, uch_signed, bcd,
uin_le, uin_le_div10, sin_le, sin_le_div10, uin_be, uin_be_div10, uin3_le, uin3_le_div10, erreur`

Tous les formats décodés sont stockés : le choix du "bon" format se fait à l'affichage.

## Formats ebusd (définis dans le CSV de config)

- Colonne 7 = registre (hex4). Champs : blocs de **6 colonnes** `(nom, part, type, divider, unit, comment)` à partir de la colonne 8 (piège : un stride de 5 décale tout).
- Types (doc officielle ebusd) : `IGN` = **données ignorées** (n octets, jamais une valeur) ; les bits sont `BI0`-`BI7` ; `UCH`/`SCH`/`D1B` (1 octet), `BCD:n` (n octets, `BCD`=1 octet 0-99, `BCD:2`=2 octets 0-9999), `PIN` (BCD 2 octets, **gros-boutiste**, défaut 2 octets), `HCD:n` (hexa, petit-boutiste), `UIN`/`SIN` (2 octets petit-boutiste, SIN signé), `ULG`/`SLG` (4 octets), `D1C` (/2), `FLT` (/1000), `D2B` (/256), `D2C` (/16).
- **Endianness BCD/HCD** (source test_data.cpp d'ebusd) : petit-boutiste — octets `26 01` → `126` ; `PIN` seul est gros-boutiste (`12 34` → `1234`). Types à chiffres (`D1B`, `D1C`, `BI6:2`...) : le regex de type doit accepter lettres ET chiffres, sinon le champ n'est jamais décodé.
- **Bits** : plusieurs champs `BIx` partagent un même octet ; un champ non-bits qui suit démarre à l'octet suivant.
- **Types du CSV Mira couverts par `decode_telegram`** : `UCH/SCH/D1B/D1C`, `BCD:n`, `PIN`, `HCD:n`, `UIN/SIN`, `U3N/S3N` (3 octets, petit-boutiste, S3N signé), `ULG/SLG`, `BI0`-`BI7`, `IGN`. Non couverts (affichés vides) : types heure/date (`HTM`, `VTM`, `TTM`...), chaînes (`STR`, `HEX`, `HDA`) et gros-boutistes `UIR`/`SIR`. `FLT` (source datatype.h) est un format signe+mantisse 11 bits+exposant 4 bits `(0.01·m)·2^e`, pas une division ; non utilisé dans le CSV Mira.
- Source de référence des sémantiques : `datatype.h` / `datatype.cpp` / `test_data.cpp` d'ebusd (commit 38db2d2) : flags `BCD/REV/SIG/IGN/REQ/HCD/EXP`, `NULL_VALUE` = `"-"`, diviseur négatif = réciproque.
- Diviseur (semantique ebusd, source datatype.cpp) : `> 1` = division ; `< 0` = **multiplication** par -div ; dans le viewer, seule la division /10 est appliquée à l'affichage (convention projet), les multiplications négatives le sont aussi. Valeur de remplacement ebusd (ex. 0xff) : affichée brute, pas masquée en "-".
- `IGN` ne s'affiche jamais : chercher un champ valeur dans le même télégramme.
- Templates (`_templates.csv`) : nom, type, valeurs `0=off;1=on`. Un type de champ peut être un nom de template (ex. `onoff`).
- Diviseur : `/10` appliqué à l'affichage ; les autres diviseurs → afficher la valeur brute.
- Si la clé d'enum est absente → valeur brute. L'unité est une colonne séparée.

## Journalisation

`viewer.py` journalise dans la console ET `logs/viewer.log` (via `log()`) :
tracés de séries, lectures live, filtres actifs. Utiliser `log()` pour tout évènement utile.

## Tester avant de livrer

0. `test_decode.bat` : suite de tests du décodage (vecteurs tirés de `test_data.cpp`
   d'ebusd, commit 38db2d2). Doit afficher `0 echec` ; les "ecarts documentes"
   (valeurs de remplacement affichées brutes) sont volontaires ;
1. `python viewer.py` démarre sans exception, crée les index, ouvre le navigateur ;
2. vues Mesures et Registres répondent (`/data?view=stats`, `view=registres`) ;
3. un filtre registre (`Entrée` dans le champ) filtre réellement ;
4. Ctrl+F5 recharge la page à jour (Cache-Control: no-store déjà en place) ;
5. le dump tourne en parallèle : vérifier qu'aucun blocage/erreur WAL n'apparaît.
