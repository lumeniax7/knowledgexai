# Ma bibliothèque — recherche IA sur ton dossier Drive

Tu tapes une question → le système cherche dans tes fichiers (sens + mots-clés) → l'IA répond **uniquement** à partir d'eux, avec les sources.

## 1. Accès Google Drive (une seule fois)
1. console.cloud.google.com → nouveau projet → activer **Google Drive API**.
2. IAM → Comptes de service → créer → Clés → JSON → enregistre-le ici sous `service-account.json`.
3. Dans Drive, **partage le dossier** avec l'e-mail du compte de service (rôle Lecteur).

## 2. Installation
```bash
cp .env.example .env        # remplis APP_PASSWORD et ta clé IA (ou LLM_PROVIDER=ollama)
python -m venv .venv && source .venv/bin/activate   # Windows : .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app:app --host 0.0.0.0 --port 8000
```
Ouvre http://localhost:8000 → **Synchroniser** (la 1re fois peut durer plusieurs minutes ; ensuite seuls les fichiers modifiés sont relus).

## 3. Mobile / en ligne
- Même Wi-Fi : `http://IP-DU-PC:8000` puis « Ajouter à l'écran d'accueil ».
- Depuis partout : Cloudflare Tunnel (`cloudflared tunnel --url http://localhost:8000`) ou un VPS avec le `Dockerfile`. Garde `APP_PASSWORD` actif.

## Ce qui est lu
PDF, Word, Excel (.xlsx/.xls), Google Docs/Sheets/Slides, txt, md, csv, json. Les fichiers web (js, css, html) sont ignorés.

## Confidentialité
Avec `anthropic`, seuls les extraits retenus pour la question sont envoyés à l'API. Avec `ollama`, rien ne quitte ta machine.

## Déploiement sur Render (important)

**Variables d'environnement** : `APP_PASSWORD`, `DRIVE_FOLDER_ID`, `GOOGLE_SA_FILE`, `ANTHROPIC_API_KEY` (ou `LLM_PROVIDER=ollama`).

**Compte de service** : dans Render → *Environment → Secret Files*, créez `service-account.json` (contenu = clé JSON), puis
`GOOGLE_SA_FILE=/etc/secrets/service-account.json`. Ne committez jamais ce fichier (le `.gitignore` l'exclut).
Partagez le dossier Drive avec l'adresse `client_email` du compte de service (rôle Lecteur).

**Diagnostic** : bouton *Diagnostic* de l'interface (ou `GET /api/diagnostic`) : vérifie chaque maillon (variables, clé JSON,
accès au dossier, listage, OCR, modèle, IA, base) et indique précisément ce qui bloque, sans afficher de secret.

**Persistance** : l'index SQLite est dans `DB_PATH` (défaut `data/index.db`). Sur une instance Render gratuite, le système de
fichiers est éphémère : l'index est perdu à chaque redéploiement ou redémarrage (y compris après mise en veille) → il faut
re-synchroniser. Un disque persistant Render (payant) règle cela : montez-le et réglez `DB_PATH=/chemin/du/disque/index.db`.
Alternative gratuite : `AUTO_SYNC=1` (ré-indexe au démarrage si l'index est vide), à n'utiliser que si la mémoire le permet.

**Synchronisation planifiée** : `.github/workflows/drive-sync.yml` déclenche une synchronisation incrémentale toutes les
15 minutes (et peut être lancée manuellement depuis GitHub Actions). Dans les paramètres du dépôt GitHub, créez le secret
`APP_PASSWORD` avec la même valeur que la variable Render `APP_PASSWORD`. Le workflow appelle Render et attend la fin de la
synchronisation ; il ne contient ni clé Google ni mot de passe en clair. Le balayage Drive est récursif à chaque passage,
mais les fichiers inchangés ne sont ni téléchargés ni ré-extraits. Les tâches cron GitHub peuvent être retardées ou ignorées
lors de forte charge ; Render Free peut aussi être endormi et requérir un démarrage à froid. Cette architecture ne garantit
donc pas une exécution exacte à la minute, ni la fin d'un traitement dépassant le délai maximal du workflow. Le déclenchement
externe ne rend pas le stockage SQLite éphémère persistant.

**Mémoire** : `sentence-transformers` + PyTorch + le modèle multilingue consomment beaucoup de RAM. Sur 512 Mo, le processus
peut être tué (OOM) pendant la première synchronisation : consultez les *Metrics*/journaux Render.

**Formats** : l'OCR (Tesseract fr+en) est installé par le Dockerfile. `.doc/.ppt/.rtf` exigent LibreOffice :
build arg Docker `WITH_LIBREOFFICE=1` (image beaucoup plus lourde). Sans lui, ces fichiers sont signalés *en erreur* (jamais « indexés »).
