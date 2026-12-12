# Installer YomiNexus

[English](install.md) · [Accueil](../README.fr.md)

Prévoyez un dossier neuf pour cet essai. Vous allez créer deux bibliothèques vides et vérifier un livre avant de transférer une collection. Si vos services fonctionnent déjà, passez aux [services existants](#services-existants).

## 1. Vérifier le serveur

Il faut un serveur Linux avec Git, OpenSSL, Docker Compose v2 ou plus récent et Python 3 pour l’étape facultative Komf. Ouvrez un terminal **sur le serveur**, avec un compte ordinaire ayant accès à Docker. Les deux premières commandes doivent afficher 1000 pour ce modèle automatique. Sinon, suivez le guide de stockage manuel.

~~~sh
id -u
id -g
docker compose version
git clone https://github.com/Gakuto-sama/yominexus.git
cd yominexus/yominexus
~~~

Le nom apparaît deux fois. Le premier dossier contient le projet, le second les fichiers Docker. Placez le projet sur le disque destiné à la bibliothèque. Vérifiez la place disponible avec `df -h .`.

## 2. Un dossier, trois points de vue

Prenons un chapitre de la série Orbit. Sur le serveur, il arrive dans `media/mangas/Source/Orbit/`. YomiNexus le voit dans `/publication/mangas/Source/Orbit/`. Une fois publié, Jellyfin l’ouvre dans `/manga/Orbit/`. Chaque application a sa propre adresse pour les mêmes données.

~~~mermaid
flowchart LR
 S[Suwayomi] --> A[media/mangas]
 A --> M[YomiNexus]
 M --> B[media/lecture]
 M --> C[media/webtoons]
 B --> J[Jellyfin]
 B --> K[Komga]
 C --> J
 C --> K
 F[Komf] -. API .-> K
~~~

| Dossier du serveur | YomiNexus | Jellyfin et Komga |
|---|---|---|
| `media/mangas` | `/publication/mangas` | Non partagé |
| `media/lecture` | `/publication/lecture` | `/manga` |
| `media/webtoons` | `/publication/webtoons` | `/webtoons` |

**Gardez les trois dossiers sur le même système de fichiers.** Un lien physique ajoute un nom aux mêmes données. Modifier le contenu par un nom le change aussi pour l’autre. Un volume assemblé occupe de la place supplémentaire. Un lien ne remplace jamais une sauvegarde. Deux partages NAS, jeux de données ou montages Docker distincts peuvent empêcher les liens, même sur un seul disque. Donnez à YomiNexus le dossier parent en un seul montage. Les lecteurs ont seulement besoin de lire les deux dossiers publiés.

## 3. Démarrer les cinq services

~~~sh
sh prepare.sh
docker compose up -d --build
docker compose ps
sh check-storage.sh
~~~

La première commande ne sert qu’une fois. Elle rend le dossier courant privé, crée les dossiers, le mot de passe provisoire et le fichier `.env`. Elle refuse d’écraser une installation existante. Le premier démarrage télécharge les images et peut prendre plusieurs minutes. Attendez cinq services actifs, puis **lecture OK** et **webtoons OK**. En cas d’échec, arrêtez-vous à cette étape.

### Comment lire les fichiers Compose

La ligne `COMPOSE_FILE` du fichier `.env` combine ces fichiers dans l’ordre. Lancez toujours les commandes depuis ce même dossier.

- [compose.yaml](../yominexus/compose.yaml) — YomiNexus, son mot de passe et ses réglages persistants.
- [compose.publication.yaml](../yominexus/compose.publication.yaml) — monte `MEDIA_ROOT` dans `/publication` et ajoute le groupe partagé `MEDIA_GID`.
- [compose.stack.yaml](../yominexus/compose.stack.yaml) — ajoute Jellyfin, Suwayomi, Komga et Komf avec leurs configurations persistantes.

Lisez `./media/lecture:/manga:ro` de gauche à droite. À gauche, le dossier sur le serveur. Au milieu, le chemin à saisir dans Jellyfin. À droite, `ro` interdit au lecteur de modifier les fichiers.

## 4. Ouvrir les services

Les ports restent accessibles uniquement sur le serveur. Depuis un autre ordinateur, ouvrez un second terminal **sur cet ordinateur**, remplacez `user@server` par votre identifiant et votre serveur SSH, puis laissez la session ouverte. N’exposez pas ces ports à Internet.

~~~sh
ssh -N -L 9187:127.0.0.1:9187 -L 8096:127.0.0.1:8096 -L 4567:127.0.0.1:4567 -L 25600:127.0.0.1:25600 -L 8085:127.0.0.1:8085 user@server
~~~

| Service | Dans le navigateur | Adresse entre conteneurs |
|---|---|---|
| Jellyfin | http://127.0.0.1:8096 | `http://jellyfin:8096` |
| Komga | http://127.0.0.1:25600 | `http://komga:25600` |
| Suwayomi | http://127.0.0.1:4567 | `http://suwayomi:4567` |
| Komf API | http://127.0.0.1:8085 | `http://komf:8085` |
| YomiNexus | http://127.0.0.1:9187/admin | `http://yominexus:8080` |

## 5. Créer les bibliothèques

1. **Jellyfin** — Créez le compte administrateur. Ajoutez deux bibliothèques de type **Livres**, Manga (`/manga`) et Webtoons (`/webtoons`). Dans Tableau de bord → Clés API, créez une clé pour YomiNexus. Gardez-la privée.
2. **Komga** — Créez le compte propriétaire avec une adresse e-mail et un mot de passe. Ajoutez les deux mêmes bibliothèques avec les mêmes chemins.
3. **Suwayomi** — Vérifiez que le téléchargement en CBZ est actif. Ajoutez un dépôt d’extensions de confiance, installez une source dans votre langue puis testez-la dans Suwayomi. Au départ, seule la source locale apparaît.
4. **Komf** — Facultatif. Lancez `python3 enable-komf.py` sur le serveur pour relier Komga et activer les métadonnées MangaDex. Saisissez les identifiants Komga à l’invite. Le script les conserve dans le volume privé de Komf et redémarre uniquement Komf. Sautez cette étape si vous ne voulez pas de recherche externe de métadonnées.

## 6. Relier YomiNexus

Ouvrez l’adresse de YomiNexus indiquée plus haut. Exécutez `cat admin-password.txt` à l’abri des regards sur le serveur. Connectez-vous avec `admin` et ce mot de passe provisoire. Choisissez Français ou English puis créez votre compte personnel. Il remplace les accès initiaux. La langue reste modifiable dans Paramètres → Langue.

Dans **Connexions**, utilisez les adresses Docker de la dernière colonne. Testez et enregistrez chaque service. Saisissez la clé API Jellyfin et les identifiants Komga (e-mail et mot de passe). Pour Suwayomi et Komf vierges sans authentification, sélectionnez Aucun dans les options d’authentification uniquement sur ce réseau privé. Conservez toute authentification déjà configurée.

![Réglages de connexion sans identifiants](images/connections.png)

Dans **Bibliothèques et lecture**, associez Manga à Manga et Webtoons à Webtoons. Pour publier les téléchargements de mangas, ouvrez aussi la section des volumes. Activez la destination, sélectionnez Manga pour Komga et Jellyfin, puis indiquez l’adresse de Jellyfin accessible au navigateur (avec le tunnel ci-dessus, `http://127.0.0.1:8096`). Enregistrez. Ces deux destinations sont nécessaires même si vous préférez assembler les volumes manuellement. Vérifiez les options d’automatisation, activez l’intégration Jellyfin et les demandes puis terminez l’assistant.

![Choix séparé des bibliothèques](images/libraries.png)

## 7. Ajouter le connecteur Jellyfin Web

Dans le tableau de bord Jellyfin, ajoutez le [dépôt de File Transformation](https://github.com/IAmParadox27/jellyfin-plugin-file-transformation) aux dépôts d’extensions avec `https://www.iamparadox.dev/jellyfin/plugins/manifest.json`. Installez File Transformation pour Jellyfin 12.4. Le script suivant compile le [connecteur](https://github.com/Gakuto-sama/yominexus-jellyfin) avec Docker et copie son fichier DLL dans ce nouveau Jellyfin. Le redémarrage interrompt la lecture.

~~~sh
sh install-connector.sh
docker compose restart jellyfin
~~~

Dans Jellyfin, ouvrez YomiNexus Connector. Saisissez `http://yominexus:8080`, testez, activez et enregistrez. Redémarrez à nouveau Jellyfin et rechargez Jellyfin Web. Aucun fichier natif de Jellyfin à modifier.

## 8. Essayer un livre

Demandez un chapitre autorisé dans Jellyfin Web. Sur une installation neuve, ouvrez les demandes dans YomiNexus et validez l’envoi. L’approbation des demandes est indépendante de l’assemblage automatique. Une source multilingue peut créer un dossier avec le suffixe `(ALL)`. Vérifiez qu’un CBZ apparaît dans `media/mangas`, puis dans le dossier de série sous `media/lecture`. Analysez les deux bibliothèques Manga et ouvrez le livre. Essayez ensuite un webtoon séparément. Un voyant vert confirme seulement que le service répond.

- **Permission denied** — Vérifiez le groupe 1000, les droits d’écriture des nouveaux fichiers et le masque 0002 de Suwayomi. Évitez les droits d’écriture pour tous.
- **Invalid cross-device link** — Cherchez des montages ou volumes NAS distincts. Relancez `sh check-storage.sh`.
- **Bibliothèque vide** — Vérifiez le type Livres et les chemins, puis relancez les deux analyses. Si seuls les originaux existent, consultez la demande avant de réessayer.
- **Aucune source** — Testez d’abord les extensions et filtres de langue dans Suwayomi. Komf fournit les métadonnées.
- **Port déjà pris** — Si le service existe déjà, utilisez le parcours ci-dessous.

## Services existants

Sauvegardez vos données. Sautez `prepare.sh` et la stack complète. Utilisez un répertoire privé pour YomiNexus, rendez `admin-password.txt` lisible par l’UID 65532 puis copiez `.env.example` vers `.env`. Retirez `:compose.stack.yaml` de COMPOSE_FILE. Indiquez dans MEDIA_ROOT le chemin absolu du parent de mangas, lecture et webtoons, et dans MEDIA_GID le numéro du groupe commun. Pour YomiNexus seul, gardez uniquement `compose.yaml`.

Pour ce parcours manuel, exécutez ces commandes dans le dossier du YomiNexus **uniquement en l’absence de fichier de mot de passe**. Gardez le parent privé. Vérifiez que le compte de téléchargement peut écrire dans les sources et que son groupe peut modifier les nouveaux fichiers. Remplacez 1000 par votre groupe commun.

~~~sh
chmod 700 .
test -e admin-password.txt || (umask 077 && openssl rand -hex 24 > admin-password.txt && chmod 644 admin-password.txt)
~~~

~~~dotenv
COMPOSE_FILE=compose.yaml:compose.publication.yaml
MEDIA_ROOT=/srv/manga
MEDIA_GID=1000
~~~

Reliez le sous-dossier `mangas` des téléchargements Suwayomi aux originaux. Vérifiez `server.downloadsPath` avant tout changement. Consultez les [exemples de montage](../yominexus/INSTALLATION-STOCKAGE.md) et le [Compose de référence](../yominexus/compose.stack.yaml). Reliez les conteneurs à un réseau commun ou indiquez des adresses accessibles. Exécutez `docker compose config -q` puis `docker compose up -d --build`. Pour un Jellyfin externe, suivez le guide du connecteur.

## Mise à niveau vers YomiNexus

Pour une installation antérieure au changement de nom, sauvegardez d’abord la configuration et les médias. Notez le nom du projet Docker avec `docker compose ls` et les chemins des montages. Arrêtez l’ancien projet sans supprimer ses volumes. Conservez ce nom via `COMPOSE_PROJECT_NAME` dans le nouveau fichier `.env` pour retrouver les volumes nommés du modèle. Reportez les chemins absolus, les secrets et les paramètres existants dans le nouveau dossier `yominexus`. Ne relancez pas `prepare.sh`. Vérifiez `docker compose config` en privé avant de démarrer. Si l’assistant de création de compte réapparaît, vérifiez le volume `/data` avant toute saisie.

Mettez à jour le serveur et le connecteur ensemble. Les deux plugins partagent un identifiant. Après sauvegarde, déplacez l’ancien dossier du plugin hors de `/config/plugins` en conservant le dossier `configurations`. Le script du modèle copie les réglages existants uniquement si la nouvelle configuration est absente. Redémarrez Jellyfin puis ouvrez **YomiNexus Connector**. Vérifiez l’adresse interne (`http://yominexus:8080` sur le réseau du modèle), testez et enregistrez. Rechargez les clients. Vérifiez une ancienne demande et la lecture d’un livre avant de retirer la sauvegarde.

## Entretien

Avant toute copie, arrêtez les services avec `docker compose stop`. Sauvegardez les médias en préservant les liens physiques, tous les volumes nommés, `.env`, le fichier de mot de passe et la révision Git. Protégez ces copies comme des mots de passe et testez leur restauration à part. Relancez avec `docker compose start`.

Pour une mise à jour, vérifiez les changements, lancez `git pull --ff-only`, puis `docker compose up -d --build` et retestez le stockage. Le connecteur se met à jour séparément. Pour désinstaller, désactivez le connecteur, redémarrez Jellyfin puis retirez le plugin avant d’arrêter YomiNexus. Sur cette stack dédiée, `docker compose down` retire les conteneurs en gardant les volumes nommés. Évitez `-v` pour préserver réglages et historique de lecture.
