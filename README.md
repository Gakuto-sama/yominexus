# YomiNexus

**The Manga & Webtoon Overhaul for Jellyfin**

[Français](README.fr.md) · [Install with Docker](docs/install.md) · [Storage](docs/install.md#2-one-folder-three-views) · [How it works](docs/features.md) · [Connector](https://github.com/Gakuto-sama/yominexus-jellyfin) · [MIT](LICENSE)

Search across your Suwayomi sources, request chapters and follow downloads from Jellyfin Web. Read manga one page at a time or scroll through a webtoon. When every chapter in a volume is present and the numbering matches, YomiNexus can assemble a CBZ and publish it to your library.

![YomiNexus dashboard on an empty demonstration library](docs/images/overview.png)

## Choose your starting point

| What you have | Where to start |
| --- | --- |
| A Linux server with Docker | [New installation](docs/install.md) with five services and empty libraries |
| Jellyfin, Suwayomi or Komga already running | [Keep your existing services](docs/install.md#existing-services) and map their folders |
| A NAS with several storage pools | [Check your storage](docs/install.md#2-one-folder-three-views) before importing books |

**Beta preview.** The reference setup uses Linux, Docker Compose and Jellyfin Web 12.4. The connector needs File Transformation. No books, third-party extensions or provider accounts are included. [What we tested](docs/verification.md)

## From a request to a book

1. **Find a series.** Choose a source and select the chapters you want. Suwayomi keeps the original files.
2. **Publish once.** YomiNexus groups chapters by series. Multiple file names can share the same data on disk.
3. **Read in Jellyfin Web.** Jellyfin and Komga scan the published folders. Komf can enrich Komga metadata.
4. **Build volumes when ready.** Check the proposed contents when editions differ. Missing chapters prevent assembly.

![Setup wizard showing four connected services and the language selector](docs/images/setup.png)

[Installation and maintenance](docs/install.md) · [Report a problem](CONTRIBUTING.md) · [Security](SECURITY.md)
