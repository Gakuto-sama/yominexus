# YomiNexus

**The Manga & Webtoon Overhaul for Jellyfin**

[Français](README.fr.md) · [Install with Docker](docs/install.md) · [Storage](docs/install.md#2-one-folder-three-views) · [How it works](docs/features.md) · [Connector](https://github.com/Gakuto-sama/yominexus-jellyfin) · [MIT](LICENSE)

Search your Suwayomi sources from Jellyfin Web, pick a series and choose how to read it.

- **Read now** — Open a chapter in Jellyfin Web and start reading without adding it to your library.
- **Download for later** — Select chapters and request a download from Jellyfin Web. Track progress, then open the book in your Jellyfin library.

Once you have every chapter in a volume and the numbering matches your edition’s table of contents, YomiNexus can automatically assemble the chapters into a single CBZ file.

![Jellyfin Web home with the book icon to the right of the profile and a first cover](docs/images/jellyfin-home.png)

## Choose your starting point

| What you have | Where to start |
| --- | --- |
| A Linux server with Docker | [New installation](docs/install.md) with five services and empty libraries |
| Jellyfin, Suwayomi or Komga already running | [Keep your existing services](docs/install.md#existing-services) and map their folders |
| A NAS with several storage pools | [Check your storage](docs/install.md#2-one-folder-three-views) before importing books |

**Beta preview.** The reference setup uses Linux, Docker Compose and Jellyfin Web 12.4. The connector needs File Transformation. No books, third-party extensions or provider accounts are included. [What we tested](docs/verification.md)

## The open book in Jellyfin Web

![Open book at the top right of Jellyfin Web](docs/images/jellyfin-toolbar.png)

Click the open book to the right of your profile. Use your Jellyfin account to search allowed Suwayomi sources, compare sources and choose whether to read now or request a download. Return to the same panel to follow your series and downloads. Readers do not need individual Suwayomi accounts.

Jellyfin administrators can approve requests in this panel. To reduce manual reviews, configure automatic approval in YomiNexus by user, source, language, chapter count and daily quota.

**Install the connector** · Add this repository in **Jellyfin → Dashboard → Plugins → Repositories**, then [follow step 7 to install both plugins](docs/install.md#7-add-the-jellyfin-web-connector).

~~~text
https://raw.githubusercontent.com/Gakuto-sama/yominexus-jellyfin/catalog/manifest.json
~~~

## Who can use which sources?

In **YomiNexus → Settings → User management**, select the Jellyfin accounts that can search, read live and request chapters. Then choose the Suwayomi sources available to this group.

For example, you can let two readers request chapters from just two sources. Both readers share that selection. Jellyfin administrators retain access. A third reader can still enjoy published books through Jellyfin library permissions alone.

![Jellyfin account and source selection in YomiNexus](docs/images/users.png)

## From downloaded chapters to a complete volume

1. **Find a series.** Choose a source and select the chapters you want. Suwayomi keeps the original files.
2. **Publish once.** YomiNexus groups chapters by series. Multiple file names can share the same data on disk.
3. **Read in Jellyfin Web.** Jellyfin and Komga scan the published folders. Komf can enrich Komga metadata.
4. **Build volumes when ready.** Check the proposed contents when editions differ. Missing chapters prevent assembly.

![Book details with cover and reading controls in Jellyfin](docs/images/jellyfin-book.png)

*Demo artwork — [Pepper&Carrot](https://www.peppercarrot.com/en/webcomic/ep01_Potion-of-Flight.html) by David Revoy, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Images resized by Jellyfin. English translation by Alex Gryson, David Revoy and Amireti.*

## Connect your services

Suwayomi keeps the originals. YomiNexus publishes chapters using hard links and creates a new archive for each assembled volume. Komga indexes the books and Komf can enrich their metadata. In Jellyfin Web, read manga page by page or scroll vertically through webtoons.

![Setup wizard showing four connected services and the language selector](docs/images/setup.png)

[Installation and maintenance](docs/install.md) · [Report a problem](CONTRIBUTING.md) · [Security](SECURITY.md)
