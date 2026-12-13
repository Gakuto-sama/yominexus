# Installer YomiNexus

[English](install.md) · [Accueil](../README.fr.md)

Prévoyez un dossier neuf pour cet essai. Vous allez créer deux bibliothèques vides et vérifier un livre avant de transférer une collection. Si vos services fonctionnent déjà, passez aux [services existants](#services-existants).

> [!IMPORTANT]
> Pour faire simple, utilisez **un seul disque dur ou SSD et une seule partition** pour les trois dossiers. Ne mettez pas les téléchargements sur un disque et la bibliothèque sur un autre.
>
> ✅ Sur le disque A, créez `media/mangas`, `media/lecture` et `media/webtoons` dans le même dossier `media`.
>
> ❌ Si Suwayomi écrit sur le disque A et que Jellyfin lit sur un disque B indépendant, les liens physiques échouent. Deux partitions du disque A peuvent poser le même problème.
>
> Un système de fichiers est l’espace dans lequel les fichiers sont organisés. Un lien physique donne deux noms au même fichier dans cet espace. Sur un NAS, un volume peut regrouper plusieurs disques. Vérifiez que les trois dossiers partagent le même système de fichiers et le même montage dans YomiNexus.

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

### Quels chemins saisir ?

Si vous avez lancé `sh prepare.sh` dans `/srv/yominexus/yominexus`, alors `MEDIA_ROOT=./media` désigne `/srv/yominexus/yominexus/media`. Avec une installation existante, indiquez le dossier parent absolu, par exemple `MEDIA_ROOT=/srv/manga`. Ne terminez pas ce chemin par `/mangas`. Compose ajoute déjà ce nom.

| Sur le serveur avec cet exemple | Dans le service | Utilisation |
|---|---|---|
| `/srv/manga/mangas` | Suwayomi → `/home/suwayomi/.local/share/Tachidesk/downloads/mangas` | Téléchargements CBZ originaux |
| `/srv/manga` | YomiNexus → `/publication` | Un seul montage en écriture pour créer les liens |
| `/srv/manga/lecture` | Jellyfin et Komga → `/manga` | Chemin de la bibliothèque Manga |
| `/srv/manga/webtoons` | Jellyfin et Komga → `/webtoons` | Chemin de la bibliothèque Webtoons |

Si Suwayomi utilise déjà un autre `server.downloadsPath`, repérez le sous-dossier `mangas` réel avant de modifier les montages. Un dossier vide masque les anciens fichiers dans le conteneur. Si vos lecteurs utilisent des chemins différents, renseignez `JELLYFIN_MANGA_PATH` et `KOMGA_MANGA_PATH` avec leurs chemins internes respectifs. Ces variables ne créent aucun montage.

`MEDIA_GID` est le numéro du groupe partagé qui autorise l’écriture. Le volume Docker `settings` conserve les réglages dans `/data`. Sauvegardez aussi les volumes de configuration des services et le dossier des médias séparément.

### Les trois fichiers Compose à lire sur place

Le modèle complet utilise ce fichier `.env` généré par `prepare.sh`. Les fichiers ci-dessous sont déjà inclus dans le dépôt. Dépliez-les pour comparer vos chemins avant de démarrer.

~~~dotenv
COMPOSE_FILE=compose.yaml:compose.publication.yaml:compose.stack.yaml
MEDIA_ROOT=./media
MEDIA_GID=1000
~~~

<details>
<summary>compose.yaml</summary>

~~~yaml
services:
  yominexus:
    build: .
    restart: unless-stopped
    read_only: true
    cap_drop: [ALL]
    security_opt: [no-new-privileges:true]
    ports:
      - "127.0.0.1:9187:8080"
    volumes:
      - settings:/data
    secrets:
      - admin_password

secrets:
  admin_password:
    file: ./admin-password.txt

volumes:
  settings:
~~~

</details>

<details>
<summary>compose.publication.yaml</summary>

~~~yaml
# Use alongside compose.yaml for downloads, webtoons and volume assembly.
services:
  yominexus:
    environment:
      MANGA_PUBLICATION_ROOT: /publication
      MANGA_ASSEMBLY_SOURCES: /publication/mangas
      MANGA_ASSEMBLY_OUTPUT: /publication/lecture
      MANGA_ASSEMBLY_KOMGA_ROOT: ${KOMGA_MANGA_PATH:-/manga}
      MANGA_ASSEMBLY_JELLYFIN_ROOT: ${JELLYFIN_MANGA_PATH:-/manga}
    group_add:
      - "${MEDIA_GID:?Set MEDIA_GID to the shared media group ID}"
    volumes:
      - type: bind
        source: ${MEDIA_ROOT:?Set MEDIA_ROOT to the shared media directory}
        target: /publication
        bind:
          create_host_path: false
~~~

</details>

<details>
<summary>compose.stack.yaml</summary>

~~~yaml
# Add to compose.yaml and compose.publication.yaml for a new Linux installation.
services:
  suwayomi:
    restart: unless-stopped
    image: ghcr.io/suwayomi/tachidesk@sha256:7e25953e143c890417d1e69426281c6e8e470cca208b1cbdca684e8236c2bb13
    command: ["sh", "-c", "umask 0002; exec /home/suwayomi/startup_script.sh"]
    environment:
      DOWNLOAD_AS_CBZ: "true"
    ports: ["127.0.0.1:4567:4567"]
    volumes:
      - ${MEDIA_ROOT:?}/mangas:/home/suwayomi/.local/share/Tachidesk/downloads/mangas
      - suwayomi:/home/suwayomi/.local/share/Tachidesk
  jellyfin:
    restart: unless-stopped
    image: jellyfin/jellyfin@sha256:fea863d0cd9ec445985d9c75fc6ed64e38a1d2766cf0c250a33d553f4fc1b771
    ports: ["127.0.0.1:8096:8096"]
    volumes:
      - jellyfin:/config
      - jellyfin-cache:/cache
      - ${MEDIA_ROOT:?}/lecture:/manga:ro
      - ${MEDIA_ROOT:?}/webtoons:/webtoons:ro
  komga:
    restart: unless-stopped
    image: 08shiro80/komga@sha256:a46dfa65812542060f0e80619b441d3f778438ddc056491b335b7f255496e94b
    ports: ["127.0.0.1:25600:25600"]
    volumes:
      - komga:/config
      - ${MEDIA_ROOT:?}/lecture:/manga:ro
      - ${MEDIA_ROOT:?}/webtoons:/webtoons:ro
  komf:
    restart: unless-stopped
    image: sndxr/komf@sha256:88111b8a3ca83ce17f341fc63c1908388015e5b33fd08b1baf0d1eeaa026e176
    ports: ["127.0.0.1:8085:8085"]
    volumes: ["komf:/config"]
    entrypoint: ["/bin/sh", "-ec"]
    command:
      - |
        if [ ! -e /config/application.yml ]; then
          umask 077
          echo '{"komga":{"baseUri":"http://komga:25600"}}' > /config/application.yml
        fi
        exec java -jar komf-app-1.0.0-SNAPSHOT-all.jar
volumes:
  suwayomi:
  jellyfin:
  jellyfin-cache:
  komga:
  komf:
~~~

</details>

Dans la stack complète, `sh check-storage.sh` crée un petit fichier temporaire avec Suwayomi et teste les deux liens depuis YomiNexus. Si vous voyez `Invalid cross-device link`, revérifiez les partitions et les montages. Pour `Permission denied`, vérifiez le groupe partagé et les droits des dossiers.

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

Sauvegardez la configuration de Jellyfin. Dans **Tableau de bord → Extensions → Dépôts**, cliquez sur **+**. Nommez le dépôt **YomiNexus**, collez cette URL et enregistrez.

~~~text
https://raw.githubusercontent.com/Gakuto-sama/yominexus-jellyfin/catalog/manifest.json
~~~

1. Si nécessaire, ajoutez aussi le dépôt de **File Transformation** avec `https://www.iamparadox.dev/jellyfin/plugins/manifest.json`.
2. Dans **Catalogue**, installez **File Transformation** puis **YomiNexus Connector**. Redémarrez Jellyfin pendant une pause de lecture.
3. Ouvrez **Mes extensions → YomiNexus Connector**. Avec la stack fournie, saisissez `http://yominexus:8080`. Sur un autre réseau, choisissez une adresse joignable depuis le serveur Jellyfin. L’adresse d’administration facultative doit être joignable depuis votre navigateur.
4. Testez la connexion, activez et enregistrez. Redémarrez Jellyfin après activation, puis rechargez Jellyfin Web. Cherchez le livre ouvert à droite du profil.

Gardez le dépôt pour les mises à jour. Si vous utilisiez déjà l’ancien connecteur, choisissez la mise à jour dans Jellyfin. La version 0.2.1.0 reprend les anciens réglages si la nouvelle configuration est absente. Vérifiez les adresses. Évitez de doubler l’installation avec une copie manuelle de la DLL.

![Jellyfin Web](images/jellyfin-toolbar.png)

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

Mettez à jour le serveur et le connecteur ensemble en suivant l’étape 7. Vérifiez une ancienne demande et un livre avant de retirer la sauvegarde.

## Entretien

Avant toute copie, arrêtez les services avec `docker compose stop`. Sauvegardez les médias en préservant les liens physiques, tous les volumes nommés, `.env`, le fichier de mot de passe et la révision Git. Protégez ces copies comme des mots de passe et testez leur restauration à part. Relancez avec `docker compose start`.

Pour une mise à jour, vérifiez les changements, lancez `git pull --ff-only`, puis `docker compose up -d --build` et retestez le stockage. Le connecteur se met à jour séparément. Pour désinstaller, désactivez le connecteur, redémarrez Jellyfin puis retirez le plugin avant d’arrêter YomiNexus. Sur cette stack dédiée, `docker compose down` retire les conteneurs en gardant les volumes nommés. Évitez `-v` pour préserver réglages et historique de lecture.
