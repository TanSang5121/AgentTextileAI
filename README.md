TextileAI — v1.1.0 ( Apllication en Vietnamienne )

Assistant métier local pensé pour garder vos données privées, centraliser vos échanges et sécuriser les actions sensibles.

Ce qui est inclus dans la v1.1.0 :
- Moteur 100 % local et confidentiel : tourne avec Ollama, qwen3:4b-instruct et qwen3-embedding:0.6b. Rien ne part sur Internet.
- Superviseur interlocuteur unique : répond directement aux salutations et questions générales (avec date et heure réelles), et délègue en interne vers 5 agents isolés : Documentation, Textile, Sales, Production et Management.
- Mémoire et règles maîtrisées : mémoire persistante par agent dans SQLite, bouton Hoàn tác pour annuler, bouton Làm mới chat pour repartir à zéro, et règles métier YAML validées avant enregistrement.
- RAG isolé et surveillance temps réel : lecture des fichiers PDF, Word et Excel, déduplication SHA-256, recherche directe par nom de fichier et indexation automatique par dossier.
- Sécurité métier et Zalo PC : confirmation obligatoire avant toute écriture, corbeille interne restaurable, et automatisation Zalo PC limitée à zalo_templates.yaml et une liste blanche de groupes.
- Déploiement propre : Setup_TextileAI_v1.1.0.exe installe ou met à jour le logiciel sans jamais toucher à Documents\TextileAI_Data\.

Vue d'ensemble :
Utilisateur
   |
   v
Superviseur (point d'entrée unique)
   |-- Réponses directes (salutations, généralités, date/heure...)
   |-- 5 agents isolés : Documentation, Textile, Sales, Production, Management
          |-- Mémoire SQLite par agent + règles YAML validées
          |-- RAG local (PDF, Word, Excel, SHA-256, dossiers surveillés)
          |-- Sécurité : confirmation d'écriture, corbeille restaurable, Zalo PC encadré

Installation :
1. Lancez Setup_TextileAI_v1.1.0.exe.
2. Validez l'installation : vos données dans Documents\TextileAI_Data\ restent intactes.
3. Vérifiez qu'Ollama tourne avec qwen3:4b-instruct et qwen3-embedding:0.6b.
