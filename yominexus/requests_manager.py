"""Request workflow. Remote downloads only happen after a recorded decision."""
from i18n import literal as _l
from functools import lru_cache
import hashlib
import json
import os
import re
from yn_runtime.chapter_selection import catalogue_number, preferred_chapter_ids
import sqlite3
import threading
import unicodedata
import time
from decimal import Decimal, InvalidOperation
from zipfile import BadZipFile, ZipFile
from xml.etree import ElementTree
from pathlib import Path
from contextlib import contextmanager, closing
from urllib.parse import urlencode
import chapter_retirement
import publication_status


LOCK = threading.RLock()
LABELS = {
    "pending": "En attente de validation", "approved": "Validée · en attente d’envoi",
    "queued": "Transmise à Suwayomi", "downloaded": "Téléchargement terminé",
    "partial": "Téléchargement partiel", "unconfirmed": "Envoi à vérifier",
    "rejected": "Refusée", "withdrawn": "Sans demandeur",
}
class ModuleAccessDenied(PermissionError):
    pass


class NoChaptersAvailable(ValueError):
    """The provider returned an explicit empty chapter list, not a network error."""
    pass


def module_allowed(settings, account):
    policy = account.get("Policy", {})
    access = settings.get("module_access", {})
    return not policy.get("IsDisabled") and (
        policy.get("IsAdministrator") is True
        or access.get("allUsers", True)
        or account["Id"] in access.get("users", [])
    )


def source_allowed(settings, account, source_id):
    access = settings.get("module_access", {})
    return (account.get("Policy", {}).get("IsAdministrator") is True
            or access.get("allSources", True)
            or str(source_id) in access.get("sources", []))


REQUEST_ADMIN = {"Id": "manga-manager-admin", "Name": "Administration YomiNexus",
                 "Policy": {"IsAdministrator": True}}


def quota_exempt(account, policy):
    return (policy.get("adminQuotaExempt") is True
            and account.get("Policy", {}).get("IsAdministrator") is True)


DEFAULT_POLICY = {"adminQuotaExempt": False, "automatic": False, "paused": False, "allUsers": False, "allSources": False, "users": [],
                  "kinds": ["manga", "webtoon"], "sources": [], "languages": ["fr", "fr-fr"],
                  "maxChapters": 50, "dailyQuota": 5, "version": 1}


def positive(value):
    if type(value) is not int or not 1 <= value <= 2147483647:
        raise ValueError(_l('Identifiant invalide.'))
    return value


def chapter_file_number(filename):
    match = re.fullmatch(r'(?:Chapitre|Chapter|Ch\.)\s+(\d+(?:[.,]\d+)?)(?:(?:\s+-\s+.+)|(?:\s+Ch\.\s*(\d+(?:[.,]\d+)?)(?:\s+-\s+.+)?))?\.cbz', filename, re.IGNORECASE)
    if not match:
        return None
    number = Decimal(match[1].replace(',', '.'))
    return number if not match[2] or Decimal(match[2].replace(',', '.')) == number else None


def native_volume_number(title):
    match = re.fullmatch(r'(?:vol(?:ume)?\.?|tome)\s*(\d{1,4})(?:\.cbz)?', title, re.IGNORECASE)
    return int(match[1]) if match and int(match[1]) > 0 else None


def filesystem_title(title):
    title = unicodedata.normalize('NFC', title)
    return re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', '_', title).strip(' .')


def reading_series_name(title):
    # Preserve existing Linux paths for punctuation that does not change directories.
    if title and title not in {'.', '..'} and not re.search(r'[/\\\x00-\x1f\x7f]', title):
        return title
    name = filesystem_title(title)
    if not name or name in {'.', '..'}:
        raise ValueError(_l('Nom de série incompatible avec le dossier de lecture.'))
    return name


def downloaded_series_folder(root, provider, title):
    clean_title = filesystem_title(title)
    if any(not part or Path(part).name != part or part in {'.', '..'} for part in (provider, clean_title)):
        raise ValueError(_l('Nom de série ou de fournisseur incompatible.'))
    names = {clean_title}
    if Path(title).name == title and title not in {'.', '..'}:
        names.add(title)
    keys = {unicodedata.normalize('NFC', name).casefold() for name in names}
    paths = set()
    for label in (provider, provider + ' (FR)', provider + ' (EN)', provider + ' (ALL)'):
        folder = root / label
        if not folder.is_dir() or folder.is_symlink():
            continue
        for path in folder.iterdir():
            if (unicodedata.normalize('NFC', path.name).casefold() in keys and path.is_dir()
                    and not path.is_symlink() and path.resolve().is_relative_to(root)):
                paths.add(path)
    if len(paths) != 1:
        raise ValueError(_l('Dossier fournisseur absent ou ambigu.'))
    return paths.pop()


def archive_comicinfo(archive):
    info = archive.getinfo('ComicInfo.xml')
    if info.file_size <= 128 * 1024:
        data = archive.read(info)
        if b'<!DOCTYPE' not in data.upper() and b'<!ENTITY' not in data.upper():
            return ElementTree.fromstring(data)
    return None


def chapter_archive_index(folder):
    by_url, by_number = {}, {}
    for path in folder.glob('*.cbz'):
        if path.is_symlink():
            continue
        url = ''
        try:
            with ZipFile(path) as archive:
                metadata = archive_comicinfo(archive)
                if metadata is not None:
                    url = (metadata.findtext('Web') or '').strip().rstrip('/')
        except (OSError, BadZipFile, KeyError, ElementTree.ParseError, RuntimeError, NotImplementedError):
            pass
        if url:
            by_url.setdefault(url, []).append(path)
        number = chapter_file_number(path.name)
        if number is not None:
            by_number.setdefault(number, []).append((path, url))
    return by_url, by_number


def chapter_archive_matches(index, chapter, known_urls):
    by_url, by_number = index
    url = (chapter.get('realUrl') or '').strip().rstrip('/')
    if url and url in by_url:
        return by_url[url]
    try:
        number = Decimal(str(chapter['chapterNumber']).replace(',', '.'))
    except InvalidOperation:
        return []
    return [path for path, web in by_number.get(number, []) if not web or web == url or web not in known_urls] if number.is_finite() else []


def series_target(database, item):
    with closing(database()) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_series_targets'").fetchone():
            row = db.execute('SELECT series FROM mm_series_targets WHERE request_id=?', (item['id'],)).fetchone()
            if row:
                return row[0]
    return reading_series_name(item['title'])


def renamed_series_target(db, server, manga_id, info, edition):
    """Keep the original shelf only for an unambiguous rename on the same source."""
    rows = db.execute("""SELECT r.title,t.series FROM mm_requests r
        LEFT JOIN mm_series_targets t ON t.request_id=r.id
        WHERE r.server=? AND r.manga_id=? AND r.source_id=? AND r.language=?
        AND r.edition=? AND r.kind='manga' AND r.state='downloaded'
        AND r.approval IN ('manual','automatic')""",
        (server,manga_id,info['sourceId'],info['language'],edition))
    targets = {target or reading_series_name(title) for title, target in rows}
    if len(targets) == 1:
        target = targets.pop()
        if re.sub(r'\s+scan\s+vf$', '', info['title'], flags=re.I).casefold() == target.casefold():
            return target


