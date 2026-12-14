"""Render the existing single-script Jellyfin bridge without a build step."""
import hashlib
import json
import os
import re
from functools import lru_cache
from pathlib import Path

import i18n
from i18n import literal as _l

ROOT = Path(__file__).resolve().parents[1]
ID = re.compile(r"[a-zA-Z0-9_-]{1,80}\Z")


def identifier(value):
    if not ID.fullmatch(value):
        raise ValueError(_l('Identifiant invalide.'))
    return value


BRIDGE_TARGETS = {
    "komga-serie": ("/komga", "series", False),
    "komga-tome": ("/read-komga", "id", False),
    "suwayomi-manga": ("/chapters", "id", False),
    "suwayomi-chapitre": ("/read-suwayomi", "id", False),
    "webtoon-komga": ("/read-komga", "id", True),
    "webtoon-suwayomi": ("/read-suwayomi", "id", True),
}


def bridge_target(value):
    kind, sep, item = value.partition(":")
    if not sep:
        kind, item = "komga-serie", kind
    if kind not in BRIDGE_TARGETS:
        raise ValueError(_l('Type de lecteur inconnu dans une correspondance Jellyfin.'))
    identifier(item)
    if "suwayomi" in kind and (not item.isascii() or not item.isdecimal() or not 1 <= int(item) <= 2147483647):
        raise ValueError(_l('Un identifiant Suwayomi doit être un entier positif.'))
    path, key, vertical = BRIDGE_TARGETS[kind]
    return path, {key: item, **({"vertical": "1"} if vertical else {})}


def jellyfin_frame_origin():
    origin = os.environ.get("MANGA_JELLYFIN_FRAME_ORIGIN", "")
    return origin if re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?", origin) else ""



@lru_cache(maxsize=4)
def render_bridge(enabled, requests_enabled, mapping, webtoon_enabled, frame_origin, language='fr'):
    code = ""
    if enabled:
        hashes = [hashlib.sha256(key.encode()).hexdigest() for key, _ in mapping]
        code = (ROOT / "bridge.js").read_text(encoding="utf-8")
        for part in ('reader', 'webtoon', 'requests', 'search'):
            fragment = (ROOT / f'bridge-{part}.js').read_text(encoding='utf-8')
            code = code.replace(f'    /* include {part} */', fragment.rstrip())
        code = code.replace("/* MAPPED_ITEMS */ []", json.dumps(hashes))
        komga_books = [hashlib.sha256(key.encode()).hexdigest()
                       for key, value in mapping
                       if bridge_target(value)[0] == "/read-komga"]
        code = code.replace("/* KOMGA_BOOKS */ []", json.dumps(komga_books))
        vertical_books = [hashlib.sha256(key.encode()).hexdigest()
                          for key, value in mapping
                          if value.startswith("webtoon-komga:")]
        code = code.replace("/* WEBTOON_BOOKS */ []", json.dumps(vertical_books))
        code = code.replace("/* WEBTOON_BRIDGE */ false", json.dumps(webtoon_enabled))
        code = code.replace("/* FRAME_ORIGIN */ null", json.dumps(frame_origin))
        code = code.replace("/* REQUESTS_ENABLED */ false", json.dumps(requests_enabled))
        if requests_enabled:
            direct_code = (ROOT / "direct-reader.js").read_text(encoding="utf-8")
            direct_code = direct_code.replace('/* DIRECT_READER_CSS */ ""',
                json.dumps((ROOT / "direct-reader.css").read_text(encoding="utf-8")))
            code = direct_code + "\n" + code
    code = i18n.javascript(code, language)
    body = code.encode("utf-8")
    return body, 'W/"' + hashlib.sha256(body).hexdigest() + '"'
