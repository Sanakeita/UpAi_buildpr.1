# Mémoire et réutilisation UPAI

Ce dossier traduit les spécifications externe et interne jointes en périmètre livrable et en état vérifiable. UPAI reste l’atelier de création. La mémoire intervient dans le parcours existant et peut être ignorée à chaque demande.

## Socle livré dans cette version

- Registre `upai_backend.memory_assets` avec identifiant stable, propriétaire, projet, version, filiation, représentation, empreinte, métadonnées, profil de modèle, visibilité et état des droits.
- Recherche limitée au compte courant et, si demandé, au projet détenu par ce compte. Aucun crawl Internet ni indexation automatique de bibliothèques tierces.
- Routes authentifiées `POST /api/memory/assets`, `POST /api/memory/search`, `GET /api/memory/assets/{id}`, `POST /api/memory/reuse/evaluate` et `DELETE /api/memory/assets/{id}`.
- Journalisation des indexations, évaluations et révocations dans `public.security_events`.
- Réutilisation exacte seulement si l’empreinte de demande correspond et les droits sont actifs. L’adaptation renvoie une proposition à confirmer par le moteur. Le réemploi de calcul reste une indication candidate, avec `runtime_execution=false` tant qu’un adaptateur partenaire n’a pas validé les conditions d’exécution.
- Les actifs révoqués sont exclus de la recherche et ne peuvent plus être récupérés par l’API.

Appliquer `migrations/0012_upai_memory_registry.sql` après les migrations `0000` à `0011`. Le démarrage Cloud exige maintenant cette migration.

## Contrat et décisions de sûreté

Le registre garde des métadonnées et des références; les fichiers lourds restent dans le stockage privé UPAI ou chez le partenaire. Les enregistrements visibles par l’API sont filtrés par `owner_id`. Les dossiers partagés avec des partenaires, les SDK publics, les connecteurs locaux, l’index multimodal et les Runtime restent inactifs jusqu’à ce qu’un mécanisme d’autorisation et un contrat d’exécution partenaire soient livrés.

Les statuts d’évaluation sont `exact`, `adaptation_candidate`, `compute_candidate` ou `none`. Un modèle absent, un droit inconnu, un actif introuvable ou un profil non identique n’autorise jamais un cache de calcul. Le repli est la génération habituelle.

## Suite à réaliser

### P0 — pilote image et audit

- Construire l’empreinte de demande côté serveur à partir du modèle et de sa version, du prompt, du seed, des paramètres, références, format et contraintes de sécurité.
- Relier l’enregistrement des assets aux résultats et versions de projet existants; empêcher une filiation vers un actif d’un autre propriétaire.
- Ajouter un flux d’autorisation explicite des espaces connectés, la suppression/révocation propagée et des cas d’intégration multi-compte.
- Mesurer latence, coût et qualité de la recherche et de l’adaptation, puis faire apparaître une proposition explicable dans l’écran de génération.

### P1 — intégration partenaire

- Stabiliser l’API versionnée des contrats indiqués dans le dossier externe (`assets/index`, `assets/search`, `reuse/evaluate`, `reuse/execute`, `compatibility/check`, `events`).
- Publier un SDK de référence, un connecteur local, des scopes minimaux, des clés d’idempotence, des délais et un format de provenance.
- Ajouter masques, profondeur, keyframes et autres représentations structurées uniquement avec des adaptateurs qui déclarent leurs capacités.

### P2 — Runtime

- Ajouter un Runtime seulement après accord d’un partenaire et tests sur modèle, version, architecture, scheduler, paramètres, matériel et format de cache.
- Exiger une preuve de compatibilité et une autorisation locale avant chargement. Toute réponse `indeterminate` est refusée pour la réutilisation de calcul.

## Validation d’un pilote

- Un propriétaire indexe, retrouve, versionne et révoque un actif.
- Un autre compte ne peut ni chercher ni lire cet actif.
- Le droit révoqué bloque les évaluations suivantes.
- L’exact ne passe qu’avec une empreinte strictement identique.
- Un calcul de compatibilité inconnu revient à `none` et garde la génération standard.
- Les événements sont auditables et n’incluent pas de contenu média privé.
