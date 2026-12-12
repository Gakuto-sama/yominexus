# Installer le stockage : comprendre les chemins et les liens physiques

Le but est simple : conserver les téléchargements Suwayomi, présenter une seule série aux lecteurs et remplacer progressivement les chapitres couverts par des tomes vérifiés. Commencer avec une nouvelle bibliothèque vide et une série pilote avant de migrer une bibliothèque existante.

## 1. Un dossier sur le serveur, plusieurs points de vue

Dans ce guide, `/srv/manga` est un **exemple de chemin sur le serveur Docker**. Remplace-le par ton emplacement réel dans toutes les lignes `source`. Les chemins `target` sont les noms vus depuis les conteneurs ; garde ceux proposés pour suivre le guide sans conversion supplémentaire.

Créer cette organisation sur un même système de fichiers :

```text
/srv/manga/
├── mangas/                ← originaux téléchargés par Suwayomi
│   └── Fournisseur/Série/Chapitre 1.cbz
├── lecture/               ← vue publiée par YomiNexus
│   └── Série/Chapitre 1.cbz
└── webtoons/              ← bibliothèque séparée, épisodes publiés

```

Le même chapitre peut apparaître dans `mangas` et `lecture` sans occuper deux fois sa taille : ce sont deux liens physiques vers les mêmes données. Les fournisseurs restent dans les sources ; les lecteurs utilisent le dossier commun par série.

```mermaid
flowchart LR
    S[Suwayomi] --> O["mangas/Fournisseur/Série"]
    O --> M[YomiNexus]
    M -->|Lien physique| L["lecture/Série"]
    M -->|Assemblage contrôlé| T["lecture/Série/Volume N.cbz"]
    L --> K[Komga]
    L --> J[Jellyfin]
    T --> K
    T --> J
    F[Komf] -->|Métadonnées via API| K
```

## 2. Lire une ligne de Compose

```yaml
volumes:
  - type: bind
    source: /srv/manga/lecture
    target: /manga
    read_only: true
```

| Élément | Ce qu’il signifie |
| --- | --- |
| `type: bind` | Donner accès à un dossier existant du serveur. |
| `source` | Chemin réel sur le serveur Docker, pas sur le PC qui affiche le navigateur. |
| `target` | Chemin que l’application voit dans son conteneur. |
| `read_only: true` | Autoriser la lecture, empêcher les modifications par ce montage. |

La forme courte équivalente est `/srv/manga/lecture:/manga:ro`. Le montage ne copie pas les fichiers et ne crée pas de liens physiques. **YomiNexus crée les liens ; Compose lui donne accès aux dossiers.**

Ainsi, lorsque Komga demande son « dossier racine », renseigner **`/manga`**, et non `/srv/manga/lecture` : Komga utilise son propre point de vue.

## 3. Trois opérations différentes

| Opération | Résultat | Usage ici |
| --- | --- | --- |
| Lien physique, ou hardlink | Deux noms pour les mêmes données, sans deuxième copie du contenu. | Publication des chapitres dans la vue de lecture. |
| Lien symbolique, ou symlink | Un raccourci vers un autre chemin ; il peut devenir invalide si sa cible disparaît ou n’est pas accessible. | Pas utilisé pour publier les chapitres. |
| Déplacement atomique | Sur un stockage compatible, changement de chemin réalisé d’un seul coup, sans recopier le contenu ; l’ancien chemin disparaît. | À distinguer de la publication, qui conserve les originaux. |

Supprimer un lien physique ne supprime pas les données tant qu’un autre lien existe. En revanche, modifier le contenu par l’un des chemins modifie les mêmes données pour les deux : ce n’est pas une sauvegarde indépendante.

Un tome assemblé est **un nouveau CBZ**, avec son propre espace disque. Le gain des liens physiques concerne les chapitres publiés, pas une déduplication du tome avec ses sources. Après vérification du tome dans les lecteurs, YomiNexus retire uniquement les liens des chapitres couverts ; les originaux restent conservés.

## 4. Le piège à éviter dans YomiNexus

