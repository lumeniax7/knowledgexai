# Rapport de tests — phases 2-3 (exécutés dans l'espace de développement)

**Résultat : 14 tests automatisés réussis** (`python -m pytest tests`).

## Vérifié pour de vrai
- Word : sections (titres) et tableaux, avec référence « section ».
- Excel : formules conservées (`A3: =SUM(A1:A2)`), références « feuille, lignes a-b ».
- PDF texte : référence de page. PDF scanné et image : OCR (testé en anglais).
- PDF protégé, fichier corrompu, fichier trop gros : refus avec message clair, sans bloquer le reste.
- CSV, HTML (scripts retirés), JSON, PPTX (diapos), RTF (via LibreOffice).
- Recherche exacte avec références ; passages courts conservés (défaut corrigé pendant ces tests).
- API : authentification, blocage après 5 échecs (HTTP 429) + journal de sécurité.
- RAG : consignes anti-injection présentes, faux `</extrait>` neutralisé, lien `javascript:` supprimé,
  corpus sans résultat → message de refus SANS appel au modèle.

## NON vérifié (à faire sur votre PC)
- Connexion Google Drive (OAuth encore à implémenter, phase 4) et synchronisation réelle.
- Recherche sémantique réelle : les tests utilisent de faux embeddings (câblage seulement).
- Qualité des réponses du modèle d'IA, y compris « recette pour les maux de tête ».
- OCR en français : seul le pack anglais était disponible ici ; installez `fra` pour Tesseract.
- Extraction .xls, formules .xls (le format ne les fournit pas), résultats de formules Excel jamais
  recalculés (affichés « None » tant que le fichier n'a pas été enregistré par Excel).
- Interface mobile, installation PWA.
