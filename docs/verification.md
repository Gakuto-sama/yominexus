# Beta checks · Vérifications de la bêta

**Linux Docker host, empty configuration volumes, isolated Compose projects.** Tests used alternate loopback ports. No production library was mounted. The connector installer used a local Git mirror of the pinned revision. File Transformation was installed from its checksummed release archive. The screenshots use demo HTML with secrets and form values removed.

| Check / Contrôle | Result / Résultat |
| --- | --- |
| New stack / Démarrage | Five running services / Cinq services actifs |
| Setup / Assistant | Admin account, four connections, library selection and dashboard / Compte, quatre connexions, bibliothèques et tableau de bord |
| Storage / Stockage | Suwayomi user → YomiNexus hard links in both destinations / Liens physiques vérifiés dans les deux dossiers |
| Test book / Livre de test | One synthetic CBZ linked manually, Jellyfin Book and Komga READY / CBZ de démonstration lié manuellement et indexé par les deux lecteurs |
| External source / Source externe | One approved chapter, real Suwayomi download, automatic hard link and scans / Un chapitre approuvé, téléchargement réel, lien physique et analyses automatiques |
| Reader APIs / API des lecteurs | Jellyfin returned the identical CBZ. Komga served the identical first page. / CBZ identique dans Jellyfin, première page identique dans Komga. |
| Jellyfin 12.4 | Connector 0.2.0.0, File Transformation 3.0.3.0, loader and bridge response / Chargement et réponse du pont |
| Komf | Komga URL and MangaDex enabled / Adresse Komga et fournisseur MangaDex configurés |

## Multilingual source / Source multilingue

Tested with [Pepper&Carrot, episode 1](https://www.peppercarrot.com/en/webcomic/ep01_Potion-of-Flight.html) by [David Revoy](https://www.peppercarrot.com/en/about/index.html), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). No comic files are distributed here.

The request was created and approved through the YomiNexus backend. Suwayomi wrote a CBZ under a source folder ending in `(ALL)`. After fixing folder recognition, the background worker retried the same request after five minutes. It published the original download without manual linking or another download. Reader checks used authenticated APIs.

La demande a été créée et approuvée via le moteur de YomiNexus. Suwayomi a enregistré le CBZ dans un dossier de source marqué `(ALL)`. Après correction, le traitement automatique a repris la demande cinq minutes plus tard, sans lien manuel ni nouveau téléchargement. Les contrôles de lecture ont utilisé les API authentifiées.

**Still to verify** — An independent machine, anonymous public clone, catalog installation, a full request and reading session through the browser, live metadata enrichment, restore and physical mobile devices. The local Suwayomi source discovered the test book but did not create an external download.

**À vérifier** — Machine indépendante, clonage public anonyme, installation par catalogue, demande et lecture de bout en bout dans le navigateur, enrichissement réel, restauration et appareils mobiles physiques. La source locale Suwayomi a reconnu le livre sans créer de téléchargement externe.

## YomiNexus Connector

On a disposable Jellyfin server, the installer refused a duplicate plugin, then preserved the existing activation and both URLs after the previous DLL was moved out. Verified the settings page, loader, request prefix and connected status.

Sur une instance Jellyfin temporaire, le script a refusé la présence simultanée de deux versions. Après retrait de l’ancienne DLL, le nouveau connecteur a conservé l’activation et les deux adresses. La page de configuration, le chargement du module, le chemin des demandes et l’état de connexion ont été vérifiés.
