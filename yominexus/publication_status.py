"""Read-only reconciliation of published requests with Jellyfin's book index."""
import json
import os
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlencode

from i18n import literal as _l

# The single download worker swaps immutable snapshots. No scan or remote I/O
# runs on progress polling. A restart rebuilds the snapshot from old records.
_snapshot = {}
_next = 0


def key(manager, item):
    cfg = manager.settings.get('assembly', {})
    return (manager.settings['jellyfin'].get('url'), manager.server, cfg.get('jellyfin_library'),
            cfg.get('jellyfin_root'), item['id'], item['fingerprint'])


def books(manager, library):
    service = manager.settings['jellyfin']
    index = {}
    start = 0
    while True:
        params = dict(ParentId=library, Recursive='true', IncludeItemTypes='Book',
                      Fields='Path', StartIndex=start, Limit=500, EnableImages='false',
                      EnableUserData='false', SortBy='SortName')
        page = manager.request(service, 'Items?' + urlencode(params), jellyfin_token=service['secret'])
        batch = page['Items']
        for book in batch:
            path = book.get('Path')
            if path and book.get('Type') == 'Book' and not book.get('IsFolder'):
                index[path] = book['Id'] if path not in index else None
        start += len(batch)
        if start >= page.get('TotalRecordCount', start):
            return index
        if not batch:
            raise ValueError('Incomplete Jellyfin index')


def original_links(manager, item, missing, webtoon):
    """Recover older native volumes and webtoons from actual published hard links."""
    from requests_manager import (chapter_archive_index, chapter_archive_matches,
                                  downloaded_series_folder, native_volume_number, series_target)
    root = Path(os.environ['MANGA_PUBLICATION_ROOT'])
    folder = downloaded_series_folder(root / 'mangas', item['source_name'], item['title'])
    dest = root / ('webtoons' if webtoon else 'lecture') / (
        folder.name if webtoon else series_target(manager.database, item))
    if dest.is_symlink() or not dest.is_dir():
        return
    catalogue = manager.local_chapters(item['manga_id'])
    urls = {(c.get('realUrl') or '').strip().rstrip('/') for c in catalogue}
    index = None
    for c in catalogue:
        if c['id'] not in missing or not c.get('isDownloaded'):
            continue
        volume = native_volume_number(c.get('name') or '')
        if volume is not None and not webtoon:
            matches = [p for p in folder.glob('*.cbz') if native_volume_number(p.name) == volume]
        else:
            if index is None:
                index = chapter_archive_index(folder)
            matches = chapter_archive_matches(index, c, urls)
        if len(matches) == 1:
            source = matches[0]
            link = dest / source.name
            if (not source.is_symlink() and not link.is_symlink() and link.is_file()
                    and link.samefile(source)):
                yield c['id'], dest.name + '/' + link.name