Même si deux dossiers sont sur le même disque, les monter séparément dans le conteneur qui crée les liens peut empêcher les liens physiques et provoquer une erreur de type `Invalid cross-device link`.

```yaml
# À éviter pour le conteneur YomiNexus : deux montages distincts.
volumes:
  - /srv/manga/mangas:/sources
  - /srv/manga/lecture:/assembled
```

Utiliser plutôt **un seul montage parent** :

```yaml
# Recommandé pour YomiNexus.
volumes:
  - /srv/manga:/publication:rw
```

Il voit alors `/publication/mangas` et `/publication/lecture` dans le même montage. Attention : deux partitions, volumes NAS ou sous-montages différents sous le même parent peuvent encore empêcher les liens. Un nom de dossier commun ne suffit pas ; vérifier sur le stockage réel.

Jellyfin et Komga peuvent recevoir uniquement le sous-dossier `lecture` : ils lisent les fichiers et ne créent pas ces liens.

## 5. Ajouter les montages aux services existants

Les blocs suivants sont **des extraits à intégrer aux Compose existants**, pas une stack complète à lancer seule. Conserver les images compatibles, ports, réseaux, volumes de configuration, caches et secrets déjà configurés. Ajouter les entrées à la liste `volumes` existante : ne pas créer une deuxième clé `volumes` dans le même service.

### YomiNexus : voir les deux dossiers

```yaml
services:
  yominexus:
    environment:
      MANGA_PUBLICATION_ROOT: /publication
      MANGA_ASSEMBLY_SOURCES: /publication/mangas
      MANGA_ASSEMBLY_OUTPUT: /publication/lecture
      MANGA_ASSEMBLY_KOMGA_ROOT: /manga
      MANGA_ASSEMBLY_JELLYFIN_ROOT: /manga
    volumes:
      - /srv/manga:/publication:rw
    group_add:
      - "1000" # Exemple : remplacer par le groupe partagé réel.
```

Conserver aussi le volume `/data` et le secret administrateur du Compose minimal. L’image exécute YomiNexus avec l’UID/GID `65532:65532` ; ajouter un groupe commun ne change pas cet utilisateur.

### Suwayomi : écrire les originaux

```yaml
services:
  suwayomi:
    # Pour l’image officielle dont la commande de démarrage est ce script.
    # Le masque est appliqué au processus qui crée les téléchargements.
    command: ["sh", "-c", "umask 0002; exec /home/suwayomi/startup_script.sh"]
    volumes:
      - /srv/manga/mangas:/home/suwayomi/.local/share/Tachidesk/downloads/mangas:rw
      # Garder le volume de configuration existant après cette ligne.
```

Le modèle suppose le chemin par défaut de Suwayomi. Si vous avez défini `server.downloadsPath`, adaptez la cible au sous-dossier `mangas` de ce chemin. Activer les téléchargements **CBZ** dans ses paramètres. Conserver son volume de configuration, qui contient notamment ses fournisseurs et réglages. Sur une installation existante, sauvegarder l’ancien `/downloads` avant de changer son montage : le nouveau dossier ne récupère pas automatiquement son contenu.

### Jellyfin et Komga : lire uniquement la publication

```yaml
services:
  jellyfin:
    volumes:
      - /srv/manga/lecture:/manga:ro
      - /srv/manga/webtoons:/webtoons:ro
  komga:
    volumes:
      - /srv/manga/lecture:/manga:ro
      - /srv/manga/webtoons:/webtoons:ro
```

Ce bloc peut être réparti entre leurs deux fichiers Compose. Pour cette organisation, ne pas scanner aussi `mangas/` : cela réintroduirait les fournisseurs et les doublons dans les vues de lecture.

### Komf : enrichir le catalogue

```yaml
services:
  komf:
    volumes:
      - /srv/manga/lecture:/manga:ro
      - /srv/manga/webtoons:/webtoons:ro
```

Conserver son montage `/config` et sa connexion à Komga. Ces chemins sont cohérents avec ceux de Komga si Komf doit lire les médias ; les mises à jour via API ne nécessitent pas l’écriture sur les CBZ. Ce guide vise ce mode API ; une écriture directe de ComicInfo demanderait des droits différents.

