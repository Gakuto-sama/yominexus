# YomiNexus

**Lire en direct ou télécharger ses mangas et webtoons depuis Jellyfin Web**

[English](README.md) · [Installer avec Docker](docs/installation.md) · [Comprendre le stockage](yominexus/INSTALLATION-STOCKAGE.md) · [Fonctionnement](docs/features.md#français) · [Licence MIT](LICENSE)

Depuis Jellyfin Web, cherchez une série dans vos sources Suwayomi et choisissez comment la lire.

- **Lire en direct** — Ouvrez un chapitre dans Jellyfin Web et commencez à lire sans l’ajouter à votre bibliothèque.
- **Télécharger pour plus tard** — Sélectionnez vos chapitres et demandez leur téléchargement depuis Jellyfin Web. Suivez leur progression, puis ouvrez le livre dans votre bibliothèque Jellyfin.

Dès que vous avez tous les chapitres d’un tome et que leur numérotation correspond au sommaire de votre édition, YomiNexus peut les assembler automatiquement en un seul fichier CBZ.

![Accueil Jellyfin Web avec le livre ouvert à droite du profil et une première jaquette](docs/images/jellyfin-home.png)

## Par où commencer ?

| Votre situation | Parcours conseillé |
| --- | --- |
| Un serveur Linux avec Docker | [Créer une installation vierge](docs/installation.md) avec cinq services |
| Jellyfin, Suwayomi ou Komga déjà installés | [Conserver vos services](docs/installation.md#services-existants) et raccorder leurs dossiers |
| Un NAS avec plusieurs volumes de stockage | [Vérifier les liens physiques](yominexus/INSTALLATION-STOCKAGE.md) avant toute importation |

**Aperçu bêta.** Le modèle utilise Linux, Docker Compose et Jellyfin Web 12.4. Le [connecteur](https://github.com/Gakuto-sama/yominexus-jellyfin) nécessite File Transformation. À vous de choisir les sources et les livres que vous êtes autorisé à utiliser. [Périmètre des tests](docs/verification.md)

## Le livre ouvert dans Jellyfin Web

![Icône du livre ouvert en haut à droite](docs/images/jellyfin-toolbar.png)

À droite de votre profil, cliquez sur le livre ouvert. Avec votre compte Jellyfin, cherchez une série parmi les sources Suwayomi autorisées, comparez les sources et choisissez entre la lecture en direct et une demande de téléchargement. Retrouvez ensuite vos séries et l’avancement des téléchargements au même endroit. Aucun compte Suwayomi personnel à créer.

Les administrateurs Jellyfin peuvent approuver les demandes dans cette interface. Pour éviter de tout valider à la main, définissez des règles d’approbation automatique dans YomiNexus selon les utilisateurs, les sources, la langue, le nombre de chapitres et le quota quotidien.

**Installer le connecteur** · Ajoutez ce dépôt dans **Jellyfin → Tableau de bord → Extensions → Dépôts**, puis suivez [l’étape 7 pour installer les deux extensions](docs/installation.md#7-ajouter-le-connecteur-jellyfin-web).

~~~text
https://raw.githubusercontent.com/Gakuto-sama/yominexus-jellyfin/catalog/manifest.json
~~~

## Qui peut utiliser quelles sources ?

Dans **YomiNexus → Paramètres → Gestion des utilisateurs**, sélectionnez les comptes Jellyfin autorisés à chercher, lire en direct et demander des chapitres. Choisissez ensuite les sources Suwayomi accessibles à ce groupe.

Par exemple, vous pouvez ouvrir les demandes à deux lecteurs et leur proposer seulement deux sources. Les deux lecteurs partagent cette sélection. Les administrateurs Jellyfin conservent leur accès. Vous pouvez aussi laisser un troisième lecteur consulter uniquement les livres publiés, grâce aux permissions de bibliothèque dans Jellyfin.

![Sélection des utilisateurs Jellyfin et des sources dans YomiNexus](docs/images/users.png)

## Du téléchargement au tome complet

1. **Choisir une source** et les chapitres souhaités. Suwayomi garde les fichiers d’origine.
2. **Publier par série.** Un même chapitre peut apparaître dans deux dossiers sans occuper deux fois sa taille.
3. **Lire dans Jellyfin Web.** Jellyfin et Komga analysent les dossiers publiés. Komf peut enrichir les fiches de Komga.
4. **Assembler les tomes complets.** Vérifiez le découpage en cas de doute sur l’édition. Un chapitre manquant empêche l’assemblage.

![Fiche du livre avec jaquette et commandes de lecture dans Jellyfin](docs/images/jellyfin-book.png)

*Illustrations de démonstration — [Pepper&Carrot](https://www.peppercarrot.com/en/webcomic/ep01_Potion-of-Flight.html), David Revoy, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Images redimensionnées par Jellyfin. Traduction anglaise par Alex Gryson, David Revoy et Amireti.*

## Relier les services

Suwayomi conserve les originaux. YomiNexus publie les chapitres par liens physiques et crée une nouvelle archive pour chaque tome assemblé. Komga indexe les livres et Komf peut compléter leurs métadonnées. Dans Jellyfin Web, choisissez la lecture page par page pour les mangas ou le défilement vertical pour les webtoons.

![Assistant avec les quatre services connectés et le choix de la langue](docs/images/setup.png)

[Installation et entretien](docs/installation.md) · [Signaler un problème](CONTRIBUTING.md) · [Sécurité](SECURITY.md)