def reconcile(manager, row, library, root, jobs, files, units):
    from requests_manager import series_target
    series = series_target(manager.database, row)
    webtoon = row['kind'] == 'webtoon'
    scope = set(json.loads(row['scope']))
    found, volumes = {}, set()
    for recipe, result in jobs:
        path = result.get('relative', '')
        if (webtoon or recipe.get('server') != row['server'] or recipe.get('manga_id') != row['manga_id']
                or Path(path).parent.as_posix() != series):
            continue
        book = library.get(root + '/' + path)
        covered = scope.intersection(result.get('chapter_ids', []))
        if book and book == result.get('jellyfin_item') and covered:
            volumes.add(book)
            found.update(dict.fromkeys(covered, book))
    for chapter, name in files:
        book = library.get(root + '/' + series + '/' + name)
        if book and chapter in scope and not webtoon:
            found.setdefault(chapter, book)
    for chapter, number in units:
        ids = [library.get(f'{root}/{series}/{term} {number}.cbz') for term in ('Tome', 'Volume')]
        if chapter in scope and sum(bool(i) for i in ids) == 1 and not webtoon:
            found.setdefault(chapter, next(i for i in ids if i))
    missing = scope - found.keys()
    if missing and not webtoon:
        # Publication keeps a validated link from another approved source when
        # both feeds supply the same number in the same reading directory.
        from requests_manager import catalogue_number, native_volume_number
        from decimal import Decimal
        with manager.db() as db:
            alternatives = db.execute("""SELECT f.number,f.link_name FROM mm_chapter_files f
                WHERE f.server=? AND f.series=? AND f.retired=0 AND f.manga_id<>?
                AND EXISTS (SELECT 1 FROM mm_requests r WHERE r.server=f.server
                    AND r.manga_id=f.manga_id AND r.language=? AND r.approval IN ('automatic','manual')
                    AND r.state NOT IN ('rejected','withdrawn'))""",
                (row['server'], series, row['manga_id'], row['language'])).fetchall()
        if alternatives:
            numbers = {Decimal(n): library.get(root + '/' + series + '/' + name) for n,name in alternatives}
            chapters = [c for c in manager.local_chapters(row['manga_id']) if c['id'] in scope]
            unique = [catalogue_number(c) for c in chapters]
            for c in chapters:
                number = catalogue_number(c)
                if (c['id'] in missing and not native_volume_number(c.get('name') or '')
                        and numbers.get(number) and unique.count(number) == 1):
                    found[c['id']] = numbers[number]
            missing = scope - found.keys()
    if missing and os.environ.get('MANGA_PUBLICATION_ROOT'):
        for chapter, rel in original_links(manager, row, missing, webtoon):
            if webtoon:
                ids = [v for k, v in library.items() if k.endswith('/' + rel)]
                book = ids[0] if len(ids) == 1 else None
            else:
                book = library.get(root + '/' + rel)
            if book:
                found[chapter] = book
    return set(found.values()), volumes, bool(scope) and scope <= found.keys()


def refresh(manager):
    global _snapshot, _next
    now = time.monotonic()
    if now < _next:
        return
    _next = now + 120
    cfg = manager.settings.get('assembly', {})
    service = manager.settings.get('jellyfin', {})
    fresh = {}
    with manager.db() as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'mm_publication' not in tables or not service.get('secret'):
            _snapshot = {}
            return
        rows = db.execute("""SELECT r.* FROM mm_requests r JOIN mm_publication p ON r.id=p.request_id
            WHERE r.server=? AND r.state='downloaded' AND p.done=1""", (manager.server,)).fetchall()
        jobs = [(json.loads(a), json.loads(b)) for a,b in db.execute(
            "SELECT recipe,result FROM mm_tome_jobs WHERE state='done'")] if 'mm_tome_jobs' in tables else []
        saved = db.execute("SELECT payload FROM settings WHERE id='webtoon'").fetchone()
        web = json.loads(saved[0]) if saved else {}
    for webtoon in (False, True):
        group = [r for r in rows if (r['kind'] == 'webtoon') == webtoon]
        lib = web.get('jellyfin_id') if webtoon else cfg.get('jellyfin_library')
        if not group or not lib or (webtoon and web.get('jellyfin_server') != service.get('url')):
            continue
        try:
            index = books(manager, lib)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        for row in group:
            try:
                from requests_manager import series_target
                with manager.db() as db:
                    files = db.execute("""SELECT chapter_id,link_name FROM mm_chapter_files
                        WHERE server=? AND manga_id=? AND series=? AND retired=0""",
                        (manager.server, row['manga_id'], series_target(manager.database, row))).fetchall()
                    units = db.execute("""SELECT chapter_id,volume FROM mm_verified_volume_units
                        WHERE server=? AND manga_id=?""", (manager.server, row['manga_id'])).fetchall()
                ids, volumes, complete = reconcile(manager, row, index, cfg.get('jellyfin_root','/manga').rstrip('/'),
                                                    jobs, files, units)
                k = key(manager, row)
                previous = _snapshot.get(k)
                since = now if complete or not previous or previous[3] else previous[4]
                fresh[k] = (now, ids, volumes, complete, since)
            except (OSError, KeyError, ValueError, TypeError, sqlite3.Error):
                continue
    _snapshot = fresh


def volume_label(volumes):
    if len(volumes) == 1:
        return _l('1 tome assemblé et disponible')
    return _l('{count} tomes assemblés et disponibles').format(count=len(volumes))


