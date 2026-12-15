# Rapport de tests — audit/correction Drive (exécutés dans un bac à sable, SANS accès à Google Drive, Render ni IA)

**34 tests automatisés exécutés, 34 réussis** (`python -m pytest tests`) : 14 existants (aucune régression) + 20 nouveaux (`tests/test_sync.py`).

## Vérifié (avec mocks : faux service Drive, faux embeddings)
- `GOOGLE_SA_FILE` absent / chemin inexistant / JSON invalide (sans fuite de la clé) → `DriveError` explicite.
- Dossier non partagé (HTTP 404) → message « partagez avec <client_email> ».
- Pagination (2 pages), récursivité, ignore `~$*` et `.js`, compte les formats non pris en charge.
- Dossier vide / sans format pris en charge → avertissement expliqué (plus de « Terminé » muet).
- Compteurs détecté / téléchargé / indexé / sans texte / en erreur / passages ; fichier sans texte jamais compté « indexé ».
- Erreur de téléchargement ou d'extraction → visible dans l'API, conservée en base, retentée à la synchro suivante.
- Modèle d'embeddings indisponible → erreur bloquante claire (au lieu d'échecs silencieux fichier par fichier).
- Incrémental : rien retraité si inchangé ; fichier modifié remplacé ; fichier supprimé purgé ; listage vide inattendu ne purge pas.
- OCR indisponible → erreur explicite (PDF scanné et image).
- API : routes protégées (dont `/api/diagnostic`), statut, diagnostic sans secret, IA indisponible signalée (HTTP 502).
- Démarrage réel d'`uvicorn` + appels HTTP sur `/api/status`, `/api/diagnostic`, `/api/sync`, page d'accueil.

## NON vérifié (impossible ici)
- Connexion réelle à Google Drive (aucun identifiant) : droits du compte de service, partage du dossier, export des Google Sheets en .xlsx.
- Build de l'image Docker (pas de Docker ici) : paquets `tesseract-ocr*`, options `--proxy-headers`, variable `$PORT`.
- Recherche sémantique réelle (embeddings factices) et qualité des réponses du modèle IA.
- Comportement mémoire / persistance sur Render ; chargement réel de `sentence-transformers`.
- Tests dépendants de `tesseract` / `soffice` : réussis ici car installés dans le bac à sable (le Dockerfile corrigé installe Tesseract ; LibreOffice reste optionnel).
