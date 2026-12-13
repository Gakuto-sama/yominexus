from i18n import literal as _l
import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import i18n
import sqlite3
import threading
import tempfile
import uuid
import admin_ui
import admin_auth
import volume_workflow
import library_status
import publication_status
import tome_jobs
import series_ui
import assembly_settings
from requests_manager import Manager as RequestsManager
from requests_manager import ModuleAccessDenied, module_allowed, source_allowed
from requests_manager import NoChaptersAvailable
from requests_manager import LOCK as REQUESTS_LOCK
from requests_manager import chapter_availability, chapter_coverage, related_series_requests, registered_chapters
from direct_reader import Reader as DirectReader
from collections import OrderedDict, deque
from datetime import datetime, timezone
from functools import lru_cache
from functools import wraps
from http.cookies import CookieError, SimpleCookie
from time import monotonic
from io import BytesIO
from zipfile import BadZipFile, ZipFile
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal, InvalidOperation
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class LocalizedPool(ThreadPoolExecutor):
    def submit(self, fn, /, *args, **kwargs):
        return super().submit(i18n.localized(fn), *args, **kwargs)


ROOT = Path(__file__).resolve().parent
HTTP_LOG = deque(maxlen=200)
HTTP_LOG_LOCK = threading.Lock()
SERVICES = ("komga", "suwayomi", "jellyfin", "komf")
FRENCH_PRIORITIES = ("aniverse", "mangasoriginesfr", "sushiscan", "lelmanga")
ENGLISH_PRIORITIES = ('weebcentral', 'mangapill', 'mangadex', 'mangafire', 'mangaplusbyshueisha', 'mangabat')
ID = re.compile(r"[a-zA-Z0-9_-]{1,80}\Z")
from contextvars import ContextVar
CSRF_CONTEXT = ContextVar("admin_csrf", default="")

def current_csrf():
    return CSRF_CONTEXT.get()


def localized_http(method):
    @wraps(method)
    def localized(self):
        with i18n.using(i18n.language(load())):
            return method(self)
    return localized
COMIC_PAGE_KEY = secrets.token_bytes(32)
COMIC_PAGE_PLACEHOLDER = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAAC0lEQVR4nGNgAAIAAAUAAXpeqz8AAAAASUVORK5CYII="
)
PAGES = {}
PAGE_LOCK = threading.Lock()
KOMGA_IMAGE_CACHE = OrderedDict()
KOMGA_IMAGE_LOCK = threading.Lock()
KOMGA_IMAGE_CACHE_LIMIT = 96 * 1024 * 1024
KOMGA_IMAGE_CACHE_BYTES = 0


def jellyfin_frame_origin():
    origin = os.environ.get("MANGA_JELLYFIN_FRAME_ORIGIN", "")
    return origin if re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?", origin) else ""



@lru_cache(maxsize=4)
def render_bridge(enabled, requests_enabled, mapping, webtoon_enabled, frame_origin, language='fr'):
    code = ""
    if enabled:
        hashes = [hashlib.sha256(key.encode()).hexdigest() for key, _ in mapping]
        code = (ROOT / "bridge.js").read_text(encoding="utf-8")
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

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


CLIENT = build_opener(NoRedirect())


class DatabaseConnection(sqlite3.Connection):
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