## 6. Les permissions font partie de l’installation

Le groupe `1000` est un exemple, pas une valeur universelle. Choisir le groupe commun réel du serveur, donner à Suwayomi et YomiNexus les droits nécessaires, et vérifier que les lecteurs peuvent traverser les dossiers et lire les archives. Avec des permissions de groupe, le bit de groupe hérité et l’umask doivent aussi permettre l’accès aux nouveaux fichiers.

**Lire les sources ne suffit pas toujours pour créer leurs liens physiques.** Avec la protection Linux habituelle `fs.protected_hardlinks`, si YomiNexus n’est pas propriétaire du fichier source, il doit notamment pouvoir le lire et l’écrire. Un CBZ appartenant à Suwayomi avec les droits `644` peut être lisible par YomiNexus tout en provoquant `Operation not permitted` à la publication. Garder cette protection activée et corriger le propriétaire ou les permissions du groupe partagé.

Configuration attendue pour des services utilisant des UID différents :

- Les fichiers sources appartiennent au groupe commun, par exemple GID `1000`.
- YomiNexus rejoint ce groupe via `group_add`, sans devenir root.
- Les sources ordinaires donnent la lecture et l’écriture au groupe, par exemple `664`.
- Les dossiers sources donnent la traversée au groupe ; le dossier de lecture lui donne aussi l’écriture. Des dossiers partagés `2775` peuvent faire hériter leur groupe aux créations, selon le stockage et ses ACL.
- Le processus Suwayomi crée les nouveaux fichiers avec un masque adapté, par exemple `0002`, comme dans l’extrait précédent. Une variable nommée `UMASK` n’a aucun effet si l’image ne la prend pas en charge. Adapter la commande si une autre image utilise un autre démarrage.

Sur le serveur, contrôler un **vrai CBZ créé par Suwayomi**, puis les groupes de YomiNexus :

```sh
stat -c 'droits=%a propriétaire=%u groupe=%g %n' \
  '/srv/manga/mangas/Fournisseur/Série/Chapitre 1.cbz'
docker compose exec yominexus id
```

Régler le masque ne corrige pas les téléchargements déjà présents. Après avoir vérifié le groupe et le chemin exact d’un fichier concerné, une correction ciblée peut être :

```sh
chmod g+rw '/srv/manga/mangas/Fournisseur/Série/Chapitre 1.cbz'
```

Cela ne change ni les octets du CBZ ni sa destination. Ne pas appliquer une modification récursive à tous les médias sans avoir identifié le périmètre. Valider ensuite une demande réelle : un fichier de test créé par YomiNexus lui-même ne prouve pas qu’il peut lier les fichiers appartenant à Suwayomi.

Éviter de résoudre un refus d’accès en ouvrant tous les dossiers à tout le monde. Un dossier parent non traversable suffit à bloquer un montage pourtant correct. Les règles des NAS, ACL et liens protégés du système peuvent aussi intervenir.

Après modification des Compose, recréer les services concernés avec leur commande habituelle `docker compose up -d`. Un simple redémarrage d’un conteneur ne change pas ses montages.

## 7. Renseigner les chemins dans les applications

| Application | Réglage |
| --- | --- |
| Suwayomi | Téléchargement en CBZ ; les originaux apparaissent dans `/srv/manga/mangas` sur le serveur. |
| Komga | Bibliothèque Manga, dossier racine `/manga`. |
| Jellyfin | Bibliothèque de type Livres, dossier `/manga`. |
| YomiNexus → Connexions | URL et accès de chaque service, joignables depuis le conteneur. |
| YomiNexus → Bibliothèques et lecture | Sélectionner les bibliothèques Manga Jellyfin et Webtoon éventuelle. |
| YomiNexus → Assemblage des tomes | Choisir les bibliothèques Komga et Jellyfin qui lisent la sortie, renseigner l’URL publique Jellyfin et activer la fonction. |
| Connecteur Jellyfin | URL du conteneur joignable depuis Jellyfin ; recharger Jellyfin Web après activation. |

