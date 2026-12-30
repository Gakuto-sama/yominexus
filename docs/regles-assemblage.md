# Revue des règles d’assemblage

Cette revue couvre le parcours d’un manga depuis les fichiers téléchargés jusqu’au retrait des chapitres. Les contrôles de publication et de retrait s’appliquent à des instants différents. Une validation du sommaire ne garantit ni la présence ultérieure des fichiers ni la lisibilité du CBZ publié.

## Ordre des décisions

| Étape | Code responsable | Règle et limite |
| --- | --- | --- |
| Identité | work_identity.py, requests_manager.py | Vérifier le serveur, la source, la destination et les identifiants. Un titre seul ne justifie pas une fusion. |
| Disponibilité | chapter_availability, inventory | Un complément peut couvrir une absence si le fichier et son lien sont vérifiés. Plusieurs candidats ambigus restent à examiner. |
| Nature des archives | yn_runtime/native_rules.py | Un fichier long déclenche un contrôle. Les seuils de détection ne définissent jamais le nombre de chapitres d’un tome. |
| Import natif | native_preview, _register_native | Le lot automatique requiert continuité, stabilité du lot et contrôles de couverture. Un cas limite exige une confirmation. Les indices décimaux inférieurs à un et les libellés de tome isolés exigent une confirmation du sous-ensemble. |
| Sommaires | volume_automation.prepare, wikipedia_contents, volume_workflow | Préserver les validations antérieures. Respecter les sources activées, l’œuvre et l’édition. Le parcours de recherche manuelle propose des choix et ne doit pas décider seul de l’automatisation. |
| Numéros et bonus | yn_runtime/volume_rules.py | Un entier absent bloque le tome automatique. Une fraction absente reste soumise à l’option et aux bornes vérifiées. Une fraction disponible peut contenir du récit. Ne jamais en déduire qu’un entier absent est couvert. |
| Décision finale | ready_to_assemble | Utiliser la même condition dans la fiche et dans la file. Une approbation ne compense pas une unité absente, indéterminée ou conflictuelle. Les règles propres à chaque référence déterminent si une approbation est requise. |
| Construction | tome_jobs.inputs, volume_builder | Relire les fichiers, vérifier leur stabilité et les signatures, refuser une archive native et les entrées en double. Conserver les pages. |
| Diffusion | tome_jobs._tick | Attendre le livre exact et son nombre de pages dans Komga, puis son chemin unique dans Jellyfin. Un livre non indexé cède la place au suivant. Une panne de service exige un diagnostic indépendant. |
| Retrait | withdraw_due_chapters, chapter_retirement | Vérifier de nouveau le tome, ses pages et ses liens. Distinguer maintien, masquage et suppression. Respecter le délai et les exclusions des assemblages partiels ou inférés. |
| Affichage | volume_automation.panel | Séparer tomes natifs, publications attestées et projets. Une omission décimale consignée ne doit pas faire passer un tome publié pour incomplet. Conserver les alertes sur les divergences. |

## Changements issus de la revue

- Les trois classifications de lots natifs sont regroupées dans un module sans accès à la base. Le lot manuel peut accepter un cas limite après confirmation. La détection automatique reste plus stricte.
- La proposition de tomes à indices artificiels conserve l’association entre identifiant, fichier et numéro explicite. Le jeton est recalculé avant enregistrement. Les vrais chapitres de la même demande restent disponibles pour la suite.
- La vérification finale du nombre de pages utilise la même estimation des doubles pages que la préparation. La limite de sécurité sur le nombre réel d’images reste distincte.
- Le diagnostic et la file partagent leur décision de disponibilité. La branche finale de validation manuelle était inaccessible après traitement des trois cas précédents. Elle a été retirée.
- L’ancien utilitaire retire_covered_links ne possédait aucun appel dans le dépôt. La procédure active de retrait conserve ses contrôles et son journal.
- La sélection de la sous-section manga d’une page contenant plusieurs œuvres est liée à une identité vérifiée. Le sommaire est lu depuis la page. Aucun nombre fixe de chapitres par volume n’est déduit.

## Points de vigilance

- Les parcours de recherche manuelle et automatique utilisent encore deux lectures des regroupements MangaDex. Ils ont des rôles différents. Comparer les résultats sur des doublons, des éditions différentes et des références incomplètes avant de les mutualiser.
- Les exceptions de catalogue existantes restent à isoler dans un registre de données sourcées. Les supprimer sans cas de test pourrait réintroduire des doubles affectations.
- La première image d’un CBZ peut être une quatrième de couverture. Ne pas remplacer systématiquement la première page par la deuxième. Une image personnalisée ou verrouillée doit être préservée.
- Une panne mémoire de Komga ne démontre pas une erreur de découpage. La reprise de file ne corrige pas la cause de la saturation de la JVM.

## Vérification

Depuis le répertoire yominexus, exécuter `python -B -m unittest discover`. Les cas ciblés se trouvent dans test_policy_consistency.py, test_mixed_units.py et test_job_recovery.py. Les tests de retrait et de reprise doivent rester actifs même si les règles de sélection sont modifiées.