def series_status(manager, item, rows):
    """Deduplicate volumes spanning multiple requests within one visible series."""
    label = status(manager, item)
    if item['state'] != 'downloaded' or not manager.settings.get('jellyfin'):
        return label
    volumes = set()
    for row in rows:
        if row['state'] != 'downloaded':
            continue
        proof = _snapshot.get(key(manager, row))
        if not proof or not proof[3] or time.monotonic() - proof[0] > 300:
            return label
        if getattr(manager, 'viewer', None) is not None and not proof[1] <= manager.viewer:
            return label
        volumes.update(proof[2])
    return volume_label(volumes) if volumes else label


def group_rows(manager, rows):
    from requests_manager import series_target
    groups = {}
    for row in rows:
        group = (series_target(manager.database, row), row['kind'] == 'webtoon')
        groups.setdefault(group, []).append(row)
    return {r['id']: group for group in groups.values() for r in group}


def status(manager, item):
    from requests_manager import LABELS
    state = item['state']
    if state != 'downloaded':
        return _l(LABELS.get(state, state))
    with manager.db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_publication'").fetchone():
            return _l('Téléchargement terminé')
        pub = db.execute("SELECT done FROM mm_publication WHERE request_id=?", (item['id'],)).fetchone()
        if not pub:
            return _l('Téléchargement terminé')
        if not pub[0]:
            failed = db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_publication_failures'").fetchone()
            if failed and db.execute("SELECT 1 FROM mm_publication_failures WHERE request_id=?", (item['id'],)).fetchone():
                return _l('Échec de la publication')
            return _l('Import en cours')
        row = db.execute('SELECT * FROM mm_requests WHERE id=?', (item['id'],)).fetchone()
    evidence = _snapshot.get(key(manager, row)) if manager.settings.get('jellyfin') else None
    if not evidence or time.monotonic() - evidence[0] > 300:
        return _l('Publié · vérification Jellyfin en attente')
    checked, ids, volumes, complete, since = evidence
    if getattr(manager, 'viewer', None) is not None and not ids <= manager.viewer:
        return _l('Téléchargement terminé')
    if not complete and checked - since >= 600:
        if not volumes:
            return _l('Import à vérifier')
        return volume_label(volumes) + ' · ' + _l('Import à vérifier')
    if volumes:
        label = volume_label(volumes)
        return label if complete else label + ' · ' + _l('Import en cours')
    return _l('Disponible dans Jellyfin') if complete else _l('Import en cours')


def visible_statuses(manager, account, token, items, series=False):
    """Only show confirmed availability for books visible to this Jellyfin user."""
    service = manager.settings.get('jellyfin', {})
    manager.viewer = set()
    if not items or not token or not service.get('url'):
        return
    pending = []
    needed = set()
    with manager.db() as db:
        groups = {}
        if series:
            groups = group_rows(manager, db.execute("""SELECT r.* FROM mm_requests r
                WHERE r.server=? AND r.state='downloaded' AND (? OR EXISTS(
                SELECT 1 FROM mm_participants p WHERE p.request_id=r.id AND p.user_id=?))""",
                (manager.server, account.get('Policy', {}).get('IsAdministrator') is True, account['Id'])))
        for item in items:
            row = db.execute("SELECT * FROM mm_requests WHERE id=? AND state='downloaded'",
                             (item.get('requestId', item.get('id')),)).fetchone()
            if row:
                proof = _snapshot.get(key(manager, row))
                if proof and proof[1]:
                    for member in groups.get(row['id'], [row]):
                        evidence = _snapshot.get(key(manager, member))
                        if evidence:
                            needed.update(evidence[1])
                    pending.append((item, row))
    ids = sorted(needed)
    for start in range(0, len(ids), 80):
        batch = ids[start:start + 80]
        params = dict(UserId=account['Id'], Ids=','.join(batch), IncludeItemTypes='Book',
                      Recursive='true', EnableImages='false', Limit=len(batch))
        try:
            page = manager.request(service, 'Items?' + urlencode(params), jellyfin_token=token, timeout=2)
            manager.viewer.update(book['Id'] for book in page['Items'] if book.get('Type') == 'Book')
        except (OSError, KeyError, TypeError, ValueError):
            break
    for item, row in pending:
        item['status'] = series_status(manager, row, groups.get(row['id'], [row]))