def database():
    path = Path(os.environ.get("MANGA_DB", "/data/settings.sqlite"))
    conn = sqlite3.connect(path, factory=DatabaseConnection)
    conn.execute("CREATE TABLE IF NOT EXISTS settings (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
    conn.execute("""CREATE TABLE IF NOT EXISTS requests (
        user_id TEXT NOT NULL, manga_id INTEGER NOT NULL, kind TEXT NOT NULL,
        title TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(user_id, manga_id, kind)
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS request_downloads (
        manga_id INTEGER PRIMARY KEY, chapters TEXT NOT NULL, state TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS volume_plans (
        id INTEGER PRIMARY KEY, series TEXT NOT NULL, edition TEXT NOT NULL,
        volume TEXT NOT NULL, chapters TEXT NOT NULL, references_text TEXT NOT NULL,
        revision INTEGER NOT NULL DEFAULT 1, UNIQUE(series, edition, volume)
    )""")
    return conn


def load():
    with database() as db:
        row = db.execute("SELECT payload FROM settings WHERE id='main'").fetchone()
        return json.loads(row[0]) if row else {}


def save(settings):
    with database() as db:
        db.execute(
            "INSERT OR REPLACE INTO settings VALUES ('main', ?)", (json.dumps(settings),)
        )


def webtoon_library(komga):
    with database() as db:
        row = db.execute("SELECT payload FROM settings WHERE id='webtoon'").fetchone()
    selected = json.loads(row[0]) if row else {}
    return selected if selected.get("id") and selected.get("server") == komga.get("url") else {}


def komga_libraries(komga):
    return {identifier(str(library["id"])): str(library["name"])
            for library in request(komga, "api/v1/libraries")}


def manga_komga_library(settings):
    komga = settings.get('komga', {})
    if not komga.get('url'):
        return ''
    if 'manga_catalogue' in settings:
        selected = settings['manga_catalogue']
        return selected.get('id', '') if selected.get('server') == komga['url'] else ''
    return settings.get('assembly', {}).get('komga_library', '')


def configure_manga_catalogue(settings, form):
    if 'manga_komga_library' not in form:
        return settings
    selected = form.get('manga_komga_library', '')
    if selected and selected not in komga_libraries(settings.get('komga', {})):
        raise ValueError(_l('Le catalogue Manga Komga n’est pas accessible.'))
    return {**settings, 'manga_catalogue': {'id':selected,'server':settings['komga']['url']} if selected else {}}


def jellyfin_libraries(jellyfin):
    token = jellyfin.get("secret") if jellyfin.get("mode") == "key" else None
    if not token:
        return {}
    return {identifier(folder["ItemId"]): folder["Name"]
            for folder in request(jellyfin, "Library/VirtualFolders", jellyfin_token=token)
            if folder.get("CollectionType") == "books" and folder.get("ItemId")}


def save_webtoon_library(komga, library_id, jellyfin, jellyfin_id):
    if jellyfin_id and jellyfin_id not in jellyfin_libraries(jellyfin):
        raise ValueError(_l('Bibliothèque Webtoon Jellyfin introuvable.'))
    payload = {}
    if library_id:
        libraries = komga_libraries(komga)
        if library_id not in libraries:
            raise ValueError(_l('Bibliothèque Komga inaccessible.'))
        payload.update(server=komga["url"], id=library_id, name=libraries[library_id])
    if jellyfin_id:
        payload.update(jellyfin_id=jellyfin_id, jellyfin_server=jellyfin["url"])
    with database() as db:
        db.execute("INSERT OR REPLACE INTO settings VALUES ('webtoon', ?)", (json.dumps(payload),))


def webtoon_bridge(settings):
    with database() as db:
        row = db.execute("SELECT payload FROM settings WHERE id='webtoon'").fetchone()
    selected = json.loads(row[0]) if row else {}
    if selected.get("jellyfin_server") == settings.get("jellyfin", {}).get("url") and selected.get("jellyfin_id"):
        return selected
    return {}


def resolve_webtoon(settings, item_id, user_id, token):
    selected = webtoon_bridge(settings)
    if not selected:
        return None
    jellyfin = settings["jellyfin"]
    query = urlencode({"userId": user_id, "fields": "Path,ParentId"})
    item = request(jellyfin, f"Items/{item_id}?{query}", jellyfin_token=token)
    if (item.get("Type") != "Book" or item.get("Id", "").lower() != item_id.lower()
            or not (item.get("Path") or "").lower().endswith(".cbz")):
        return None
    parents = request(jellyfin, f"Items/{item_id}/Ancestors?{urlencode({'userId': user_id})}", jellyfin_token=token)
    if any(entry.get("Id", "").lower() == selected["jellyfin_id"].lower() for entry in parents):
        return item
    return None



def webtoon_navigation(settings, item, user_id, token):
    parent = item.get("ParentId")
    library = webtoon_bridge(settings)
    if not parent or not library or parent.lower() == library["jellyfin_id"].lower():
        return {"previousId": None, "nextId": None, "position": None, "total": 0}
    siblings = []
    # Jellyfin may paginate large series. Do not mistake a page boundary for
    # the end of the series, or exceed the response-size limit in request().
    for start in range(0, 20000, 200):
        query = urlencode({"userId": user_id, "parentId": parent, "includeItemTypes": "Book",
                           "fields": "Path", "sortBy": "SortName", "sortOrder": "Ascending",
                           "startIndex": start, "limit": 200})
        result = request(settings["jellyfin"], f"Items?{query}", jellyfin_token=token)
        batch = result["Items"]
        siblings.extend(batch)
        if not batch or len(batch) < 200 or len(siblings) >= result.get("TotalRecordCount", 20001):
            break
    else:
        raise ValueError(_l('Série trop longue pour charger la navigation.'))
    directory = Path(item["Path"]).parent
    chapters = [entry["Id"] for entry in siblings
                if entry.get("Id") and (path := entry.get("Path"))
                and Path(path).parent == directory and Path(path).suffix.lower() == ".cbz"]
    current = item["Id"].lower()
    for index, chapter in enumerate(chapters):
        if chapter.lower() == current:
            return {"previousId": chapters[index - 1] if index else None,
                    "nextId": chapters[index + 1] if index + 1 < len(chapters) else None,
                    "position": index + 1, "total": len(chapters)}
    raise ValueError(_l('Chapitre absent de la liste de la série. Réessaie la navigation.'))


def next_webtoon_chapter(settings, item, user_id, token):
    return webtoon_navigation(settings, item, user_id, token)["nextId"]


def require_visible_jellyfin_library(jellyfin, item_id, user_id, token):
    query = urlencode({"userId": user_id})
    views = request(jellyfin, f"UserViews?{query}", jellyfin_token=token)["Items"]
    parents = request(jellyfin, f"Items/{item_id}/Ancestors?{query}", jellyfin_token=token)
    visible = {view["Id"].lower() for view in views}
    if not any(parent["Id"].lower() in visible for parent in parents):
        raise ModuleAccessDenied(_l('Ce livre ne fait pas partie d’une bibliothèque Jellyfin accessible.'))


def manga_key(value):
    return " ".join(re.findall(r"\w+", value.casefold()))


def komga_manga_book(settings, item, user_id, token):
    path = (item.get("Path") or "").replace("\\", "/")
    if not path.lower().endswith(".cbz"):
        return None
    series_title = item.get("SeriesName") or Path(path).parent.name
    if not series_title:
        return None
    jellyfin = settings["jellyfin"]

    def jellyfin_items(**filters):
        query = urlencode({"userId": user_id, **filters})
        return request(jellyfin, f"Items?{query}", jellyfin_token=token)["Items"]

    views = request(jellyfin, "UserViews?" + urlencode({"userId": user_id}), jellyfin_token=token)["Items"]
    selected = settings.get("manga_library", {})
    if "manga_library" in settings and (not selected.get("id") or selected.get("server") != jellyfin.get("url")):
        return None
    libraries = [library for library in views
                 if (library["Id"] == settings["manga_library"]["id"]
                     if settings.get("manga_library", {}).get("server") == jellyfin.get("url")
                     else library["Name"].casefold() == "manga")]
    if len(libraries) != 1 or not jellyfin_items(parentId=identifier(libraries[0]["Id"]),
                                                ids=identifier(item["Id"]), recursive="true"):
        return None

    komga = settings.get("komga", {})
    if not komga.get("url"):
        return None
    if 'manga_catalogue' in settings and not manga_komga_library(settings):
        return None
    return find_komga_manga_book(tuple(sorted(komga.items())), series_title,
                                 Path(path).name, int(monotonic() // 90),
                                 manga_komga_library(settings) or None)


@lru_cache(maxsize=256)
def find_komga_manga_book(connection, series_title, filename, cache_interval, selected_library=None):
    komga = dict(connection)
    libraries = [library for library in request(komga, "api/v1/libraries")
                 if (str(library['id']) == str(selected_library) if selected_library
                     else library["name"].casefold() == "manga")]
    if len(libraries) != 1:
        return None
    library_id = str(libraries[0]["id"])
    query = urlencode({"search": series_title, "library_id": library_id, "size": 100})
    series_results = request(komga, f"api/v1/series?{query}")
    if not series_results["last"]:
        return None
    series_key = manga_key(series_title)
    series = [entry for entry in series_results["content"]
              if not entry.get('deleted') and str(entry.get("libraryId")) == library_id and
              series_key in {manga_key(entry["name"]), manga_key(entry.get("metadata", {}).get("title") or "")}]
    if len(series) != 1:
        return None

    series_id = identifier(str(series[0]["id"]))
    catalog = request(komga, f"api/v1/series/{series_id}/books?unpaged=true")
    if not catalog["last"]:
        return None
    files = [(book, Path(unquote(urlsplit(book.get("url") or "").path)).name)
             for book in catalog["content"] if not book.get('deleted')]
    exact = [book for book, name in files if name.casefold() == filename.casefold()]
    if len(exact) == 1:
        return identifier(str(exact[0]["id"]))
    if exact:
        return None

    def numbered_volume(name):
        match = re.search(r"(?:^|\b)(?:volume|tome)\s*0*(\d+)$", manga_key(Path(name).stem))
        return int(match[1]) if match else None

    volume = numbered_volume(filename)
    if volume is None:
        return None
    matches = [book for book, name in files if name.lower().endswith(".cbz") and numbered_volume(name) == volume]
    return identifier(str(matches[0]["id"])) if len(matches) == 1 else None


def komga_image(komga, book, number):
    global KOMGA_IMAGE_CACHE_BYTES
    key = (tuple(sorted(komga.items())), book, number)
    now = monotonic()
    with KOMGA_IMAGE_LOCK:
        previous = KOMGA_IMAGE_CACHE.pop(key, None)
        if previous:
            saved_at, media, data = previous
            if now - saved_at <= 120:
                KOMGA_IMAGE_CACHE[key] = previous
                return media, data
            KOMGA_IMAGE_CACHE_BYTES -= len(data)
    page = f"api/v1/books/{book}/pages/{number}"
    try:
        media, data = request(komga, page, image=True)
    except ValueError:
        media, data = request(komga, page + "?convert=jpeg", image=True)
    with KOMGA_IMAGE_LOCK:
        previous = KOMGA_IMAGE_CACHE.pop(key, None)
        if previous:
            KOMGA_IMAGE_CACHE_BYTES -= len(previous[2])
        KOMGA_IMAGE_CACHE[key] = (now, media, data)
        KOMGA_IMAGE_CACHE_BYTES += len(data)
        while KOMGA_IMAGE_CACHE_BYTES > KOMGA_IMAGE_CACHE_LIMIT:
            _, (_, _, discarded) = KOMGA_IMAGE_CACHE.popitem(last=False)
            KOMGA_IMAGE_CACHE_BYTES -= len(discarded)
    return media, data


def comic_page_ticket(item_id, book_id, user_id):
    payload = f"{item_id}.{book_id}.{user_id}"
    return book_id + "." + hmac.new(COMIC_PAGE_KEY, payload.encode(), hashlib.sha256).hexdigest()


def comic_book_from_ticket(ticket, item_id, user_id):
    if not isinstance(ticket, str) or len(ticket) > 160:
        raise PermissionError
    book_id = identifier(ticket.partition(".")[0])
    if not hmac.compare_digest(ticket, comic_page_ticket(item_id, book_id, user_id)):
        raise PermissionError
    return book_id


def komga_page_index(item_id, ticket, count):
    if not 1 <= count <= 10000:
        raise ValueError(_l('Nombre de pages Komga invalide.'))
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for number in range(1, count + 1):
            archive.writestr(f"mm-komga-{item_id}-{number:05d}-{ticket}.png", COMIC_PAGE_PLACEHOLDER)
    return buffer.getvalue()


def webtoon_lines(data, title):
    formats = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
               ".webp": "image/webp", ".gif": "image/gif", ".avif": "image/avif"}
    with ZipFile(BytesIO(data)) as archive:
        entries = [entry for entry in archive.infolist()
                   if not entry.is_dir() and Path(entry.filename).suffix.lower() in formats
                   and not any(part.startswith((".", "__MACOSX")) for part in entry.filename.split("/"))]
        if not 1 <= len(entries) <= 1000 or sum(entry.file_size for entry in entries) > 64 * 1024 * 1024:
            raise ValueError(_l('Taille ou nombre de pages du CBZ invalide.'))
        entries.sort(key=lambda entry: [int(part) if index % 2 else part.casefold()
                                       for index, part in enumerate(re.split(r"(\d+)", entry.filename))])
        yield {"title": title}
        for entry in entries:
            yield {"type": formats[Path(entry.filename).suffix.lower()],
                   "data": base64.b64encode(archive.read(entry)).decode("ascii")}
        yield {"done": True}


def get_volume_plan(plan_id):
    with database() as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM volume_plans WHERE id=?", (plan_id,)).fetchone()
    if row is None:
        raise ValueError(_l('Plan de tome introuvable.'))
    return dict(row)


def save_volume_plan(form):
    series = form.get("series", "").strip()
    edition = form.get("edition", "").strip()
    volume = form.get('volume', '').strip()
    references = form.get("references", "").strip()
    chapters = [line.strip() for line in form.get("chapters", "").splitlines() if line.strip()]
    if not all((series, edition, volume, chapters)):
        raise ValueError(_l('Renseigne la série, l’édition, le tome et au moins un chapitre.'))
    if max(map(len, (series, edition))) > 160 or len(volume) > 40 or len(references) > 4000:
        raise ValueError(_l('Le titre, le numéro de tome ou les références sont trop longs.'))
    if len(chapters) > 250 or any(len(chapter) > 80 for chapter in chapters):
        raise ValueError(_l('Limite de 250 chapitres, avec 80 caractères par entrée.'))
    if len({chapter.casefold() for chapter in chapters}) != len(chapters):
        raise ValueError(_l('Le plan contient un chapitre en double.'))
    values = (series, edition, volume, json.dumps(chapters, ensure_ascii=False), references)
    try:
        with database() as db:
            if not form.get("id"):
                cursor = db.execute(
                    "INSERT INTO volume_plans (series, edition, volume, chapters, references_text) VALUES (?, ?, ?, ?, ?)",
                    values,
                )
                return cursor.lastrowid
            plan_id = int(form["id"])
            cursor = db.execute(
                """UPDATE volume_plans SET series=?, edition=?, volume=?, chapters=?, references_text=?,
                   revision=revision+1 WHERE id=? AND revision=?""",
                (*values, plan_id, int(form["revision"])),
            )
            if not cursor.rowcount:
                raise ValueError(_l('Ce plan a changé. Rouvre-le avant d’enregistrer.'))
            return plan_id
    except sqlite3.IntegrityError as error:
        raise ValueError(_l('Ce tome existe déjà pour cette série et cette édition.')) from error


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


def server_url(value):
    parsed = urlsplit(value.rstrip("/"))
    if (
        parsed.scheme not in {"http", "https"} or not parsed.hostname
        or parsed.username is not None or parsed.password is not None
        or parsed.query or parsed.fragment or any(c.isspace() for c in value)
    ):
        raise ValueError(_l('Saisis une adresse HTTP(S) de serveur valide.'))
    parsed.port
    return value.rstrip("/")


def request(service, path, payload=None, image=False, jellyfin_token=None, archive_limit=0, consume=None, method=None, timeout=12):
    if not service.get("url"):
        raise ValueError(_l('Configure d’abord cette connexion dans Administration.'))
    base = service["url"]
    target = urljoin(base + "/", path)
    if urlsplit(target)[:2] != urlsplit(base)[:2]:
        raise ValueError(_l('Le serveur a renvoyé une page sur une origine différente.'))
    headers = {"Accept": "image/*" if image else "application/zip, application/octet-stream" if archive_limit or consume else "application/json"}
    if jellyfin_token:
        headers["Authorization"] = f'MediaBrowser Token="{jellyfin_token}"'
    elif service.get("mode") == "basic":
        values = f'{service.get("user", "")}:{service.get("secret", "")}'
        headers["Authorization"] = "Basic " + base64.b64encode(values.encode()).decode()
    elif service.get("mode") == "bearer":
        headers["Authorization"] = "Bearer " + service["secret"]
    elif service.get("mode") == "key":
        headers["X-API-Key"] = service["secret"]
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    with CLIENT.open(Request(target, data=data, headers=headers, method=method), timeout=timeout) as response:
        if consume is not None:
            return consume(response)
        media = response.headers.get_content_type()
        limit = (archive_limit or (16 if image else 4)) * 1024 * 1024
        body = response.read(limit + 1)
        if len(body) > limit:
            raise ValueError(_l('Réponse trop volumineuse.'))
        if image:
            if media == "image/jpg":
                media = "image/jpeg"
            if media not in {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"}:
                raise ValueError(_l('Le lecteur a reçu un format d’image non pris en charge.'))
            return media, body
        return body if archive_limit else json.loads(body) if body else None


def graph(service, query, variables=None, *, timeout=12):
    result = request(service, "api/graphql", {"query": query, "variables": variables or {}}, timeout=timeout)
    if result.get("errors") or not result.get("data"):
        messages = [str(error.get('message', '')).casefold() for error in (result.get('errors') or []) if isinstance(error, dict)]
        if any('cloudflare' in message for message in messages):
            raise ValueError(_l('Cette source est bloquée par Cloudflare dans Suwayomi. Essaie un autre fournisseur.'))
        if 'fetchChapters' in query and any('no chapters found' in message for message in messages):
            raise NoChaptersAvailable(_l('Aucun chapitre disponible sur cette source dans la langue choisie.'))
        if 'fetchChapters' in query:
            raise ValueError(_l('Suwayomi n’a pas pu charger les chapitres de cette source. Réessaie ou choisis un autre fournisseur.'))
        raise ValueError(_l('La requête GraphQL a échoué. Vérifie la version et l’authentification Suwayomi.'))
    return result["data"]


def suwayomi_sources(service):
    return graph(service, "{sources {nodes {id name lang}}}")["sources"]["nodes"]


def french_source_groups(sources):
    return source_groups(sources, 'fr')


def source_groups(sources, language=None):
    def source_key(source):
        return re.sub(r"[^a-z0-9]", "", source["name"].lower())

    language = language or i18n.CURRENT.get()
    sources = list(sources)
    localized = [s for s in sources if s["lang"].lower().split('-')[0] == language]
    multilingual = [s for s in sources if s["lang"].lower() == 'all' and language != 'all']
    priorities = {name: rank for rank, name in enumerate(FRENCH_PRIORITIES if language == 'fr' else ENGLISH_PRIORITIES)}
    primary = [source for source in localized if source_key(source) in priorities]
    primary.sort(key=lambda source: priorities[source_key(source)])
    remaining = [source for source in localized if source_key(source) not in priorities]
    return [group[index:index + 4] for group in (primary, remaining, multilingual) for index in range(0, len(group), 4)]


def source_results(service, source_id, query, page=1):
    return graph(service, """mutation Search($input:FetchSourceMangaInput!){
        fetchSourceManga(input:$input){hasNextPage mangas{id title}}
    }""", {"input": {"source": source_id, "query": query, "page": page, "type": "SEARCH"}}, timeout=3)["fetchSourceManga"]


def grouped_results(service, sources, query, start=0):
    groups = source_groups(sources)
    errors = 0
    if start < 0 or start >= len(groups):
        return [], None, errors
    stop = min(start + (1 if start else 2), len(groups))
    with LocalizedPool(max_workers=4) as workers:
        for index in range(start, stop):
            batch = groups[index]
            per_source = []
            pending = [(s, workers.submit(source_results, service, s["id"], query)) for s in batch]
            for source, task in pending:
                try:
                    matches = task.result().get("mangas", [])
                except (ValueError, OSError, KeyError, TypeError):
                    errors += 1
                    continue
                per_source.append([(manga, source['name']) for manga in matches[:30]])
            results = [items[rank] for rank in range(30) for items in per_source if rank < len(items)]
            if results:
                return results, index + 1 if index + 1 < len(groups) else None, errors
    return [], stop if stop < len(groups) else None, errors


SOURCE_DIAGNOSTIC_LOCK = threading.Lock()
SOURCE_DIAGNOSTIC = {'server': '', 'running': False, 'rows': []}
SLOW_CATALOG_SECONDS = 5


def slow_search_sources(scan, server):
    if not server or scan['server'] != server or scan['running']:
        return set()
    return {key for key, _, _, duration, _ in scan['rows'] if duration >= SLOW_CATALOG_SECONDS}


def inaccessible_search_sources(scan, server):
    if not server or scan['server'] != server or scan['running']:
        return set()
    return {key for key, _, checks, _, _ in scan['rows'] if checks and all(count is None for _, count, _ in checks)}


def search_sources(settings):
    excluded = set(settings.get('search_excluded_sources', []))
    language = settings.get('source_language', i18n.language(settings))
    return [source for source in suwayomi_sources(settings.get('suwayomi', {}))
            if str(source['id']) not in excluded and source['lang'].lower().split('-')[0] in {language, 'all'}]


def scan_search_sources(service):
    selected_language = i18n.CURRENT.get()
    server = service.get('url', '')
    if not server:
        raise ValueError(_l('Configure Suwayomi avant de tester les sources.'))
    with SOURCE_DIAGNOSTIC_LOCK:
        if SOURCE_DIAGNOSTIC['running']:
            return
        SOURCE_DIAGNOSTIC.update(server=server, running=True, rows=[], error='', total=0)

    def probe(source, extension):
        i18n.CURRENT.set(selected_language)
        started = monotonic()
        checks = []
        modes = ['POPULAR', 'LATEST'] if source.get('supportsLatest') else ['POPULAR']
        for mode in modes:
            try:
                data = request(service, 'api/graphql', {
                    'query': 'mutation($i:FetchSourceMangaInput!){fetchSourceManga(input:$i){mangas{id}}}',
                    'variables': {'i': {'source': source['id'], 'page': 1, 'type': mode}},
                }, timeout=5)
                errors = data.get('errors') or []
                if errors:
                    blocked = any('cloudflare' in str(error.get('message', '')).casefold() for error in errors)
                    checks.append((mode, None, _l('Cloudflare signalé') if blocked else _l('Erreur Suwayomi')))
                else:
                    checks.append((mode, len(data['data']['fetchSourceManga']['mangas']), ''))
            except TimeoutError:
                checks.append((mode, None, _l('Délai dépassé')))
            except (OSError, ValueError, KeyError, TypeError):
                checks.append((mode, None, _l('Catalogue inaccessible')))
        return str(source['id']), source['name'], checks, round(monotonic() - started, 2), extension

    def worker():
        i18n.CURRENT.set(selected_language)
        try:
            upstream = graph(service, '{sources{nodes{id name lang supportsLatest}}}')['sources']['nodes']
            sources = [source for group in source_groups(upstream, selected_language) for source in group]
            extensions = {}
            try:
                catalog = graph(service, _l('mutation{fetchExtensions(input:{}){extensions{isInstalled isObsolete hasUpdate source{nodes{id}}}}}'), timeout=12)
                for item in catalog['fetchExtensions']['extensions']:
                    if item['isInstalled']:
                        label = _l('Extension obsolète') if item['isObsolete'] else _l('Mise à jour disponible') if item['hasUpdate'] else ''
                        for node in (item.get('source') or {}).get('nodes', []):
                            extensions[str(node['id'])] = label
            except (OSError, ValueError, KeyError, TypeError):
                pass
            with SOURCE_DIAGNOSTIC_LOCK:
                SOURCE_DIAGNOSTIC['total'] = len(sources)
            executor = LocalizedPool(max_workers=4)
            try:
                pending = [executor.submit(probe, source, extensions.get(str(source['id']), '')) for source in sources]
                for future in as_completed(pending, timeout=75):
                    with SOURCE_DIAGNOSTIC_LOCK:
                        SOURCE_DIAGNOSTIC['rows'].append(future.result())
            except TimeoutError:
                with SOURCE_DIAGNOSTIC_LOCK:
                    SOURCE_DIAGNOSTIC['error'] = _l('Temps maximal atteint. Seuls les tests terminés sont affichés.')
            finally:
                executor.shutdown(wait=False, cancel_futures=True)
        except (OSError, ValueError, KeyError, TypeError):
            with SOURCE_DIAGNOSTIC_LOCK:
                SOURCE_DIAGNOSTIC['error'] = _l('Impossible de charger la liste des sources Suwayomi.')
        finally:
            with SOURCE_DIAGNOSTIC_LOCK:
                SOURCE_DIAGNOSTIC['running'] = False

    threading.Thread(target=i18n.localized(worker), name='search-source-diagnostics', daemon=True).start()


def source_exclusion(settings, key, choice):
    excluded = set(map(str, settings.get('search_excluded_sources', [])))
    if choice not in {'include', 'exclude'}:
        raise ValueError(_l('Choix de fournisseur invalide.'))
    if not (choice == 'include' and key in excluded):
        known = {str(s['id']) for group in source_groups(suwayomi_sources(settings.get('suwayomi', {})), settings.get('source_language', i18n.language(settings))) for s in group}
        if key not in known:
            raise ValueError(_l('Fournisseur introuvable pour la langue choisie. Actualise la liste.'))
    if choice == 'exclude':
        excluded.add(key)
    else:
        excluded.discard(key)
    return {**settings, 'search_excluded_sources': sorted(excluded)}


def source_selection_panel(settings, csrf):
    excluded = set(map(str, settings.get('search_excluded_sources', [])))
    warning = ''
    try:
        sources = {str(s['id']):s['name'] for group in source_groups(suwayomi_sources(settings.get('suwayomi', {})), settings.get('source_language', i18n.language(settings))) for s in group}
    except (OSError, ValueError, KeyError, TypeError):
        sources = {}
        warning = _l('<p role="status">Liste Suwayomi indisponible. Les exclusions enregistrées sont conservées.</p>')
    with SOURCE_DIAGNOSTIC_LOCK:
        scan = dict(SOURCE_DIAGNOSTIC, rows=list(SOURCE_DIAGNOSTIC['rows']))
    checked = {str(row[0]):row for row in scan['rows']} if scan['server'] == settings.get('suwayomi', {}).get('url') else {}
    names = {key:row[1] for key,row in checked.items()}
    names.update(sources)
    included = set(sources) - excluded
    body = _l('<p>Choisis les fournisseurs utilisés dans les prochaines recherches. Aucun scan nécessaire pour les inclure ou les exclure.</p>') + warning
    body += '<div class="mm-source-choices">'
    for title, keys, choice, tone in [(_l('Inclus dans la recherche'), included, 'exclude', 'included'), (_l('Exclus de la recherche'), excluded, 'include', 'excluded')]:
        body += f'<details class="mm-source-group mm-source-{tone}" aria-label="{title}"><summary>{title} <span>{len(keys)}</span></summary><div class="mm-source-list">'
        for key in sorted(keys, key=lambda value:(names.get(value, value).casefold(), value)):
            name = names.get(key, _l('Fournisseur non disponible · ') + key)
            row = checked.get(key)
            status = _l('Non testé') if not row else _l('Catalogue accessible') if any((count for _, count, _ in row[2])) else _l('Catalogue inaccessible') if any((count is None for _, count, _ in row[2])) else _l('Catalogue vide')
            body += (f'''<div class="mm-source-choice"><div><strong>{esc(name)}</strong><small>{esc(status)}</small></div><form method="post" action="/admin/settings"><input type="hidden" name="csrf" value="{esc(csrf)}"><input type="hidden" name="action" value="set_source"><input type="hidden" name="source" value="{esc(key)}"><input type="hidden" name="choice" value="{choice}"><button class="secondary" aria-label="{(_l('Exclure') if choice == 'exclude' else _l('Inclure'))} {esc(name)}">{(_l('Exclure') if choice == 'exclude' else _l('Inclure'))}</button></form></div>''')
        if not keys:
            body += _l('<p class="mm-auth-note">Aucun fournisseur dans cette liste.</p>')
        body += '</div></details>'
    return body + _l('</div><p class="mm-auth-note">Inclus signifie autorisé dans la recherche, pas fonctionnement garanti. Les résultats de scan sont temporaires ; tes exclusions restent enregistrées.</p>')


def http_log_panel():
    with HTTP_LOG_LOCK:
        entries = "\n".join(reversed(HTTP_LOG))
    return (_l('<article class="mm-panel"><h2>Journaux HTTP</h2><p>Les 200 dernières erreurs HTTP depuis le démarrage du conteneur.</p><div class="mm-home-actions"><a class="mm-button secondary" href="/admin/settings?tab=logs">Actualiser</a></div>') + (f'<pre class="mm-http-log">{esc(entries)}</pre>' if entries else _l('<p>Aucune erreur enregistrée.</p>')) + '</article>')


def search_diagnostic_panel(settings, csrf):
    hidden = f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
    body = (_l('<article class="mm-panel"><h2>Sources de recherche</h2>') + source_selection_panel(settings, csrf) + _l('<section class="mm-source-diagnostic" aria-labelledby="source-diagnostic-title"><h3 id="source-diagnostic-title">Diagnostic des fournisseurs</h3><div class="mm-source-scan-action"><form method="post" action="/admin/settings">') + hidden + _l('<input type="hidden" name="action" value="scan_sources"><button>Scanner les fournisseurs</button></form><p>Teste les catalogues de tous les fournisseurs francophones, y compris les exclus, sans changer ta sélection.</p></div>'))
    with SOURCE_DIAGNOSTIC_LOCK:
        current = dict(SOURCE_DIAGNOSTIC, rows=list(SOURCE_DIAGNOSTIC['rows']))
    if current['server'] == settings.get('suwayomi', {}).get('url'):
        excluded = set(settings.get('search_excluded_sources', []))
        slow = slow_search_sources(current, settings.get('suwayomi', {}).get('url')) - excluded
        if current['rows'] and not current['running']:
            disabled = '' if slow else ' disabled'
            body += (f"""<form method="post" action="/admin/settings">{hidden}<input type="hidden" name="action" value="exclude_slow_sources"><button{disabled}{_l('>Exclure les sources trop lentes (')}{len(slow)})</button><p>Au moins {SLOW_CATALOG_SECONDS}{_l(' s pour les vérifications de catalogue du dernier scan.</p></form>')}""")
            inaccessible = inaccessible_search_sources(current, settings.get('suwayomi', {}).get('url')) - excluded
            disabled = '' if inaccessible else ' disabled'
            body += (f"""<form method="post" action="/admin/settings">{hidden}<input type="hidden" name="action" value="exclude_inaccessible_sources"><button{disabled}{_l('>Exclure les sources inaccessibles (')}{len(inaccessible)}{_l(')</button><p>Aucune liste de catalogue accessible au dernier scan, y compris en cas de blocage Cloudflare.</p></form>')}""")
        if current['running']:
            total = current.get('total', 0)
            progress = f" · {len(current['rows'])}/{total}{_l(' sources testées')}" if total else ''
            body += f"""{_l('<p role="status">Test en cours')}{progress}{_l('. <a href="/admin/settings?tab=sources#sources-recherche">Actualiser les résultats</a></p>')}"""
        if current.get('error'):
            body += f'<p role="status">{esc(current["error"])}</p>'
        for key, label, checks, duration, extension in sorted(current['rows'], key=lambda r: (-sum(c[1] is None for c in r[2]), r[1].casefold())):
            failures = sum(count is None for _, count, _ in checks)
            found = any(count for _, count, _ in checks)
            status = ('Fonctionnelle' if found and (not failures) else _l('Accès partiel') if found or 0 < failures < len(checks) else 'Inaccessible' if failures else _l('Catalogue vide dans les listes testées'))
            detail = ' · '.join(((_l('Populaires') if mode == 'POPULAR' else _l('Dernières sorties')) + f" : {error or str(count) + _l(' résultat(s)')}" for mode, count, error in checks))
            body += (f'''<form method="post" action="/admin/settings">{hidden}<input type="hidden" name="action" value="toggle_source"><input type="hidden" name="source" value="{esc(key)}"><p><strong>{esc(label)}</strong> · {esc(status)} · {duration:g} s</p><p>{esc(detail)}{(' · ' + esc(extension) if extension else '')}</p><button>{(_l('Réactiver dans la recherche') if key in excluded else _l('Exclure de la recherche'))}</button></form>''')
    return '<div id="sources-recherche">' + body + '</section></article></div>'


COVER_CACHE = OrderedDict()
COVER_CACHE_LOCK = threading.Lock()


def suwayomi_cover(service, manga_id):
    key = (hashlib.sha256(json.dumps(service, sort_keys=True).encode()).digest(), manga_id)
    with COVER_CACHE_LOCK:
        cached = COVER_CACHE.get(key)
        if cached and monotonic() - cached[0] < 600:
            COVER_CACHE.move_to_end(key)
            return cached[1]
    cover = request(service, f'api/v1/manga/{manga_id}/thumbnail', image=True, timeout=5)
    if len(cover[1]) <= 512 * 1024:
        with COVER_CACHE_LOCK:
            COVER_CACHE[key] = (monotonic(), cover)
            COVER_CACHE.move_to_end(key)
            while len(COVER_CACHE) > 48:
                COVER_CACHE.popitem(last=False)
    return cover


def request_download(service, manga_id, action):
    # Serialize submissions in this process. Persist the exact batch before
    # calling Suwayomi so an uncertain response can be checked before retrying.
    with DOWNLOAD_LOCK:
        with database() as db:
            if not db.execute("SELECT 1 FROM requests WHERE manga_id=?", (manga_id,)).fetchone():
                raise ValueError(_l('Demande introuvable.'))
            job = db.execute("SELECT chapters, state FROM request_downloads WHERE manga_id=?", (manga_id,)).fetchone()
            if action == "submit" and db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_batches'").fetchone():
                active = db.execute("""SELECT 1 FROM mm_batches b JOIN mm_requests r ON r.id=b.request_id
                    WHERE r.manga_id=? AND r.server=? AND b.state IN ('queued','unconfirmed') LIMIT 1""",
                    (manga_id, service.get("url", ""))).fetchone()
                if active:
                    raise ValueError(_l('Un lot existe dans le nouveau module Demandes. Vérifie sa file avant un nouvel envoi.'))
        chapters = graph(service, """mutation Chapters($id:Int!){
            fetchChapters(input:{mangaId:$id}){chapters{id isDownloaded}}
        }""", {"id": manga_id})["fetchChapters"]["chapters"]
        available = {chapter["id"]: chapter["isDownloaded"] for chapter in chapters}
        if action == "refresh":
            if job and all(available.get(chapter_id) for chapter_id in json.loads(job[0])):
                with database() as db:
                    db.execute("UPDATE request_downloads SET state='downloaded' WHERE manga_id=?", (manga_id,))
            return
        if job:
            raise ValueError(_l('Un lot existe déjà pour ce titre. Vérifie son état dans Suwayomi.'))
        pending = [chapter_id for chapter_id, downloaded in available.items() if not downloaded]
        if not pending or len(pending) > 50:
            raise ValueError(_l('Le transfert nécessite entre 1 et 50 chapitres non téléchargés.'))
        with database() as db:
            db.execute("INSERT INTO request_downloads VALUES (?, ?, 'unconfirmed')", (manga_id, json.dumps(pending)))
        graph(service, """mutation Download($ids:[Int!]!){
            enqueueChapterDownloads(input:{ids:$ids}){downloadStatus{__typename}}
        }""", {"ids": pending})
        with database() as db:
            db.execute("UPDATE request_downloads SET state='queued' WHERE manga_id=?", (manga_id,))


DOWNLOAD_LOCK = REQUESTS_LOCK
DOWNLOAD_LABELS = {
    "pending": "En attente de validation",
    "unconfirmed": "Envoi à vérifier dans Suwayomi",
    "queued": "Transmis à Suwayomi",
    "downloaded": "Lot téléchargé dans Suwayomi",
}


def chapter_number(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() and number >= 0 else None


class ComparisonError(ValueError):
    """Message de comparaison affichable dans Jellyfin."""


def komga_books(komga, series):
    books = []
    for page in range(50):
        result = request(komga, f"api/v1/series/{series}/books?size=100&page={page}")
        books.extend(result["content"])
        if result["last"]:
            break
    else:
        raise ComparisonError(_l('La série est trop volumineuse pour une comparaison complète.'))

    return [book for book in books if not book.get('deleted')]


def komga_numbers(komga, series):
    books = komga_books(komga, series)
    if not books:
        raise ComparisonError(_l('Cette série Komga ne contient aucune référence à comparer.'))
    numbers = [chapter_number(book.get("metadata", {}).get("number")) for book in books]
    if None in numbers:
        raise ComparisonError(_l('Au moins un livre de cette série Komga n’a pas de numéro de chapitre exploitable.'))
    present = set(numbers)
    if len(present) != len(numbers):
        raise ComparisonError(_l('Des numéros se répètent dans cette série Komga. Vérifie la série et son édition.'))
    return present


def collection_complete(komga, series):
    count = series.get('booksCount', 0)
    if series.get('oneshot') and count == 1:
        return True
    total = series.get('metadata', {}).get('totalBookCount')
    if type(total) is not int or not 1 <= total <= count <= 5000:
        return False
    try:
        numbers = komga_numbers(komga, series['id'])
    except ValueError:
        return False
    return all(number in numbers for number in range(1, total + 1))


def published_chapter_numbers(komga, suwayomi, books):
    """Use recorded chapter identity only when the published hardlink is intact.

    Provider filenames such as MANGA Plus_#001 need not use Chapter/Chapitre.
    Volume metadata numbers alone are never interpreted as chapter numbers.
    """
    import chapter_retirement
    from requests_manager import native_volume_number
    with database() as db:
        db.row_factory = sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_chapter_files'").fetchone():
            return {}
        rows = [dict(row) for row in db.execute('SELECT * FROM mm_chapter_files WHERE server=? AND retired=0', (suwayomi.get('url',''),))]
        verified = set()
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_verified_volume_units'").fetchone():
            verified = set(db.execute('SELECT server,manga_id,chapter_id FROM mm_verified_volume_units'))
            verified = {tuple(row) for row in verified}
    if not rows:
        return {}
    settings = load()
    if settings.get('komga',{}).get('url') != komga.get('url'):
        return {}
    prefix = settings.get('assembly',{}).get('komga_root','/books').rstrip('/')
    sources, reading = chapter_retirement.roots()
    # Komga returns raw filesystem paths; '#' in MANGA Plus filenames is not a
    # URL fragment. Decode only actual file: URIs from older server versions.
    active = {(unquote(urlsplit(book.get('url','')).path) if book.get('url','').startswith('file:') else book.get('url','')):book['id'] for book in books}
    result = {}
    for row in rows:
        if native_volume_number(row['file']) is not None or (row['server'],row['manga_id'],row['chapter_id']) in verified:
            continue
        relative = Path(row['series']) / row['link_name']
        book = active.get(prefix + '/' + relative.as_posix())
        if not book:
            continue
        original = chapter_retirement.inside(sources, Path(row['folder']) / row['file'])
        published = chapter_retirement.inside(reading, relative)
        number = chapter_number(row['number'])
        if number is not None and original.is_file() and published.is_file() and published.samefile(original):
            if book in result and result[book] != number:
                raise ComparisonError(_l('Des numéros se répètent dans cette série Komga. Vérifie la série et son édition.'))
            result[book] = number
    return result


def preview_complements(komga, suwayomi, series, manga, structured=False, grid=None):
    try:
        books = komga_books(komga, series)
        present = set()
        active_ids = {book.get('id') for book in books}
        covered = set()
        with database() as db:
            jobs = ()
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_tome_jobs'").fetchone():
                jobs = db.execute("SELECT id,recipe,result FROM mm_tome_jobs WHERE state='done' AND json_extract(result,'$.komga_series')=?", (series,))
            journals = {}
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_original_retirement'").fetchone():
                journals = dict(db.execute('SELECT job,manifest FROM mm_original_retirement'))
            for job, recipe, result in jobs:
                book_id = json.loads(result).get('komga_book')
                if job in journals:
                    import chapter_retirement
                    manifest = json.loads(journals[job])
                    _, status = chapter_retirement.find_volume(chapter_retirement.roots()[1], manifest)
                    covered.add(book_id)
                    if status == 'unknown':
                        raise ComparisonError(_l('Vérification des tomes indisponible. Réessayez lorsque le stockage est accessible.'))
                    if status == 'available':
                        present.update(Decimal(number) for number, *_ in manifest['units'])
                    continue
                if book_id in active_ids:
                    covered.add(book_id)
                    present.update(n for chapter in json.loads(recipe)['chapters'] if (n := chapter_number(chapter)) is not None)
        published = published_chapter_numbers(komga, suwayomi, books)
        unreadable = 0
        for book in books:
            if book.get('id') in covered:
                continue
            if book.get('id') in published:
                present.add(published[book['id']])
                continue
            match = re.match(r'^(?:chapitre|chapter|ch\.)\s*(\d+(?:[.,]\d+)?)(?![\d.,])', book.get('name') or '', re.IGNORECASE)
            if match:
                present.add(chapter_number(match[1].replace(',', '.')))
            else:
                unreadable += 1
        if not present:
            raise ComparisonError(_l('Aucun chapitre identifiable dans Komga. Pour une série en tomes, vérifie d’abord le sommaire.'))
    except ComparisonError:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise ComparisonError(_l('Impossible de lire les livres de cette série dans Komga.')) from error
    try:
        data = graph(suwayomi, """mutation Chapters($id:Int!){
            fetchChapters(input:{mangaId:$id}){chapters{id name chapterNumber}}
        }""", {"id": manga})
        chapters = data['fetchChapters']['chapters']
        if not isinstance(chapters, list) or not chapters:
            raise ComparisonError(_l('Cette source Suwayomi ne fournit aucun chapitre à comparer.'))
    except ComparisonError:
        raise
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ComparisonError(_l('Suwayomi n’a pas pu charger les chapitres de cette source. Réessaie ou choisis une autre source.')) from error
    candidates = {}
    ignored = unreadable
    for chapter in chapters:
        number = chapter_number(chapter.get("chapterNumber"))
        if number is None:
            ignored += 1
        else:
            candidates.setdefault(number, []).append(chapter)
    rows = []
    if grid is not None:
        grid['present'] = [str(number) for number in sorted(present)]
        grid['ambiguous'] = [str(number) for number, editions in sorted(candidates.items()) if number not in present and len(editions) > 1]
    for number, editions in sorted(candidates.items()):
        if number in present:
            continue
        if len(editions) != 1:
            ignored += len(editions)
            continue
        chapter = editions[0]
        if structured:
            rows.append({"id": chapter["id"], "number": str(number), "title": chapter["name"]})
            continue
        rows.append(esc(number) + " · " + link(chapter["name"], "/read-suwayomi", id=chapter["id"]))
    return len(present), rows, ignored


def update_chapter_gallery(settings):
    service = settings.get('suwayomi', {})
    komga = settings.get('komga', {})
    if not service.get('url') or not komga.get('url'):
        return
    with database() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS mm_chapter_gallery (
            request_id INTEGER PRIMARY KEY, missing TEXT NOT NULL, checked TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        rows = db.execute('''SELECT r.id,r.title,r.manga_id FROM mm_requests r
            LEFT JOIN mm_chapter_gallery g ON g.request_id=r.id
            WHERE r.server=? AND r.kind IN ('manga','complement') AND r.state IN ('downloaded','partial','queued')
            AND (g.checked IS NULL OR g.checked < datetime('now','-30 minutes'))
            ORDER BY COALESCE(g.checked,'') LIMIT 2''', (service['url'],)).fetchall()
    for key, title, manga in rows:
        missing = []
        try:
            with database() as db:
                db.row_factory = sqlite3.Row
                item = dict(db.execute('SELECT * FROM mm_requests WHERE id=?', (key,)).fetchone())
            manager = requests_manager(settings)
            catalogues = {}
            for related in related_series_requests(database, item):
                mid = related['manga_id']
                if mid not in catalogues:
                    catalogues[mid] = manager.local_chapters(mid)
            chapters = catalogues[manga]
            covered = chapter_coverage(database, item)
            present = set()
            for entries in catalogues.values():
                available = chapter_availability(database, item, covered, entries)
                present.update(volume_workflow.number(c.get('chapterNumber')) for c in entries if available[c['id']])
            root = Path(os.environ.get('MANGA_ASSEMBLY_SOURCES', '/sources')).resolve()
            for unit in registered_chapters(database, item):
                path = root / unit['folder'] / unit['file']
                if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root):
                    present.add(volume_workflow.number(unit['number']))
            present.update(number for number, (status, _) in covered.items()
                           if status in {'available', 'unknown'})
            if present - {None}:
                numbers = {volume_workflow.number(c.get('chapterNumber')) for c in chapters}
                missing = [str(n) for n in sorted(numbers - present - {None})]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        with database() as db:
            db.execute('INSERT OR REPLACE INTO mm_chapter_gallery(request_id,missing) VALUES (?,?)', (key, json.dumps(missing)))


def chapter_gallery(settings):
    heading = _l('<section class="mm-panel" aria-labelledby="chapter-gallery-title"><h2 id="chapter-gallery-title">Séries à compléter</h2>')
    with database() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS mm_chapter_gallery (
            request_id INTEGER PRIMARY KEY, missing TEXT NOT NULL, checked TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        rows = db.execute('''SELECT r.id,r.title,r.manga_id,
            CASE WHEN g.checked >= datetime('now','-2 hours') THEN g.missing ELSE NULL END
            FROM mm_requests r LEFT JOIN mm_chapter_gallery g ON r.id=g.request_id
            LEFT JOIN mm_download_progress p ON p.request_id=r.id
            WHERE r.server=? AND r.kind IN ('manga','complement') AND r.approval IN ('automatic','manual')
            AND r.state IN ('downloaded','partial','queued')
            AND (r.state IN ('downloaded','partial') OR COALESCE(p.downloaded,0)>0)
            AND (g.checked IS NULL OR g.checked < datetime('now','-2 hours') OR g.missing != '[]')
            ORDER BY r.title,r.id DESC''',
            (settings.get('suwayomi', {}).get('url', ''),)).fetchall()
    if not rows:
        return (heading + _l('<p role="status">Aucune série à afficher pour le moment.</p><p>La galerie propose les séries déjà téléchargées, même partiellement. Pour vérifier une autre série, utilise la recherche par titre.</p></section>'))
    cards = []
    shown = set()
    for key, title, manga, raw in rows:
        if manga in shown:
            continue
        shown.add(manga)
        missing = json.loads(raw) if raw else []
        label = f"{len(missing)}{_l(' chapitre(s) manquant(s)')}" if raw else _l('Chapitres à vérifier')
        url = '/admin/volumes?' + urlencode({'mode': 'chapters', 'request_id': key, 'title': title, 'wanted': ','.join(missing), 'action': 'chapter_sources'})
        cards.append(f"""<article class="mm-tome-card"><img src="/admin/request-cover?manga_id={int(manga)}" alt="" loading="lazy"><div><h3>{esc(title)}</h3><p>{label}{_l('</p><details><summary>Voir les numéros</summary><p>')}{esc(', '.join(missing))}</p></details><a class="mm-button" href="/admin/series?request_id={key}{_l('#chapitres">Ouvrir la fiche série</a></div></article>')}""")
    return heading + '<div class="mm-tome-grid">' + ''.join(cards) + '</div></section>'


def download_queue_panel(data):
    body = _l('<article class="mm-panel"><h2>Téléchargements en cours</h2>')
    remote = data.get('nativeQueue')
    if remote is None:
        return body + '<p>' + esc(data.get('nativeQueueError', _l('File momentanément indisponible.'))) + '</p></article>'
    state = _l('File vide') if not remote['total'] else _l('En cours') if remote['state'] == 'STARTED' else _l('En pause')
    body += f"""<p>{state} · {remote['total']}{_l(' chapitre(s) · ')}{remote['errors']}{_l(' en échec</p><p>Les commandes concernent la file Suwayomi entière. Les transferts associés apparaissent directement dans leurs demandes.</p><div class="mm-home-actions">')}"""
    for action,label in [('queuePause', _l('Mettre en pause')), ('queueResume', _l('Reprendre')), ('queueRetryErrors', _l('Relancer les erreurs'))]:
        body += f'<form method="post" action="/admin/requests"><input type="hidden" name="csrf" value="{esc(current_csrf())}"><input type="hidden" name="action" value="{action}"><button>{label}</button></form>'
    body += _l('<a href="/admin/requests">Actualiser</a></div>')
    if remote['other']:
        body += _l('<details><summary>Autres transferts Suwayomi</summary><ul>') + ''.join('<li>'+esc(q['manga']['title'])+' · '+esc(q['chapter']['name'])+' · '+esc(q['state'])+'</li>' for q in remote['other'][:250]) + '</ul></details>'
    return body + '</article>'


def admin_search_panel(settings, params):
    if not settings.get('requests'):
        return _l('<article class="mm-panel"><p>Activez les demandes dans la configuration pour rechercher et demander un manga.</p><a href="/admin/setup">Configurer les demandes</a></article>')
    query = str(params.get('query','')).strip()[:100]
    body = _l('<article class="mm-panel"><form method="get" action="/admin/search" class="mm-search-form"><label>Titre du manga ou Webtoon<input type="search" name="query" required minlength="2" maxlength="100" value="') + esc(query) + _l('"></label><button>Rechercher</button></form></article>')
    manga = params.get('manga')
    if manga:
        mid = int(manga)
        if not 1 <= mid <= 2147483647:
            raise ValueError(_l('Identifiant invalide.'))
        info = requests_manager(settings).inspect(mid, local=True)
        if not info['chapters']:
            alternative = '/admin/search?' + urlencode({'query': query or info['title']})
            return (body + '<article class="mm-panel"><h2>' + esc(info['title']) + '</h2><p>' + esc(info['source']) + ' · ' + esc(info['language']) + '</p>'
                    + _l('<p role="status">Cette source référence l’œuvre, mais ne propose aucun chapitre dans la langue choisie. Choisissez une autre source.</p>')
                    + '<a class="mm-button" href="' + esc(alternative) + '">' + _l('Choisir une autre source') + '</a></article>')
        entries = []
        for c in sorted(info['chapters'],key=lambda c: (volume_workflow.number(c.get('chapterNumber')) is None, volume_workflow.number(c.get('chapterNumber')) or 0)):
            n = volume_workflow.number(c.get('chapterNumber'))
            label = format(n.normalize(),'f') if n is not None else c['name']
            if c.get('isDownloaded'):
                entries.append(_l('<span class="mm-select-cell present" aria-label="Déjà téléchargé">✓ ') + esc(label) + '</span>')
            else:
                entries.append(f'<label class="mm-select-cell"><input type="checkbox" name="chapter_id" value="{int(c["id"])}" aria-label="{_l("Chapitre")} {esc(label)}"><span>{esc(label)}</span></label>')
        toolbar = '<div class="mm-select-toolbar">' + ''.join((f'<button type="button" data-select="{n}">+ {n}</button>' for n in (5, 10, 50, 100))) + _l('<button type="button" data-select="all">Tout cocher</button><button type="button" data-select="none">Tout décocher</button></div>')
        body += '<article class="mm-panel"><div class="mm-select-summary">'+f'<img src="/admin/request-cover?manga_id={mid}" alt=""><div><h2>{esc(info["title"])}</h2><p>{esc(info["source"])} · {esc(info["language"])}</p></div></div>'
        body += f'<form method="post" action="/admin/search"><input type="hidden" name="csrf" value="{esc(current_csrf())}"><input type="hidden" name="manga" value="{mid}">'
        body += _l('<label>Bibliothèque de destination<select name="kind" required><option value="">Choisir Manga ou Webtoon</option><option value="manga">Manga</option><option value="webtoon">Webtoon</option></select></label>')
        body += _l('<p class="mm-auth-note">Les chapitres verts sont déjà téléchargés. Jusqu’à 250 chapitres par demande.</p>') + toolbar + '<div class="mm-select-grid">' + ''.join(entries) + _l('</div><p class="mm-select-count" role="status" aria-live="polite">0 chapitre sélectionné</p>')
        body += _l('<button>Demander les chapitres sélectionnés</button></form><p class="mm-auth-note">La demande suit les mêmes règles de validation et de téléchargement que dans Jellyfin.</p></article><script src="/admin/chapter-selection.js" defer></script>')
        return body
    if not query:
        return body + _l('<article class="mm-panel"><p>Recherchez un titre, choisissez sa source puis les chapitres à demander.</p></article>')
    if len(query)<2:
        raise ValueError(_l('Saisissez au moins deux caractères.'))
    group = int(params.get('group','0'))
    if not 0 <= group <= 1000:
        raise ValueError(_l('Groupe de sources invalide.'))
    matches, more, failures = grouped_results(settings.get('suwayomi',{}),search_sources(settings),query,group)
    body += '<article class="mm-panel"><div class="mm-tome-grid">'
    for item, source in matches[:30]:
        mid = int(item['id'])
        url = '/admin/search?' + urlencode(dict(manga=mid,query=query))
        body += f'''<section class="mm-tome-card"><img src="/admin/request-cover?manga_id={mid}" alt="" loading="lazy"><div><h3>{esc(item['title'])}</h3><p>{esc(source)}</p><a class="mm-button" href="{esc(url)}{_l('">Choisir les chapitres</a></div></section>')}'''
    body += '</div>'
    if not matches:
        body += _l('<p>Aucun résultat dans ces sources. Essayez un autre titre ou les sources suivantes.</p>')
    if failures:
        body += f"""<p class="mm-auth-note">{failures}{_l(' source(s) n’ont pas répondu.</p>')}"""
    if more is not None:
        body += '<p><a class="mm-button secondary" href="'+esc('/admin/search?'+urlencode(dict(query=query,group=more)))+'">'+_l('Autres sources')+'</a></p>'
    return body + '</article>'


def following_panel(settings):
    manager = requests_manager(settings)
    def control(action,label,group,secondary=False):
        return ('<form method="post" action="/admin/following">'
                f'<input type="hidden" name="csrf" value="{esc(current_csrf())}"><input type="hidden" name="action" value="{action}">'
                f'<input type="hidden" name="request_id" value="{int(group)}"><button class="'+('secondary' if secondary else '')+'">'+label+'</button></form>')
    body = _l('<article class="mm-panel mm-follow-intro"><div><h2>Vos séries</h2><p>Surveillez les futurs chapitres auprès du fournisseur choisi.</p></div><a class="mm-button secondary" href="/admin/following">Actualiser</a></article>')
    body += '<div class="mm-follow-grid">'
    for item in manager.watch_overview()['series']:
        active = item['automatic']
        coverage = item['sourceCoverage']
        source_label = str(coverage['present']) + ' / ' + str(coverage['known']) + _l(' chapitres présents') if coverage else _l('À vérifier')
        publication = item['publication'].replace(_l('Publication terminée selon le fournisseur'), _l('Terminée selon la source')).replace(_l('Publication en cours selon le fournisseur'), _l('En cours selon la source')).replace(_l('Publication : état à vérifier'), _l('À vérifier'))
        url = '/admin/series?' + urlencode(dict(request_id=item['id']))
        body += '<article class="mm-follow-card"><header class="mm-follow-heading">' + f"""<img src="/admin/request-cover?manga_id={item['manga_id']}" alt="" loading="lazy"><div><h3>{esc(item['title'])}</h3><p>{esc(item['source'])}</p><span class="mm-follow-state """ + ('active' if active else '') + '">' + (_l('Suivi actif · toutes les 12 h') if active else _l('Suivi désactivé')) + '</span></div></header>'
        body += _l('<dl class="mm-follow-facts"><div><dt>Chapitres de la source</dt><dd>') + esc(source_label) + '</dd></div><div><dt>Publication</dt><dd>' + esc(publication) + _l('</dd></div><div><dt>Collection officielle</dt><dd>À confirmer</dd></div></dl>')
        body += '<p class="mm-follow-result">'+esc(item['detail'])+'</p><div class="mm-follow-actions">'
        body += control('watchCheck', _l('Vérifier les nouveautés'), item['id']) + control('watchStop' if active else 'watchStart', _l('Arrêter le suivi') if active else _l('Suivre la série'), item['id'], True)
        body += '</div><a class="mm-follow-complete" href="' + esc(url) + _l('">Ouvrir la fiche série →</a></article>')
    body += _l('</div><details class="mm-panel"><summary>Comment fonctionne le suivi ?</summary><p>Une vérification toutes les 12 heures, une série à la fois. Seuls les futurs chapitres sont demandés selon vos règles. Les chapitres déjà parus se récupèrent avec « Compléter ». Si la source déclare la publication terminée et que tous ses chapitres connus sont présents, le suivi s’arrête. Cela ne prouve pas que l’édition officielle est complète.</p></details>')
    return body


def admin_chapter_panel(settings, request_id=None, form=None, inline=False):
    values = dict(form or {})
    title = values.get('title', '').strip()[:160]
    if request_id and not title:
        with database() as db:
            row = db.execute('SELECT title FROM mm_requests WHERE id=? AND server=?', (int(request_id), settings.get('suwayomi', {}).get('url', ''))).fetchone()
        title = row[0] if row else ''
    provider_id = values.get('provider_id', '')
    expected = {n for raw in values.get('wanted', '')[:3000].split(',') if (n := volume_workflow.number(raw)) is not None}
    if title and expected and not values.get('action'):
        values['action'] = 'chapter_sources'
    form = values
    prefix = (f'<input type="hidden" name="csrf" value="{esc(current_csrf())}">'
              f'<input type="hidden" name="request_id" value="{int(request_id) if request_id else ""}">'
              f'<input type="hidden" name="provider_id" value="{esc(provider_id)}">'
              f'<input type="hidden" name="wanted" value="{esc(",".join(map(str, sorted(expected))))}">')
    def action(name, fields, label):
        readonly = name in {'chapter_sources', 'chapter_compare'}
        method = 'get' if readonly else 'post'
        mode = '<input type="hidden" name="mode" value="chapters">' if readonly else ''
        return (f'<form method="{method}" action="/admin/volumes#completer-chapitres">{mode}{prefix}'
                f'<input type="hidden" name="action" value="{name}">{fields}<button>{label}</button></form>')

    body = '<article class="mm-panel" id="completer-chapitres">'
    if not inline:
        body += _l('<h2>Compléter les chapitres</h2>')
        body += '<p><a href="/admin/volumes' + ('?' + esc(urlencode({'request_id': request_id, **({'provider_id': provider_id} if provider_id else {})})) if request_id else '') + _l('">← Revenir aux tomes</a></p>')
    title_field = f'<input type="hidden" name="title" value="{esc(title)}">'
    if expected and values.get('action') != 'chapter_compare':
        body += ('' if inline else f'<h3>{esc(title)}</h3>') + f"<p><strong>{len(expected)}{_l(' chapitre(s) à compléter</strong></p>')}"
    if values.get('action') in {'chapter_sources', 'chapter_compare'}:
        step = _l('2 · Vérifier les chapitres') if values.get('action') == 'chapter_compare' else _l('1 · Choisir une source')
        body += ('<h3 class="mm-workflow-step">' + (_l('Chapitres disponibles') if values.get('action') == 'chapter_compare' else _l('Choisir une source')) + '</h3>' if inline else '<p class="mm-auth-note">' + step + _l(' → Demander le complément</p>'))
    if values.get('action') not in {'chapter_sources', 'chapter_compare'}:
        body += action('chapter_sources', f"""{_l('<label>Titre de la série<input name="title" value="')}{esc(title)}" required maxlength="160"></label>""", _l('Rechercher les chapitres manquants')) + '</article>'
        return body + (chapter_gallery(settings) if not title and not expected else '')
    if not title:
        raise ValueError(_l('Renseigne le titre de la série.'))
    komga, service = settings.get('komga', {}), settings.get('suwayomi', {})
    if form.get('action') == 'chapter_compare':
        series, manga = identifier(form['series']), int(form['manga'])
        if not 1 <= manga <= 2147483647:
            raise ValueError(_l('Source Suwayomi invalide.'))
        grid = {}
        count, missing, ignored = preview_complements(komga, service, series, manga, structured=True, grid=grid)
        all_present = sorted({volume_workflow.number(n) for n in grid.get('present', [])} - {None})
        if expected:
            missing = [chapter for chapter in missing if volume_workflow.number(chapter['number']) in expected]
            present = expected.intersection(volume_workflow.number(n) for n in grid['present'])
            unresolved = expected - present - {volume_workflow.number(chapter['number']) for chapter in missing}
            count = len(present)
            if unresolved:
                body += f"{_l('<p>À vérifier dans une autre source : ')}{esc(', '.join(map(str, sorted(unresolved))))}</p>"
        numbers = ', '.join(chapter['number'] for chapter in missing)
        body += f"<p><strong>{count}{_l(' présents · ')}{len(missing)} manquants</strong></p>"
        if not missing and (not expected or count == len(expected)):
            body += _l('<p>Tous les chapitres recherchés sont présents.</p>') if expected else _l('<p>Tous les chapitres comparables sont présents.</p>')
        if ignored:
            body += f"<p>{ignored}{_l(' entrées à vérifier.</p>')}"
        if missing:
            cells = {volume_workflow.number(c['number']): c for c in missing}
            entries = []
            for n in sorted(set(all_present) | set(cells)):
                label = format(n.normalize(), 'f')
                if n in all_present:
                    entries.append(f'<span class="mm-select-cell present" aria-label="Chapitre {esc(label)} présent">✓ {esc(label)}</span>')
                else:
                    c = cells[n]
                    entries.append(f'<label class="mm-select-cell"><input type="checkbox" name="chapter_id" value="{int(c["id"])}" aria-label="Chapitre {esc(label)}"><span>{esc(label)}</span></label>')
            toolbar = _l('<div class="mm-select-toolbar"><button type="button" data-select="missing" aria-pressed="false">Manquants seulement</button>') + ''.join((f'<button type="button" data-select="{n}">+ {n}</button>' for n in (5, 10, 50, 100))) + _l('<button type="button" data-select="all">Tout cocher</button><button type="button" data-select="none">Tout décocher</button></div>')
            if inline:
                toolbar = toolbar.replace('<button type="button" data-select="5">+ 5</button>', '').replace('<button type="button" data-select="100">+ 100</button>', '')
            fields = (f'<input type="hidden" name="series" value="{esc(series)}"><input type="hidden" name="manga" value="{manga}">' + title_field + f"""<div class="mm-select-summary"><img src="/admin/request-cover?manga_id={manga}" alt=""><div><h3>{esc(title)}</h3><p>{len(all_present)}{_l(' déjà présents dans Komga · ')}{len(missing)}{_l(' manquants</p><p>Destination : bibliothèque de la série existante</p></div></div>')}""" + _l('<h3>Chapitres</h3><p class="mm-select-legend">Présent · Sélectionné · À télécharger</p>') + toolbar + '<div class="mm-select-grid">' + ''.join(entries) + _l('</div><p class="mm-select-count" role="status" aria-live="polite">0 chapitre sélectionné</p>') + _l('<label class="mm-check"><input type="checkbox" name="same_edition" value="yes" required>Je confirme la même édition et la même numérotation.</label>'))
            if inline:
                # The series title, cover and availability count already appear above.
                start = fields.index('<div class="mm-select-summary">')
                end = fields.index('<p class="mm-select-legend">', start)
                fields = fields[:start] + fields[end:]
            body += action('chapter_download', fields, _l('Demander les chapitres sélectionnés'))
            body += '<script src="/admin/chapter-selection.js" defer></script>'
            if not inline:
                body += _l('<p>La demande suit les règles de validation et de téléchargement configurées.</p>')
        return body + ('</article>' if inline else _l('<details><summary>Choisir une autre source</summary>') + action('chapter_sources', title_field, _l('Afficher les sources')) + '</details></article>')

    catalogue = request(komga, 'api/v1/series?' + urlencode({'search': title, 'size': 30})) if komga.get('url') else {'content':[]}
    choices = [(row['id'], row.get('metadata', {}).get('title') or row.get('name', '')) for row in catalogue.get('content', [])]
    if not choices:
        body += _l('<p role="status">Vous pouvez rechercher les sources pendant l’indexation Komga. La comparaison et la demande de chapitres seront disponibles après cette indexation.</p>') if komga.get('url') else _l('<p role="status">La recherche de sources est disponible sans Komga. Configurez un catalogue Komga pour comparer les chapitres de cette bibliothèque.</p>')
    group = int(form.get('group', '0'))
    if not 0 <= group <= 1000:
        raise ValueError(_l('Groupe de sources invalide.'))
    matches, more, failures = grouped_results(service, search_sources(settings), title, group)
    options = ''.join(f'<option value="{esc(key)}">{esc(title)}</option>' for key, title in choices)
    if matches:
        body += ('' if inline else _l('<p>Choisissez une source. Les chapitres déjà présents seront écartés automatiquement.</p>')) + _l('<details><summary>Modifier la recherche</summary>') + action('chapter_sources', f"""{_l('<label>Titre<input name="title" value="')}{esc(title)}" required maxlength="160"></label>""", _l('Rechercher')) + '</details><div class="mm-tome-grid">'
        for manga, source in matches[:30]:
            if inline:
                alternative = f'<span>{esc(manga["title"])}</span>' if manga['title'].casefold() != title.casefold() else ''
                body += f'<details class="mm-inline-source"><summary><strong>{esc(source)}</strong>{alternative}</summary><div class="mm-inline-source-content">'
            else:
                body += f'<section class="mm-tome-card"><img src="/admin/request-cover?manga_id={int(manga["id"])}" alt="" loading="lazy"><div><h3>{esc(manga["title"])}</h3><p>{esc(source)}</p>'
            if choices:
                catalogue_field = (f'<input type="hidden" name="series" value="{esc(choices[0][0])}">' if len(choices) == 1 else f"""{_l('<label>Série Komga<select name="series">')}{options}</select></label>""")
                body += action('chapter_compare', title_field + catalogue_field + f'''<input type="hidden" name="manga" value="{esc(manga['id'])}">''', _l('Voir les chapitres disponibles'))
            else:
                body += _l('<p>Source trouvée · comparaison en attente de l’indexation.</p>')
            body += '</div></details>' if inline else '</div></section>'
        body += '</div>'
    else:
        body += _l('<p>Aucune source trouvée pour cette série.</p>')
    if failures:
        body += f"<p>{failures}{_l(' sources n’ont pas répondu.</p>')}"
    if more is not None:
        body += action('chapter_sources', title_field + f'<input type="hidden" name="group" value="{more}">', _l('Autres sources'))
    return body + '</article>'


def preview_volume_complements(komga, series, plan_series, edition):
    present = komga_numbers(komga, series)
    with database() as db:
        plans = db.execute("""SELECT volume, chapters FROM volume_plans
                            WHERE series = ? AND edition = ?""", (plan_series, edition)).fetchall()
    if not plans:
        raise ValueError(_l('Aucun plan de tome enregistré pour cette série et cette édition.'))
    missing = []
    ignored = 0
    for volume, chapters in plans:
        number = chapter_number(volume)
        if number is None:
            ignored += 1
        elif number not in present:
            missing.append((number, {'number': volume, 'title': _l('Chapitres prévus : ') + ', '.join(json.loads(chapters))}))
    return len(present), [item for _, item in sorted(missing, key=lambda entry: entry[0])], ignored


def esc(value):
    return html.escape(str(value), quote=True)


def link(label, path, **params):
    href = path + ("?" + urlencode(params) if params else "")
    return f'<a href="{esc(href)}">{esc(label)}</a>'


def listing(rows):
    return '<ul>' + ''.join((f'<li>{row}</li>' for row in rows)) + '</ul>' if rows else _l('<p>Aucun résultat.</p>')


def volume_plans_page(plan_id="", saved=False):
    plan = get_volume_plan(int(plan_id)) if plan_id else {}
    with database() as db:
        rows = db.execute("SELECT id, series, edition, volume FROM volume_plans ORDER BY series, edition, id").fetchall()
    existing = [link(f"{series} · {edition}{_l(' · Tome ')}{volume}", '/volumes', id=key) for key, series, edition, volume in rows]
    ordered = "\n".join(json.loads(plan["chapters"])) if plan else ""
    form = f'''{_l('<p>Enregistre l’ordre des chapitres d’un tome pour une édition précise.</p>\n<form action="/volumes" method="post">\n<input type="hidden" name="csrf" value="')}{current_csrf()}">\n<input type="hidden" name="id" value="{esc(plan_id)}">\n<input type="hidden" name="revision" value="{esc(plan.get('revision', ''))}">\n<fieldset><legend>{(_l('Modifier un plan') if plan else _l('Nouveau plan'))}{_l('</legend>\n<label>Série <input name="series" maxlength="160" value="')}{esc(plan.get('series', ''))}{_l('" required></label>\n<label>Édition et langue <input name="edition" maxlength="160" value="')}{esc(plan.get('edition', ''))}{_l('" required></label>\n<label>Numéro du tome <input name="volume" maxlength="40" value="')}{esc(plan.get('volume', ''))}{_l('" required></label>\n<label>Chapitres dans l’ordre, une entrée par ligne <textarea name="chapters" rows="9" required>')}{esc(ordered)}{_l('</textarea></label>\n<label>Références et notes d’édition <textarea name="references" maxlength="4000" rows="4">')}{esc(plan.get('references_text', ''))}{_l('</textarea></label>\n<button>Enregistrer le plan</button></fieldset></form>')}'''
    notice = _l("<p role='status'>Plan enregistré.</p>") if saved else ''
    return render(_l('Plans de tomes'), notice + form + _l('<h2>Plans enregistrés</h2>') + link(_l('Nouveau plan'), '/volumes') + listing(existing))


def render(title, body):
    return f"""<!doctype html><html lang="{i18n.CURRENT.get()}"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} · YomiNexus</title><link rel="stylesheet" href="/style.css">
<main><nav>{link("YomiNexus", "/")} {link("Komga", "/komga")}
{link("Suwayomi", "/suwayomi")} {link("Webtoons", "/webtoons")} {link("Administration", "/admin")}</nav>
<h1>{esc(title)}</h1>{body}</main></html>"""


def admin(settings):
    fields = []
    modes = {"komga": ("key", "basic"), "suwayomi": ("none", "basic", "bearer"), "jellyfin": ("none", "key"), "komf": ("none", "basic", "bearer")}
    labels = {'key': _l('Clé API'), 'basic': _l('Identifiant et mot de passe'), 'none': _l('Sans identifiant'), 'bearer': 'Jeton Bearer fourni'}
    descriptions = {'komga': _l('Bibliothèque, tomes et pages du lecteur.'), 'suwayomi': _l('Recherche par source et lecture des chapitres.'), 'jellyfin': _l('Connexion au serveur associé au raccourci manga.'), 'komf': _l('Service de métadonnées. Le test vérifie son API de configuration. Enrichissement dans Komga à vérifier séparément.')}
    configured = sum(bool(settings.get(name, {}).get("url")) for name in SERVICES)
    mapping = settings.get("mapping", {})
    overview = f"""{_l('<div class="admin-overview">\n<div><span>Services configurés</span><strong>')}{configured} / {len(SERVICES)}</strong></div>\n<div><span>Pont Jellyfin</span><strong>{(_l('Activé') if settings.get('bridge') else _l('Désactivé'))}{_l('</strong></div>\n<div><span>Fiches associées</span><strong>')}{len(mapping)}</strong></div>\n</div>\n<div class="admin-sections" aria-label="Sections d’administration">\n{link(_l('État des services et des ponts'), '/admin/status')}{_l('<a href="#integrations">Intégrations</a><a href="#pont">Pont Jellyfin</a>\n')}{link(_l('Demandes'), '/admin/requests')}{_l('<a href="#demandes">Compléments</a>')}{link(_l('Plans de tomes'), '/volumes')}\n{link(_l('Lecteur Webtoon'), '/admin/webtoons')}</div>"""
    for name in SERVICES:
        data = settings.get(name, {})
        status = _l('Adresse configurée') if data.get('url') else _l('À configurer')
        options = "".join(
            f'<option value="{mode}" {"selected" if mode == data.get("mode") else ""}>{labels[mode]}</option>'
            for mode in modes[name]
        )
        secret_fields = ""
        if name == "jellyfin":
            secret_fields = f"""{_l('<label>Clé API <input type="password" autocomplete="new-password" name="jellyfin_secret"></label>\n<p class="admin-note">Utilisée pour afficher les bibliothèques dans les réglages Webtoon.</p>\n<label><input type="checkbox" name="jellyfin_clear"> Effacer la clé enregistrée</label>')}"""
        else:
            secret_fields = f'''{_l('<label>Identifiant <input name="')}{name}_user" value="{esc(data.get('user', ''))}"></label>\n<label>Secret <input type="password" autocomplete="new-password" name="{name}_secret"></label>\n<p class="admin-note">{(_l('Secret enregistré. Laisse ce champ vide pour le conserver.') if data.get('secret') else _l('Aucun secret enregistré.'))}</p>\n<label><input type="checkbox" name="{name}{_l('_clear"> Effacer le secret enregistré</label>')}'''
        fields.append(f'''<fieldset class="integration"><legend>{name.title()}</legend>\n<p class="admin-note">{descriptions[name]}</p><p class="status">{status}{_l('</p>\n<label>Adresse du serveur <input type="url" name="')}{name}_url" value="{esc(data.get('url', ''))}"></label>\n<label>Authentification <select name="{name}_mode">{options}</select></label>\n{secret_fields}\n<button name="test" value="{name}{_l('">Tester et enregistrer ')}{name.title()}</button></fieldset>''')
    return (
        overview + f'<form method="post" action="/admin"><input type="hidden" name="csrf" value="{current_csrf()}">' + _l('<section id="integrations"><h2>Intégrations</h2><div class="integration-grid">') + ''.join(fields) + '</div></section>' + f"""{_l('<section id="pont"><h2>Pont Jellyfin</h2><fieldset><legend>Raccourci et fiches manga</legend>\n<p class="admin-note">Le pont de cette instance répond sur <code>/bridge.js</code>. Recharge Jellyfin Web après avoir changé son état.</p>\n<details><summary>Raccorder une nouvelle installation Jellyfin</summary>\n<p>Rétablis les routes du proxy vers YomiNexus. Dans Jellyfin Web, ajoute ce chargeur à JavaScript Injector et active son option d’authentification.</p>\n<textarea readonly rows="5">const script = document.createElement("script");\nscript.src = "/yominexus-live.js";\ndocument.head.append(script);</textarea>\n<p>Le proxy doit servir ce fichier depuis <code>/bridge.js</code> et transmettre les trois routes de demandes. Les réglages sont conservés dans le volume <code>/data</code> de YomiNexus.</p></details>\n<label><input type="checkbox" name="bridge" ')}{('checked' if settings.get('bridge') else '')}{_l('> Activer le lien dans Jellyfin Web</label>\n<label><input type="checkbox" name="requests" ')}{('checked' if settings.get('requests') else '')}{_l('> Afficher les demandes de mangas et webtoons dans Jellyfin</label>\n<label>Correspondances, une par ligne (fiche Jellyfin=type:identifiant)\n<textarea rows="5" name="mapping">')}{esc(chr(10).join((f'{k}={v}' for k, v in mapping.items())))}{_l('</textarea></label>\n<p class="admin-note">Types : <code>komga-serie</code>, <code>komga-tome</code>,\n<code>suwayomi-manga</code>, <code>suwayomi-chapitre</code>,\n<code>webtoon-komga</code> et <code>webtoon-suwayomi</code>.\nLes associations déjà enregistrées sans type restent des séries Komga.</p>\n</fieldset><button>Enregistrer la configuration</button></section></form>\n<section id="demandes"><h2>Compléments automatiques</h2>\n<div class="admin-empty"><strong>Aperçu en lecture seule</strong>\n<p>Compare les numéros d’une série Komga avec ceux de sa source Suwayomi avant de migrer l’import.</p>\n')}{link(_l('Comparer les chapitres'), '/complements')}</div></section>"""
    )


def webtoon_admin(komga, jellyfin, saved=False):
    selected = webtoon_library(komga).get("id")
    options = [_l('<option value="">Aucune bibliothèque</option>')]
    for key, name in sorted((komga_libraries(komga) if komga.get("url") else {}).items(), key=lambda item: item[1].casefold()):
        options.append(f'<option value="{esc(key)}" {"selected" if key == selected else ""}>{esc(name)}</option>')
    selected_jellyfin = webtoon_bridge({"jellyfin": jellyfin})
    jellyfin_id = selected_jellyfin.get("jellyfin_id") if selected_jellyfin.get("jellyfin_server") == jellyfin.get("url") else None
    jellyfin_options = [_l('<option value="">Aucune bibliothèque Jellyfin</option>')]
    if jellyfin.get("url"):
        for key, name in sorted(jellyfin_libraries(jellyfin).items(), key=lambda item: item[1].casefold()):
            jellyfin_options.append(f'<option value="{esc(key)}" {"selected" if key == jellyfin_id else ""}>{esc(name)}</option>')
    notice = _l('<p role="status">Réglage enregistré.</p>') if saved else ''
    return render(_l('Lecteur Webtoon'), notice + f"""{_l('<p>Choisis la bibliothèque Jellyfin dont les chapitres CBZ s’ouvrent en défilement vertical.</p>\n<form method="post" action="/admin/webtoons">\n<input type="hidden" name="csrf" value="')}{current_csrf()}{_l('">\n<label>Bibliothèque Jellyfin <select name="jellyfin_library">')}{''.join(jellyfin_options)}{_l('</select></label>\n<p>Pour afficher les bibliothèques Jellyfin, renseigne sa clé API dans les intégrations.</p>\n<p>La bibliothèque Komga est facultative et sert au catalogue Webtoons de YomiNexus.</p>\n<label>Bibliothèque Komga <select name="library">')}{''.join(options)}{_l('</select></label>\n<button>Enregistrer</button></form>')}""" + link(_l('Ouvrir le catalogue Webtoons'), '/webtoons'))


def apply_form(form):
    old = load()
    updated = {**old, "bridge": "bridge" in form, "requests": "requests" in form, "mapping": {}}
    for name in SERVICES:
        prefix = name + "_"
        mode = form.get(prefix + "mode", "")
        allowed = {"komga": {"key", "basic"}, "suwayomi": {"none", "basic", "bearer"}, "jellyfin": {"none", "key"}, "komf": {"none", "basic", "bearer"}}
        if mode not in allowed[name]:
            raise ValueError(_l('Mode de connexion invalide.'))
        url = form.get(prefix + "url", "").strip()
        url = server_url(url) if url else ""
        user = form.get(prefix + "user", "")
        previous = old.get(name, {})
        keep_secret = (url, mode, user) == tuple(previous.get(key) for key in ("url", "mode", "user"))
        secret = form.get(prefix + "secret") or (previous.get("secret", "") if keep_secret else "")
        updated[name] = {"url": url, "mode": mode, "user": user,
                         "secret": "" if prefix + "clear" in form or mode == "none" else secret}
    for line in form.get("mapping", "").splitlines():
        if line.strip():
            jellyfin, sep, komga = line.partition("=")
            if not sep:
                raise ValueError(_l('Utilise une correspondance identifiant=identifiant par ligne.'))
            key = identifier(jellyfin.strip())
            if key in updated["mapping"]:
                raise ValueError(_l('Une fiche Jellyfin est associée plusieurs fois.'))
            value = komga.strip()
            bridge_target(value)
            updated["mapping"][key] = value
    return updated


def test_connection(settings, name):
    service = settings[name]
    if name == "suwayomi":
        suwayomi_sources(service)
    elif name == "komga":
        request(service, "api/v1/libraries")
    elif name == "komf":
        if not isinstance(request(service, "api/config"), dict):
            raise ValueError(_l('Réponse inattendue de l’API Komf.'))
    elif name == "jellyfin" and service.get("mode") == "key":
        if not service.get("secret"):
            raise ValueError(_l('Renseigne la clé API Jellyfin.'))
        jellyfin_libraries(service)
    else:
        request(service, "System/Info/Public")


SERVICE_HEALTH_CACHE = {}
SERVICE_HEALTH_LOCK = threading.Lock()


def service_health(settings):
    selected_language = i18n.CURRENT.get()
    key = hashlib.sha256(json.dumps({'services':{n:settings.get(n,{}) for n in SERVICES},'language':selected_language}, sort_keys=True).encode()).hexdigest()
    with SERVICE_HEALTH_LOCK:
        cached = SERVICE_HEALTH_CACHE.get(key)
        if cached and monotonic() - cached[0] < 60:
            return cached[1]
    def check(name):
        i18n.CURRENT.set(selected_language)
        if not settings.get(name, {}).get('url'):
            return {'state': 'missing', 'label': _l('À configurer')}
        try:
            test_connection(settings, name)
            return {'state': 'up', 'label': _l('API joignable')}
        except HTTPError as error:
            return {'state': 'down', 'label': _l('Accès refusé') if error.code in {401, 403} else _l('Service indisponible')}
        except (OSError, ValueError, KeyError, TypeError):
            return {'state': 'down', 'label': _l('Connexion impossible')}
    with LocalizedPool(max_workers=4) as pool:
        states = dict(zip(SERVICES, pool.map(check, SERVICES)))
    with SERVICE_HEALTH_LOCK:
        if len(SERVICE_HEALTH_CACHE) >= 8:
            SERVICE_HEALTH_CACHE.clear()
        SERVICE_HEALTH_CACHE[key] = (monotonic(), states)
    return states


def integration_status(settings):
    def check(name):
        if not settings.get(name, {}).get("url"):
            return _l('À configurer')
        try:
            test_connection(settings, name)
        except HTTPError as error:
            return f"{_l('Échec HTTP ')}{error.code}"
        except (OSError, ValueError, KeyError, TypeError):
            return _l('Test en échec')
        return "API joignable"

    with LocalizedPool(max_workers=len(SERVICES)) as workers:
        states = dict(zip(SERVICES, workers.map(check, SERVICES)))
    mapping = settings.get("mapping", {})
    requests = settings.get("bridge") and settings.get("requests")
    return render(_l('État des services et des ponts'), _l('<p>Contrôles à la demande depuis YomiNexus.</p>') + '<div class="integration-grid">' + ''.join((f'<fieldset><legend>{name.title()}</legend><p>{esc(state)}</p></fieldset>' for name, state in states.items())) + '</div><h2>Parcours Jellyfin</h2><ul>' + f"{_l('<li>Script du pont : ')}{(_l('activé') if settings.get('bridge') else _l('désactivé'))}</li>" + f"{_l('<li>Demandes Jellyfin → Suwayomi : ')}{(_l('activées') if requests else _l('désactivées'))}{_l('. Recherche et envoi à vérifier depuis Jellyfin.</li>')}" + f"{_l('<li>Lecture depuis Jellyfin : ')}{len(mapping)}{_l(' fiche(s) associée(s). Ouverture à vérifier dans Jellyfin.</li>')}" + _l('<li>Komf → Komga : enrichissement des métadonnées à vérifier dans Komga.</li></ul>') + '<p>' + link(_l('Relancer les contrôles'), '/admin/status') + '</p>')


def reader(title, urls, vertical):
    return render(title, (
        '<div class="reader' + (' vertical' if vertical else '') + '">' +
        "".join(f'<img loading="lazy" alt="Page {number}" src="{esc(url)}">'
                for number, url in enumerate(urls, 1)) + "</div>"
    ))


def requests_manager(settings):
    return RequestsManager(database, settings, graph, request,
        compare=lambda series, manga: preview_complements(settings.get("komga", {}),
            settings.get("suwayomi", {}), identifier(series), manga, structured=True)[1])


REQUEST_ADMIN = {"Id": "manga-manager-admin", "Name": "Administration YomiNexus",
                 "Policy": {"IsAdministrator": True}}


def operation_summary(settings):
    manager = requests_manager(settings)
    with manager.db() as db:
        counts = dict(db.execute("SELECT state,COUNT(*) FROM mm_requests WHERE server=? GROUP BY state", (manager.server,)))
        blocked = db.execute("""SELECT COUNT(*) FROM mm_requests r JOIN mm_transfer_status t ON t.request_id=r.id
            WHERE r.server=? AND r.state IN ('queued','partial','unconfirmed') AND t.state IN ('error','absent','paused')""", (manager.server,)).fetchone()[0]
        plans = db.execute('SELECT COUNT(*) FROM volume_plans').fetchone()[0]
    return [(sum((counts.get(k, 0) for k in ('queued', 'partial', 'unconfirmed'))), _l('Téléchargements à suivre'), '/admin/requests'), (blocked, _l('Demandes à vérifier'), '/admin/requests?state=blocked'), (plans, _l('Plans de tomes à vérifier'), '/admin/volumes')]


class App(BaseHTTPRequestHandler):
    timeout = 15

    def prepare_csrf(self):
        value, pending = admin_auth.form_token(self)
        CSRF_CONTEXT.set(value)
        self.csrf_cookie = pending

    def log_message(self, format, *args):
        pass

    def log_request(self, code="-", size="-"):
        path = getattr(self, "path", "").partition("?")[0]
        if type(code) is not int or code < 400 or path == "/admin/logs":
            return
        if path in admin_ui.ROUTES or path in {"/admin/requests", "/admin/volumes"}:
            route = path
        elif path in {"/jellyfin", "/komga", "/chapters", "/read-komga", "/read-suwayomi"}:
            route = path
        elif path in {"/yominexus/requests/search", "/yominexus/requests/create", "/yominexus/requests/list"}:
            route = path
        else:
            route = "Autre route"
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with HTTP_LOG_LOCK:
            HTTP_LOG.append(f"{timestamp}  HTTP {code}  {route}")

    def send(self, status, body, media="text/html; charset=utf-8", headers=None, stream=None, cache_control="no-store"):
        series_return = getattr(self, '_series_return', None)
        if series_return and headers and 'Location' in headers:
            headers = {**headers, 'Location': series_ui.workflow_url(headers['Location'], series_return['request_id'], series_return['panel'])}
        body = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", media)
        if stream is None:
            if status != 304:
                self.send_header("Content-Length", str(len(body)))
        else:
            self.close_connection = True
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
        self.send_header("Cache-Control", cache_control)
        self.send_header(_l('X-Content-Type-Options'), 'nosniff')
        self.send_header("Referrer-Policy", "same-origin")
        frame_hosts = "'none'"
        if urlsplit(self.path).path in {"/jellyfin", "/komga", "/chapters", "/read-komga", "/read-suwayomi"}:
            frame_hosts = jellyfin_frame_origin() or frame_hosts
        scripts = "script-src 'self'; connect-src 'self'; " if urlsplit(self.path).path in {'/admin/volumes','/admin/search','/admin/series'} else ''
        self.send_header("Content-Security-Policy", f"default-src 'none'; {scripts}style-src 'self'; img-src 'self'; form-action 'self'; frame-ancestors {frame_hosts}; base-uri 'none'")
        if getattr(self, "csrf_cookie", None):
            self.send_header("Set-Cookie", self.csrf_cookie)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        try:
            self.end_headers()
            self.wfile.write(body)
            if stream is not None:
                for chunk in stream:
                    self.wfile.write(chunk)
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            # The browser left or cancelled the request; do not send an error
            # response on the already closed connection.
            self.close_connection = True

    def authorized(self):
        return admin_auth.authorize(self, load())

    def failure(self, error):
        if isinstance(error, HTTPError):
            message = f"{_l('Le service distant a répondu HTTP ')}{error.code}."
        elif isinstance(error, (URLError, TimeoutError)):
            message = _l('Le service distant est injoignable.')
        elif isinstance(error, ValueError) and not isinstance(error, json.JSONDecodeError):
            message = str(error)
        else:
            message = _l('Le service a renvoyé une réponse inattendue.')
        if self.path == '/admin/setup' and not load().get('admin_access'):
            self.send(400, admin_ui.page('/admin/setup', {}, load(), current_csrf(), {}, message, True))
        else:
            self.send(400, render(_l('Action impossible'), f"<p>{esc(message)}</p>"))

    def requests_api(self, operation):
        settings = load()
        try:
            if not settings.get("bridge"):
                self.send(404, _l('{"error":"Demandes désactivées."}'), 'application/json')
                return
            token = self.headers.get("X-Emby-Token", "")
            if not re.fullmatch(r"[a-zA-Z0-9._~-]{16,512}", token):
                raise PermissionError
            try:
                account = request(settings.get("jellyfin", {}), "Users/Me", jellyfin_token=token)
            except HTTPError as error:
                if error.code in {401, 403}:
                    raise PermissionError from error
                raise
            user_id = identifier(account["Id"])
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 16384 or self.headers.get_content_type() != "application/json":
                raise ValueError(_l('Requête invalide.'))
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError(_l('Requête invalide.'))
            administrator = account.get("Policy", {}).get("IsAdministrator") is True
            webtoon_page = operation == "search" and "webtoonItem" in body
            comic_page = operation == "search" and "komgaItem" in body
            if account.get("Policy", {}).get("IsDisabled") or (
                    not (comic_page or webtoon_page) and not module_allowed(settings, account)):
                raise ModuleAccessDenied(_l('L’accès aux demandes et à la lecture directe est désactivé pour ce compte.'))
            if not (comic_page or webtoon_page) and not settings.get("requests"):
                self.send(404, _l('{"error":"Demandes désactivées."}'), 'application/json')
                return
            service = settings.get("suwayomi", {})
            if operation == "search" and "directReader" in body:
                manager = requests_manager(settings)
                direct = DirectReader(database, settings, graph, request,
                                      lambda manga_id: manager.inspect(manga_id, account=account))
                action = body["directReader"]
                if action == "image":
                    media, image = direct.image(body, account)
                    self.send(200, image, media)
                else:
                    self.send(200, json.dumps(direct.handle(action, body, account)), "application/json")
                return
            if body.get("requestsV2") is True and operation in {"list", "create"}:
                action = body.get('action')
                if operation == 'list' and action in {'seriesCards', 'seriesCard', 'seriesMissing', 'seriesPause', 'seriesResume', 'seriesRetry'}:
                    manager = requests_manager(settings)
                    manager.viewer = set()
                    if action == 'seriesCards':
                        result = series_ui.connector_cards(manager, account, str(body.get('query', ''))[:100])
                    else:
                        item = manager.accessible(body.get('requestId'), account)
                        if action in {'seriesPause', 'seriesResume', 'seriesRetry'}:
                            manager.series_download_action(action, item['id'], account)
                        result = (series_ui.connector_missing(manager, item, account) if action == 'seriesMissing'
                                  else series_ui.connector_card(settings, manager, item, account))
                    targets = []
                    if action == 'seriesCards':
                        targets = result['items']
                    elif action != 'seriesMissing':
                        progress = result['progress']
                        if not progress['active'] and not progress['paused']:
                            targets = [progress]
                    publication_status.visible_statuses(manager, account, token, targets, series=True)
                    self.send(200, json.dumps(result), 'application/json')
                    return
                if body.get("action") in {"policy", "savePolicy"}:
                    self.send(403, json.dumps({'error': _l('Les règles se gèrent dans Administration YomiNexus → Demandes.')}), 'application/json')
                    return
                try:
                    manager = requests_manager(settings)
                    manager.viewer = set()
                    result = manager.handle(operation, body, account)
                except ValueError as error:
                    self.send(400, json.dumps({"error": str(error)}), "application/json")
                    return
                if isinstance(result, dict) and isinstance(result.get('items'), list):
                    with manager.db() as db:
                        scopes = {i['id']: json.loads(db.execute('SELECT scope FROM mm_requests WHERE id=?', (i['id'],)).fetchone()[0]) for i in result['items']}
                    def attach_item(item):
                        def lookup(service,path,**kwargs):
                            return request(service,path,timeout=2,**kwargs)
                        library_status.attach([item],settings,account,token,lookup,scopes)
                    with LocalizedPool(max_workers=6) as workers:
                        list(workers.map(attach_item,result['items']))
                    publication_status.visible_statuses(manager, account, token, result['items'])
                elif isinstance(result, dict) and isinstance(result.get('item'), dict):
                    publication_status.visible_statuses(manager, account, token, [result['item']])
                self.send(200, json.dumps(result), "application/json")
                return
            if operation == "list" and body.get("manage") is True:
                if not administrator:
                    raise PermissionError
                if "approve" in body:
                    manga_id = body["approve"]
                    if type(manga_id) is not int or not 1 <= manga_id <= 2147483647:
                        raise ValueError(_l('Demande invalide.'))
                    request_download(service, manga_id, "submit")
                with database() as db:
                    rows = db.execute("""SELECT manga_id, MAX(title), COUNT(*), COALESCE(state, 'pending')
                        FROM requests LEFT JOIN request_downloads USING (manga_id)
                        GROUP BY manga_id ORDER BY MAX(created) DESC LIMIT 100""").fetchall()
                items = [{'id': key, 'title': title, 'count': count, 'state': state, 'status': _l(DOWNLOAD_LABELS[state])} for key, title, count, state in rows]
                self.send(200, json.dumps({"items": items}), "application/json")
                return
            if operation == "search":
                if 'volumeLookup' in body:
                    self.send(403, json.dumps({'error': _l('L’assemblage des tomes se gère dans l’administration YomiNexus.')}), 'application/json')
                    return
                if "complementLookup" in body:
                    if not administrator:
                        raise PermissionError
                    lookup = body['complementLookup']
                    query = str(lookup.get('query', '')).strip()
                    if lookup.get('workspace') is True:
                        public = os.environ.get('MANGA_ADMIN_PUBLIC_URL') or settings.get('admin_public_url', '')
                        target = urlsplit(public)
                        if target.scheme not in {'http', 'https'} or not target.hostname or target.username or target.password or target.query or target.fragment:
                            raise ValueError(_l('L’adresse publique de l’administration YomiNexus est à configurer.'))
                        self.send(200, json.dumps({'url': public.rstrip('/') + '/admin/volumes?mode=tomes'}), 'application/json')
                        return
                    series_id = lookup.get('series', '')
                    if series_id:
                        series_id = identifier(series_id)
                        series = request(settings.get('komga', {}), f'api/v1/series/{series_id}')
                        query = query or series.get('metadata', {}).get('title') or series.get('name', '')
                        group = lookup.get('group', 0)
                        if type(group) is not int or not 0 <= group <= 1000:
                            raise ValueError('Groupe invalide.')
                        matches, more, failures = grouped_results(service, search_sources(settings), query, group)
                        result = {'series': series_id, 'title': query, 'items': [dict(id=m['id'],title=m['title'],source=source) for m,source in matches[:30]], 'nextGroup': more, 'failedSources': failures}
                    else:
                        if len(query) > 160:
                            raise ValueError(_l('Titre trop long.'))
                        data = request(settings.get('komga', {}), 'api/v1/series?' + urlencode({'search': query, 'size': 30, 'page': 0}))
                        result = {'series': [{'id': row['id'], 'title': row.get('metadata', {}).get('title') or row.get('name', ''), 'books': row.get('booksCount', 0)} for row in data.get('content', []) if not collection_complete(settings.get('komga', {}), row)], 'more': not data.get('last', True)}
                        public = os.environ.get('MANGA_ADMIN_PUBLIC_URL') or settings.get('admin_public_url', '')
                        target = urlsplit(public)
                        if target.scheme in {'http', 'https'} and target.hostname and not (target.username or target.password or target.query or target.fragment):
                            result.update(seriesWorkspace=public.rstrip('/') + '/admin/volumes', query=query)
                    self.send(200, json.dumps(result), 'application/json')
                    return
                if "complements" in body:
                    if not administrator:
                        raise PermissionError
                    comparison = body["complements"]
                    if comparison.get("same") is not True:
                        raise ValueError(_l('Confirme que la numérotation correspond.'))
                    series = identifier(comparison["series"])
                    komga = settings.get("komga", {})
                    grid = {}
                    if comparison.get("mode") == "volumes":
                        count, items, ignored = preview_volume_complements(komga, series,
                            comparison["planSeries"].strip(), comparison["edition"].strip())
                    else:
                        manga_id = comparison["manga"]
                        if type(manga_id) is not int or not 1 <= manga_id <= 2147483647:
                            raise ValueError(_l('Identifiant manga Suwayomi invalide.'))
                        count, items, ignored = preview_complements(komga, service, series, manga_id, structured=True, grid=grid)
                    self.send(200, json.dumps({"count": count, "items": items, "ignored": ignored, **grid}), "application/json")
                    return
                if webtoon_page:
                    item_id = identifier(body["webtoonItem"])
                    resolved = resolve_webtoon(settings, item_id, user_id, token)
                    if not resolved:
                        self.send(404, _l('{"error":"Chapitre CBZ hors de la bibliothèque Webtoons."}'), 'application/json')
                        return
                    if body.get("nextChapter") is True or body.get("chapterNavigation") is True:
                        navigation = webtoon_navigation(settings, resolved, user_id, token)
                        self.send(200, json.dumps(navigation), "application/json")
                        return
                    if body.get("probe") is True:
                        self.send(200, '{"webtoon":true}', "application/json")
                        return
                    try:
                        data = request(settings["jellyfin"], f"Items/{item_id}/File",
                                       jellyfin_token=token, archive_limit=64)
                        lines = webtoon_lines(data, resolved["Name"])
                        first = next(lines)
                    except (BadZipFile, RuntimeError, NotImplementedError) as error:
                        raise ValueError("Archive CBZ illisible.") from error
                    try:
                        self.send(200, json.dumps(first) + "\n", "application/x-ndjson",
                                  stream=((json.dumps(record) + "\n").encode() for record in lines))
                    except (BadZipFile, RuntimeError, NotImplementedError, OSError):
                        self.close_connection = True
                    finally:
                        lines.close()
                    return
                if comic_page:
                    item_id = identifier(body["komgaItem"])
                    destination = settings.get("mapping", {}).get(item_id)
                    if "pageTicket" in body:
                        book = comic_book_from_ticket(body["pageTicket"], item_id, user_id)
                        if destination:
                            require_visible_jellyfin_library(settings["jellyfin"], item_id, user_id, token)
                        self.send_komga_image(settings["komga"], book, body["page"])
                        return
                    item = request(settings["jellyfin"], f"Items/{item_id}?{urlencode({'userId': user_id, 'fields': 'Path,SeriesName'})}",
                                   jellyfin_token=token)
                    if item.get("Type") != "Book" or item.get("Id", "").lower() != item_id.lower():
                        self.send(404, _l('{"error":"Ce fichier ne correspond pas à un manga accessible."}'), 'application/json')
                        return
                    book = None
                    if destination:
                        path, params = bridge_target(destination)
                        if path == "/read-komga" and not destination.startswith("webtoon-komga:"):
                            require_visible_jellyfin_library(settings["jellyfin"], item_id, user_id, token)
                            book = params["id"]
                    elif body.get("archive") is True or body.get("pageIndex") is True:
                        book = komga_manga_book(settings, item, user_id, token)
                    if not book:
                        self.send(404, _l('{"error":"Ce tome n’a pas de correspondance Komga unique."}'), 'application/json')
                        return
                    if body.get("pageIndex") is True:
                        pages = request(settings["komga"], f"api/v1/books/{book}/pages")
                        ticket = comic_page_ticket(item_id, book, user_id)
                        self.send(200, komga_page_index(item_id, ticket, len(pages)), "application/zip",
                                  {"X-YomiNexus-Source": "Komga", "X-YomiNexus-Mode": "pages",
                                   "X-YomiNexus-Pages": str(len(pages))})
                        return
                    if body.get("archive") is True:
                        request(settings["komga"], f"api/v1/books/{book}/file", consume=self.send_cbz)
                        return
                    self.send_komga_page(settings["komga"], book, item, body)
                    return
                if "cover" in body:
                    manga_id = body["cover"]
                    if type(manga_id) is not int or not 1 <= manga_id <= 2147483647:
                        raise ValueError("Pochette invalide.")
                    if not source_allowed(settings, account, None):
                        requests_manager(settings).manga_for_account(manga_id, account)
                    media, image = suwayomi_cover(service, manga_id)
                    self.send(200, image, media)
                    return
                query = body["query"].strip()
                if not 2 <= len(query) <= 100:
                    raise ValueError(_l('Saisis un titre de 2 à 100 caractères.'))
                group = body.get("group", 0)
                if type(group) is not int or not 0 <= group <= 1000:
                    raise ValueError(_l('Groupe de sources invalide.'))
                sources = [source for source in search_sources(settings)
                           if source_allowed(settings, account, source["id"])]
                matches, next_group, failures = grouped_results(service, sources, query, group)
                languages = {source["name"]: source["lang"] for source in sources}
                result = {"items": [{"id": manga["id"], "title": manga["title"], "source": source, "language": languages.get(source, i18n.CURRENT.get())}
                                    for manga, source in matches[:30]], "more": next_group is not None,
                          "failedSources": failures, "nextGroup": next_group}
                requests_manager(settings).search_badges(result['items'])
                def annotate(item):
                    def lookup(service, path, **kwargs):
                        return request(service, path, timeout=2, **kwargs)
                    library_status.attach([item], settings, account, token, lookup)

                with LocalizedPool(max_workers=4) as workers:
                    list(workers.map(annotate, result['items']))
            else:
                with database() as db:
                    db.row_factory = sqlite3.Row
                    if operation == "create":
                        manga_id, kind = body["id"], body["kind"]
                        if type(manga_id) is not int or not 1 <= manga_id <= 2147483647 or kind not in {"manga", "webtoon"}:
                            raise ValueError(_l('Demande invalide.'))
                        manga = requests_manager(settings).manga_for_account(manga_id, account)
                        db.execute("INSERT OR IGNORE INTO requests(user_id,manga_id,kind,title) VALUES (?,?,?,?)",
                                   (user_id, manga_id, kind, manga["title"]))
                    rows = db.execute("""SELECT title, kind, created, COALESCE(state, 'pending') AS state
                                      FROM requests LEFT JOIN request_downloads USING (manga_id)
                                      WHERE user_id=? ORDER BY created DESC LIMIT 100""",
                                      (user_id,))
                    result = {'administrator': administrator, 'items': [{**dict(row), 'status': _l(DOWNLOAD_LABELS[row['state']])} for row in rows]}
            self.send(200, json.dumps(result), "application/json")
        except ModuleAccessDenied as error:
            self.send(403, json.dumps({"error": str(error)}), "application/json")
        except PermissionError:
            self.send(401, _l('{"error":"Reconnecte-toi à Jellyfin."}'), 'application/json')
        except ComparisonError as error:
            self.send(400, json.dumps({'error': str(error)}), 'application/json')
        except (ValueError, KeyError, OSError, TypeError, AttributeError):
            self.send(400, _l('{"error":"La demande a échoué. Vérifie les connexions dans YomiNexus."}'), 'application/json')

    def send_cbz(self, response):
        first = response.read(64 * 1024)
        if not first.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            raise ValueError(_l('Le fichier Komga n’est pas un CBZ.'))
        try:
            length = response.headers.get("Content-Length", "")
            headers = {"X-YomiNexus-Source": "Komga"}
            if length.isdecimal():
                headers["Content-Length"] = length
            self.send(200, first, "application/zip", headers=headers,
                      stream=iter(lambda: response.read(64 * 1024), b""))
        except (HTTPException, OSError):
            self.close_connection = True

    def send_komga_image(self, komga, book, number):
        if type(number) is not int or not 1 <= number <= 10000:
            raise ValueError(_l('Numéro de page invalide.'))
        media, image = komga_image(komga, book, number)
        self.send(200, image, media, {"X-YomiNexus-Source": "Komga"})

    def send_komga_page(self, komga, book, item, body):
        if "page" in body:
            self.send_komga_image(komga, book, body["page"])
            return
        pages = request(komga, f"api/v1/books/{book}/pages")
        self.send(200, json.dumps({"title": item["Name"], "pages": len(pages)}), "application/json")

    def post_series(self, form, _fields):
        action = form.get("action")
        if action not in {"watchStart", "watchStop", "watchCheck", "retry", "refresh", "approveAndSubmit", "seriesPause", "seriesResume", "seriesRetry", "assemblyStart", "assemblyStop", "autoAnalyse", "autoValidate", "autoSource", "confirmNativeVolumes"}:
            raise ValueError(_l('Action de série inconnue.'))
        group = int(form["request_id"])
        settings = load()
        manager = requests_manager(settings)
        if action in {'autoAnalyse', 'autoValidate', 'autoSource', 'confirmNativeVolumes'}:
            self._series_return = {'request_id': group, 'panel': 'tomes'}
            item = manager.accessible(group, REQUEST_ADMIN)
            if item['kind'] == 'webtoon':
                raise ValueError(_l('Les Webtoons restent en épisodes.'))
            if action == 'confirmNativeVolumes':
                try:
                    manager.confirm_native_volume_batch(item, form.get('confirmed'), form)
                except (BadZipFile, RuntimeError, NotImplementedError) as error:
                    raise ValueError(_l('Une des archives est illisible. Aucun reclassement enregistré.')) from error
            elif action == 'autoAnalyse':
                series_ui.volume_automation.prepare(manager, item, force=True)
            elif action == 'autoSource':
                series_ui.volume_automation.use_source(manager, item, form.get('source_manga'), form.get('confirmed'))
            else:
                series_ui.volume_automation.approve(manager, item, form.get('fingerprint', ''), form.get('confirmed'))
            self.send(303, '', headers={'Location': '/admin/series?' + urlencode(dict(request_id=group, panel='tomes')) + _l('#tomes')})
            return
        if action.startswith("series"):
            manager.series_download_action(action, group, REQUEST_ADMIN)
        elif action.startswith("assembly"):
            item = manager.accessible(group, REQUEST_ADMIN)
            if item['kind'] == 'webtoon' or not settings.get('assembly', {}).get('enabled'):
                raise ValueError(_l('Configurez la sortie d’assemblage pour une série manga.'))
            series_ui.automation(manager, item, action == 'assemblyStart')
            self.send(303, '', headers={'Location': '/admin/series?' + urlencode(dict(request_id=group, panel='tomes')) + _l('#tomes')})
            return
        else:
            manager.handle("list", {"action": action, "requestId": group}, REQUEST_ADMIN)
        self.send(303, "", headers={"Location": "/admin/series?" + urlencode({"request_id": group})})
        return

    def post_search(self, form, fields):
        settings = load()
        if not settings.get('requests'):
            raise ValueError(_l('Les demandes sont désactivées.'))
        result = requests_manager(settings).handle('create',dict(id=int(form['manga']),kind=form.get('kind',''),
            chapters=[int(value) for value in fields.get('chapter_id',[])]),REQUEST_ADMIN)
        self.send(303,'',headers={'Location':'/admin/series?request_id='+str(result['requestId'])})
        return

    def post_following(self, form, _fields):
        action = form.get('action')
        if action not in {'watchStart','watchStop','watchCheck','queuePause','queueResume','queueRetryErrors'}:
            raise ValueError(_l('Action de suivi inconnue.'))
        requests_manager(load()).handle('list',dict(action=action,requestId=int(form.get('request_id') or 0)),REQUEST_ADMIN)
        self.send(303,'',headers={'Location':'/admin/following'})
        return

    def post_settings(self, form, _fields):
        action = form.get('action')
        if action in {'assembly_automation', 'assembly_providers', 'tome_summary_sources', 'chapter_retirement'}:
            save(assembly_settings.update(load(), form, request))
            self.send(303, '', headers={'Location': '/admin/settings?tab=assembly&saved=1#assemblage-automatique'})
            return
        if action in {'scan_sources', 'toggle_source', 'set_source', 'exclude_slow_sources', 'exclude_inaccessible_sources'}:
            settings = load()
            if action == 'scan_sources':
                scan_search_sources(settings.get('suwayomi', {}))
            elif action == 'set_source':
                save(source_exclusion(settings, form.get('source', ''), form.get('choice', '')))
            elif action in {'exclude_slow_sources', 'exclude_inaccessible_sources'}:
                select_sources = slow_search_sources if action == 'exclude_slow_sources' else inaccessible_search_sources
                with SOURCE_DIAGNOSTIC_LOCK:
                    matching = select_sources(SOURCE_DIAGNOSTIC, settings.get('suwayomi', {}).get('url'))
                if not matching:
                    raise ValueError(_l('Aucune source correspondante dans le dernier scan terminé.'))
                settings['search_excluded_sources'] = sorted(set(settings.get('search_excluded_sources', [])) | matching)
                save(settings)
            else:
                key = form.get('source', '')
                with SOURCE_DIAGNOSTIC_LOCK:
                    valid = SOURCE_DIAGNOSTIC['server'] == settings.get('suwayomi', {}).get('url') and any(row[0] == key for row in SOURCE_DIAGNOSTIC['rows'])
                if not valid:
                    raise ValueError(_l('Relance le diagnostic avant de modifier cette source.'))
                excluded = set(settings.get('search_excluded_sources', []))
                excluded.symmetric_difference_update({key})
                settings['search_excluded_sources'] = sorted(excluded)
                save(settings)
            self.send(303, '', headers={'Location': '/admin/settings?tab=sources#sources-recherche'})
            return
        if action == 'diagnostic':
            with SERVICE_HEALTH_LOCK:
                SERVICE_HEALTH_CACHE.clear()
            service_health(load())
            self.send(303, b'', headers={'Location': '/admin/settings?tab=diagnostic&saved=1'})
            return
        if action not in {'account', 'revoke_sessions'}:
            raise ValueError('Action inconnue.')
        with admin_auth.LOCK:
            settings = load()
            access = settings.get('admin_access', {})
            if not verify_admin_access(access, access.get('username', ''), form.get('current_password', '')):
                raise ValueError(_l('Mot de passe actuel incorrect.'))
            if action == 'account':
                settings['admin_access'] = updated_admin_access(access, form)
                save(settings)
            admin_auth.SESSIONS.clear()
        self.send(303, b'', headers={'Location': '/auth/login', 'Set-Cookie': admin_auth.cookie('', 0)})
        return

    def post_volumes(self, form, fields):
        if form.get('return_series'):
            group = int(form['return_series'])
            requests_manager(load()).accessible(group, REQUEST_ADMIN)
            if form.get('return_panel') not in {'chapters', 'tomes'}:
                raise ValueError(_l('Bloc de série inconnu.'))
            self._series_return = {'request_id': group, 'panel': form['return_panel']}
        settings = load()
        requests_manager(settings)
        if form.get('action') == 'chapter_download':
            if form.get('same_edition') != 'yes':
                raise ValueError(_l('Confirme la même édition et la même numérotation.'))
            selected = [int(value) for value in fields.get('chapter_id', [])]
            result = requests_manager(settings).handle('create', {'id':int(form['manga']), 'kind':'complement',
                'chapters':selected, 'series':identifier(form['series']), 'confirmed':True}, REQUEST_ADMIN)
            self.send(303, '', headers={'Location':'/admin/requests?request_id='+str(result['requestId'])})
            return
        if form.get('action') in {'chapter_sources', 'chapter_compare'}:
            request_id = int(form['request_id']) if form.get('request_id') else None
            try:
                chapters_panel = admin_chapter_panel(settings, request_id, form)
            except (ValueError, KeyError, OSError) as error:
                notice = str(error) if isinstance(error, ValueError) else _l('Vérifie la connexion à Komga et Suwayomi.')
                chapters_panel = f'<p class="mm-alert" role="status">{esc(notice)}</p>' + admin_chapter_panel(settings, request_id, {k: form[k] for k in ('title','provider_id','wanted') if k in form})
            self.send(200, admin_ui.shell(_l('Trouver les chapitres manquants'), '', chapters_panel, '/admin/volumes', settings=settings, health=service_health(settings)))
            return
        if form.get('action') in {'validate_assemble', 'assemble_ready'}:
            if form.get('manual_contents') == 'yes' and form.get('confirmed') != 'yes':
                raise ValueError(_l('Confirmez le sommaire complet et l’édition de ce tome.'))
            item, chapters, ready, _ = volume_workflow.context(form, settings, database, graph)
            if not ready:
                raise ValueError(_l('Attends la fin du téléchargement de cette demande.'))
            provider = str(uuid.UUID(form['provider_id'])) if form.get('provider_id') else ''
            if form['action'] == 'assemble_ready':
                if not provider or form.get('confirmed') != 'yes':
                    raise ValueError(_l('Confirme le sommaire et l’édition des tomes complets.'))
                service = {'url': 'https://api.mangadex.org', 'mode': 'none'}
                data = request(service, f'manga/{provider}/aggregate')
                editorial = volume_workflow.EDITORIAL_CONTENTS.get(provider, {})
                options = volume_workflow.proposals(data, chapters, editorial)
                candidates = []
                for row in options:
                    if row['missing'] or row['ambiguous'] or row['duplicate']:
                        continue
                    ref = editorial.get(row['volume'])
                    values = dict(volume=row['volume'], chapters='\n'.join(row['chapters']), provider_id=provider,
                                  edition=item['edition'] or item['source_name'],
                                  references=' — '.join(ref[:2]) if ref else f'https://mangadex.org/title/{provider}')
                    recipe = tome_jobs.recipe_from_form(item, values, volume_workflow.number, database)
                    tome_jobs.inputs(recipe, settings, graph)
                    candidates.append(recipe)
                if not candidates:
                    raise ValueError(_l('Aucun tome complet à assembler. Utilise Compléter les chapitres.'))
            else:
                candidates = [tome_jobs.recipe_from_form(item, form, volume_workflow.number, database)]
            for recipe in candidates:
                tome_jobs.enqueue(settings, database, graph, item['id'], recipe['volume'], approved_recipe=recipe)
            query = {'request_id': item['id']}
            if provider:
                query['provider_id'] = provider
            self.send(303, '', headers={'Location': '/admin/volumes?' + urlencode(query) + '#'})
            return
        if form.get('action') in {'assemble','reenrich','retry'}:
            if form['action'] == 'retry':
                tome_jobs.retry_saved_job(settings,database,graph,int(form['request_id']),form['volume'])
            else:
                tome_jobs.enqueue(settings,database,graph,int(form['request_id']),form['volume'],reenrich=form['action']=='reenrich')
            self.send(303, '', headers={'Location': '/admin/volumes?request_id=' + str(int(form['request_id'])) + '#'})
            return
        # Searches are reloadable pages, never POST entries in browser history.
        query = {key: form[key] for key in ('request_id', 'query', 'provider_id') if form.get(key)}
        self.send(303, '', headers={'Location': '/admin/volumes?' + urlencode(query)})
        return

    def post_volume_plan(self, form, _fields):
        plan_id = save_volume_plan(form)
        self.send(303, '', headers={'Location': f"{'/volumes?id='}{plan_id}&saved=1"})
        return

    def post_webtoons(self, form, _fields):
        settings = load()
        save_webtoon_library(settings.get("komga", {}), form.get("library", ""),
                             settings.get("jellyfin", {}), form.get("jellyfin_library", ""))
        self.send(303, "", headers={"Location": "/admin/webtoons?saved=1"})
        return

    @localized_http
    def do_POST(self):
        self.prepare_csrf()
        self._series_return = None
        if not self.path.startswith('/yominexus/requests/') and not admin_auth.same_origin(self):
            self.send(403, _l('Origine du formulaire refusée.'))
            return
        if admin_auth.login(self, load(), current_csrf(), verify_admin_access):
            return
        if self.path in {"/yominexus/requests/search", "/yominexus/requests/create", "/yominexus/requests/list"}:
            self.requests_api(self.path.rsplit("/", 1)[1])
            return
        if not self.authorized():
            return
        handlers = {
            "/admin/series": self.post_series,
            "/admin/search": self.post_search,
            "/admin/following": self.post_following,
            "/admin/settings": self.post_settings,
            "/admin/volumes": self.post_volumes,
            "/volumes": self.post_volume_plan,
            "/admin/webtoons": self.post_webtoons,
        }
        handler = handlers.get(self.path)
        if handler is None and self.path not in {"/admin", "/admin/setup", "/admin/connections", "/admin/libraries",
                                                  "/admin/users", "/admin/requests"}:
            self.send(404, render("Page introuvable", ""))
            return
        form = {}
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536:
                raise ValueError("Formulaire trop volumineux.")
            fields = parse_qs(self.rfile.read(length).decode(), keep_blank_values=True, max_num_fields=512)
            form = {key: values[0] for key, values in fields.items()}
            if not current_csrf() or not hmac.compare_digest(form.get("csrf", "").encode(), current_csrf().encode()):
                raise ValueError(_l('Recharge le formulaire avant de recommencer.'))
            if form.get('action') == 'language' and self.path in {'/admin/settings', '/admin/setup'}:
                selected = form.get('ui_language')
                if selected not in i18n.SUPPORTED:
                    raise ValueError(_l('Langue non prise en charge.'))
                with admin_auth.LOCK:
                    settings = load()
                    settings['ui_language'] = selected
                    if (form.get('apply_title_language') == 'yes' and settings.get('admin_access')
                            and settings.get('komf', {}).get('url')):
                        assembly_settings.apply_title_language(settings, request)
                    save(settings)
                self.send(303, '', headers={'Location': '/admin/setup?saved=1' if self.path == '/admin/setup' else '/admin/settings?tab=language&saved=1'})
                return
            if handler is not None:
                handler(form, fields)
                return
            if self.path == '/admin/requests' and form.get('action') in {'queuePause','queueResume','queueRetryErrors'}:
                requests_manager(load()).handle('list',dict(action=form['action']),REQUEST_ADMIN)
                self.send(303,'',headers={'Location':'/admin/requests'})
                return
            if self.path == '/admin/setup' and form.get('action') == 'finish_setup':
                settings = load()
                if not settings.get('admin_access'):
                    raise ValueError(_l('Créez votre compte administrateur en premier.'))
                if not settings.get('jellyfin', {}).get('url'):
                    raise ValueError(_l('Connectez Jellyfin avant de terminer.'))
                test_connection(settings, 'jellyfin')
                libraries = jellyfin_libraries(settings['jellyfin'])
                manga = settings.get('manga_library', {})
                webtoon = webtoon_bridge(settings)
                manga_ready = manga.get('server') == settings['jellyfin']['url'] and manga.get('id') in libraries
                if not manga_ready and webtoon.get('jellyfin_id') not in libraries:
                    raise ValueError(_l('Choisissez au moins une bibliothèque Manga ou Webtoon accessible dans Jellyfin.'))
                if not settings.get('setup_features_reviewed'):
                    raise ValueError(_l('Enregistrez votre choix de fonctionnalités à la dernière étape.'))
                settings['setup_completed'] = True
                save(settings)
                self.send(303, b'', headers={'Location': '/admin'})
                return
            if self.path == "/admin/setup" and form.get("action") == "admin_access":
                access = create_admin_access(form.get("username", ""), form.get("password", ""), form.get("confirmation", ""))
                with admin_auth.LOCK:
                    settings = load()
                    if settings.get("admin_access"):
                        raise ValueError(_l('Le compte administrateur est déjà configuré.'))
                    settings.setdefault('ui_language', i18n.language(settings))
                    settings["admin_access"] = access
                    save(settings)
                self.send(303, b"", headers={"Location": "/admin/setup?saved=1", "Set-Cookie": admin_auth.issue(self, settings)})
                return
            if self.path in {"/admin", "/admin/setup", "/admin/connections", "/admin/libraries"} and form.get("action") in {"connection", "features", "libraries", "assembly"}:
                settings = load()
                action = form["action"]
                if action == "connection":
                    settings, service = admin_ui.update_connection(settings, form, server_url)
                    if form.get("test") == "yes":
                        test_connection(settings, service)
                        settings["connection_tests"][service] = "verified"
                        if service == 'komf' and form.get('apply_title_language') == 'yes':
                            assembly_settings.apply_title_language(settings, request)
                elif action == 'assembly':
                    kg, jf = form.get('assembly_komga_library',''), form.get('assembly_jellyfin_library','')
                    enabled = 'assembly_enabled' in form
                    if enabled and (kg not in komga_libraries(settings.get('komga',{})) or jf not in jellyfin_libraries(settings.get('jellyfin',{}))):
                        raise ValueError(_l('Choisissez des bibliothèques accessibles dans Komga et Jellyfin.'))
                    public = form.get('assembly_public','').strip()
                    if enabled and not public:
                        raise ValueError(_l('Renseignez l’adresse de Jellyfin accessible au navigateur.'))
                    if public: public = server_url(public)
                    settings = {**settings, 'assembly': {**assembly_settings.destination_policy(settings.get('assembly', {}), enabled, form), 'komga_library':kg,'jellyfin_library':jf,
                        'komga_root':os.environ.get('MANGA_ASSEMBLY_KOMGA_ROOT','/books'),
                        'jellyfin_root':os.environ.get('MANGA_ASSEMBLY_JELLYFIN_ROOT','/assembled'),'jellyfin_public':public}}
                elif action == "features":
                    if "bridge" in form and not settings.get("jellyfin", {}).get("url"):
                        raise ValueError(_l('Connectez Jellyfin avant d’activer l’interface.'))
                    if "requests" in form and not settings.get("suwayomi", {}).get("url"):
                        raise ValueError(_l('Connectez Suwayomi avant d’activer les demandes et la lecture directe.'))
                    if 'requests' in form and 'bridge' not in form:
                        raise ValueError(_l('Activez YomiNexus dans Jellyfin pour utiliser les demandes et la lecture en direct.'))
                    if 'bridge' in form or 'requests' in form:
                        test_connection(settings, 'jellyfin')
                    if 'requests' in form:
                        test_connection(settings, 'suwayomi')
                    settings = {**settings, "bridge": "bridge" in form, "requests": "requests" in form}
                    if self.path == '/admin/setup':
                        settings['setup_features_reviewed'] = True
                else:
                    selected = form.get("manga_library", "")
                    if selected and selected == form.get("jellyfin_library"):
                        raise ValueError(_l('Choisissez des bibliothèques distinctes pour Manga et Webtoon.'))
                    if selected and selected not in jellyfin_libraries(settings.get("jellyfin", {})):
                        raise ValueError(_l('La bibliothèque Manga n’est pas accessible.'))
                    settings = configure_manga_catalogue(settings, form)
                    save_webtoon_library(settings.get("komga", {}), form.get("library", ""),
                        settings.get("jellyfin", {}), form.get("jellyfin_library", ""))
                    settings = {**settings, "manga_library": {"id": selected,
                        "server": settings.get("jellyfin", {}).get("url", "")} if selected else {}}
                save(settings)
                tab = admin_ui.SETTINGS_ROUTES.get(self.path) if settings.get('setup_completed') else None
                location = f'/admin/settings?tab={tab}&saved=1' if tab else self.path + '?saved=1'
                self.send(303, "", headers={"Location": location})
                return
            if self.path in {"/admin/requests", "/admin/users"}:
                action = form.get("action")
                if self.path == "/admin/users" and action == "module_access":
                    if form.get("module_user_mode") not in {"all", "selected"} or form.get("module_source_mode") not in {"all", "selected"}:
                        raise ValueError(_l('Choisissez une règle d’accès valide.'))
                    users = [identifier(value) for value in fields.get("module_users", [])]
                    sources = fields.get("module_sources", [])
                    if any(not value or len(value) > 160 for value in sources):
                        raise ValueError(_l('Identifiant de source invalide.'))
                    settings = load()
                    settings["module_access"] = {
                        "allUsers": form["module_user_mode"] == "all", "users": sorted(set(users)),
                        "allSources": form["module_source_mode"] == "all", "sources": sorted(set(sources)),
                    }
                    save(settings)
                    self.send(303, "", headers={"Location": admin_ui.USERS_SETTINGS + "&saved=1"})
                    return
                if action == "policy":
                    manager = requests_manager(load())
                    manager.save_policy({"policy": {"version": int(form["version"]),
                        "automatic": "automatic" in form, "paused": "paused" in form,
                        "allUsers": form.get("userMode") == "all", "allSources": form.get('sourceMode') == 'all' if 'sourceMode' in form else "allSources" in form,
                        "users": fields.get("users", []), "sources": fields.get("sources", []),
                        "kinds": fields.get("kinds", []), "languages": fields.get("languages", []),
                        "maxChapters": int(form["maxChapters"]), "dailyQuota": int(form["dailyQuota"])}})
                    self.send(303, "", headers={"Location": admin_ui.USERS_SETTINGS + "&saved=1"})
                    return
                if self.path == '/admin/users':
                    raise ValueError(_l('Action inconnue dans la gestion des utilisateurs.'))
                if "request_id" in form:
                    if action not in {"approve", "approveAndSubmit", "reject", "submit", "retry", "refresh"}:
                        raise ValueError("Action inconnue.")
                    requests_manager(load()).handle("list", {"action": action,
                        "requestId": int(form["request_id"]), "reason": form.get("reason", "")}, REQUEST_ADMIN)
                    self.send(303, "", headers={"Location": "/admin/requests"})
                    return
                if action not in {"submit", "refresh"}:
                    raise ValueError("Action inconnue.")
                request_download(load().get("suwayomi", {}), int(form["manga_id"]), action)
                self.send(303, "", headers={"Location": "/admin/requests"})
                return
            settings = apply_form(form)
            service = form.get("test")
            if service in SERVICES:
                test_connection(settings, service)
            save(settings)
            self.send(200, render('Administration', _l('<p>Configuration enregistrée.') + (_l(' Connexion vérifiée.') if service in SERVICES else '') + '</p>' + admin(settings)))
        except (ValueError, KeyError, OSError) as error:
            if getattr(self, '_series_return', None):
                values = {**self._series_return, 'notice': str(error) if isinstance(error, ValueError) else _l('Opération indisponible. Vérifiez la connexion aux services.')}
                self.send(400, self.page('/admin/series', values, load()))
                return
            if self.path in admin_ui.ROUTES:
                message = (f"{_l('Le service a répondu HTTP ')}{error.code}{_l('. Vérifiez les accès et les droits.')}" if isinstance(error, HTTPError) else str(error) if isinstance(error, ValueError) else _l('Connexion impossible. Vérifiez l’adresse et le réseau du service.'))
                tab = admin_ui.SETTINGS_ROUTES.get(self.path)
                if self.path == '/admin/settings':
                    action = form.get('action')
                    if action in {'assembly_automation', 'assembly_providers', 'tome_summary_sources', 'chapter_retirement'}:
                        tab = 'assembly'
                    elif action in {'account', 'revoke_sessions', 'diagnostic'}:
                        tab = 'diagnostic' if action == 'diagnostic' else 'account'
                    else:
                        tab = 'sources'
                location = f'/admin/settings?tab={tab}' if tab and load().get('setup_completed') else self.path
                self.send(400, admin_ui.shell(_l('Réglage non enregistré'), _l('La configuration précédente est conservée.'), '<article class="mm-panel"><a href="' + location + _l('">← Revenir aux réglages</a></article>'), '/admin/settings' if location.startswith('/admin/settings') else self.path, message, True))
            else:
                self.failure(error)

    @localized_http
    def do_GET(self):
        self.prepare_csrf()
        target = urlsplit(self.path)
        if target.path == '/style.css':
            self.send(200, (ROOT / 'style.css').read_bytes(), 'text/css; charset=utf-8')
            return
        if admin_auth.login(self, load(), current_csrf(), verify_admin_access):
            return
        if target.path == "/health":
            self.send(200, json.dumps({"service": "yominexus", "version": admin_ui.VERSION, "protocol": 1}), "application/json")
            return
        plugin_assets = {
            "/plugin-repository/manifest.json": ("manifest.json", "application/json"),
            "/plugin-repository/yominexus-connector-0.1.4-jellyfin-12.4.zip":
                ("yominexus-connector-0.1.4-jellyfin-12.4.zip", "application/zip"),
        }
        if target.path in plugin_assets:
            filename, content_type = plugin_assets[target.path]
            asset = ROOT / "plugin-repository" / filename
            if asset.is_file():
                self.send(200, asset.read_bytes(), content_type)
            else:
                self.send(404, _l('{"error":"Dépôt indisponible."}'), 'application/json')
            return
        if target.path == "/bridge.js":
            settings = load()
            body, etag = render_bridge(
                bool(settings.get("bridge")), bool(settings.get("requests")),
                tuple(settings.get("mapping", {}).items()), bool(webtoon_bridge(settings)),
                jellyfin_frame_origin(),
                i18n.language(settings),
            )
            validators = self.headers.get("If-None-Match", "").split(",")
            unchanged = any(value.strip().removeprefix("W/") in {"*", etag[2:]} for value in validators)
            self.send(304 if unchanged else 200, b"" if unchanged else body,
                      "text/javascript; charset=utf-8",
                      headers={"ETag": etag}, cache_control="private, no-cache")
            return
        if not self.authorized():
            return
        try:
            params = {key: values[0] for key, values in parse_qs(target.query, max_num_fields=12).items()}
            if target.path == '/admin/chapter-selection.js':
                self.send(200, i18n.javascript(admin_ui.CHAPTER_SELECTION_JS, i18n.CURRENT.get()), 'text/javascript; charset=utf-8')
                return
            if target.path == '/admin/series-progress.js':
                self.send(200, i18n.javascript((ROOT / 'series-progress.js').read_text(encoding='utf-8'), i18n.CURRENT.get()), 'text/javascript; charset=utf-8')
                return
            view_cookie = None
            if target.path == '/admin/series' and not params.get('request_id'):
                try:
                    saved = SimpleCookie(self.headers.get('Cookie', '')).get('mm_series_view')
                except CookieError:
                    saved = None
                saved_view = saved.value if saved else None
                requested_view = params.get('view')
                if requested_view not in series_ui.COLLECTION_VIEWS:
                    params['view'] = saved_view if saved_view in series_ui.COLLECTION_VIEWS else 'cards'
                elif requested_view != saved_view:
                    secure = '; Secure' if os.environ.get('MANGA_EXTERNAL_HTTPS') == 'true' else ''
                    view_cookie = (f'mm_series_view={requested_view}; Path=/admin/series; '
                                   f'Max-Age=31536000; HttpOnly; SameSite=Strict{secure}')
            response = self.page(target.path, params, load())
            if isinstance(response, tuple):
                media, data = response
                disposition = {'/admin/backup': 'yominexus-backup.sqlite', '/admin/diagnostics': 'yominexus-diagnostic.json'}
                self.send(200, data, media, {"Content-Disposition": 'attachment; filename="' + disposition[target.path] + '"'} if target.path in disposition else None)
            else:
                self.send(200, response, headers={'Set-Cookie': view_cookie} if view_cookie else None)
        except (ValueError, KeyError, OSError, TypeError, IndexError) as error:
            self.failure(error)

    def page(self, path, params, settings):
        if path == '/admin/series-progress':
            manager = requests_manager(settings)
            item = manager.accessible(int(params['request_id']), REQUEST_ADMIN)
            return 'application/json; charset=utf-8', json.dumps(series_ui.progress_snapshot(manager, item))
        if path == "/admin/configuration":
            links = [('/admin/connections', _l('Connexions')), ('/admin/libraries', _l('Bibliothèques et lecture')), (admin_ui.USERS_SETTINGS, _l('Gestion des utilisateurs')), ('/admin/settings', _l('Paramètres et journaux')), ('/admin?activity=1#activite', _l('Activité')), ('/admin/setup', _l('Configuration guidée'))]
            body = '<div class="mm-tome-grid">' + ''.join(
                f'<a class="mm-panel mm-button secondary" href="{url}">{label}</a>' for url, label in links) + '</div>'
            return admin_ui.shell("Administration", "", body, path, settings=settings, show_services=False)
        if path == "/admin/series":
            manager = requests_manager(settings)
            if params.get("request_id"):
                item = manager.accessible(int(params["request_id"]), REQUEST_ADMIN)
                workflow = ''
                notice = params.get('notice', '')
                try:
                    if params.get('panel') == 'chapters':
                        values = {'title': item['title'], 'action': 'chapter_sources', **params}
                        workflow = admin_chapter_panel(settings, item['id'], values, inline=True)
                    elif params.get('panel') == 'tomes' and item['kind'] != 'webtoon':
                        plan = series_ui.volume_automation.read(manager, item)
                        default_reference = plan.get('reference', {}).get('id', '')
                        if series_ui.automation(manager, item)['enabled'] or default_reference.startswith(('suwayomi:', 'wikipedia:', 'saved:')):
                            default_reference = ''
                        provider = params.get('provider_id') or ('' if params.get('query') or params.get('change_reference') else default_reference)
                        workflow = series_ui.volume_automation.panel(manager, item, current_csrf(), show_volumes=not (provider or params.get('query') or params.get('change_reference')))
                        workflow += series_ui.volume_automation.source_picker(manager, item, params,
                            lambda title, group: grouped_results(manager.service, search_sources(settings), title, group), current_csrf())
                        manual = ''
                        if provider or params.get('query') or params.get('change_reference'):
                            values = {**params, 'request_id': str(item['id'])}
                            if params.get('change_reference') and not provider:
                                values.setdefault('query', item['title'])
                            if provider:
                                values['provider_id'] = provider
                            workflow += volume_workflow.search(values, settings, database, graph, request, current_csrf(), inline=True)
                        else:
                            manual = volume_workflow.start({'request_id': str(item['id'])}, settings, database, graph, current_csrf(), inline=True)
                            workflow += _l('<details><summary>Recherche et sommaire manuels</summary>') + manual + '</details>'
                        workflow += _l('<details class="mm-assembly-history"><summary>Actions et historique des assemblages</summary>') + tome_jobs.panel(settings, database, graph, current_csrf(), item['id']) + '</details>'
                except (ValueError, OSError, KeyError, TypeError) as error:
                    notice = str(error) if isinstance(error, ValueError) else _l('Vérification indisponible. Réessayez dans quelques instants.')
                return series_ui.card(settings, manager, item, current_csrf(), params, workflow, notice)
            return series_ui.collection(settings, manager, current_csrf(), params)
        if path == "/admin/logs":
            return admin_ui.page('/admin/settings', {'tab': 'logs'}, settings, current_csrf(), globals())
        if path == '/admin/diagnostics':
            return 'application/json; charset=utf-8', json.dumps(safe_diagnostic(settings, service_health(settings)), ensure_ascii=False, indent=2)
        if path == "/admin/backup":
            source = database()
            try:
                directory = str(Path(os.environ.get("MANGA_DB", "/data/settings.sqlite")).parent)
                with tempfile.TemporaryDirectory(dir=directory) as temp:
                    filename = Path(temp) / "backup.sqlite"
                    destination = sqlite3.connect(filename)
                    try: source.backup(destination)
                    finally: destination.close()
                    body = filename.read_bytes()
            finally:
                source.close()
            return "application/vnd.sqlite3", body
        if path in admin_ui.ROUTES:
            return admin_ui.page(path, params, settings, current_csrf(), globals())
        if path == "/admin/volumes":
            requests_manager(settings)
            if params.get('mode') == 'chapters':
                panel = admin_chapter_panel(settings, int(params['request_id']) if params.get('request_id') else None, params)
                return admin_ui.shell(_l('Trouver les chapitres manquants'), '', panel, '/admin/volumes', settings=settings, health=service_health(settings))
            if not params.get('request_id') and not params.get('title') and params.get('mode') != 'tomes':
                health = service_health(settings)
                chapter_services = admin_ui.service_requirements('/admin/volumes/chapters', settings, health, compact=True)
                tome_services = admin_ui.service_requirements('/admin/volumes/tomes', settings, health, compact=True)
                body = (_l('<div class="mm-tome-grid"><article class="mm-panel"><h2>Trouver les chapitres manquants</h2><p>Compare les chapitres de ta série avec une autre source.</p>') + chapter_services + _l('<p class="mm-auth-note">Jellyfin intervient ensuite pour la publication et la lecture.</p><a class="mm-button" href="/admin/volumes?mode=chapters">Chercher les chapitres</a></article><article class="mm-panel"><h2>Préparer les tomes</h2><p>Vérifie le sommaire et assemble les tomes complets.</p>') + tome_services + _l('<p class="mm-auth-note">MangaDex fournit les propositions de découpage ; son accès est vérifié lors de la recherche.</p><a class="mm-button" href="/admin/volumes?mode=tomes">Choisir une série</a></article></div>'))
                return admin_ui.shell(_l('Mangas et tomes'), '', body, '/admin/volumes', settings=settings, health=health, show_services=False)
            if params.get('request_id') and (params.get('provider_id') or params.get('query')):
                body = volume_workflow.search(params, settings, database, graph, request, current_csrf())
            else:
                body = volume_workflow.start(params, settings, database, graph, current_csrf())
            if params.get('request_id'):
                body += '<div id="suivi-tomes">' + tome_jobs.panel(settings,database,graph,current_csrf(),int(params['request_id'])) + '</div>'
            return admin_ui.shell(_l('Compléter la série'), '', body, '/admin/volumes', settings=settings, health=service_health(settings))
        if path == "/admin/status":
            return integration_status(settings)
        if path == "/admin/requests":
            offset = max(0, int(params.get("offset", "0")))
            data = requests_manager(settings).download_workspace(REQUEST_ADMIN, offset=offset, state=params.get("state", ""))
            created = next((item for item in data['items'] if str(item['id'])==params.get('created')),None)
            confirmation = _l('<article class="mm-panel" role="status"><strong>Demande enregistrée : ') + esc(created['title']) + '</strong><p>' + esc(created['status']) + '</p></article>' if created else ''
            controls = []
            for item in data["items"]:
                progress = item.get('progress')
                download_progress = (f'''<progress value="{progress['downloaded']}" max="{max(1, progress['total'])}{_l('" aria-label="Chapitres téléchargés"></progress><p>')}{progress['downloaded']} / {progress['total']}{_l(' chapitres téléchargés · vérifié le ')}{esc(progress['checked'])} UTC</p>''' if progress else _l('<p>Progression en attente de vérification.</p>'))
                live = item.get('liveQueue', [])
                if live:
                    errors = sum(q['state']=='ERROR' for q in live)
                    download_progress += f"<p>{len(live)}{_l(' chapitre(s) dans Suwayomi · ')}{errors}{_l(' en échec</p><details><summary>Chapitres en cours</summary><ul>')}" + ''.join(('<li>' + esc(q['chapter']['name']) + ' · ' + esc(q['state']) + '</li>' for q in live)) + '</ul></details>'
                people = ', '.join((p['name'] for p in item['participants'])) or _l('Aucun participant')
                actions = ''
                if (item.get('transfer') or {}).get('state') in {'error','absent'} and item['state'] in {'queued','partial','unconfirmed'}:
                    actions += _l('<button name="action" value="retry">Réessayer</button>')
                if item["chapterCount"] and item["state"] in {"pending", "rejected"}:
                    actions += _l('<button name="action" value="approveAndSubmit">Valider et télécharger</button>')
                if item["state"] in {"approved", "partial"}:
                    actions += _l('<button name="action" value="submit">Lancer les chapitres restants</button>')
                if item["state"] in {"pending", "rejected"}:
                    actions += _l('<label>Motif du refus <input name="reason" maxlength="500"></label><button name="action" value="reject">Refuser</button>')
                chips = ''.join(('<span class="mm-request-person"><span class="mm-person-initial" aria-hidden="true">' + esc(p['name'][:1].upper()) + '</span>' + esc(p['name']) + '</span>' for p in item['participants'])) or _l('<span class="mm-auth-note">Aucun demandeur</span>')
                count = item['chapterCount']
                tome = link(_l('Ouvrir la fiche série'), '/admin/series', request_id=item['id'])
                controls.append(f'''<form class="mm-request-card mm-admin-request" method="post" action="/admin/requests"><input type="hidden" name="csrf" value="{current_csrf()}"><input type="hidden" name="request_id" value="{item['id']}"><header class="mm-request-heading"><img class="mm-request-cover" src="/admin/request-cover?manga_id={item['manga_id']}" alt="" loading="lazy"><div><h2>{esc(item['title'])}</h2><span class="mm-badge">{esc(item['status'])}{_l('</span></div></header><section class="mm-request-people"><h3>Demandé par <span>')}{item['count']}</span></h3><div>{chips}</div></section><div class="mm-request-metrics"><div class="mm-request-chapter-count"><strong>{count}</strong><span>{(_l('chapitre demandé') if count == 1 else _l('chapitres demandés'))}</span></div><div class="mm-request-transfer">{download_progress}</div></div>''' + (f"""<p class="mm-request-reason">{esc(item['reason'])}</p>""" if item.get('reason') else '') + f'<div class="mm-request-actions">{actions}{tome}</div></form>')
            paging = (link(_l('Page précédente'), '/admin/requests', offset=max(0, offset - 30)) if offset else '')
            if data["more"]:
                paging += " " + link("Page suivante", "/admin/requests", offset=offset+30)
            return admin_ui.shell(_l('Demandes et téléchargements'), _l('Validation des demandes et file Suwayomi réunies.'), confirmation + download_queue_panel(data) + ('<div class="mm-admin-request-list">' + ''.join(controls) + '</div>' if controls else _l('<article class="mm-panel"><h2>Aucune demande pour le moment</h2></article>')) + _l('<p class="mm-auth-note">Téléchargé dans Suwayomi ne signifie pas encore disponible dans Jellyfin.</p>') + paging, '/admin/requests', settings=settings, health=service_health(settings))
        komga = settings.get("komga", {})
        suwayomi = settings.get("suwayomi", {})
        if path == '/admin/request-cover':
            manga_id = int(params.get('manga_id', '0'))
            if not 1 <= manga_id <= 2147483647:
                raise ValueError(_l('Identifiant invalide.'))
            return suwayomi_cover(suwayomi, manga_id)
        if path == '/admin/reference-cover':
            manga, filename = params.get('manga', ''), params.get('file', '')
            if not re.fullmatch(r'[0-9a-fA-F-]{36}', manga) or not re.fullmatch(r'[0-9a-fA-F-]{36}\.(?:jpg|jpeg|png|webp)', filename):
                raise ValueError(_l('Jaquette de référence invalide.'))
            return request({'url': 'https://uploads.mangadex.org', 'mode': 'none'}, f'covers/{manga}/{filename}.256.jpg', image=True)
        if path == "/style.css":
            return "text/css; charset=utf-8", (ROOT / "style.css").read_bytes()
        if path == "/":
            return render('YomiNexus', _l('<p>Retrouve tes tomes Komga ou explore une source Suwayomi.</p>') + listing([link(_l('Bibliothèque Komga'), '/komga'), link(_l('Découverte Suwayomi'), '/suwayomi')]))
        if path == "/admin":
            return render("Administration", admin(settings))
        if path == "/admin/webtoons":
            return webtoon_admin(komga, settings.get("jellyfin", {}), params.get("saved") == "1")
        if path == "/webtoons":
            library = webtoon_library(komga)
            if not library:
                return render('Webtoons', _l('<p>Choisis une bibliothèque pour afficher les webtoons.</p>') + link(_l('Choisir la bibliothèque'), '/admin/webtoons'))
            page = max(0, int(params.get("page", "0")))
            search = params.get("q", "")
            result = request(komga, f"api/v1/series/list?size=30&page={page}",
                             {"condition": {"libraryId": {"in": [library["id"]]}},
                              "fullTextSearch": search})
            rows = [link(series["name"], "/komga", series=series["id"], vertical="1")
                    for series in result["content"] if str(series.get("libraryId")) == library["id"]]
            previous = link(_l('Page précédente'), '/webtoons', q=search, page=page - 1) if page else ''
            following = link("Page suivante", "/webtoons", q=search, page=page+1) if not result["last"] else ""
            form = f"""{_l('<form><label>Rechercher <input name="q" value="')}{esc(search)}{_l('"></label><button>Rechercher</button></form>')}"""
            return render("Webtoons", f'<p>{esc(library["name"])}</p>' + form + listing(rows) + previous + " " + following)
        if path == "/volumes":
            return volume_plans_page(params.get("id", ""), params.get("saved") == "1")
        if path == "/complements":
            series = params.get("series", "")
            manga = params.get("manga", "")
            form = f"""{_l('<p>Utilise une série Komga organisée par chapitres de la même édition que la source Suwayomi.</p>\n<form><label>Identifiant de la série Komga <input name="series" value="')}{esc(series)}{_l('" required></label>\n<label>Identifiant du manga Suwayomi <input name="manga" type="number" min="1" value="')}{esc(manga)}{_l('" required></label>\n<label><input type="checkbox" name="same" required> Les deux catalogues utilisent la même numérotation par chapitre</label>\n<button>Comparer les chapitres</button></form>')}"""
            if not series or not manga or params.get("same") != "on":
                return render(_l('Compléments'), form)
            count, rows, ignored = preview_complements(komga, suwayomi, identifier(series), int(manga))
            summary = f"<p>{count}{_l(' chapitres Komga comparés · ')}{len(rows)} candidats · {ignored}{_l(' entrées Suwayomi ignorées (numéro ambigu ou absent).</p>')}"
            return render(_l('Compléments'), form + summary + listing(rows))
        if path == "/jellyfin":
            target = settings.get("mapping", {}).get(params.get("id"))
            if not settings.get("bridge") or not target:
                raise ValueError(_l('Aucune correspondance active pour cette fiche Jellyfin.'))
            route, arguments = bridge_target(target)
            return self.page(route, arguments, settings)
        if path == "/komga":
            if series := params.get("series"):
                series = identifier(series)
                vertical = params.get("vertical") == "1"
                reading_mode = {"vertical": "1"} if vertical else {}
                page = max(0, int(params.get("page", "0")))
                books = request(komga, f"api/v1/series/{series}/books?size=100&page={page}&sort=metadata.numberSort,asc")
                rows = []
                for book in books.get("content", []):
                    book_id = identifier(book["id"])
                    entry = link(book.get("name", book_id), "/read-komga", id=book_id, **reading_mode)
                    if not vertical:
                        entry += " · " + link("Webtoon", "/read-komga", id=book_id, vertical="1")
                    rows.append(entry)
                navigation = link(_l('Page précédente'), '/komga', series=series, page=page - 1, **reading_mode) if page else ''
                if not books.get("last", True):
                    navigation += " " + link("Page suivante", "/komga", series=series, page=page+1, **reading_mode)
                return render(_l('Épisodes Webtoon') if vertical else _l('Tomes Komga'), listing(rows) + navigation)
            query = params.get("q", "")
            page = max(0, int(params.get("page", "0")))
            result = request(komga, f"api/v1/series/list?size=30&page={page}", {"fullTextSearch": query})
            navigation = link(_l('Page précédente'), '/komga', q=query, page=page - 1) if page else ''
            if not result.get("last", True):
                navigation += " " + link("Page suivante", "/komga", q=query, page=page+1)
            return render('Komga', f"""{_l('<form><label>Rechercher <input name="q" value="')}{esc(query)}{_l('"></label><button>Rechercher</button></form>')}""" + listing([link(s['name'], '/komga', series=s['id']) for s in result['content']]) + navigation)
        if path == "/read-komga":
            book = identifier(params["id"])
            pages = request(komga, f"api/v1/books/{book}/pages")
            urls = ["/image-komga?" + urlencode({"id": book, "page": i})
                    for i in range(1, len(pages) + 1)]
            return reader(_l('Lecture Komga'), urls, params.get('vertical') == '1')
        if path == "/image-komga":
            book = identifier(params["id"])
            number = int(params["page"])
            if not 1 <= number <= 10000:
                raise ValueError(_l('Numéro de page invalide.'))
            return request(komga, f"api/v1/books/{book}/pages/{number}?convert=jpeg", image=True)
        if path == "/suwayomi":
            if params.get("source") == "grouped-fr" and params.get("q"):
                query = params["q"]
                hits, next_group, errors = grouped_results(
                    suwayomi, search_sources(settings), query, int(params.get("group", "0"))
                )
                rows = [link(manga["title"], "/chapters", id=manga["id"]) + " · " + esc(source)
                        for manga, source in hits]
                footer = ""
                if errors:
                    footer += f"<p>{errors}{_l(' source(s) n’ont pas répondu correctement.</p>')}"
                if next_group is not None:
                    footer += link(_l('Chercher dans les sources suivantes'), '/suwayomi', source='grouped-fr', q=query, group=next_group)
                return render(_l('Résultats des sources françaises'), listing(rows) + footer)
            if params.get('source') and params.get('q'):
                page = max(1, int(params.get("page", "1")))
                search = source_results(suwayomi, params["source"], params["q"], page)
                rows = [link(m["title"], "/chapters", id=m["id"]) for m in search["mangas"]]
                if search.get("hasNextPage"):
                    rows.append(link("Page suivante", "/suwayomi", source=params["source"], q=params["q"], page=page+1))
                return render(_l('Résultats Suwayomi'), listing(rows))
            sources = suwayomi_sources(suwayomi)
            options = "".join(f'<option value="{esc(s["id"])}">{esc(s["name"])} · {esc(s["lang"])}</option>' for s in sources)
            return render(_l('Découverte Suwayomi'), f"""{_l('<form><label>Source <select name="source"><option value="grouped-fr">Recherche groupée · sources françaises</option>')}{options}{_l('</select></label><label>Titre <input name="q" required></label><button>Rechercher</button></form>')}""")
        if path == "/chapters":
            result = graph(suwayomi, """mutation Chapters($id:Int!){
                fetchChapters(input:{mangaId:$id}){chapters{id name chapterNumber}}
            }""", {"id": int(params["id"])})
            rows = [link(ch["name"], "/read-suwayomi", id=ch["id"]) + " · " +
                    link("Webtoon", "/read-suwayomi", id=ch["id"], vertical="1")
                    for ch in result["fetchChapters"]["chapters"]]
            return render(_l('Chapitres Suwayomi'), listing(rows))
        if path == "/read-suwayomi":
            data = graph(suwayomi, """mutation Pages($id:Int!){
                fetchChapterPages(input:{chapterId:$id}){chapter{name} pages}
            }""", {"id": int(params["id"])})["fetchChapterPages"]
            token = secrets.token_urlsafe(18)
            with PAGE_LOCK:
                if len(PAGES) >= 32:
                    PAGES.pop(next(iter(PAGES)))
                PAGES[token] = (suwayomi.get("url"), data["pages"])
            urls = ["/image-suwayomi?" + urlencode({"token": token, "page": i})
                    for i in range(len(data["pages"]))]
            return reader(data["chapter"]["name"], urls, params.get("vertical") == "1")
        if path == "/image-suwayomi":
            page = int(params["page"])
            with PAGE_LOCK:
                origin, pages = PAGES[params["token"]]
                if origin != suwayomi.get("url") or not 0 <= page < len(pages):
                    raise ValueError(_l('Cette session de lecture a expiré.'))
                url = pages[page]
            return request(suwayomi, url, image=True)
        raise ValueError("Page inconnue.")


def upload_jellyfin_image(service, item, token, media, image):
    target = service['url'].rstrip('/')+'/Items/'+identifier(item)+'/Images/Primary'
    req = Request(target, data=base64.b64encode(image), method='POST', headers={'Authorization':'MediaBrowser Token="'+token+'"','Content-Type':media})
    with CLIENT.open(req, timeout=30) as response:
        response.read()


def upload_komga_series_image(service, series, media, image):
    boundary = 'YomiNexus' + uuid.uuid4().hex
    extension = {'image/png':'png','image/webp':'webp','image/jpeg':'jpg','image/avif':'avif','image/gif':'gif'}.get(media)
    if not extension:
        raise ValueError(_l('Format de jaquette non pris en charge.'))
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="series.{extension}"\r\nContent-Type: {media}\r\n\r\n').encode() + image + f'\r\n--{boundary}--\r\n'.encode()
    headers = {'Content-Type':'multipart/form-data; boundary='+boundary}
    if service.get('mode')=='key':
        headers['X-API-Key'] = service['secret']
    elif service.get('mode')=='basic':
        headers['Authorization'] = 'Basic '+base64.b64encode((service.get('user','')+':'+service.get('secret','')).encode()).decode()
    target = service['url'].rstrip('/')+'/api/v1/series/'+identifier(series)+'/thumbnails?selected=true'
    with CLIENT.open(Request(target,data=body,headers=headers,method='POST'),timeout=30) as response:
        response.read(65536)


def ensure_series_artwork(settings, manga_id, series):
    """Ensure dedicated series images via supported APIs, independently of tome covers."""
    cfg = settings['assembly']
    kg = settings['komga']
    data = request(kg,'api/v1/series?'+urlencode({'search':series,'size':100}))
    expected = cfg.get('komga_root','/books').rstrip('/')+'/'+series
    matches = [item for item in data.get('content',[]) if item.get('libraryId')==cfg['komga_library'] and item.get('url','').rstrip('/')==expected]
    if len(matches)!=1:
        return (False, _l('En attente de l’indexation de la série Komga.'))
    key = matches[0]['id']
    thumbnails = request(kg,'api/v1/series/'+key+'/thumbnails')
    dedicated = any(row.get('selected') and row.get('type')!='GENERATED' for row in thumbnails)
    if dedicated:
        media,image = request(kg,'api/v1/series/'+key+'/thumbnail',image=True)
        origin = _l('Illustration de série conservée depuis Komga.')
    else:
        media,image = suwayomi_cover(settings['suwayomi'],manga_id)
        upload_komga_series_image(kg,key,media,image)
        origin = _l('Illustration du manga récupérée depuis Suwayomi.')
    jf = settings['jellyfin']
    token = jf['secret']
    expected = cfg.get('jellyfin_root','/media').rstrip('/')+'/'+series
    data = request(jf,'Items?'+urlencode({'ParentId':cfg['jellyfin_library'],'Recursive':'true','IncludeItemTypes':'Folder','Fields':'Path','Limit':1000}),jellyfin_token=token)
    matches = [item for item in data.get('Items',[]) if item.get('Path','').rstrip('/')==expected]
    if len(matches)!=1:
        return (False, origin + _l(' En attente de l’indexation de la série Jellyfin.'))
    item = matches[0]
    if not item.get('ImageTags',{}).get('Primary'):
        upload_jellyfin_image(jf,item['Id'],token,media,image)
    return (True, origin + _l(' Illustration principale présente dans Jellyfin.'))


def sync_series_artwork(settings):
    if not os.environ.get('MANGA_PUBLICATION_ROOT') or not all(settings.get('assembly',{}).get(key) for key in ('komga_library','jellyfin_library')):
        return
    signature = hashlib.sha256(json.dumps([settings.get(name,{}) for name in ('suwayomi','komga','jellyfin','assembly')],sort_keys=True).encode()).hexdigest()
    with database() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS mm_series_artwork(target TEXT NOT NULL,series TEXT NOT NULL,
            done INTEGER NOT NULL,detail TEXT NOT NULL,checked TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(target,series))''')
        rows = db.execute("""SELECT id,title,source_name,edition,manga_id FROM mm_requests WHERE server=?
            AND kind IN ('manga','complement') AND state='downloaded' AND approval IN ('automatic','manual') ORDER BY id""",
            (settings['suwayomi']['url'],)).fetchall()
        recent = {row[0] for row in db.execute("""SELECT series FROM mm_series_artwork WHERE target=? AND
            ((done=1 AND checked>datetime('now','-1 day')) OR (done=0 AND checked>datetime('now','-1 minute')))""",(signature,))}
    tried = 0
    for card in volume_workflow.series_cards(rows,database):
        series = card['title']
        if series in recent:
            continue
        try:
            done,detail = ensure_series_artwork(settings,card['manga_id'],series)
        except (OSError,ValueError,KeyError,TypeError):
            done,detail = (False, _l('Illustration de série à vérifier ; nouvelle tentative automatique.'))
        with database() as db:
            db.execute('INSERT OR REPLACE INTO mm_series_artwork(target,series,done,detail) VALUES(?,?,?,?)',
                       (signature,series,int(done),detail))
        tried += 1
        if tried>=3:
            break


def safe_diagnostic(settings, health):
    """Whitelist diagnostic fields: never export configuration or raw exceptions."""
    return {'service': 'yominexus', 'version': admin_ui.VERSION, 'protocol': 1, 'connector': _l('Non vérifié dans les clients Jellyfin'), 'installation_complete': bool(settings.get('setup_completed')), 'features': {'jellyfin': bool(settings.get('bridge')), 'requests': bool(settings.get('requests'))}, 'services': {name: {'configured': bool(settings.get(name, {}).get('url')), 'state': health.get(name, {}).get('state') if health.get(name, {}).get('state') in {'up', 'down', 'missing'} else 'unknown'} for name in SERVICES}}


def updated_admin_access(access, form):
    current = form.get('current_password', '')
    if not verify_admin_access(access, access.get('username', ''), current):
        raise ValueError(_l('Mot de passe actuel incorrect.'))
    password = form.get('password', '')
    confirmation = form.get('confirmation', '')
    if not password and confirmation:
        raise ValueError(_l('Renseignez le nouveau mot de passe avant sa confirmation.'))
    return create_admin_access(form.get('username', ''), password or current, confirmation if password else current)


def create_admin_access(username, password, confirmation):
    username = username.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.@-]{3,64}", username):
        raise ValueError(_l('Identifiant : 3 à 64 lettres, chiffres ou caractères . _ @ -.'))
    if len(password) < 16 or len(password) > 256:
        raise ValueError(_l('Choisissez un mot de passe de 16 à 256 caractères.'))
    if password != confirmation:
        raise ValueError(_l('Les mots de passe ne correspondent pas.'))
    salt = secrets.token_bytes(32)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600000)
    return {"username": username, "salt": salt.hex(), "digest": digest.hex()}


def verify_admin_access(access, username, password):
    if len(password) > 256:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(access["salt"]), 600000)
    return hmac.compare_digest(username.encode(), access["username"].encode()) and hmac.compare_digest(digest.hex(), access["digest"])


def main():
    os.umask(0o077)
    password_file = Path(os.environ.get("MANGA_ADMIN_PASSWORD_FILE", "/run/secrets/admin_password"))
    password = password_file.read_text().strip() if password_file.exists() else ''
    if not load().get('admin_access') and len(password) < 16:
        raise SystemExit(_l('Le fichier du mot de passe doit contenir au moins 16 caractères.'))
    with database():
        pass
    server = ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), App)
    server.admin_password = password
    stop = threading.Event()
    def verify_publications():
        while not stop.wait(10):
            try:
                settings = load()
                if settings.get('requests') and settings.get('suwayomi', {}).get('url'):
                    publication_status.refresh(requests_manager(settings))
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
                continue

    threading.Thread(target=verify_publications, name='publication-status', daemon=True).start()

    def follow_downloads():
        while not stop.wait(15):
            try:
                settings = load()
                i18n.CURRENT.set(i18n.language(settings))
                if settings.get('requests') and settings.get('suwayomi', {}).get('url'):
                    manager = requests_manager(settings)
                    manager.tick_downloads(REQUEST_ADMIN)
                    try:
                        manager.publish_downloads()
                    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
                        pass  # A publication configuration error must not stop tome jobs.
                    try:
                        update_chapter_gallery(settings)
                    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
                        pass
                if settings.get('requests') and settings.get('suwayomi', {}).get('url'):
                    series_ui.tick_assembly(settings, requests_manager(settings), graph)
                tome_jobs.tick(settings,database,graph,request,upload_jellyfin_image)
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
                continue
    threading.Thread(target=follow_downloads, name='download-progress', daemon=True).start()
    def follow_artwork():
        while not stop.wait(20):
            try:
                settings = load()
                with i18n.using(i18n.language(settings)):
                    sync_series_artwork(settings)
            except (OSError,ValueError,KeyError,TypeError,sqlite3.Error):
                continue
    threading.Thread(target=follow_artwork, name='series-artwork', daemon=True).start()
    def follow_series():
        while not stop.wait(30):
            try:
                settings = load()
                if settings.get('requests') and settings.get('suwayomi',{}).get('url'):
                    with i18n.using(i18n.language(settings)):
                        requests_manager(settings).tick_watches(REQUEST_ADMIN)
            except (OSError,ValueError,KeyError,TypeError,sqlite3.Error):
                continue
    threading.Thread(target=follow_series, name='series-following', daemon=True).start()
    try:
        server.serve_forever()
    finally:
        stop.set()


if __name__ == "__main__":
    main()
