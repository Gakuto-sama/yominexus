#!/bin/sh
set -eu
# Create a unique disposable file as Suwayomi and link it as YomiNexus.
name=$(docker compose exec -T suwayomi sh -ec '
  umask 0002
  cd /home/suwayomi/.local/share/Tachidesk/downloads/mangas
  dir=$(mktemp -d .mm-check-XXXXXXXX)
  chmod 775 "$dir"
  echo sample > "$dir/probe"
  echo "$dir"
')
case "$name" in .mm-check-????????) ;; *) exit 1;; esac
cleanup() {
  docker compose exec -T suwayomi sh -ec '
    cd /home/suwayomi/.local/share/Tachidesk/downloads/mangas
    rm -- "$1/probe"
    rmdir -- "$1"
  ' sh "$name"
}
trap cleanup EXIT
docker compose exec -T yominexus python - "$name" <<'PY'
import os, sys
from pathlib import Path
root = Path('/publication')
src = root / 'mangas' / sys.argv[1] / 'probe'
for library in ('lecture', 'webtoons'):
    link = root / library / sys.argv[1]
    os.link(src, link)
    try:
        assert link.samefile(src) and link.read_bytes() == b'sample\n'
        print(library, 'OK')
    finally:
        link.unlink()
PY
