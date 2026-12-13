# What each service does

[Français](#français) · [Install](install.md)

| Task | Required | What to expect |
|---|---|---|
| Browse local books | Jellyfin Books | Separate manga and vertical webtoon libraries |
| Open YomiNexus in Jellyfin Web | YomiNexus, connector and File Transformation | Settings and requests appear in the web client after activation |
| Search, read directly or request | Suwayomi and a working source | Direct reading does not submit a download |
| Publish chapters | Shared writable storage with hard links | Original CBZ files remain in the source folders |
| Serve linked manga pages | Komga | Select the matching catalog, then scan it |
| Enrich catalog entries | Komf and a configured provider | Provider coverage varies by language and edition |

## Assembly and languages

A chapter is one installment. A volume groups chapters according to the edition's table of contents. A native volume is already a book. Verify its edition instead of splitting it into chapters.

Choose the output libraries separately from the browsing catalog. Automatic assembly checks chapter availability and numbering. A reference can be incomplete or refer to another edition. Review ambiguous suggestions, especially bonus chapters and alternate numbering. Confirming a match does not supply missing files.

English and French are available at setup and later in Settings. The choice guides metadata lookup. It does not translate page images, install extensions or change other applications’ interfaces. Applying the Komf option affects default title preferences across libraries without overrides.

## Cover sync

Open **Settings → Covers and metadata** to enable background checks, find missing covers or resync with Jellyfin. The history shows the last source for each series and assembled volume. Missing artwork is checked again after 5 minutes, then 15 minutes, an hour and daily. The worker prioritizes dedicated Komga artwork, including covers supplied by Komf. It can query MangaDex for a numbered volume using a verified catalogue identity and send the series title to MangaDex to match external IDs. For series it also checks Suwayomi. AVIF and WebP covers are converted to JPEG.

The worker preserves locked items and unrecognized existing images. It can replace an extracted first page, an inherited landscape preview matching a child book or an image it previously installed. In Jellyfin Web, **Folders** groups books by series. Select **Books** to browse individual volumes. Use primary images for portrait covers.

## Français

[Installation](installation.md) · [Détail du stockage](../yominexus/INSTALLATION-STOCKAGE.md)

| Action | Prérequis | Résultat |
|---|---|---|
| Parcourir les livres | Bibliothèques Livres Jellyfin | Manga et Webtoons séparés |
| Ouvrir YomiNexus dans Jellyfin Web | YomiNexus, connecteur et File Transformation | Accès au module après activation |
| Chercher, lire directement ou demander | Suwayomi et une source disponible | La lecture directe ne lance aucun téléchargement |
| Publier des chapitres | Stockage partagé avec liens physiques | Les CBZ originaux restent dans les sources |
| Servir les pages associées | Komga | Choisir le catalogue et l’analyser |
| Enrichir les fiches | Komf et un fournisseur configuré | Résultats variables selon la langue et l’édition |

Un volume regroupe les chapitres prévus par le sommaire de son édition. Un volume natif est déjà un livre. Vérifiez son édition avant l’import.

Choisissez les destinations d’assemblage séparément du catalogue de consultation. L’automatisation vérifie les chapitres disponibles et leur numérotation. Une référence peut être incomplète ou viser une autre édition. Vérifiez les bonus et les numérotations différentes. Confirmer l’édition ne compense pas un fichier absent.

Le français et l’anglais sont disponibles à l’installation puis dans Paramètres. Ce choix oriente les métadonnées. Les pages, les extensions et les interfaces des autres applications restent indépendantes. L’option Komf modifie les préférences de titre par défaut des bibliothèques sans réglage spécifique.

## Synchronisation des jaquettes

Dans **Paramètres → Jaquettes et métadonnées**, activez les vérifications, recherchez les images manquantes ou relancez la synchronisation avec Jellyfin. Chaque fiche et chaque tome assemblé indiquent la dernière source utilisée. Les nouvelles tentatives ont lieu après 5 minutes, puis 15 minutes, une heure et enfin chaque jour. Les jaquettes dédiées de Komga, y compris celles fournies par Komf, sont prioritaires. Pour retrouver un tome numéroté, YomiNexus peut envoyer le titre de la série à MangaDex et recouper les identifiants des catalogues. Pour les séries, il consulte aussi Suwayomi. Les jaquettes AVIF et WebP sont converties en JPEG.

Les images verrouillées ou d’origine inconnue sont conservées. YomiNexus peut remplacer une première page extraite, un aperçu horizontal identique à celui d’un livre de la série ou une image qu’il a lui-même installée. Dans Jellyfin Web, **Dossiers** regroupe les livres par série. Choisissez **Livres** pour parcourir les tomes séparément et utilisez les images principales pour les jaquettes verticales.
