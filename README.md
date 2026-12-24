# UPAI

Studio vidéo avec une interface autonome `index.html` et une API FastAPI. Les fonctions qui demandent un fournisseur restent indisponibles tant que leur service et leur clé ne sont pas configurés.

Pour reprendre le travail, consulter [HANDOFF.md](HANDOFF.md) pour l’état, les vérifications, les limites connues et les prochaines étapes.

## Installation

Prérequis : Python 3.11+, FFmpeg, FFprobe et un projet Supabase. Docker Compose v2 est requis pour VoiceStudio.

```powershell
cd UPAI
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn backend.main:app --reload
```

Ouvrir `http://127.0.0.1:8000`. Sans configuration Cloud, le serveur démarre en mode de configuration et affiche la page publique; les fonctions privées restent indisponibles. Renseigner dans `.env` Supabase, PostgreSQL, le service de modération et les clés des fournisseurs voulus. Appliquer les migrations `0000` à `0012` et garder le bucket `upai-media` privé. `.env.example` répertorie les variables.

## Fournisseurs

Kling, Runway, Veo et Luma passent par des adaptateurs FastAPI. VoiceStudio fournit voix, clonage, musique, bruitages et transcription. Le ZIP contient la source VoiceStudio `0.6.2-beta.1` dans `vendor/voicestudio-source`; Compose construit le service à partir de cette source :

```powershell
docker compose --profile audio up -d --build
```

La source AudioGPT de l’archive fournie est conservée dans `vendor/audiogpt-source` pour référence. Son `LICENSE` racine est vide; son lanceur demande deux périphériques CUDA, télécharge ses modèles et active un partage Gradio public. Elle n’est donc pas lancée par UPAI. Les créations audio utilisées par l’application passent par VoiceStudio.

Docker avec Compose v2 et un accès réseau sont nécessaires pour télécharger les images de base et construire le service. Définir une clé aléatoire `OMNIVOICE_API_KEY` dans `.env`; la même valeur protège VoiceStudio et authentifie FastAPI. `VOICESTUDIO_URL` vaut `http://127.0.0.1:3900` pour le lancement local. VoiceStudio télécharge ses modèles au premier usage; leur taille, licence et conditions d’utilisation dépendent du modèle choisi. Les fonctions sans prix configuré restent désactivées.

Le storyboard découpe le texte source en plans hiérarchisés et modifiables. Il utilise l’API Responses configurée par `OPENAI_API_KEY` et `UPAI_STORYBOARD_MODEL`, après le contrôle `MODERATION_URL`; si l’un de ces services manque, l’action reste désactivée. Le script source est conservé dans le document du projet. Les nouveaux plans sont ajoutés sans écraser les modifications faites pendant la demande. Chaque plan peut réutiliser une image de personnage comme première image ou référence. Le lot est refusé si le fournisseur choisi ne prend pas ces images en charge.

Kling Motion Control demande une image de personnage et une vidéo de mouvement. Le prompt et ses exclusions totalisent au plus 2 200 caractères. La vidéo peut durer 3 à 10 secondes quand l’orientation suit l’image, ou 3 à 30 secondes quand elle suit la vidéo. Le mode produit une variante en 720p ou 1080p; la fréquence d’images est fixée par Kling. Il ne reprend pas l’audio de la vidéo de référence. Le pinceau de mouvement est disponible en mode image vers vidéo lorsque `KLING_IMAGE_MODEL=kling-v1` et que les URL média signées sont configurées. Il permet de peindre une zone mobile avec trajectoire ou une zone fixe; ces masques sont privés et doivent appartenir au compte connecté. Les clips avec pinceau durent 5 secondes en 720p ou 1080p. Kling 4.0 reste le réglage par défaut.

