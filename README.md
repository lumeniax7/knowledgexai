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