def related_series_requests(database, item):
    """Approved requests sharing an explicit reading destination on this server."""
    target = series_target(database, item)
    with closing(database()) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""SELECT * FROM mm_requests WHERE server=?
            AND kind IN ('manga','complement') AND approval IN ('automatic','manual')
            AND state NOT IN ('rejected','withdrawn')""", (item.get('server', ''),)).fetchall()
    return [item] + [dict(row) for row in rows if row['id'] != item['id']
                    and series_target(database, dict(row)) == target]


def registered_chapters(database, item):
    if not database:
        return []
    target = series_target(database, item)
    with closing(database()) as db:
        db.row_factory = sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_chapter_files'").fetchone():
            return []
        return [dict(row) for row in db.execute('SELECT * FROM mm_chapter_files WHERE server=? AND series=?', (item['server'],target))
                if native_volume_number(row['file']) is None]


def registered_scan_folder(root, row, records):
    """Resolve a renamed folder only with a live link from this provider."""
    folder = downloaded_series_folder(root, row['source_name'], row['title'] + ' Scan VF')
    reading = Path(os.environ.get('MANGA_ASSEMBLY_OUTPUT','/assembled')).resolve()
    for r in records:
        if (r['manga_id'] != row['manga_id'] or r['retired'] or r['source'] != row['source_name']
                or r['folder'] != str(folder.relative_to(root))):
            continue
        source = folder / r['file']
        link = reading / r['series'] / r['link_name']
        if (source.resolve().parent == folder and link.resolve().is_relative_to(reading)
                and not source.is_symlink() and not link.is_symlink()
                and source.is_file() and link.is_file() and link.samefile(source)):
            return folder
    raise ValueError(_l('Dossier fournisseur absent ou ambigu.'))


def verified_volume_units(database, item):
    """Explicit mappings confirmed against the original archive and its edition."""
    with closing(database()) as db:
        db.row_factory = sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_verified_volume_units'").fetchone():
            return {}
        return {row['chapter_id']: dict(row) for row in db.execute(
            'SELECT * FROM mm_verified_volume_units WHERE server=? AND manga_id=?',
            (dict(item).get('server', ''), item['manga_id']))}


def native_volumes(database, item):
    sources, reading = chapter_retirement.roots()
    destination = reading / series_target(database, item)
    if not destination.is_dir() or destination.is_symlink() or destination.parent != reading:
        return []
    originals = []
    verified = {}
    for row in related_series_requests(database, item):
        if row.get('approval') not in {'manual', 'automatic'}:
            continue
        try:
            folder = downloaded_series_folder(sources, row['source_name'], row['title'])
            originals.append(folder)
            for unit in verified_volume_units(database, row).values():
                if Path(unit['filename']).name == unit['filename']:
                    verified.setdefault(unit['volume'], []).append(folder / unit['filename'])
        except ValueError:
            continue
    volumes = set()
    for path in destination.glob('*.cbz'):
        volume = native_volume_number(path.name)
        if volume is None or path.is_symlink():
            continue
        candidates = [folder / path.name for folder in originals]
        if path.name in {f'Tome {volume}.cbz', f'Volume {volume}.cbz'}:
            candidates.extend(verified.get(volume, []))
        for source in candidates:
            try:
                if not source.is_symlink() and source.is_file() and path.samefile(source):
                    volumes.add(volume)
                    break
            except OSError:
                continue
    return sorted(volumes)


def chapter_coverage(database, item):
    return chapter_retirement.coverage(database, item.get('server', ''), series_target(database, item))

def chapter_state(coverage, chapter):
    return coverage.get(catalogue_number(chapter), (None, None))

def chapter_availability(database, item, coverage, catalogue):
    """For retired chapters, an old Suwayomi download flag is not proof of a file."""
    local = set()
    if any(status == 'missing' for status, _ in coverage.values()):
        root, _ = chapter_retirement.roots()
        for unit in registered_chapters(database, item):
            try:
                path = chapter_retirement.inside(root, Path(unit['folder']) / unit['file'])
                chapter_retirement.file_signature(path)
            except (OSError, ValueError):
                continue
            local.add(Decimal(unit['number']))
    if item.get('server') and item.get('manga_id') and any(not c.get('isDownloaded') for c in catalogue):
        root, reading = chapter_retirement.roots()
        for r in registered_chapters(database, item):
            if r['manga_id'] == item['manga_id'] or r['retired']:
                continue
            try:
                source = chapter_retirement.inside(root, Path(r['folder']) / r['file'])
                link = chapter_retirement.inside(reading, Path(r['series']) / r['link_name'])
                if source.is_file() and link.samefile(source):
                    local.add(Decimal(r['number']))
            except (OSError, ValueError):
                continue
    available = {}
    for chapter in catalogue:
        status, _ = chapter_state(coverage, chapter)
        if status == 'missing':
            downloaded = catalogue_number(chapter) in local
        else:
            downloaded = status != 'unknown' and (chapter.get('isDownloaded') or status == 'available'
                                                   or catalogue_number(chapter) in local)
        available[chapter['id']] = bool(downloaded)
    return available


LONG_UNIT_PAGES = 120


def page_ratio(archive, pages, index):
    from io import BytesIO
    from PIL import Image
    # Pillow needs the whole WebP/AVIF container even for dimensions.
    with archive.open(pages[index]) as stream:
        header = stream.read(65536)
        if header[8:12] == b'WEBP' or header[4:8] == b'ftyp':
            if pages[index].file_size > 4 * 1024**2:
                return 0
            header += stream.read(4 * 1024**2 - len(header))
    with Image.open(BytesIO(header), formats=['JPEG','PNG','WEBP','AVIF']) as image:
        return image.width / max(image.height, 1)


def review_page_count(archive, pages):
    """Estimate only for the review gate. Never split, reorder or rewrite images."""
    count = len(pages)
    if count < 70 or count >= LONG_UNIT_PAGES:
        return count
    from PIL import Image
    try:
        if not 0.48 <= page_ratio(archive, pages, 0) <= 0.88:
            return count
        spreads = sum(1.05 <= page_ratio(archive, pages, i * (count - 1) // 10) <= 1.8 for i in range(1,10))
        if spreads >= 8:
            return count + (count - 1) * spreads // 9
    except (OSError, ValueError, Image.DecompressionBombError, SyntaxError):
        pass
    return count


def mixed_units(units):
    """Suggest a subset only. A page count never authorizes a native import."""
    long = sorted((n, pages) for n, pages in units if pages >= LONG_UNIT_PAGES)
    short = sorted((n, pages) for n, pages in units if 0 < pages < LONG_UNIT_PAGES)
    if not long or not short:
        return None
    numbers = [n for n, _ in long]
    tail = [n for n, _ in short]
    # Do not silently classify borderline, interleaved or discontinuous runs.
    if (numbers != list(range(numbers[0], numbers[0]+len(numbers))) or tail[0] <= numbers[-1]+1
            or max(p for _,p in short)*2 >= min(p for _,p in long)):
        return {'uncertain': True}
    return dict(first=numbers[0], last=numbers[-1], start=tail[0], end=tail[-1],
                count=len(numbers), rest=len(tail), minimum=min(p for _,p in long),
                maximum=max(p for _,p in short),
                token=hashlib.sha256(json.dumps(sorted(units)).encode()).hexdigest())


def manual_native_proposal(counts):
    """Allow explicit cover verification for one borderline book inside a run."""
    ordered = sorted(counts)
    short = [n for n, pages in ordered if pages < LONG_UNIT_PAGES]
    if (len(ordered) >= 5 and len(short) == 1 and 1 < short[0] < len(ordered)
            and [n for n, _ in ordered] == list(range(1, len(ordered)+1))
            and min(p for _, p in ordered) >= LONG_UNIT_PAGES * 0.9
            and max(p for _, p in ordered) <= 2 * min(p for _, p in ordered)):
        return None
    return mixed_units(counts)


def native_preview(database, row):
    return manual_native_proposal(registered_counts(database, row) or [])


@lru_cache(maxsize=4096)
def archive_count(path, size, modified, inode):
    with ZipFile(path) as archive:
        return review_page_count(archive, chapter_retirement.pages_of(archive))


def automatic_run(counts, previous):
    if not counts or len(counts) > 100 or len({n for n,_ in counts}) != len(counts):
        return False
    if any(n < 1 or n > 9999 or pages <= 0 for n,pages in counts):
        return False
    proposal = mixed_units(counts)
    if proposal and proposal.get('uncertain'):
        return False
    long = sorted((n,p) for n,p in counts if p >= LONG_UNIT_PAGES)
    if not long or (not previous and len(long) < 3):
        return False
    numbers = sorted(previous) + [n for n,_ in long]
    sizes = [p for _,p in long]
    return numbers == list(range(1,len(numbers)+1)) and max(sizes) <= 2 * min(sizes)


def registered_counts(database, row):
    root, _ = chapter_retirement.roots()
    scope = set(json.loads(row['scope']))
    units = []
    for record in registered_chapters(database, row):
        if record['manga_id'] != row['manga_id'] or record['chapter_id'] not in scope:
            continue
        path = root / record['folder'] / record['file']
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            return None
        try:
            number = Decimal(record['number'])
            if not number.is_finite() or number != int(number):
                return None
            stat = path.stat()
            units.append((int(number), archive_count(path, stat.st_size, stat.st_mtime_ns, stat.st_ino)))
        except (OSError, BadZipFile, InvalidOperation, ValueError):
            return None
    return units if len(units) == len(scope) else None


def attach_native_ids(book, row, chapter_id):
    """Attach the verified Suwayomi unit, never an inferred chapter range."""
    if book.get('LockData') or 'ProviderIds' in (book.get('LockedFields') or []):
        return False
    providers = book.get('ProviderIds') or {}
    current = {key.lower(): str(value) for key, value in providers.items()}
    new = dict(SuwayomiMangaId=str(row['manga_id']), YomiNexusServer=row['server'],
               YomiNexusChapters=json.dumps([chapter_id]))
    for key, value in new.items():
        for variant in (key, key.replace('YomiNexus', 'MangaManager')):
            if current.get(variant.lower(), value) != value:
                return False
    if all(key.lower() in current for key in new):
        return False
    book['ProviderIds'] = {**providers, **{k: v for k, v in new.items() if k.lower() not in current}}
    return True


class Manager:
    def __init__(self, database, settings, graph, request, compare=None):
        self.database, self.settings, self.graph, self.request = database, settings, graph, request
        self.service = settings.get("suwayomi", {})
        self.server = self.service.get("url", "")
        self.compare = compare
        self.initialize()

    @contextmanager
    def db(self):
        db = self.database()
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def initialize(self):
        # Schema setup is needed once, not for each read while another thread
        # holds the download lock during a provider request.
        with self.db() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_verified_volume_units'").fetchone():
                db.execute("""CREATE TABLE IF NOT EXISTS mm_verified_volume_units(
                    server TEXT NOT NULL, manga_id INTEGER NOT NULL, chapter_id INTEGER NOT NULL,
                    volume INTEGER NOT NULL CHECK(volume BETWEEN 1 AND 9999),
                    filename TEXT NOT NULL, sha256 TEXT NOT NULL,
                    PRIMARY KEY(server,manga_id,chapter_id))""")
            if db.execute("SELECT COUNT(*) FROM settings WHERE id IN ('mm_schema_following_v2','requests_v2_migrated')").fetchone()[0] == 2:
                return
        with LOCK, self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS mm_watch(request_id INTEGER PRIMARY KEY, server TEXT NOT NULL,
                    automatic INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL DEFAULT 0,
                    seen TEXT NOT NULL, checked REAL NOT NULL DEFAULT 0, detail TEXT NOT NULL DEFAULT '',
                    new_count INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS mm_watch_clock(server TEXT PRIMARY KEY, due REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS mm_queue_control(server TEXT PRIMARY KEY, paused INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS mm_series_control(server TEXT NOT NULL, manga_id INTEGER NOT NULL,
                    paused INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(server,manga_id));
                CREATE TABLE IF NOT EXISTS mm_watch_catalog(request_id INTEGER PRIMARY KEY,
                    source_status TEXT NOT NULL, known_count INTEGER NOT NULL, present_count INTEGER NOT NULL,
                    checked REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS mm_series_targets(request_id INTEGER PRIMARY KEY, series TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS mm_chapter_files(
                    server TEXT NOT NULL, series TEXT NOT NULL, number TEXT NOT NULL,
                    folder TEXT NOT NULL, file TEXT NOT NULL, link_name TEXT NOT NULL,
                    manga_id INTEGER NOT NULL, chapter_id INTEGER NOT NULL, source TEXT NOT NULL,
                    retired INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(server,series,number));
                CREATE TABLE IF NOT EXISTS mm_people(user_id TEXT PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS mm_requests(
                    id INTEGER PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, manga_id INTEGER NOT NULL,
                    kind TEXT NOT NULL, title TEXT NOT NULL, server TEXT NOT NULL, source_id TEXT NOT NULL,
                    source_name TEXT NOT NULL, language TEXT NOT NULL, scope TEXT NOT NULL,
                    edition TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
                    approval TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '',
                    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE IF NOT EXISTS mm_participants(
                    request_id INTEGER NOT NULL, user_id TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY(request_id,user_id));
                CREATE TABLE IF NOT EXISTS mm_events(id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL,
                    actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL,
                    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE IF NOT EXISTS mm_batches(id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL,
                    fingerprint TEXT UNIQUE NOT NULL, chapters TEXT NOT NULL, state TEXT NOT NULL,
                    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE IF NOT EXISTS mm_download_progress(request_id INTEGER PRIMARY KEY,
                    downloaded INTEGER NOT NULL, total INTEGER NOT NULL, checked TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE IF NOT EXISTS mm_transfer_status(request_id INTEGER PRIMARY KEY,
                    state TEXT NOT NULL, checked TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            """)
            if db.execute("SELECT 1 FROM settings WHERE id='requests_v2_migrated'").fetchone():
                db.execute("INSERT OR IGNORE INTO settings VALUES('mm_schema_following_v2','true')")
                return
            path = db.execute("PRAGMA database_list").fetchone()[2]
            if path:
                backup = Path(path + ".pre-requests-v2.sqlite")
                if not backup.exists():
                    with closing(sqlite3.connect(backup)) as saved:
                        db.backup(saved)
                    backup.chmod(0o600)
            for row in db.execute("SELECT * FROM requests").fetchall():
                key = self.fingerprint(row["manga_id"], row["kind"], [], "legacy")
                db.execute("INSERT OR IGNORE INTO mm_requests(fingerprint,manga_id,kind,title,server,\n                    source_id,source_name,language,scope,edition,reason) VALUES(?,?,?,?,?,'','','','[]','legacy',?)", (key, row['manga_id'], row['kind'], row['title'], self.server, _l('Demande historique : sélectionner les chapitres avant validation.')))
                group = db.execute("SELECT id FROM mm_requests WHERE fingerprint=?", (key,)).fetchone()[0]
                db.execute("UPDATE mm_requests SET created=MIN(created,?) WHERE id=?", (row["created"], group))
                db.execute("INSERT OR IGNORE INTO mm_participants(request_id,user_id,created) VALUES(?,?,?)",
                           (group, row["user_id"], row["created"]))
                old = db.execute("SELECT * FROM request_downloads WHERE manga_id=?", (row["manga_id"],)).fetchone()
                if old:
                    db.execute("UPDATE mm_requests SET state=?,approval='historique' WHERE id=?", (old["state"], group))
                    db.execute("INSERT OR IGNORE INTO mm_batches(request_id,fingerprint,chapters,state) VALUES(?,?,?,?)",
                               (group, "legacy:" + str(row["manga_id"]), old["chapters"], old["state"]))
            db.execute("INSERT INTO settings VALUES('requests_v2_migrated','true')")
            db.execute("INSERT OR IGNORE INTO settings VALUES('mm_schema_following_v2','true')")

    def fingerprint(self, manga, kind, chapters, edition):
        return hashlib.sha256(json.dumps([self.server, manga, kind, sorted(chapters), edition],
                                       ensure_ascii=False).encode()).hexdigest()

    def event(self, db, group, actor, action, detail=""):
        db.execute("INSERT INTO mm_events(request_id,actor,action,detail) VALUES(?,?,?,?)",
                   (group, actor, action, detail))

    def policy(self):
        with self.db() as db:
            row = db.execute("SELECT payload FROM settings WHERE id='requests_policy'").fetchone()
        import i18n
        defaults = {**DEFAULT_POLICY, 'languages': ['en', 'en-us', 'en-gb'] if self.settings.get('ui_language') == 'en' else ['fr', 'fr-fr']}
        return {**defaults, **(json.loads(row[0]) if row else {})}

    def preferences(self, account, values=None):
        key = 'preferences:' + hashlib.sha256((self.server + ':' + account['Id']).encode()).hexdigest()
        with self.db() as db:
            row = db.execute('SELECT payload FROM settings WHERE id=?', (key,)).fetchone()
            saved = json.loads(row[0]) if row else {}
            if values is not None:
                if not isinstance(values, dict) or values.get('kind') not in {'manga','webtoon'}:
                    raise ValueError(_l('Préférences invalides.'))
                saved = {'kind': values['kind'], 'source': str(values.get('source', ''))[:160]}
                db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', (key, json.dumps(saved)))
        return saved

    def search_badges(self, items):
        with self.db() as db:
            for item in items:
                rows = db.execute("""SELECT DISTINCT p.user_id,COALESCE(n.name,'Un utilisateur') name
                    FROM mm_requests r JOIN mm_participants p ON p.request_id=r.id
                    LEFT JOIN mm_people n ON n.user_id=p.user_id WHERE r.server=? AND r.manga_id=?
                    AND r.state NOT IN ('rejected','withdrawn')""", (self.server, item['id'])).fetchall()
                item['requestedLabel'] = _l('Déjà demandé par ') + ', '.join((r['name'] for r in rows)) if rows else ''
        return items

    def save_policy(self, body):
        policy = body.get("policy")
        if not isinstance(policy, dict):
            raise ValueError(_l('Règles invalides.'))
        clean = {}
        for key in ("allUsers", "allSources", "adminQuotaExempt"):
            value = policy.get(key, False)
            if type(value) is not bool:
                raise ValueError(_l('Choisissez les comptes et sources autorisés.'))
            clean[key] = value
        for key in ("automatic", "paused"):
            if type(policy.get(key)) is not bool:
                raise ValueError(_l('Choisis le mode de validation et la pause.'))
            clean[key] = policy[key]
        for key in ("users", "kinds", "sources", "languages"):
            values = policy.get(key)
            if not isinstance(values, list) or len(values) > 100 or any(
                    not isinstance(v, str) or not v.strip() or len(v) > 100 for v in values):
                raise ValueError(_l('Liste de règles invalide.'))
            clean[key] = sorted(set(v.strip() for v in values))
        if not set(clean["kinds"]) <= {"manga", "webtoon", "complement"}:
            raise ValueError(_l('Type de demande inconnu.'))
        for key, maximum in (("maxChapters", 50), ("dailyQuota", 100)):
            value = policy.get(key)
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError(_l('Les limites doivent être comprises entre 1 et ') + str(maximum) + '.')
            clean[key] = value
        with LOCK, self.db() as db:
            current = self.policy()
            if policy.get("version") != current["version"]:
                raise ValueError(_l('Les règles ont changé. Recharge-les avant d’enregistrer.'))
            clean["version"] = current["version"] + 1
            db.execute("INSERT OR REPLACE INTO settings VALUES('requests_policy',?)", (json.dumps(clean),))
        return clean

    def remember(self, account):
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO mm_people VALUES(?,?)",
                       (account["Id"], str(account.get("Name") or "Compte indisponible")[:200]))

    def update_names(self):
        # Account directory is queried only on the server using the configured key.
        jellyfin = self.settings.get("jellyfin", {})
        if jellyfin.get("mode") != "key" or not jellyfin.get("secret"):
            return
        try:
            people = self.request(jellyfin, "Users", jellyfin_token=jellyfin["secret"], timeout=2)
            with self.db() as db:
                db.execute("UPDATE mm_people SET name='Compte indisponible' WHERE user_id<>'manga-manager-admin'")
                for person in people:
                    db.execute("INSERT OR REPLACE INTO mm_people VALUES(?,?)",
                               (person["Id"], str(person.get("Name") or "Compte indisponible")[:200]))
        except (OSError, ValueError, KeyError, TypeError):
            pass  # Last known names remain usable during an upstream outage.

    def chapters(self, manga_id):
        data = self.graph(self.service, """mutation Chapters($id:Int!){fetchChapters(input:{mangaId:$id}){
            chapters{id name chapterNumber isDownloaded realUrl scanlator}}}""", {"id": positive(manga_id)})
        return data["fetchChapters"]["chapters"]

    def local_chapters(self, manga_id):
        data = self.graph(self.service, """query LocalChapters($id:Int!){manga(id:$id){
            chapters{nodes{id name chapterNumber isDownloaded realUrl scanlator}}}}""", {"id": positive(manga_id)})
        return data["manga"]["chapters"]["nodes"]

    def manga_for_account(self, manga_id, account=None):
        manga = self.graph(self.service, "query Title($id:Int!){manga(id:$id){id title sourceId}}",
                           {"id": positive(manga_id)})["manga"]
        if account is not None and not source_allowed(self.settings, account, manga["sourceId"]):
            raise ModuleAccessDenied(_l('Cette source Suwayomi est désactivée pour ce compte.'))
        return manga

    def inspect(self, manga_id, local=False, account=None):
        manga = self.manga_for_account(manga_id, account)
        sources = self.graph(self.service, "{sources {nodes {id name lang}}}")["sources"]["nodes"]
        source = next((s for s in sources if str(s["id"]) == str(manga["sourceId"])), {})
        chapters = self.local_chapters(manga_id) if local else []
        if not chapters:
            try:
                chapters = self.chapters(manga_id)
            except NoChaptersAvailable:
                chapters = []
            except (OSError, ValueError) as error:
                raise ValueError(f"{_l('Œuvre trouvée : ')}{manga['title']} · {source.get('name', _l('Source inconnue'))} ({source.get('lang', '')}{_l('). Chargement des chapitres impossible ; réessayez cette source ou choisissez un autre fournisseur.')}") from error
        return {'id': manga_id, 'title': manga['title'], 'sourceId': str(manga['sourceId']), 'source': source.get('name', _l('Source inconnue')), 'language': source.get('lang', ''), 'chapters': chapters}

    def accessible(self, group, account):
        with self.db() as db:
            item = db.execute("SELECT * FROM mm_requests WHERE id=? AND server=?", (positive(group), self.server)).fetchone()
            own = db.execute("SELECT 1 FROM mm_participants WHERE request_id=? AND user_id=?", (group, account["Id"])).fetchone()
        if not item or not (own or account.get("Policy", {}).get("IsAdministrator") is True):
            raise PermissionError
        return dict(item)

    def list(self, account, manage=False, offset=0, state="", query="", person=""):
        if manage and account.get("Policy", {}).get("IsAdministrator") is not True:
            raise PermissionError
        if type(offset) is not int or not 0 <= offset <= 100000:
            raise ValueError("Page invalide.")
        self.update_names()
        where, args = ["r.server=?"], [self.server]
        if not manage:
            where.append("EXISTS(SELECT 1 FROM mm_participants p WHERE p.request_id=r.id AND p.user_id=?)")
            args.append(account["Id"])
        if state:
            if state == 'blocked':
                where.append("EXISTS(SELECT 1 FROM mm_transfer_status t WHERE t.request_id=r.id AND t.state IN ('error','absent','paused')) AND r.state IN ('queued','partial','unconfirmed')")
            elif state not in LABELS:
                raise ValueError(_l('État invalide.'))
            else:
                where.append("r.state=?"); args.append(state)
        if query:
            where.append("r.title LIKE ?"); args.append("%" + str(query)[:100] + "%")
        if person:
            where.append("EXISTS(SELECT 1 FROM mm_participants p LEFT JOIN mm_people n USING(user_id) "
                         "WHERE p.request_id=r.id AND n.name LIKE ?)")
            args.append("%" + str(person)[:100] + "%")
        with self.db() as db:
            clause = " AND ".join(where)
            total = db.execute("SELECT COUNT(*) FROM mm_requests r WHERE " + clause, args).fetchone()[0]
            rows = db.execute("SELECT r.* FROM mm_requests r WHERE " + clause + " ORDER BY r.id DESC LIMIT 30 OFFSET ?",
                              [*args, offset]).fetchall()
            items = []
            for row in rows:
                item = dict(row)
                people = db.execute("""SELECT p.user_id,p.created,COALESCE(n.name,'Compte indisponible') name
                    FROM mm_participants p LEFT JOIN mm_people n USING(user_id) WHERE request_id=? ORDER BY p.created""",
                    (item["id"],)).fetchall()
                item["participants"] = [{"name": p["name"], "created": p["created"], "you": p["user_id"] == account["Id"]} for p in people]
                item["count"] = len(people)
                item["status"] = publication_status.status(self, item)
                item["chapterCount"] = len(json.loads(item.pop("scope")))
                progress = db.execute("SELECT downloaded,total,checked FROM mm_download_progress WHERE request_id=?", (item["id"],)).fetchone()
                item["progress"] = dict(progress) if progress else None
                transfer = db.execute('SELECT state,checked FROM mm_transfer_status WHERE request_id=?', (item['id'],)).fetchone()
                item['transfer'] = dict(transfer) if transfer else None
                if transfer and transfer['state'] == 'error':
                    item['transfer']['detail'] = (_l('Suwayomi signale un échec. La cause du fournisseur n’est pas exposée par cette API ; consultez les journaux Suwayomi avant une relance manuelle. Aucun assemblage ne peut compenser une archive absente.'))
                elif transfer and transfer['state'] == 'absent':
                    item['transfer']['detail'] = _l('Archives encore manquantes et demande absente de la file Suwayomi ; vérifiez la source avant de réessayer.')
                labels = {'downloading': _l('En téléchargement'), 'queued': _l('Dans la file Suwayomi'), 'paused': _l('File Suwayomi arrêtée'), 'error': _l('Échec signalé par Suwayomi'), 'absent': _l('Téléchargement interrompu · absent de la file')}
                if item['state'] in {'queued','partial','unconfirmed'} and transfer:
                    item['status'] = labels.get(transfer['state'], item['status'])
                for key in ("fingerprint", "server", "source_id"):
                    item.pop(key, None)
                items.append(item)
        return {"items": items, "total": total, "offset": offset, "more": offset + len(items) < total,
                "preferences": self.preferences(account),
                "administrator": account.get("Policy", {}).get("IsAdministrator") is True}

    def daily_usage(self, actor=None):
        sql = """SELECT e.actor,COUNT(*) FROM mm_events e JOIN mm_requests r ON r.id=e.request_id
                 WHERE e.action='automatic' AND r.kind<>'webtoon'
                 AND e.created >= date('now') AND e.created < date('now','+1 day')"""
        if actor is not None:
            sql += " AND e.actor=?"
        with self.db() as db:
            return dict(db.execute(sql + " GROUP BY e.actor", () if actor is None else (actor,)))

    def eligibility(self, item, account, policy, count):
        if not policy["automatic"]:
            return _l('Validation manuelle activée.')
        if policy["paused"]:
            return _l('La file est en pause.')
        if not policy.get("allUsers") and account["Id"] not in policy["users"]:
            return _l('Ce compte n’est pas autorisé à la validation automatique.')
        if item["kind"] not in policy["kinds"]:
            if item["kind"] == "complement":
                return _l('Les chapitres manquants ne sont pas activés dans les règles de validation automatique.')
            return _l('Ce type de demande attend une validation manuelle.')
        if not policy.get("allSources") and item["source_id"] not in policy["sources"]:
            if not policy["sources"]:
                return _l('Aucune source sélectionnée pour la validation automatique.')
            return _l('Cette source n’est pas autorisée pour la validation automatique.')
        if item["language"] not in policy["languages"]:
            return _l('Cette langue attend une validation manuelle.')
        if item['kind'] == 'webtoon':
            return ""
        # maxChapters is a batch size, not a reason to reject an entire selection.
        if quota_exempt(account, policy):
            return ""
        daily = self.daily_usage(account["Id"]).get(account["Id"], 0)
        if daily >= policy["dailyQuota"]:
            return _l('Quota quotidien de validations automatiques atteint.')
        return ""

    def create(self, body, account):
        manga_id, kind = positive(body.get("id")), body.get("kind")
        if kind not in {"manga", "webtoon", "complement"}:
            raise ValueError(_l('Type de demande invalide.'))
        selected = body.get("chapters")
        if not isinstance(selected, list) or not 1 <= len(selected) <= 250 or len(set(selected)) != len(selected):
            raise ValueError(_l('Sélectionne entre 1 et 250 chapitres distincts.'))
        for chapter in selected:
            positive(chapter)
        edition = str(body.get("edition", "")).strip()[:160]
        if kind == "complement" and body.get("confirmed") is not True:
            raise ValueError(_l('Confirme l’édition et la numérotation du complément.'))
        if kind == "complement":
            if account.get("Policy", {}).get("IsAdministrator") is not True:
                raise PermissionError
            if not self.compare or not isinstance(body.get("series"), str):
                raise ValueError(_l('Compare d’abord la série Komga avec cette source.'))
            candidates = {c["id"] for c in self.compare(body["series"], manga_id)}
            if not set(selected) <= candidates:
                raise ValueError(_l('La comparaison a changé. Recommence l’aperçu des compléments.'))
        info = self.inspect(manga_id, account=account)
        target_series = reading_series_name(info['title'])
        if kind == 'complement' and self.settings.get('komga', {}).get('url') and self.settings.get('assembly', {}).get('komga_library'):
            from urllib.parse import unquote, urlsplit
            target = self.request(self.settings['komga'], 'api/v1/series/' + body['series'])
            cfg = self.settings.get('assembly', {})
            prefix = cfg.get('komga_root', '/books').rstrip('/') + '/'
            location = unquote(urlsplit(target.get('url', '')).path)
            if target.get('libraryId') != cfg.get('komga_library') or not location.startswith(prefix):
                raise ValueError(_l('La série choisie doit appartenir à la bibliothèque de mangas configurée.'))
            target_series = location[len(prefix):].rstrip('/')
            if not target_series or Path(target_series).name != target_series or target_series in {'.','..'}:
                raise ValueError(_l('Dossier de série invalide pour le complément.'))
        available = {c["id"] for c in info["chapters"]}
        if not set(selected) <= available:
            raise ValueError(_l('Des chapitres ne font plus partie de cette source. Recharge la fiche.'))
        if kind != 'webtoon':
            selected = preferred_chapter_ids(info['chapters'], selected)
        key = self.fingerprint(manga_id, kind, selected, edition)
        if kind == 'complement':
            key = hashlib.sha256((key + '\n' + target_series).encode()).hexdigest()
        with LOCK, self.db() as db:
            # Joining an exact existing request does not restart its job or decision.
            row = db.execute("SELECT id FROM mm_requests WHERE fingerprint=?", (key,)).fetchone()
            legacy_id = body.get("requestId")
            if legacy_id is not None:
                legacy = self.accessible(positive(legacy_id), account)
                if (legacy["scope"] != "[]" or legacy["state"] != "pending" or legacy["manga_id"] != manga_id
                        or legacy["kind"] != kind or (row and row[0] != legacy_id)):
                    raise ValueError(_l('Cette demande ne peut pas être reprise avec ce périmètre.'))
                group, fresh = legacy_id, True
                db.execute("""UPDATE mm_requests SET fingerprint=?,scope=?,source_id=?,source_name=?,language=?,
                    edition=?,reason='' WHERE id=?""", (key, json.dumps(sorted(selected)), info["sourceId"],
                    info["source"], info["language"], edition, group))
                self.event(db, group, account['Id'], 'selected', str(len(selected)) + _l(' chapitres sélectionnés'))
            elif row:
                group, fresh = row[0], False
            else:
                cur = db.execute("""INSERT INTO mm_requests(fingerprint,manga_id,kind,title,server,
                    source_id,source_name,language,scope,edition) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (key, manga_id, kind, info["title"], self.server, info["sourceId"], info["source"],
                     info["language"], json.dumps(sorted(selected)), edition))
                group, fresh = cur.lastrowid, True
            joined = db.execute("INSERT OR IGNORE INTO mm_participants(request_id,user_id) VALUES(?,?)", (group, account["Id"])).rowcount
            if joined:
                self.event(db, group, account["Id"], "created" if fresh else "joined")
            if kind == 'complement':
                db.execute('INSERT OR IGNORE INTO mm_series_targets(request_id,series) VALUES(?,?)', (group,target_series))
            elif fresh and kind == 'manga':
                previous = renamed_series_target(db, self.server, manga_id, info, edition)
                if previous and previous != target_series:
                    db.execute('INSERT OR IGNORE INTO mm_series_targets VALUES(?,?)', (group,previous))
        if fresh:
            with LOCK:
                item = self.accessible(group, account)
                policy = self.policy()
                reason = self.eligibility(item, account, policy, len(selected))
                with self.db() as db:
                    if not reason:
                        db.execute("UPDATE mm_requests SET state='approved',approval='automatic',reason=? WHERE id=?", (_l('Règle version ') + str(policy['version']), group))
                        self.event(db, group, account['Id'], 'automatic', _l('Règle version ') + str(policy['version']))
                    else:
                        db.execute("UPDATE mm_requests SET reason=? WHERE id=?", (reason, group))
                if not reason:
                    try:
                        self.submit(group, account)
                    except (OSError, ValueError) as error:
                        with self.db() as db:
                            db.execute("UPDATE mm_requests SET reason=? WHERE id=?", (str(error)[:500], group))
                            self.event(db, group, account['Id'], 'send_deferred', _l('Envoi différé ; vérifier la file avant relance.'))
        return {"requestId": group, "joined": bool(joined), "created": fresh}

    def submit(self, group, account):
        with LOCK:
            item = self.accessible(group, account)
            if self.series_paused(item['manga_id']):
                raise ValueError(_l('Les téléchargements de cette série sont en pause.'))
            if self.policy()["paused"]:
                raise ValueError(_l('La file est en pause.'))
            if item["state"] not in {"approved", "partial", "downloaded", "queued"}:
                raise ValueError(_l('Valide la demande avant de l’envoyer.'))
            scope = json.loads(item["scope"])
            if not scope:
                raise ValueError(_l('Demande historique : crée une nouvelle sélection explicite de chapitres.'))
            covered = chapter_coverage(self.database, item)
            catalogue = self.chapters(item["manga_id"])
            if any(c['id'] in scope and chapter_state(covered, c)[0] == 'unknown' for c in catalogue):
                raise ValueError(_l('Vérification des tomes indisponible ; relances suspendues.'))
            chapters = chapter_availability(self.database, item, covered, catalogue)
            if not set(scope) <= chapters.keys():
                raise ValueError(_l('La liste des chapitres de la source a changé. Vérifie la sélection.'))
            with self.db() as db:
                legacy = db.execute("SELECT state FROM request_downloads WHERE manga_id=?", (item["manga_id"],)).fetchone()
                if legacy and legacy[0] in {"unconfirmed", "queued"}:
                    raise ValueError(_l('Un ancien lot existe. Vérifie son état dans Suwayomi avant un nouvel envoi.'))
                # Reserve chapter IDs globally for this server, including overlapping requests.
                held = set()
                for batch in db.execute("""SELECT b.chapters,b.state FROM mm_batches b JOIN mm_requests r
                    ON r.id=b.request_id WHERE r.server=? AND r.manga_id=?""", (self.server, item["manga_id"])):
                    if batch["state"] in {"unconfirmed", "queued"}:
                        held.update(json.loads(batch["chapters"]))
                pending = [c for c in scope if not chapters[c] and c not in held]
                batch_ids = pending[:self.policy()["maxChapters"]]
                if not batch_ids:
                    state = "downloaded" if all(chapters[c] for c in scope) else "queued"
                    db.execute("UPDATE mm_requests SET state=? WHERE id=?", (state, group))
                    return
                key = hashlib.sha256(json.dumps([self.server, item["manga_id"], batch_ids]).encode()).hexdigest()
                exists = db.execute("SELECT state FROM mm_batches WHERE fingerprint=?", (key,)).fetchone()
                if exists and exists[0] != 'retryable':
                    raise ValueError(_l('Ce lot a déjà été envoyé. Vérifie son état avant de réessayer.'))
                if exists:
                    db.execute("UPDATE mm_batches SET state='unconfirmed' WHERE fingerprint=?", (key,))
                else:
                    db.execute("INSERT INTO mm_batches(request_id,fingerprint,chapters,state) VALUES(?,?,?,'unconfirmed')",
                               (group, key, json.dumps(batch_ids)))
                db.execute("UPDATE mm_requests SET state='unconfirmed' WHERE id=?", (group,))
                self.event(db, group, account['Id'], 'sending', str(len(batch_ids)) + _l(' chapitres'))
            try:
                self.graph(self.service, """mutation Download($ids:[Int!]!){enqueueChapterDownloads(input:{ids:$ids}){
                    downloadStatus{__typename}}}""", {"ids": batch_ids})
            except (OSError, ValueError, KeyError, TypeError):
                # Preserve the reservation: a timeout can occur after the enqueue succeeded.
                return
            with self.db() as db:
                db.execute("UPDATE mm_batches SET state='queued' WHERE fingerprint=?", (key,))
                db.execute("UPDATE mm_requests SET state='queued' WHERE id=?", (group,))
                self.event(db, group, account['Id'], 'queued', str(len(batch_ids)) + _l(' chapitres'))

    def refresh(self, group, account):
        with LOCK:
            item = self.accessible(group, account)
            scope = json.loads(item["scope"])
            covered = chapter_coverage(self.database, item)
            catalogue = self.local_chapters(item["manga_id"])
            if any(c['id'] in scope and chapter_state(covered, c)[0] == 'unknown' for c in catalogue):
                raise ValueError(_l('Vérification des tomes indisponible.'))
            chapters = chapter_availability(self.database, item, covered, catalogue)
            remote = self.download_status()
            with self.db() as db:
                batches = db.execute("SELECT * FROM mm_batches WHERE request_id=?", (group,)).fetchall()
                for batch in batches:
                    ids = json.loads(batch["chapters"])
                    if ids and all(chapters.get(c) for c in ids):
                        db.execute("UPDATE mm_batches SET state='downloaded' WHERE id=?", (batch["id"],))
                ids = scope or [c for b in batches for c in json.loads(b["chapters"])]
                downloaded = sum(bool(chapters.get(c)) for c in ids)
                state = "downloaded" if ids and downloaded == len(ids) else "partial" if downloaded else item["state"]
                if item["state"] not in {"pending", "rejected", "withdrawn"}:
                    db.execute("UPDATE mm_requests SET state=? WHERE id=?", (state, group))
                if state == 'downloaded' and item['state'] != 'downloaded':
                    # A failed attempt during transfer must not delay the completed download.
                    if db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_publication'").fetchone():
                        db.execute("DELETE FROM mm_publication WHERE request_id=? AND done=0", (group,))
                previous = db.execute('SELECT downloaded,total FROM mm_download_progress WHERE request_id=?', (group,)).fetchone()
                if previous is None or tuple(previous) != (downloaded, len(ids)):
                    self.event(db, group, account['Id'], 'checked', str(downloaded) + ' / ' + str(len(ids)) + _l(' téléchargés'))
                db.execute("INSERT OR REPLACE INTO mm_download_progress(request_id,downloaded,total) VALUES(?,?,?)", (group, downloaded, len(ids)))
                if remote is not None:
                    missing = {c for c in ids if not chapters.get(c)}
                    states = {q['state'] for q in remote.get('queue', []) if q.get('chapter', {}).get('id') in missing}
                    transfer = ('finished' if not missing else 'error' if 'ERROR' in states else
                                'downloading' if 'DOWNLOADING' in states else 'paused' if states and remote.get('state') == 'STOPPED' else
                                'queued' if states else 'absent')
                    db.execute('INSERT OR REPLACE INTO mm_transfer_status(request_id,state) VALUES(?,?)', (group, transfer))
                in_flight = any(b['state'] in {'queued','unconfirmed'} and not all(chapters.get(c) for c in json.loads(b['chapters'])) for b in batches)
            if item['approval'] in {'automatic', 'manual'} and ids and downloaded < len(ids) and not in_flight and not self.policy()['paused'] and not self.series_paused(item['manga_id']):
                self.submit(group, account)

    def series_paused(self, manga_id):
        with self.db() as db:
            row = db.execute('SELECT paused FROM mm_series_control WHERE server=? AND manga_id=?', (self.server, manga_id)).fetchone()
        return bool(row and row[0])

    def series_download_action(self, action, group, account):
        if account.get('Policy', {}).get('IsAdministrator') is not True:
            raise PermissionError
        with LOCK:
            item = self.accessible(positive(group), account)
            related = related_series_requests(self.database, item)
            mangas = {row['manga_id'] for row in related}
            if action == 'seriesPause':
                # Persist intent before contacting Suwayomi; background batches must stop too.
                with self.db() as db:
                    for manga in mangas:
                        db.execute('INSERT OR REPLACE INTO mm_series_control VALUES(?,?,1)', (self.server, manga))
                remote = self.download_status()
                if remote is None:
                    raise ValueError(_l('Pause enregistrée ; Suwayomi est inaccessible. Réessayez pour retirer les chapitres en cours.'))
                scopes = {c for row in related for c in json.loads(row['scope'])}
                ids = [q['chapter']['id'] for q in remote.get('queue', []) if q['chapter']['id'] in scopes]
                if ids:
                    self.graph(self.service, 'mutation PauseSeries($ids:[Int!]!){dequeueChapterDownloads(input:{ids:$ids}){__typename}}', {'ids': ids})
                return {'paused': True}
            if action == 'seriesResume':
                remote = self.download_status()
                if remote is None:
                    raise ValueError(_l('File Suwayomi non vérifiable. Réessayez plus tard.'))
                queued = {q['chapter']['id'] for q in remote.get('queue', [])}
                with self.db() as db:
                    for manga in mangas:
                        db.execute('INSERT OR REPLACE INTO mm_series_control VALUES(?,?,0)', (self.server, manga))
                    for row in related:
                        for batch in db.execute("SELECT id,chapters FROM mm_batches WHERE request_id=? AND state IN ('queued','unconfirmed')", (row['id'],)).fetchall():
                            if not queued.intersection(json.loads(batch['chapters'])):
                                db.execute("UPDATE mm_batches SET state='retryable' WHERE id=?", (batch['id'],))
                for row in related:
                    if row['approval'] in {'manual','automatic'} and row['state'] in {'approved','queued','partial','downloaded','unconfirmed'}:
                        if row['state'] == 'unconfirmed':
                            with self.db() as db:
                                db.execute("UPDATE mm_requests SET state='approved' WHERE id=?", (row['id'],))
                        self.submit(row['id'], account)
                return {'paused': False}
            if action == 'seriesRetry':
                if any(self.series_paused(manga) for manga in mangas):
                    raise ValueError(_l('Reprenez la série avant de relancer ses erreurs.'))
                remote = self.download_status()
                if remote is None:
                    raise ValueError(_l('File Suwayomi non vérifiable. Réessayez plus tard.'))
                for row in related:
                    if row['state'] in {'queued','partial','unconfirmed'}:
                        scope = set(json.loads(row['scope']))
                        entries = [q for q in remote.get('queue', []) if q['chapter']['id'] in scope]
                        errors = [q['chapter']['id'] for q in entries if q['state'] == 'ERROR']
                        if errors:
                            self.graph(self.service, 'mutation RetrySeriesRemove($ids:[Int!]!){dequeueChapterDownloads(input:{ids:$ids}){__typename}}', {'ids': errors})
                            self.graph(self.service, 'mutation RetrySeriesAdd($ids:[Int!]!){enqueueChapterDownloads(input:{ids:$ids}){__typename}}', {'ids': errors})
                        elif not entries:
                            self.retry(row['id'], account)
                return {'retried': True}
            raise ValueError(_l('Commande de téléchargement inconnue.'))

    def download_status(self):
        try:
            data = self.graph(self.service, '{downloadStatus{state queue{state chapter{id}}}}')
            return data.get('downloadStatus')
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def retry(self, group, account):
        with LOCK:
            item = self.accessible(group, account)
            if self.series_paused(item['manga_id']):
                raise ValueError(_l('Reprenez la série avant de relancer ses erreurs.'))
            remote = self.download_status()
            if remote is None:
                raise ValueError(_l('File Suwayomi non vérifiable. Réessayez plus tard.'))
            scope = set(json.loads(item['scope']))
            selected_queue = [q for q in remote.get('queue', []) if q.get('chapter', {}).get('id') in scope]
            if any(q['state'] != 'ERROR' for q in selected_queue):
                raise ValueError(_l('Des chapitres sont encore dans Suwayomi. Vérifiez sa file avant de relancer.'))
            if item['state'] not in {'queued','partial','unconfirmed'}:
                raise ValueError(_l('Cette demande ne nécessite pas de relance.'))
            if selected_queue:
                self.graph(self.service, 'mutation Retry($ids:[Int!]!){dequeueChapterDownloads(input:{ids:$ids}){__typename}}',
                           {'ids': [q['chapter']['id'] for q in selected_queue]})
                remote = self.download_status()
                if remote is None or any(q.get('chapter', {}).get('id') in scope for q in remote.get('queue', [])):
                    raise ValueError(_l('La file a changé. Vérifiez son état avant de relancer.'))
            with self.db() as db:
                db.execute("UPDATE mm_batches SET state='retryable' WHERE request_id=? AND state IN ('queued','unconfirmed')", (group,))
                db.execute("UPDATE mm_requests SET state='approved' WHERE id=?", (group,))
                self.event(db, group, account['Id'], 'retry', _l('Absence de la file vérifiée avant relance.'))
            self.submit(group, account)

    def publish_downloads(self):
        root_value = os.environ.get('MANGA_PUBLICATION_ROOT')
        if not root_value:
            return
        root = Path(root_value).resolve()
        sources, reading = (root / 'mangas', root / 'lecture')
        cfg = self.settings.get('assembly', {})
        if not sources.is_dir() or sources.is_symlink():
            raise ValueError(_l('Publication : dossier source mangas absent ou invalide.'))
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS mm_publication (request_id INTEGER PRIMARY KEY, done INTEGER NOT NULL, detail TEXT NOT NULL, checked TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)')
            rows = db.execute("""SELECT r.* FROM mm_requests r LEFT JOIN mm_publication p ON p.request_id=r.id
                WHERE r.server=? AND r.kind IN ('manga','complement','webtoon') AND r.state IN ('downloaded','partial','queued') AND r.approval IN ('automatic','manual')
                AND (p.request_id IS NULL OR (p.done=0 AND p.checked < datetime('now','-5 minutes')))
                ORDER BY r.id LIMIT 3""", (self.server,)).fetchall()
        for row in rows:
            try:
                failed = False
                volumes = {}
                if row['kind'] == 'webtoon':
                    self.publish_webtoon(row, sources, root / 'webtoons')
                else:
                    if not reading.is_dir() or reading.is_symlink() or not cfg.get('komga_library') or not cfg.get('jellyfin_library'):
                        raise ValueError(_l('Publication Manga : dossier ou bibliothèques non configurés.'))
                    provenance = {}
                    volumes = self.publish_manga(row, sources, reading, provenance)
                    self.request(self.settings['komga'], 'api/v1/libraries/'+cfg['komga_library']+'/scan', method='POST')
                jellyfin = self.settings['jellyfin']
                self.request(jellyfin, 'Library/Refresh', method='POST', jellyfin_token=jellyfin['secret'])
                if row['kind'] == 'webtoon':
                    # Refresh Jellyfin first so an unavailable optional Komga cannot block it.
                    komga = self.settings.get('komga', {})
                    with self.db() as db:
                        saved = db.execute("SELECT payload FROM settings WHERE id='webtoon'").fetchone()
                    library = json.loads(saved[0]) if saved else {}
                    library_id = library.get('id', '')
                    if (komga.get('url') and library.get('server') == komga['url']
                            and re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', library_id or '')):
                        self.request(komga, 'api/v1/libraries/' + library_id + '/scan', method='POST')
                titled = not volumes or self.title_imported_volumes(row, volumes, provenance)
                done = int(row['state'] == 'downloaded' and titled)
                detail = _l('Liens publiés · scans demandés') if titled else _l('Tomes publiés · titres en attente d’indexation Jellyfin')
            except (OSError, ValueError, KeyError, TypeError, BadZipFile) as error:
                failed = True
                done, detail = (0, str(error)[:250] if isinstance(error, ValueError) else _l('Publication ou scan à vérifier.'))
            with self.db() as db:
                db.execute('CREATE TABLE IF NOT EXISTS mm_publication_failures (request_id INTEGER PRIMARY KEY)')
                if failed:
                    db.execute('INSERT OR IGNORE INTO mm_publication_failures VALUES (?)', (row['id'],))
                else:
                    db.execute('DELETE FROM mm_publication_failures WHERE request_id=?', (row['id'],))
                db.execute('INSERT OR REPLACE INTO mm_publication(request_id,done,detail) VALUES (?,?,?)', (row['id'], done, detail))
                if done:
                    self.event(db, row['id'], 'yominexus', 'published', detail)

    def publish_webtoon(self, row, sources, webtoons):
        if not webtoons.is_dir() or webtoons.is_symlink():
            raise ValueError('Publication Webtoon : dossier webtoons absent ou invalide.')
        folder = downloaded_series_folder(sources, row['source_name'], row['title'])
        destination = webtoons / folder.name
        if destination.is_symlink():
            raise ValueError(_l('Publication Webtoon : dossier de série invalide.'))
        selected = set(json.loads(row['scope']))
        catalogue = self.local_chapters(row['manga_id'])
        episodes = [chapter for chapter in catalogue
                    if chapter['id'] in selected and chapter.get('isDownloaded') is True]
        if not episodes or (row['state'] == 'downloaded' and len(episodes) != len(selected)):
            raise ValueError(_l('Publication Webtoon : épisodes sélectionnés indisponibles.'))
        index = chapter_archive_index(folder)
        known_urls = {(chapter.get('realUrl') or '').strip().rstrip('/') for chapter in catalogue}
        pairs = []
        targets = set()
        for episode in episodes:
            matches = chapter_archive_matches(index, episode, known_urls)
            if len(matches) != 1:
                raise ValueError(f"{_l('Publication Webtoon : CBZ absent ou ambigu pour le chapitre ')}{episode['chapterNumber']}.")
            source = matches[0]
            target = destination / source.name
            if target in targets or target.is_symlink() or (target.exists() and not target.samefile(source)):
                raise ValueError(_l('Publication Webtoon : une autre archive porte déjà ce nom.'))
            targets.add(target)
            if target.exists():
                continue
            with ZipFile(source) as archive:
                entries = archive.infolist()
                if (not any(not entry.is_dir() and Path(entry.filename).suffix.lower() in
                            {'.jpg', '.jpeg', '.png', '.webp', '.avif', '.gif', '.bmp'} for entry in entries)
                        or sum(entry.file_size for entry in entries) > 2 * 1024**3
                        or archive.testzip() is not None):
                    raise ValueError('Publication Webtoon : archive CBZ invalide ou trop volumineuse.')
            pairs.append((source, target))
        if pairs:
            if not destination.exists():
                destination.mkdir(mode=0o755)
                destination.chmod(0o755)
            for source, target in pairs:
                os.link(source, target, follow_symlinks=False)

    def publish_manga(self, row, sources, reading, provenance=None):
        row = dict(row)
        title, provider = row['title'], row['source_name']
        try:
            folder = downloaded_series_folder(sources, provider, title)
        except ValueError:
            folder = registered_scan_folder(sources, row, registered_chapters(self.database, row))
        selected = set(json.loads(row['scope']))
        catalogue = self.local_chapters(row['manga_id'])
        chapters = {c['id']: c for c in catalogue if c['id'] in selected and c.get('isDownloaded') is True}
        if not chapters:
            available = chapter_availability(self.database, row, chapter_coverage(self.database, row), catalogue)
            if selected and all(available.get(cid) for cid in selected):
                return {}
            raise ValueError(_l('Publication : aucun chapitre sélectionné téléchargé dans Suwayomi.'))
        files = chapter_archive_index(folder)
        by_url, _ = files
        volume_files = {}
        for path in folder.glob('*.cbz'):
            volume = native_volume_number(path.name)
            if volume is not None and not path.is_symlink() and path.is_file():
                volume_files.setdefault(volume, []).append(path)
        archive_urls = {path: url for url, paths in by_url.items() for path in paths}
        known_urls = {(c.get('realUrl') or '').strip().rstrip('/') for c in catalogue}
        covered = set()
        retired_ids = set()
        with self.db() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_tome_jobs'").fetchone():
                for recipe, result, state in db.execute("SELECT recipe,result,state FROM mm_tome_jobs WHERE json_extract(recipe,'$.server')=? AND json_extract(recipe,'$.manga_id')=?", (row['server'],row['manga_id'])):
                    result = json.loads(result)
                    # A rejected build kept in quarantine no longer covers its inputs.
                    # Preserve its historical retirement journal without hiding the
                    # explicitly reclassified original volumes from publication.
                    if state == 'error' and result.get('content_review', {}).get('status') == 'quarantined':
                        continue
                    covered.update(result.get('withdrawal_manifest', []))
                    if state == 'done' and result.get('withdrawal_done'):
                        retired_ids.update(result.get('chapter_ids', []))
        pairs = []
        imported = {}
        verified = verified_volume_units(self.database, row)
        target_series = series_target(self.database, row)
        destination = reading / target_series
        if destination.parent != reading or target_series in {'.','..'}:
            raise ValueError(_l('Publication : dossier de série invalide.'))
        if destination.is_symlink():
            raise ValueError(_l('Publication : le dossier de lecture est un lien symbolique.'))
        records = {Decimal(record['number']):record for record in registered_chapters(self.database,row)}
        with self.db() as db:
            related = [dict(candidate) for candidate in db.execute("SELECT * FROM mm_requests WHERE server=? AND kind IN ('manga','complement') AND approval IN ('automatic','manual')", (row['server'],))]
        related = [candidate for candidate in related if series_target(self.database,candidate)==target_series]
        catalogues = {row['manga_id']:catalogue}
        for existing in destination.glob('*.cbz'):
            if not re.match(r'^(?:chapitre|chapter)\s+\d', existing.name, re.IGNORECASE):
                continue
            n = chapter_file_number(existing.name)
            record = records.get(n)
            if record:
                original = sources / record['folder'] / record['file']
                if not original.resolve().is_relative_to(sources.resolve()) or existing.name != record['link_name'] or existing.is_symlink() or original.is_symlink() or not original.is_file() or not existing.samefile(original):
                    raise ValueError(_l('Publication : la provenance d’un chapitre existant a changé.'))
                continue
            candidates = {}
            for candidate in related:
                try:
                    source_folder = downloaded_series_folder(sources,candidate['source_name'],candidate['title'])
                except ValueError:
                    continue
                original = source_folder / existing.name
                if not existing.is_symlink() and original.is_file() and not original.is_symlink() and existing.samefile(original):
                    candidates[str(original)] = (candidate,original)
            if n is None or len(candidates)!=1:
                raise ValueError(_l('Publication : provenance non vérifiée pour un chapitre existant.'))
            candidate, original = next(iter(candidates.values()))
            if candidate['manga_id'] not in catalogues:
                catalogues[candidate['manga_id']] = self.local_chapters(candidate['manga_id'])
            entries = [c for c in catalogues[candidate['manga_id']] if Decimal(str(c['chapterNumber']))==n and c.get('isDownloaded') is True]
            if len(entries)!=1:
                raise ValueError(_l('Publication : numéro ambigu dans les chapitres existants.'))
            records[n] = dict(server=row['server'],series=target_series,number=str(n.normalize()),folder=str(original.parent.relative_to(sources)),file=original.name,link_name=existing.name,manga_id=candidate['manga_id'],chapter_id=entries[0]['id'],source=candidate['source_name'],retired=0)
            self.record_chapter(records[n])
        # Suwayomi can still flag retired inputs as downloaded after assembly.
        retired = {r['chapter_id'] for r in records.values() if r['retired']
                   and r['manga_id'] == row['manga_id'] and r['file'] in covered}
        for cid in preferred_chapter_ids(catalogue, list(chapters)):
            chapter = chapters[cid]
            if chapter['id'] in retired_ids and chapter['id'] in retired:
                continue
            volume = native_volume_number(chapter.get('name') or '')
            if volume is None:
                matches = [path for path in chapter_archive_matches(files, chapter, known_urls)
                           if native_volume_number(path.name) is None]
            else:
                url = (chapter.get('realUrl') or '').strip().rstrip('/')
                named = volume_files.get(volume, [])
                matches = ([path for path in named if path in by_url[url]] if url in by_url
                           else [path for path in named if archive_urls.get(path) not in known_urls - {''}])
            if len(matches) != 1:
                raise ValueError(f"{_l('Publication : CBZ absent ou ambigu pour le chapitre ')}{chapter.get('chapterNumber')}.")
            source = matches[0]
            n = Decimal(str(chapter['chapterNumber']))
            if source.name in covered:
                continue
            unit = verified.get(chapter['id'])
            if volume is None and not unit:
                unit = self.identify_downloaded_volume(row, source)
            if volume is None and unit:
                # Filenames must remain stable when the interface language changes.
                term = 'Volume' if self.settings.get('ui_language') == 'en' else 'Tome'
                target = destination / f"{term} {unit['volume']}.cbz"
                alternative = destination / f"{'Tome' if term == 'Volume' else 'Volume'} {unit['volume']}.cbz"
                if alternative.exists() and not target.exists():
                    target = alternative
                if source.name != unit['filename']:
                    raise ValueError(_l('Publication : le fichier du tome vérifié a changé.'))
                with source.open('rb') as original:
                    if hashlib.file_digest(original, 'sha256').hexdigest() != unit['sha256']:
                        raise ValueError(_l('Publication : le contenu du tome vérifié a changé.'))
                self.publish_verified_volume(row, source, target, chapter['id'], target_series)
                imported[target.name] = unit['volume']
                if provenance is not None:
                    provenance[target.name] = chapter['id']
                if chapter['id'] not in verified:
                    with self.db() as db:
                        db.execute('INSERT OR IGNORE INTO mm_verified_volume_units VALUES (?,?,?,?,?,?)',
                                   (row['server'], row['manga_id'], chapter['id'], unit['volume'],
                                    unit['filename'], unit['sha256']))
                continue
            if volume is None and n in records:
                continue  # Existing validated chapter wins, irrespective of provider.
            target = destination / source.name
            if volume is not None and provenance is not None:
                if provenance.setdefault(target.name, chapter['id']) != chapter['id']:
                    raise ValueError(_l('Publication : numéro ambigu dans les chapitres existants.'))
            if target.exists() or target.is_symlink():
                if target.is_symlink() or not target.samefile(source):
                    raise ValueError(_l('Publication : une autre archive porte déjà ce nom.'))
                if volume is not None:
                    imported[target.name] = volume
                continue
            with ZipFile(source) as archive:
                if not any(Path(entry.filename).suffix.lower() in {'.jpg','.jpeg','.png','.webp','.avif','.gif','.bmp'} for entry in archive.infolist()) or sum(entry.file_size for entry in archive.infolist()) > 2*1024**3 or archive.testzip() is not None:
                    raise ValueError('Publication : archive CBZ invalide ou trop volumineuse.')
            pairs.append((source, target, chapter, volume))
        if pairs and not destination.exists():
            destination.mkdir(mode=0o755)
            destination.chmod(0o755)
        for source, target, chapter, volume in pairs:
            os.link(source, target, follow_symlinks=False)
            if volume is None:
                self.record_chapter(dict(server=row['server'],series=target_series,number=str(Decimal(str(chapter['chapterNumber'])).normalize()),folder=str(source.parent.relative_to(sources)),file=source.name,link_name=target.name,manga_id=row['manga_id'],chapter_id=chapter['id'],source=provider,retired=0))
            else:
                imported[target.name] = volume
        return imported

    def title_imported_volumes(self, row, volumes, provenance=None):
        from tome_jobs import jellyfin_item, jellyfin_volume_term, set_jellyfin_volume_title, reading_sort

        cfg = self.settings['assembly']
        jellyfin = self.settings['jellyfin']
        token = jellyfin['secret']
        series = series_target(self.database, row)
        folder = cfg.get('jellyfin_root', '/media/assembled').rstrip('/') + '/' + series
        options = dict(ParentId=cfg['jellyfin_library'], SearchTerm=series, Fields='Path', Limit=100)
        folders = self.request(jellyfin, 'Items?' + urlencode(options), jellyfin_token=token)['Items']
        matches = [item for item in folders if item.get('Path') == folder]
        if len(matches) > 1:
            return False
        # Jellyfin can flatten a directory containing a single book into its parent.
        options = dict(ParentId=matches[0]['Id'] if matches else cfg['jellyfin_library'],
                       IncludeItemTypes='Book', Fields='Path', Limit=1000)
        if not matches:
            options['Recursive'] = 'true'
        options['StartIndex'] = 0
        books = []
        while True:
            page = self.request(jellyfin, 'Items?' + urlencode(options), jellyfin_token=token)
            batch = page.get('Items', [])
            books.extend(batch)
            if not batch or len(books) >= page.get('TotalRecordCount', len(books)):
                break
            options['StartIndex'] += len(batch)
        expected = {folder + '/' + filename: number for filename, number in volumes.items()}
        found = {}
        for book in books:
            path = book.get('Path')
            if path in expected:
                if path in found:
                    return False
                found[path] = book
        if found.keys() != expected.keys():
            return False
        term = jellyfin_volume_term(self.settings, self.request)
        edition = self.edition_info(row) if 'fingerprint' in row.keys() else {}
        display = ' · '.join(filter(None, (edition.get('work_title') or series,
                                           edition.get('publisher'), edition.get('edition_name'))))
        for path, number in expected.items():
            book = jellyfin_item(jellyfin, self.request, found[path]['Id'])
            if book.get('Path') != path:
                return False
            label = f'{term} {number}'
            changed = set_jellyfin_volume_title(book, display, label)
            # Native volumes bypass the assembly queue and its reading-order sync.
            if (book.get('Name') == display + ' · ' + label and not book.get('LockData')
                    and not book.get('ForcedSortName') and 'SortName' not in (book.get('LockedFields') or [])):
                book['ForcedSortName'] = reading_sort(number, label, True)
                changed = True
            chapter_id = (provenance or {}).get(Path(path).name)
            if chapter_id is not None:
                changed |= attach_native_ids(book, row, chapter_id)
            if changed:
                self.request(jellyfin, 'Items/' + book['Id'], book, jellyfin_token=token)
        return True

    def edition_info(self, row):
        with self.db() as db:
            result = db.execute('SELECT payload FROM settings WHERE id=?',
                                ('native-edition:' + row['fingerprint'],)).fetchone()
        return json.loads(result[0]) if result else {}

    def confirm_native_volume_batch(self, row, confirmed, metadata=None):
        if confirmed != 'yes':
            raise ValueError(_l('Confirmez les tomes d’origine pour une demande Manga téléchargée et validée.'))
        self._register_native(row, metadata)

    def _remaining_native_ids(self, row, jobs):
        scope = set(json.loads(row['scope']))
        if not jobs:
            return scope
        root, reading = chapter_retirement.roots()
        target = reading / series_target(self.database,row)
        covered = set()
        volumes = set()
        for _, recipe, state, result in jobs:
            if (state != 'done' or recipe.get('manga_id') != row['manga_id']
                    or not result.get('withdrawal_done') or not result.get('chapter_ids')):
                return set()
            output = reading / result.get('relative','')
            if output.parent != target or output.is_symlink() or not output.is_file():
                return set()
            volumes.add(int(recipe['volume']))
            covered.update(result['chapter_ids'])
        # Only backfill a contiguous prefix before the first published build.
        remaining = set()
        seen = set()
        numbers = set()
        for record in registered_chapters(self.database,row):
            cid = record['chapter_id']
            if cid not in scope or record['manga_id'] != row['manga_id']:
                continue
            if cid in seen:
                return set()
            seen.add(cid)
            n = Decimal(record['number'])
            if not n.is_finite() or n <= 0:
                return set()
            if cid in covered:
                if not record['retired'] or n <= min(volumes):
                    return set()
                continue
            if record['retired']:
                return set()
            if n != int(n) and n > max(volumes):
                # Leave short fractional extras linked and outside the volume mapping.
                path = root / record['folder'] / record['file']
                if path.is_symlink() or not path.resolve().is_relative_to(root):
                    return set()
                with ZipFile(path) as archive:
                    if not 0 < len(chapter_retirement.pages_of(archive)) <= 40:
                        return set()
                continue
            if n != int(n) or n >= min(volumes):
                return set()
            remaining.add(cid)
            numbers.add(int(n))
        if seen != scope or not numbers or max(numbers)+1 != min(volumes) or not covered.intersection(scope):
            return set()
        return remaining

    def auto_native_batch(self, row, queue_snapshot):
        import tome_jobs
        if (row['kind'] != 'manga' or not self.settings.get('assembly', {}).get('automatic')
                or not self.settings['assembly'].get('enabled') or not os.environ.get('MANGA_PUBLICATION_ROOT')):
            return False
        saved = verified_volume_units(self.database, row)
        if set(json.loads(row['scope'])).intersection(saved):
            return False
        jobs = tome_jobs.series_jobs(self.settings, self.database, row['id'])
        try:
            eligible = self._remaining_native_ids(row, jobs)
        except (BadZipFile, InvalidOperation, ValueError):
            return False
        if not eligible:
            return False
        counts = registered_counts(self.database, dict(row, scope=json.dumps(sorted(eligible))))
        if not automatic_run(counts, [unit['volume'] for unit in saved.values()]):
            return False
        remote = queue_snapshot()
        if remote is None or remote.get('queue'):
            return False
        try:
            self._register_native(row, None, automatic=True, eligible=eligible)
        except (BadZipFile, InvalidOperation, SyntaxError) as error:
            raise ValueError(_l('Vérifiez les couvertures des tomes.')) from error
        return True

    def _register_native(self, row, metadata, *, automatic=False, eligible=None):
        import tome_jobs

        recovered = self.native_reclassification_ready(row)
        if (row['kind'] != 'manga' or (row['state'] != 'downloaded' and not recovered)
                or row['approval'] not in {'manual', 'automatic'}):
            raise ValueError(_l('Confirmez les tomes d’origine pour une demande Manga téléchargée et validée.'))
        if not self.settings.get('assembly', {}).get('enabled') or not os.environ.get('MANGA_PUBLICATION_ROOT'):
            raise ValueError(_l('Configurez la destination de publication Manga.'))
        if not automatic and tome_jobs.series_jobs(self.settings, self.database, row['id']) and not recovered:
            raise ValueError(_l('Cette série a déjà des tâches d’assemblage. Vérifiez leur historique avant de reclasser les fichiers.'))
        sources, reading = chapter_retirement.roots()
        folder = downloaded_series_folder(sources, row['source_name'], row['title'])
        destination = reading / series_target(self.database, row)
        if destination.parent != reading or destination.is_symlink() or (not automatic and native_volumes(self.database, row)):
            raise ValueError(_l('Destination de publication invalide ou tomes d’origine déjà importés.'))
        selected = eligible if automatic else set(json.loads(row['scope']))
        if not 1 <= len(selected) <= 100:
            raise ValueError(_l('Sélectionnez entre 1 et 100 tomes d’origine par demande.'))
        catalogue = self.local_chapters(row['manga_id'])
        index = chapter_archive_index(folder)
        urls = {(c.get('realUrl') or '').strip().rstrip('/') for c in catalogue}
        records, numbers, counts = [], set(), []
        for chapter in catalogue:
            if chapter['id'] not in selected or chapter.get('isDownloaded') is not True:
                continue
            number = Decimal(str(chapter['chapterNumber']))
            if not number.is_finite() or not 1 <= number <= 9999 or number != int(number) or number in numbers:
                raise ValueError(_l('Les entrées doivent porter des numéros de tome entiers et uniques.'))
            volume = int(number)
            matches = chapter_archive_matches(index, chapter, urls)
            if len(matches) != 1 or chapter_file_number(matches[0].name) != number:
                raise ValueError(f"{_l('Archive d’origine absente ou ambiguë pour le tome ')}{volume}.")
            source = matches[0]
            with ZipFile(source) as archive:
                pages = chapter_retirement.pages_of(archive)
                estimate = review_page_count(archive, pages)
                if automatic and estimate >= LONG_UNIT_PAGES:
                    if not 0.48 <= page_ratio(archive, pages, 0) <= 0.88:
                        raise ValueError(_l('Vérifiez les couvertures des tomes.'))
                    if any((destination / f'{term} {volume}.cbz').exists() for term in ('Tome','Volume')):
                        raise ValueError(_l('Destination de publication invalide ou tomes d’origine déjà importés.'))
                if not pages or sum(entry.file_size for entry in archive.infolist()) > 2 * 1024**3 or archive.testzip() is not None:
                    raise ValueError(f"{_l('Archive non valide pour le tome ')}{volume}.")
            with source.open('rb') as original:
                digest = hashlib.file_digest(original, 'sha256').hexdigest()
            records.append((row['server'], row['manga_id'], chapter['id'], volume, source.name, digest))
            numbers.add(number)
            counts.append((volume,estimate))
        if len(records) != len(selected):
            raise ValueError(_l('Tous les fichiers de la demande doivent être téléchargés et vérifiables.'))
        proposal = mixed_units(counts) if automatic or recovered else manual_native_proposal(counts)
        token = (metadata or {}).get('mixed_token')
        if proposal and proposal.get('uncertain'):
            raise ValueError(_l('Tailles hétérogènes. Vérifiez les fichiers avant tout import groupé.'))
        if not automatic and (proposal or token) and (not proposal or token != proposal['token'] or recovered):
            raise ValueError(_l('Lot mixte détecté. Rouvrez la fiche et vérifiez les tomes proposés.'))
        if proposal:
            records = [r for r in records if proposal['first'] <= r[3] <= proposal['last']]
        if automatic:
            import series_ui
            live = self.download_status()
            if (live is None or live.get('queue') or self.series_paused(row['manga_id'])
                    or not series_ui.automation(self,row)['enabled'] or recovered
                    or self._remaining_native_ids(row, tome_jobs.series_jobs(self.settings, self.database, row['id'])) != selected):
                raise ValueError(_l('Assemblage en attente.'))
        with LOCK, self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            saved = verified_volume_units(self.database, row)
            previous = [unit['volume'] for unit in saved.values()]
            if automatic:
                current = db.execute("SELECT state,scope,approval FROM mm_requests WHERE id=?", (row['id'],)).fetchone()
                if (not current or tuple(current) != (row['state'],row['scope'],row['approval'])
                        or selected.intersection(saved) or not automatic_run(counts, previous)
                        or sorted(previous) != sorted(native_volumes(self.database,row))):
                    raise ValueError(_l('Assemblage en attente.'))
            elif saved:
                raise ValueError(_l('Cette source contient déjà des tomes vérifiés. Vérifiez la publication en cours.'))
            if metadata:
                edition = {k: metadata.get(k, '').strip()[:160] for k in ('work_title', 'publisher', 'edition_name')}
                if any(edition.values()):
                    db.execute('INSERT OR REPLACE INTO settings VALUES(?, ?)',
                               ('native-edition:' + row['fingerprint'], json.dumps(edition)))
            db.executemany('INSERT INTO mm_verified_volume_units VALUES (?,?,?,?,?,?)', records)
            if recovered:
                db.execute("UPDATE mm_requests SET state='downloaded',reason=? WHERE id=?", (_l('Tomes d’origine confirmés ; assemblage antérieur conservé en quarantaine.'), row['id']))
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_publication'").fetchone():
                db.execute("UPDATE mm_publication SET done=0,checked=datetime('now','-6 minutes') WHERE request_id=?", (row['id'],))
            if automatic:
                self.event(db, row['id'], 'yominexus', 'nativeVolumesDetected', str(len(records)))
                return
            self.event(db, row['id'], 'manga-manager-admin', 'nativeVolumesConfirmed', f"{len(records)}{_l(' tomes d’origine confirmés')}")

    def native_reclassification_ready(self, row):
        """Allow explicit reclassification only after every old build was quarantined."""
        import tome_jobs
        jobs = tome_jobs.series_jobs(self.settings, self.database, row['id'])
        root = os.environ.get('MANGA_PUBLICATION_ROOT')
        if not jobs or not root:
            return False
        root = Path(root).resolve()
        reading = Path(os.environ.get('MANGA_ASSEMBLY_OUTPUT', '/assembled')).resolve()
        if not reading.is_relative_to(root):
            return False
        for _, _, state, result in jobs:
            review = result.get('content_review', {})
            relative = Path(result.get('relative') or '.')
            original = reading / relative
            if (state != 'error' or review.get('status') != 'quarantined' or relative.is_absolute()
                    or not original.resolve().is_relative_to(reading) or original.exists() or original.is_symlink()):
                return False
            copies = [Path(m.get('to', '')) for m in review.get('moved', []) if m.get('from') == str(original)]
            if (len(copies) != 1 or copies[0].is_symlink() or not copies[0].is_file()
                    or not copies[0].resolve().is_relative_to(root) or copies[0].resolve().is_relative_to(reading)):
                return False
        return True

    def identify_downloaded_volume(self, row, source):
        import volume_synopsis
        try:
            with ZipFile(source) as archive:
                metadata = archive_comicinfo(archive)
                if metadata is None:
                    return None
                volume = volume_synopsis.identify_archive_volume(self, row, archive, metadata)
                if volume is None or sum(entry.file_size for entry in archive.infolist()) > 2 * 1024**3:
                    return None
                if archive.testzip() is not None:
                    return None
            with source.open('rb') as original:
                digest = hashlib.file_digest(original, 'sha256').hexdigest()
        except (OSError, ValueError, TypeError, KeyError, BadZipFile, ElementTree.ParseError,
                RuntimeError, NotImplementedError):
            return None
        return dict(volume=volume, filename=source.name, sha256=digest)

    def publish_verified_volume(self, row, source, target, chapter_id, series):
        previous = target.parent / source.name
        with LOCK, self.db() as db:
            target.parent.mkdir(mode=0o755, exist_ok=True)
            if target.parent.is_symlink():
                raise ValueError(_l('Publication : le dossier de lecture est un lien symbolique.'))
            if not target.exists() and not target.is_symlink():
                os.link(source, target, follow_symlinks=False)
            if target.is_symlink() or not target.samefile(source):
                raise ValueError(_l('Publication : un autre fichier occupe le numéro de tome.'))
            if previous != target and previous.is_file() and not previous.is_symlink() and previous.samefile(source):
                previous.unlink()
            db.execute("""DELETE FROM mm_chapter_files WHERE server=? AND series=? AND manga_id=?
                AND chapter_id=? AND file=? AND retired=0""",
                (row['server'], series, row['manga_id'], chapter_id, source.name))

    def record_chapter(self, record):
        with self.db() as db:
            db.execute('INSERT INTO mm_chapter_files(server,series,number,folder,file,link_name,manga_id,chapter_id,source,retired) VALUES(:server,:series,:number,:folder,:file,:link_name,:manga_id,:chapter_id,:source,:retired)', record)

    def tick_downloads(self, account):
        # Refresh accepted jobs only. Never approve or start historical pending jobs.
        with self.db() as db:
            rows = db.execute("""SELECT r.id FROM mm_requests r LEFT JOIN mm_download_progress p
                ON p.request_id=r.id WHERE r.server=? AND r.state IN ('queued','partial','unconfirmed')
                ORDER BY COALESCE(p.checked,'') LIMIT 6""", (self.server,)).fetchall()
        for row in rows:
            try:
                self.refresh(row['id'], account)
            except (OSError, ValueError, KeyError, TypeError):
                continue

    def watch_overview(self):
        with self.db() as db:
            rows = db.execute("""SELECT r.*,w.automatic,w.checked,w.detail,w.new_count,
                c.source_status,c.known_count,c.present_count FROM mm_requests r
                LEFT JOIN mm_watch w ON w.request_id=r.id
                LEFT JOIN mm_watch_catalog c ON c.request_id=r.id WHERE r.server=?
                AND r.kind IN ('manga','complement','webtoon') AND r.approval IN ('manual','automatic')
                AND r.state NOT IN ('rejected','withdrawn') ORDER BY COALESCE(w.automatic,0) DESC,COALESCE(w.checked,0) DESC,r.id""", (self.server,)).fetchall()
        groups = {}
        for row in rows:
            item = dict(row)
            key = (series_target(self.database,item), 'webtoon' if item['kind']=='webtoon' else 'manga')
            if key not in groups:
                groups[key] = dict(id=item['id'], title=key[0], source=item['source_name'], manga_id=item['manga_id'], automatic=bool(item['automatic']), checked=item['checked'] or 0, detail=(item['detail'] or _l('Pas encore vérifiée')).replace(_l('Terminée et complète · suivi arrêté'), _l('Tous les chapitres connus de cette source sont présents · suivi arrêté')), new_count=item['new_count'] or 0, publication={'COMPLETED': _l('Publication terminée selon le fournisseur'), 'ONGOING': _l('Publication en cours selon le fournisseur'), 'HIATUS': _l('Publication en pause selon le fournisseur'), 'CANCELLED': _l('Publication interrompue selon le fournisseur')}.get(item['source_status'], _l('Publication : état à vérifier')), sourceCoverage=dict(present=item['present_count'], known=item['known_count']) if item['known_count'] is not None else None, collection=_l('Collection officielle : à confirmer'))
        return {'series': list(groups.values()), 'intervalHours': 12}

    def watch_action(self, action, group, account):
        item = self.accessible(positive(group), account)
        if item['approval'] not in {'manual','automatic'} or item['state'] in {'rejected','withdrawn'}:
            raise ValueError(_l('Une demande validée est nécessaire pour suivre cette série.'))
        if action == 'watchStop':
            with LOCK, self.db() as db:
                db.execute("UPDATE mm_watch SET automatic=0,due=0,detail='Suivi désactivé' WHERE request_id=? AND server=?",(group,self.server))
            return self.watch_overview()
        with self.db() as db:
            existing = db.execute('SELECT * FROM mm_watch WHERE request_id=? AND server=?',(group,self.server)).fetchone()
        # Snapshot local IDs once: enabling a subscription never requests the old backlog.
        seen = existing['seen'] if existing else json.dumps([c['id'] for c in self.local_chapters(item['manga_id'])])
        automatic = 1 if action == 'watchStart' else int(bool(existing and existing['automatic']))
        other_ids = [r['id'] for r in related_series_requests(self.database,item) if r['id']!=group] if action=='watchStart' else []
        with LOCK, self.db() as db:
            for other in other_ids:
                db.execute("UPDATE mm_watch SET automatic=0,due=0,detail='Suivi déplacé vers le fournisseur choisi' WHERE request_id=? AND server=?",(other,self.server))
            db.execute("""INSERT INTO mm_watch(request_id,server,automatic,due,seen,detail) VALUES(?,?,?,?,?,'Vérification demandée')
                ON CONFLICT(request_id) DO UPDATE SET automatic=excluded.automatic,due=excluded.due,detail=excluded.detail""",
                (group,self.server,automatic,time.time(),seen))
            self.event(db, group, account['Id'], action, _l('Fournisseur choisi · nouveaux chapitres seulement'))
        return self.watch_overview()

    def tick_watches(self, account):
        now = time.time()
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            clock = db.execute('SELECT due FROM mm_watch_clock WHERE server=?',(self.server,)).fetchone()
            if clock and clock[0] > now:
                return
            watch = db.execute('SELECT * FROM mm_watch WHERE server=? AND due>0 AND due<=? ORDER BY due LIMIT 1',(self.server,now)).fetchone()
            if not watch:
                return
            watch = dict(watch)
            db.execute('INSERT OR REPLACE INTO mm_watch_clock VALUES(?,?)',(self.server,now+60))
            db.execute('UPDATE mm_watch SET due=? WHERE request_id=?',(now+43200 if watch['automatic'] else 0,watch['request_id']))
        try:
            item = self.accessible(watch['request_id'],account)
            if item['state'] in {'rejected','withdrawn'}:
                raise ValueError(_l('La demande d’origine n’est plus active.'))
            data = self.graph(self.service,'''mutation Watch($id:Int!){fetchChapters(input:{mangaId:$id}){
                chapters{id name chapterNumber isDownloaded realUrl scanlator}}}''',{'id':item['manga_id']})
            chapters = data['fetchChapters']['chapters']
            if not chapters:
                raise ValueError(_l('La source ne fournit aucun chapitre ; suivi conservé.'))
            meta = self.graph(self.service,'query WatchInfo($id:Int!){manga(id:$id){status sourceId}}',{'id':item['manga_id']})['manga']
            if str(meta['sourceId']) != str(item['source_id']):
                raise ValueError(_l('Le fournisseur a changé ; vérifiez la source avant de continuer.'))
            related = related_series_requests(self.database,item)
            present, held = set(), set()
            def number(c):
                try:
                    n = Decimal(str(c['chapterNumber']).replace(',','.'))
                    return n if n.is_finite() and n>=0 else None
                except (InvalidOperation,KeyError):
                    return None
            covered = chapter_coverage(self.database, item)
            if any(status == 'unknown' for status, _ in covered.values()):
                raise ValueError(_l('Vérification des tomes indisponible ; relances suspendues.'))
            for origin in related:
                entries = chapters if origin['manga_id']==item['manga_id'] else self.local_chapters(origin['manga_id'])
                available = chapter_availability(self.database, item, covered, entries)
                present.update(number(c) for c in entries if available[c['id']])
                if origin['manga_id']==item['manga_id']:
                    held.update(json.loads(origin['scope']))
            present.update(chapter for chapter, (status, _) in covered.items() if status == 'available')
            present.discard(None)
            seen = set(json.loads(watch['seen']))
            if item['kind'] != 'webtoon':
                preferred = set(preferred_chapter_ids(chapters, [c['id'] for c in chapters]))
                chapters = [c for c in chapters if c['id'] in preferred]
            novel = [c for c in chapters if c['id'] not in seen and c['id'] not in held
                     and number(c) is not None and number(c) not in present]
            counts = {}
            for c in chapters: counts[number(c)] = counts.get(number(c),0)+1
            if any(counts[number(c)]>1 for c in novel):
                raise ValueError(_l('Numérotation ambiguë : vérification manuelle nécessaire.'))
            new_ids = [c['id'] for c in sorted(novel,key=lambda c:number(c))[:250]]
            requested = False
            with LOCK:
                with self.db() as db:
                    current = db.execute('SELECT automatic FROM mm_watch WHERE request_id=?',(item['id'],)).fetchone()
                    paused = db.execute('SELECT paused FROM mm_queue_control WHERE server=?',(self.server,)).fetchone()
                if new_ids and watch['automatic'] and current and current[0] and not (paused and paused[0]) and not self.series_paused(item['manga_id']):
                    result = self.create(dict(id=item['manga_id'],kind='webtoon' if item['kind']=='webtoon' else 'manga',
                        chapters=new_ids,edition=item['edition']),account)
                    with self.db() as db:
                        db.execute('INSERT OR REPLACE INTO mm_series_targets VALUES(?,?)',(result['requestId'],series_target(self.database,item)))
                    requested = True
            deferred = {c['id'] for c in novel} - (set(new_ids) if requested else set())
            seen.update(c['id'] for c in chapters if c['id'] not in deferred)
            complete = str(meta['status']).upper() == 'COMPLETED' and all(number(c) in present for c in chapters)
            detail = _l('Tous les chapitres connus de cette source sont présents · suivi arrêté') if complete else f"{len(new_ids)}{_l(' nouveau(x) chapitre(s) ')}" + (_l('demandé(s)') if requested else 'disponible(s)') if new_ids else _l('Aucun nouveau chapitre')
            with self.db() as db:
                known = {number(c) for c in chapters} - {None}
                db.execute('INSERT OR REPLACE INTO mm_watch_catalog VALUES(?,?,?,?,?)',
                           (item['id'],str(meta['status']).upper(),len(known),len(known & present),now))
                # Recheck the subscription: disabling it during a scan must remain effective.
                db.execute('UPDATE mm_watch SET seen=?,checked=?,detail=?,new_count=? WHERE request_id=?',
                           (json.dumps(sorted(seen)),now,detail,len(new_ids),item['id']))
                if complete:
                    db.execute('UPDATE mm_watch SET automatic=0,due=0 WHERE request_id=?',(item['id'],))
                self.event(db,item['id'],account['Id'],'watchChecked',detail)
        except (OSError,ValueError,KeyError,TypeError,PermissionError) as error:
            with self.db() as db:
                db.execute('UPDATE mm_watch SET checked=?,detail=? WHERE request_id=?', (now, str(error)[:250] if isinstance(error, ValueError) else _l('Fournisseur indisponible · réessayez plus tard'), watch['request_id']))

    def native_queue(self, action='nativeQueue'):
        if action in {'queuePause','queueResume'}:
            command = 'stopDownloader' if action=='queuePause' else 'startDownloader'
            with LOCK:
                self.graph(self.service,'mutation{'+command+'(input:{}){__typename}}')
                with self.db() as db:
                    db.execute('INSERT OR REPLACE INTO mm_queue_control VALUES(?,?)',(self.server,int(action=='queuePause')))
                    if action=='queueResume':
                        db.execute('UPDATE mm_watch SET due=? WHERE server=? AND automatic=1',(time.time(),self.server))
        remote = self.graph(self.service,'{downloadStatus{state queue{state progress chapter{id name} manga{id title}}}}')['downloadStatus']
        if action=='queueRetryErrors':
            ids = [q['chapter']['id'] for q in remote['queue'] if q['state']=='ERROR'][:250]
            if ids:
                self.graph(self.service,'mutation RetryRemove($ids:[Int!]!){dequeueChapterDownloads(input:{ids:$ids}){__typename}}',{'ids':ids})
                self.graph(self.service,'mutation RetryAdd($ids:[Int!]!){enqueueChapterDownloads(input:{ids:$ids}){__typename}}',{'ids':ids})
            remote = self.graph(self.service,'{downloadStatus{state queue{state progress chapter{id name} manga{id title}}}}')['downloadStatus']
        return {'nativeQueue':remote}

    def download_workspace(self, account, data=None, **filters):
        admin = account.get('Policy',{}).get('IsAdministrator') is True
        data = data if data is not None else self.list(account,manage=admin,**filters)
        if not admin:
            return data
        try:
            remote = self.native_queue()['nativeQueue']
        except (OSError,ValueError,KeyError,TypeError):
            data['nativeQueueError'] = _l('La file Suwayomi est indisponible ; les demandes restent accessibles.')
            return data
        linked = set()
        with self.db() as db:
            for item in data['items']:
                row = db.execute('SELECT scope FROM mm_requests WHERE id=? AND server=?',(item['id'],self.server)).fetchone()
                scope = set(json.loads(row[0])) if row else set()
                entries = [q for q in remote['queue'] if q['chapter']['id'] in scope and q['manga']['id']==item['manga_id']]
                item['liveQueue'] = entries
                linked.update(q['chapter']['id'] for q in entries)
        data['nativeQueue'] = dict(state=remote['state'],total=len(remote['queue']),
            errors=sum(q['state']=='ERROR' for q in remote['queue']),
            other=[q for q in remote['queue'] if q['chapter']['id'] not in linked])
        return data

    def handle(self, operation, body, account):
        self.remember(account)
        admin = account.get("Policy", {}).get("IsAdministrator") is True
        action = body.get("action", "mine")
        if action in {'watchOverview','watchStart','watchStop','watchCheck','nativeQueue','queuePause','queueResume','queueRetryErrors'}:
            if not admin:
                raise PermissionError
            if action=='watchOverview': return self.watch_overview()
            if action.startswith('watch'): return self.watch_action(action,body.get('requestId'),account)
            result = self.native_queue(action)
            if body.get('workspace') is True:
                return self.download_workspace(account,offset=body.get('offset',0),state=body.get('state',''),query=body.get('query',''),person=body.get('person',''))
            return result
        if action == 'savePreferences':
            return {'preferences': self.preferences(account, body.get('preferences'))}
        approve_and_submit = action == 'approveAndSubmit'
        if approve_and_submit:
            action = 'approve'
        if action == "downloads":
            # Opening the page must never wait on a provider or submit a batch.
            # The background worker updates verified counts and their timestamps.
            data = self.list(account, manage=admin, offset=body.get('offset', 0), state=body.get('state', ''), query=body.get('query', ''), person=body.get('person', ''))
            return self.download_workspace(account,data=data)
        if operation == "create":
            return self.create(body, account)
        if action == "inspect":
            return self.inspect(positive(body.get("id")), account=account)
        if action in {"policy", "savePolicy"}:
            if not admin:
                raise PermissionError
            policy = self.save_policy(body) if action == "savePolicy" else self.policy()
            self.update_names()
            sources = self.graph(self.service, "{sources {nodes {id name lang}}}")["sources"]["nodes"]
            with self.db() as db:
                people = [dict(p) for p in db.execute("SELECT user_id id,name FROM mm_people WHERE user_id<>'manga-manager-admin' ORDER BY name")]
            return {"policy": policy, "sources": sources, "people": people}
        if action in {"approve", "reject", "submit", "retry", "refresh", "withdraw", "detail"}:
            group = positive(body.get("requestId"))
            item = self.accessible(group, account)
            if action in {"approve", "reject", "submit", "retry"} and not admin:
                raise PermissionError
            if action in {"approve", "reject"}:
                if item["state"] not in {"pending", "rejected"}:
                    raise ValueError(_l('Une décision ou un envoi existe déjà pour cette demande.'))
                reason = str(body.get("reason", "")).strip()[:500]
                if action == "reject" and not reason:
                    raise ValueError(_l('Indique la raison du refus.'))
                with LOCK, self.db() as db:
                    changed = db.execute("UPDATE mm_requests SET state=?,approval='manual',reason=? WHERE id=? AND state IN ('pending','rejected')",
                                         ("approved" if action == "approve" else "rejected", reason, group)).rowcount
                    if not changed:
                        raise ValueError(_l('La demande a changé. Recharge la file avant de décider.'))
                    self.event(db, group, account["Id"], action, reason)
            if action == "submit" or approve_and_submit: self.submit(group, account)
            if action == 'retry': self.retry(group, account)
            if action == "refresh": self.refresh(group, account)
            if action == "withdraw":
                with LOCK, self.db() as db:
                    db.execute("DELETE FROM mm_participants WHERE request_id=? AND user_id=?", (group, account["Id"]))
                    self.event(db, group, account["Id"], "withdrawn")
            if action == "withdraw": return {"withdrawn": True}
            with self.db() as db:
                item = dict(db.execute("SELECT * FROM mm_requests WHERE id=?", (group,)).fetchone())
                events = [dict(e) for e in db.execute("""SELECT action,detail,created,COALESCE(p.name,'Compte indisponible') actor
                    FROM mm_events e LEFT JOIN mm_people p ON p.user_id=e.actor WHERE request_id=? ORDER BY e.id DESC LIMIT 100""", (group,))]
                batches = [dict(b) for b in db.execute("SELECT id,state,chapters,created FROM mm_batches WHERE request_id=?", (group,))]
            return {'item': {'id': group, 'title': item['title'], 'status': publication_status.status(self, item), 'reason': item['reason'], 'approval': item['approval']}, 'events': events, 'batches': [{**b, 'chapters': len(json.loads(b['chapters']))} for b in batches]}
        return self.list(account, manage=action == "queue", offset=body.get("offset", 0),
                         state=body.get("state", ""), query=body.get("query", ""), person=body.get("person", ""))
