# Passation UPAI

Ce dépôt est prêt à être repris par un autre développeur. Branche de travail: `main`. Dépôt: `https://github.com/Sanakeita/UpAi_buildpr.1`. Le commit de référence au moment de cette note est `854a59f`.

## État actuel

- Interface autonome dans `index.html`; API FastAPI dans `backend/`.
- Le hero et les quatre chapitres du scroll-telling utilisent des images locales extraites de `upai-source.zip`, sous `assets/story/`. Les polices utilisées sont Archivo et Barlow Condensed.
- L’authentification conserve l’intégration Supabase: connexion, inscription, nom de profil facultatif, affichage du mot de passe et envoi d’un lien de récupération. L’interface reprend les motifs du `Auth.tsx` joint dans une mise en page HTML/CSS adaptée au projet. Le traitement du retour de récupération pour définir un nouveau mot de passe reste à vérifier/compléter.
- Sources VoiceStudio et AudioGPT conservées sous `vendor/`; AudioGPT n’est pas lancé par défaut. Lire `THIRD_PARTY_NOTICES.md` avant distribution ou usage commercial.
- Les tests locaux comptent 82 cas et passaient au dernier contrôle. Commande: `python -m unittest discover -s tests -v`.

## Mémoire et réutilisation

Les deux dossiers Word sont documentés dans `docs/memory-reuse-architecture.md`. Le premier socle API existe dans `backend/memory.py`, avec les routes `/api/memory/*`, audit des décisions et migration `migrations/0012_upai_memory_registry.sql`. La migration 0012 doit être appliquée à Supabase avant le démarrage Cloud.

Ce socle n’est pas encore relié au formulaire de génération. Il ne fournit pas de SDK partenaire, de connecteur externe, de recherche multimodale ni d’exécution Runtime. Les empreintes de demande sont encore fournies à l’évaluation; la prochaine étape P0 est de les calculer côté serveur et de proposer les actifs compatibles dans l’atelier. Toute compatibilité incertaine doit continuer à revenir à la génération standard.

## Déploiement et reprise

Le code est poussé sur GitHub `main`. Aucun workflow ni cible de déploiement web n’est configuré dans ce dépôt. Un push met à jour la source GitHub; il ne publie pas à lui seul une instance FastAPI. Avant de promettre une URL en ligne, identifier l’hébergeur et configurer variables `.env`, PostgreSQL/Supabase, migrations, stockage privé, FFmpeg et services fournisseurs.

Pour lancer localement, suivre `README.md`. Éviter les push forcés ou toute réécriture de l’historique: le dépôt est relié à Lovable.
