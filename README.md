# UPAI

Studio vidéo avec une interface autonome `index.html` et une API FastAPI. Les fonctions qui demandent un fournisseur restent indisponibles tant que leur service et leur clé ne sont pas configurés.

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

Ouvrir `http://127.0.0.1:8000`. Sans configuration Cloud, le serveur démarre en mode de configuration et affiche la page publique; les fonctions privées restent indisponibles. Renseigner dans `.env` Supabase, PostgreSQL, le service de modération et les clés des fournisseurs voulus. Appliquer les migrations `0000` à `0011` et garder le bucket `upai-media` privé. `.env.example` répertorie les variables.

## Fournisseurs

Kling, Runway, Veo et Luma passent par des adaptateurs FastAPI. VoiceStudio fournit voix, clonage, musique, bruitages et transcription. Le profil Docker télécharge l’image GHCR correspondant à la version source `0.6.2-beta.1` de l’archive fournie; l’image elle-même n’est pas incluse dans `UPAI.zip` :

```powershell
docker compose --profile audio up -d
```

Renseigner `OMNIVOICE_API_KEY` et `VOICESTUDIO_URL` dans `.env`. Docker et un accès réseau à GHCR sont nécessaires pour télécharger l’image; VoiceStudio télécharge ensuite ses modèles (environ 4 Go) et peut demander leur installation ou acceptation depuis son service. Les fonctions sans prix configuré restent désactivées.

Le storyboard découpe le texte source en plans hiérarchisés et modifiables. Il utilise l’API Responses configurée par `OPENAI_API_KEY` et `UPAI_STORYBOARD_MODEL`, après le contrôle `MODERATION_URL`; si l’un de ces services manque, l’action reste désactivée. Le script source est conservé dans le document du projet. Les nouveaux plans sont ajoutés sans écraser les modifications faites pendant la demande. Chaque plan peut réutiliser une image de personnage comme première image ou référence. Le lot est refusé si le fournisseur choisi ne prend pas ces images en charge.

Kling Motion Control demande une image de personnage et une vidéo de mouvement. Le prompt et ses exclusions totalisent au plus 2 200 caractères. La vidéo peut durer 3 à 10 secondes quand l’orientation suit l’image, ou 3 à 30 secondes quand elle suit la vidéo. Le mode produit une variante en 720p ou 1080p; la fréquence d’images est fixée par Kling. Il ne reprend pas l’audio de la vidéo de référence. Le pinceau de mouvement reste désactivé; aucun adaptateur fourni n’accepte un masque de trajectoire.

La bibliothèque média avance par pages de 100 éléments et les projets par pages de 50, avec un curseur stable par propriétaire; les créations anciennes restent accessibles sans plafond fixe. Le montage enregistre plusieurs instances d’un média, la découpe, les offsets source, le volume et les transitions. Le storyboard conserve les images de référence choisies; les lots se bloquent quand le fournisseur ou le modèle ne peut pas toutes les utiliser. L’export inclut le document du projet et les octets des médias référencés; il échoue si une référence est manquante. Le calcul des packs applique la règle fournie de 7 crédits par dollar. Les images de la page d’accueil viennent d’Unsplash, avec crédit affiché et image locale de secours.

Le choix de variantes lance une tâche réservée par variante. Le coût affiché couvre l’ensemble; lorsqu’un modèle accepte le seed, sa valeur augmente d’une unité pour chaque variante suivante.

Le panneau Administration apparaît uniquement pour les comptes ayant le rôle `admin`. Il permet de parcourir les comptes Auth par pages, de consulter les crédits, les tâches et les événements récents, d’accorder ou de retirer le rôle admin et d’ajuster les crédits. Les actions de rôle et de crédit sont revérifiées côté serveur et consignées dans `public.security_events`.

## Vérifications

```powershell
py -m unittest discover -s tests -v
```

La suite locale exécute 66 tests, y compris les contrôles de modération et de schéma du storyboard. `compileall`, la syntaxe JavaScript embarquée, les 50 tests React, TypeScript, ESLint ciblé et le build Vite/Nitro ont aussi été vérifiés. Les validations locales ne remplacent pas les essais avec les clés de fournisseurs.

Les tests couvrent le calculateur de crédits UPAI (montants, ratio et niveaux), la présence dans `.env.example` de chaque variable lue par le backend, les curseurs stables média et projet limités au propriétaire, les contrats Kling 4.0 et Motion Control 3.0, Luma Ray 3.2, Veo 3.1 et Runway, les routes VoiceStudio de voix, profils, musique et bruitages, le démarrage sans Cloud configuré, le flux SSE des tâches avec contrôle du propriétaire et déduplication des états inchangés, les reprises bornées de suivi, la segmentation de 60 secondes en deux clips de 30 secondes, l’export du document et des octets médias référencés, ainsi que les exports FFmpeg MP4, WebM et GIF avec offsets source et mixage audio; le débit vidéo s’applique au MP4/WebM et est désactivé pour le GIF. Ils ne remplacent pas les essais réseau avec des clés actives.

AudioGPT a été examiné, mais son fichier `LICENSE` est vide; son lanceur exige `OPENAI_API_KEY`, charge des modèles sur `cuda:0` et `cuda:1`, puis démarre Gradio en partage public. Son code n’est pas inclus. VoiceStudio couvre les fonctions audio via une API locale; ses modèles ont leurs propres licences, dont les poids OmniVoice marqués CC-BY-NC. Voir [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) avant tout usage commercial. Le paquet UPAI fourni a servi au calcul des crédits (7 crédits par dollar) et le paquet HTML a servi de référence, sans reprendre ses effets visuels interdits.
