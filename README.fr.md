# YomiNexus

**Demander, assembler et lire ses mangas et webtoons dans Jellyfin Web**

[English](README.md) · [Installer avec Docker](docs/installation.md) · [Comprendre le stockage](yominexus/INSTALLATION-STOCKAGE.md) · [Fonctionnement](docs/features.md#français) · [Licence MIT](LICENSE)

Cherchez une série dans vos sources Suwayomi depuis Jellyfin Web. Choisissez vos chapitres, suivez le téléchargement puis ouvrez le livre. Vous pouvez tourner les pages d’un manga ou faire défiler un webtoon. Lorsque le sommaire correspond et que tous les chapitres sont présents, YomiNexus peut créer un volume CBZ.

![Tableau de bord avec une bibliothèque de démonstration vide](docs/images/overview.png)

## Par où commencer ?

| Votre situation | Parcours conseillé |
| --- | --- |
| Un serveur Linux avec Docker | [Créer une installation vierge](docs/installation.md) avec cinq services |
| Jellyfin, Suwayomi ou Komga déjà installés | [Conserver vos services](docs/installation.md#services-existants) et raccorder leurs dossiers |
| Un NAS avec plusieurs volumes de stockage | [Vérifier les liens physiques](yominexus/INSTALLATION-STOCKAGE.md) avant toute importation |

**Aperçu bêta.** Le modèle utilise Linux, Docker Compose et Jellyfin Web 12.4. Le [connecteur](https://github.com/Gakuto-sama/yominexus-jellyfin) nécessite File Transformation. À vous de choisir les sources et les livres que vous êtes autorisé à utiliser. [Périmètre des tests](docs/verification.md)

## De la demande à la lecture

1. **Choisir une source** et les chapitres souhaités. Suwayomi garde les fichiers d’origine.
2. **Publier par série.** Un même chapitre peut apparaître dans deux dossiers sans occuper deux fois sa taille.
3. **Lire dans Jellyfin Web.** Jellyfin et Komga analysent les dossiers publiés. Komf peut enrichir les fiches de Komga.
4. **Assembler les volumes complets.** Vérifiez le découpage en cas de doute sur l’édition. Un chapitre manquant empêche l’assemblage.

![Assistant avec les quatre services connectés et le choix de la langue](docs/images/setup.png)

[Installation et entretien](docs/installation.md) · [Signaler un problème](CONTRIBUTING.md) · [Sécurité](SECURITY.md)