Les URL de services ne sont pas des chemins de fichiers. Le nom Docker d’un service doit être résolu sur leur réseau commun ; il n’est pas nécessairement joignable depuis le navigateur. Le connecteur relaie les écrans et opérations autorisées, sans script injecté manuellement ni modification de Jellyfin Web.

Pour les Webtoons, configurez une bibliothèque Livres Jellyfin et, si souhaité, une bibliothèque Komga pointant toutes deux vers `/webtoons`. Sélectionnez-les dans **Bibliothèques et lecture**. Après publication des épisodes, YomiNexus actualise Jellyfin puis lance le scan de la bibliothèque Webtoon du serveur Komga sélectionné. Les noms fournis par la source peuvent rester dans leur langue originale.

## 8. Vérifier avec une seule série

1. Créer une demande Manga dans YomiNexus, sélectionner quelques chapitres et appliquer les règles de validation habituelles. Un téléchargement lancé seulement dans Suwayomi ne crée pas automatiquement une demande YomiNexus.
2. Attendre les CBZ dans `mangas/Fournisseur/Série`, puis leurs liens dans `lecture/Série`. Un téléchargement terminé et une publication confirmée restent deux étapes distinctes.
3. Vérifier la présence et la lecture dans Komga et Jellyfin, sans dossier fournisseur au-dessus de la série publiée.
4. Pour deux chemins correspondant au **même chapitre**, contrôler depuis le serveur Linux :

```sh
stat -c 'périphérique=%d inode=%i liens=%h %n' \
  '/srv/manga/mangas/Fournisseur/Série/Chapitre 1.cbz' \
  '/srv/manga/lecture/Série/Chapitre 1.cbz'
```

Le périphérique et l’inode doivent être identiques, et le nombre de liens au moins égal à deux. Le nom publié peut être normalisé : adapter les deux chemins au fichier réel. Une taille identique ne prouve pas un lien physique.

5. Tester ensuite un tome avec tous les chapitres de son sommaire approuvé. Les téléchargements actifs et la stabilité des archives sont contrôlés. Vérifier le tome et le retrait des seuls liens couverts ; conserver les originaux.

## 9. Si quelque chose manque

| Symptôme | Vérifier d’abord |
| --- | --- |
| Les CBZ sont dans Suwayomi mais pas dans les lecteurs | Demande YomiNexus, validation, montages, bibliothèques de publication et suivi de la demande. |
| Des dossiers fournisseurs apparaissent dans Jellyfin | La bibliothèque lit probablement les sources au lieu de `lecture/`. |
| `Invalid cross-device link` | Un seul montage parent dans YomiNexus, même système de fichiers réel pour sources et lecture. |
| `Permission denied` | Traversée des parents, UID/GID, groupe partagé, ACL et permissions des nouveaux fichiers. |
| `Operation not permitted` lors de la création du lien | Propriétaire du CBZ, lecture **et écriture** pour le groupe commun, masque Suwayomi et protection des liens Linux ; ne pas désactiver celle-ci. |
| Deux versions de la même série dans les lecteurs | Ne pas scanner simultanément les sources et la vue publiée ; vérifier aussi l’association des éditions. |
| Les liens sont présents mais le lecteur reste vide | Chemin racine côté conteneur, scan et permissions du lecteur. |

Changer le chemin d’une bibliothèque existante peut changer les identifiants, associations et progressions. Une migration demande une sauvegarde et une vérification dédiée ; ce guide n’autorise aucune suppression automatique des bibliothèques ou originaux existants.

## Pour approfondir

Cette présentation reprend l’idée pédagogique « une arborescence, puis le point de vue de chaque conteneur » des [TRaSH Guides sur Docker](https://trash-guides.info/Hardlinks/How-to-setup-for/Docker/), adaptée au fonctionnement propre de YomiNexus. Les exemples et explications ci-dessus sont rédigés pour ce projet.

- [Liens physiques et déplacements atomiques](https://trash-guides.info/File-and-Folder-Structure/Hardlinks-and-Instant-Moves/).
- [Vérifier les liens physiques](https://trash-guides.info/File-and-Folder-Structure/Check-if-hardlinks-are-working/).
- [Fonctionnement et contrôles de l’assemblage](../docs/features.md#français).