La bibliothèque média avance par pages de 100 éléments et les projets par pages de 50, avec un curseur stable par propriétaire; les créations anciennes restent accessibles sans plafond fixe. Le montage enregistre plusieurs instances d’un média, la découpe, les offsets source, le volume et les transitions. Le storyboard conserve les images de référence choisies; les lots se bloquent quand le fournisseur ou le modèle ne peut pas toutes les utiliser. L’export inclut le document du projet et les octets des médias référencés; il échoue si une référence est manquante. Le calcul des packs applique la règle fournie de 7 crédits par dollar. La page d’accueil et son récit utilisent des images locales sélectionnées dans le package source fourni. Le hero, les quatre chapitres, les légendes et les cadres ont été repris avec des rayons adaptés aux écrans; les polices Archivo et Barlow Condensed sont conservées.

## Mémoire et réutilisation

La migration `0012_upai_memory_registry.sql` ajoute le registre privé des assets, versions, profils et droits. Les routes authentifiées `/api/memory/assets`, `/api/memory/search`, `/api/memory/reuse/evaluate` et `/api/memory/assets/{id}` indexent, recherchent, évaluent et révoquent des ressources du propriétaire courant. Un droit réutilisable doit être fourni explicitement avec `rights.grant_reference`; son état par défaut est inconnu. Les évaluations exactes demandent une empreinte identique. L’adaptation reste une proposition, et le calcul n’est jamais déclaré exécuté sans Runtime partenaire. Le détail de conception, les critères P0 et les phases d’intégration se trouvent dans [docs/memory-reuse-architecture.md](docs/memory-reuse-architecture.md).

L’authentification reprend les modes connexion, inscription et récupération du package joint dans une mise en page image et formulaire sur ordinateur, adaptée au mobile. Elle ajoute l’affichage du mot de passe et l’envoi d’un lien Supabase. Les visuels du récit sont locaux; les polices Archivo et Barlow Condensed restent celles de l’application UPAI.

Le choix de variantes lance une tâche réservée par variante. Le coût affiché couvre l’ensemble; lorsqu’un modèle accepte le seed, sa valeur augmente d’une unité pour chaque variante suivante.

Le panneau Administration apparaît uniquement pour les comptes ayant le rôle `admin`. Il permet de parcourir les comptes Auth par pages, de consulter les crédits, les tâches et les événements récents, d’accorder ou de retirer le rôle admin et d’ajuster les crédits. Les actions de rôle et de crédit sont revérifiées côté serveur et consignées dans `public.security_events`.

## Vérifications

```powershell
python -m unittest discover -s tests -v
```

La suite locale exécute 82 tests, y compris les contrôles de modération et de schéma du storyboard, le routage de tâche Kling V1, le masquage de capacité et la présence des sources VoiceStudio et AudioGPT dans le package. `compileall` et la syntaxe JavaScript embarquée ont aussi été vérifiés. Les validations locales ne remplacent pas les essais avec les clés de fournisseurs.

Les tests couvrent le calculateur de crédits UPAI (montants, ratio et niveaux), la présence dans `.env.example` de chaque variable lue par le backend, les curseurs stables média et projet limités au propriétaire, les contrats Kling 4.0 et Motion Control 3.0, Luma Ray 3.2, Veo 3.1 et Runway, les routes VoiceStudio de voix, profils, musique et bruitages, le démarrage sans Cloud configuré, le flux SSE des tâches avec contrôle du propriétaire et déduplication des états inchangés, les reprises bornées de suivi, la segmentation de 60 secondes en deux clips de 30 secondes, l’export du document et des octets médias référencés, ainsi que les exports FFmpeg MP4, WebM et GIF avec offsets source et mixage audio; le débit vidéo s’applique au MP4/WebM et est désactivé pour le GIF. Ils ne remplacent pas les essais réseau avec des clés actives.

La source AudioGPT jointe est conservée dans `vendor/audiogpt-source`; elle n’est pas activée dans UPAI. Son lanceur demande `OPENAI_API_KEY`, charge des modèles sur `cuda:0` et `cuda:1`, puis démarre Gradio avec partage public. VoiceStudio couvre les fonctions audio du runtime; ses modèles ont leurs propres licences, dont les poids OmniVoice marqués CC-BY-NC. Voir [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) avant tout usage commercial. Le paquet UPAI fourni a servi au calcul des crédits (7 crédits par dollar) et le paquet HTML a servi de référence, sans reprendre ses effets visuels interdits.
