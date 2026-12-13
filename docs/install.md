# Install YomiNexus

[Français](installation.md) · [Home](../README.md)

Allow a new folder for this trial. You will create empty libraries and publish one book before importing a collection. If you already run these services, [skip to existing services](#existing-services).

> [!IMPORTANT]
> For a simple setup, use **one hard drive or SSD and a single partition** for all three folders. Keep downloads and the published library together.
>
> ✅ On drive A, create `media/mangas`, `media/lecture` and `media/webtoons` under the same `media` folder.
>
> ❌ If Suwayomi writes to drive A and Jellyfin reads from a separate drive B, hard links fail. Two partitions on drive A can also cause this.
>
> A filesystem is the space in which files are organized. A hard link gives one file two names within that space. A NAS volume may span several disks. Check that the folders share one filesystem and one mount inside YomiNexus.

## 1. Check the server

Use a Linux Docker host with Git, OpenSSL, Docker Compose v2 or newer and Python 3 for the optional Komf step. Run these commands in a terminal **on the server**, as a regular account with Docker access. The automatic example expects both numbers below to be 1000. Otherwise follow the manual storage guide.

~~~sh
id -u
id -g
docker compose version
git clone https://github.com/Gakuto-sama/yominexus.git
cd yominexus/yominexus
~~~

The repeated name is intentional. The first directory is the repository. The second contains the Docker files. Keep this folder on the disk that will hold your library. Check free space with `df -h .`.

## 2. One folder, three views

Imagine one chapter of Orbit. On the server it starts under `media/mangas/Source/Orbit/`. Inside YomiNexus, that same file is under `/publication/mangas/Source/Orbit/`. After publication, Jellyfin opens the book under `/manga/Orbit/`. Each app has its own address for the same data.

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

| Server folder | YomiNexus | Jellyfin and Komga |
|---|---|---|
| `media/mangas` | `/publication/mangas` | Hidden |
| `media/lecture` | `/publication/lecture` | `/manga` |
| `media/webtoons` | `/publication/webtoons` | `/webtoons` |

**Keep all three folders on one filesystem.** A hard link adds a name for existing data. Editing either name changes both. A new assembled volume needs extra space. Never treat a link as a backup. Two NAS shares, datasets or separate Docker mounts may break linking even on one disk. Give YomiNexus one parent mount. Readers only need read access to the two published folders.

## 3. Start the five services

~~~sh
sh prepare.sh
docker compose up -d --build
docker compose ps
sh check-storage.sh
~~~

Run the first command once. It makes the current folder private, creates the media directories and an initial password, then writes `.env`. It refuses to overwrite an existing setup. The first start downloads images and may take several minutes. Expect five running services, then **lecture OK** and **webtoons OK**. Stop here if either check fails.

### What Compose does

The `COMPOSE_FILE` line in `.env` combines these files in order. Run commands from the same directory every time.

- [compose.yaml](../yominexus/compose.yaml) — YomiNexus, its password and a persistent settings volume.
- [compose.publication.yaml](../yominexus/compose.publication.yaml) — maps `MEDIA_ROOT` to `/publication` and grants membership in the shared group `MEDIA_GID`.
- [compose.stack.yaml](../yominexus/compose.stack.yaml) — adds Jellyfin, Suwayomi, Komga and Komf, each with its own persistent configuration.

Read `./media/lecture:/manga:ro` from left to right. The left side is a directory on the host. The middle is what you enter in Jellyfin. The final `ro` protects the files from changes by this reader.

### Which paths do I enter?

If you ran `sh prepare.sh` in `/srv/yominexus/yominexus`, then `MEDIA_ROOT=./media` means `/srv/yominexus/yominexus/media`. For an existing installation use the absolute parent, for example `MEDIA_ROOT=/srv/manga`. Leave off the final `/mangas` because Compose adds it.

| On the host in this example | Inside the service | Purpose |
|---|---|---|
| `/srv/manga/mangas` | Suwayomi → `/home/suwayomi/.local/share/Tachidesk/downloads/mangas` | Original CBZ downloads |
| `/srv/manga` | YomiNexus → `/publication` | One writable mount for hard links |
| `/srv/manga/lecture` | Jellyfin and Komga → `/manga` | Manga library path |
| `/srv/manga/webtoons` | Jellyfin and Komga → `/webtoons` | Webtoon library path |

If Suwayomi already uses a custom `server.downloadsPath`, locate its actual `mangas` subfolder before editing mounts. An empty mount hides existing files inside the container. If your readers use different paths, set `JELLYFIN_MANGA_PATH` and `KOMGA_MANGA_PATH` to their respective internal paths. These variables do not create mounts.

`MEDIA_GID` is the numeric group ID granting write access. The Docker volume `settings` stores settings at `/data`. Back up service configuration volumes and media separately.

### Inspect the three Compose files

The full setup uses this `.env` generated by `prepare.sh`. The repository includes all three files. Expand each one to compare paths before starting.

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

In the full stack, `sh check-storage.sh` creates a temporary file as Suwayomi and tests both links as YomiNexus. For `Invalid cross-device link`, check partitions and mounts. For `Permission denied`, check the shared group and directory permissions.

## 4. Open the services

Ports are bound to the server itself. From another computer, open a second terminal **on that computer**, replace `user@server` with your SSH login and host, then leave the session open. Do not expose these ports to the Internet.

~~~sh
ssh -N -L 9187:127.0.0.1:9187 -L 8096:127.0.0.1:8096 -L 4567:127.0.0.1:4567 -L 25600:127.0.0.1:25600 -L 8085:127.0.0.1:8085 user@server
~~~

| Service | Open in your browser | Enter inside Docker |
|---|---|---|
| Jellyfin | http://127.0.0.1:8096 | `http://jellyfin:8096` |
| Komga | http://127.0.0.1:25600 | `http://komga:25600` |
| Suwayomi | http://127.0.0.1:4567 | `http://suwayomi:4567` |
| Komf API | http://127.0.0.1:8085 | `http://komf:8085` |
| YomiNexus | http://127.0.0.1:9187/admin | `http://yominexus:8080` |

## 5. Create your libraries

1. **Jellyfin** — Create the first admin. Add two **Books** libraries named Manga (`/manga`) and Webtoons (`/webtoons`). Under Dashboard → API Keys, create a key for YomiNexus. Keep it private.
2. **Komga** — Claim the server with an email and password. Add the same two library names and paths.
3. **Suwayomi** — Check that CBZ downloads are enabled. Add a trusted extension repository, install a source available in your language and test it inside Suwayomi. A new server only has the local source.
4. **Komf** — Optional. Run `python3 enable-komf.py` on the server to connect to Komga and enable MangaDex metadata. Enter the Komga email and password when prompted. This stores credentials in the private Komf configuration volume and restarts only Komf. Skip this step if you prefer no external metadata lookups.

## 6. Connect YomiNexus

Open the YomiNexus URL above. Run `cat admin-password.txt` privately on the server. Sign in as `admin` with that temporary password, choose English or French and create your own account. The initial login is then retired. You can change languages later in Settings → Language.

In **Connections**, use the Docker addresses from the last column. Test and save each service. Use the Jellyfin API key and Komga username (email) and password. For fresh Suwayomi and Komf services without authentication, select None under authentication options only on this private network. Keep existing authentication if configured.

![Connection settings with credentials hidden](images/connections.png)

In **Libraries and reading**, match Manga to Manga and Webtoons to Webtoons. To publish manga downloads, also open the volume section. Enable the destination, select Manga for both Komga and Jellyfin, and enter the Jellyfin URL your browser can reach (`http://127.0.0.1:8096` with the tunnel above). Save. Both destinations are needed even if you prefer to assemble volumes manually. Check automatic assembly preferences, enable the Jellyfin integration and requests, then finish the wizard.

![Separate library selectors](images/libraries.png)

## 7. Add the Jellyfin Web connector

Back up your Jellyfin configuration. Open **Dashboard → Plugins → Repositories**, click **+**, name the repository **YomiNexus**, paste this URL and save.

~~~text
https://raw.githubusercontent.com/Gakuto-sama/yominexus-jellyfin/catalog/manifest.json
~~~

1. If needed, add the **File Transformation** repository using `https://www.iamparadox.dev/jellyfin/plugins/manifest.json`.
2. Open **Catalog** and install **File Transformation**, then **YomiNexus Connector**. Restart Jellyfin during a break in playback.
3. Open **My Plugins → YomiNexus Connector**. Enter `http://yominexus:8080` for the supplied stack. On another network use an address reachable from the Jellyfin server. The optional admin URL must work in your browser.
4. Test the connection, enable and save. Restart Jellyfin after activation and reload Jellyfin Web. Look for the open book to the right of your profile.

Keep the repository for updates. If you already use the previous connector, update it through Jellyfin. Version 0.2.1.0 imports the old settings when the new configuration is absent. Check both addresses. Avoid installing a second copy of the DLL manually.

![Jellyfin Web](images/jellyfin-toolbar.png)

## 8. Try one book

Request one authorized chapter in Jellyfin Web. On a fresh installation, open requests in YomiNexus and approve the download. Request approval is independent of automatic volume assembly. A multilingual source may add `(ALL)` to its folder name. Confirm a CBZ appears inside `media/mangas`, then under the series in `media/lecture`. Scan both Manga libraries and open the book. Try a webtoon separately. A green connection only confirms that the service responds.

- **Permission denied** — Check group 1000, write access to new files and the Suwayomi startup mask 0002. Avoid global write access.
- **Invalid cross-device link** — Check for separate mounts or NAS datasets. Rerun `sh check-storage.sh`.
- **Empty library** — Check the Books type and paths, then scan in both applications. If only originals exist, inspect the request status before retrying.
- **No sources** — Test extensions and language filters in Suwayomi first. Komf supplies metadata, not downloads.
- **Port already allocated** — Stop here if you already have this service. Use the existing installation path below.

## Existing services

Back up first. Skip `prepare.sh` and the full stack. Create a private working directory for YomiNexus, keep `admin-password.txt` readable by UID 65532, and copy `.env.example` to `.env`. Remove `:compose.stack.yaml` from COMPOSE_FILE. Set MEDIA_ROOT to the absolute parent of mangas, lecture and webtoons, and MEDIA_GID to the numeric shared group. For YomiNexus alone use only `compose.yaml`.

For the manual setup, from the YomiNexus directory, run the following **only if you have no existing password file**. Keep the parent private. Verify that the UID of your download service can write to the source directory and that its files are group-writable. Replace 1000 in the example with your shared group.

~~~sh
chmod 700 .
test -e admin-password.txt || (umask 077 && openssl rand -hex 24 > admin-password.txt && chmod 644 admin-password.txt)
~~~

~~~dotenv
COMPOSE_FILE=compose.yaml:compose.publication.yaml
MEDIA_ROOT=/srv/manga
MEDIA_GID=1000
~~~

Map Suwayomi’s actual downloads subfolder `mangas` to the host originals. Check `server.downloadsPath` before changing anything. Use the [mount examples](../yominexus/INSTALLATION-STOCKAGE.md) and the [reference Compose](../yominexus/compose.stack.yaml). Connect containers to a shared network or use reachable service URLs. Run `docker compose config -q` then `docker compose up -d --build`. Use the separate connector instructions for external Jellyfin.

## Upgrade to YomiNexus

If your installation predates the rename, back up configuration and media first. Record the Docker project name with `docker compose ls` and note all mount paths. Stop the old project without removing its volumes. Preserve its name with `COMPOSE_PROJECT_NAME` in the new `.env` to reuse the template’s named volumes. Carry over absolute paths, secrets and settings to the new `yominexus` directory. Skip `prepare.sh`. Review `docker compose config` privately before starting. If the account creation wizard reappears, check the `/data` volume before continuing.

Upgrade the server and connector together following step 7. Verify an existing request and book before retiring your backup.

## Maintenance

Stop the services with `docker compose stop` before copying data. Back up the media tree with hard links preserved, all named volumes, `.env`, the password file and your current Git revision. Protect backups like passwords. Verify a restore separately. Start again with `docker compose start`.

For updates, review changes, run `git pull --ff-only`, then `docker compose up -d --build` and check storage again. Update the connector separately. To uninstall, disable the connector in Jellyfin, restart it and remove the plugin before stopping YomiNexus. For this dedicated stack, `docker compose down` removes containers and keeps named volumes. Never add `-v` if you want to keep settings and reading history.
