#!/bin/sh
# For the Jellyfin service in compose.stack.yaml, with File Transformation installed.
set -eu
pin=43af16c0c0422a47626e47cad73144d5dd890b4d
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
git clone --quiet "${YOMINEXUS_CONNECTOR_REPO:-https://github.com/Gakuto-sama/yominexus-jellyfin.git}" "$tmp/repo"
git -C "$tmp/repo" archive "$pin" > "$tmp/code.tar"
mkdir "$tmp/src"
tar -xf "$tmp/code.tar" -C "$tmp/src"
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$tmp/src:/src" -w /src mcr.microsoft.com/dotnet/sdk:10.0 dotnet build -c Release
dest=/config/plugins/YomiNexusConnector
docker compose exec -T jellyfin sh -ec '
  cd /config/plugins
  if [ -n "$(find . -iname MangaManagerConnector.dll -print -quit)" ]; then
    echo "Back up the old connector and move its directory outside plugins first." >&2
    exit 1
  fi
  test ! -e "$1/YomiNexusConnector.dll" && mkdir -p "$1"
  mkdir -p configurations
  cd configurations
  if [ -f MangaManagerConnector.xml ] && [ ! -e YomiNexusConnector.xml ]; then
    cp MangaManagerConnector.xml YomiNexusConnector.xml
  fi
' sh "$dest"
docker compose cp "$tmp/src/bin/Release/net10.0/YomiNexusConnector.dll" "jellyfin:$dest/"
echo "Restart this Jellyfin instance with docker compose restart jellyfin"
