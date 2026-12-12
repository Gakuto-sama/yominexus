#!/bin/sh
# New Linux installations only. Run from this directory as a regular Docker user.
set -eu
[ "$(id -u)" = 1000 ] && [ "$(id -g)" = 1000 ] || {
  echo "This example needs UID and GID 1000. See the existing storage guide." >&2; exit 1;
}
[ ! -e .env ] && [ ! -e admin-password.txt ] && [ ! -e media ] || {
  echo "Existing configuration or media found. Nothing changed." >&2; exit 1;
}
command -v openssl >/dev/null
docker compose version
umask 077
chmod 700 .
mkdir media
mkdir media/mangas media/lecture media/webtoons
chmod 755 media
chmod 2775 media/mangas media/lecture media/webtoons
sed 's|^MEDIA_ROOT=.*|MEDIA_ROOT=./media|' .env.example > .env
openssl rand -hex 24 > admin-password.txt
# Docker bind-mounts the secret as a file for UID 65532. Its parent stays private.
chmod 644 admin-password.txt
docker compose config -q
echo "Ready. Run docker compose up -d --build"
