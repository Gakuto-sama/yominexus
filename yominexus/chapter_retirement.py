"""Verified volume coverage for chapter archives permanently removed after publication."""
from i18n import literal as _l
from contextlib import closing
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import stat
import zipfile

import volume_builder


class Blocked(ValueError):
    """Reason safe to display in the administration."""


def mode(settings):
    policy = settings.get('chapter_retirement', {})
    if policy.get('delete_originals') is True:
        return 'delete'
    if policy.get('mode') == 'keep':
        return 'keep'
    return 'hide'


def roots():
    return (Path(os.environ.get('MANGA_ASSEMBLY_SOURCES', '/sources')).resolve(),
            Path(os.environ.get('MANGA_ASSEMBLY_OUTPUT', '/assembled')).resolve())


def file_signature(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise Blocked(f"{_l('Fichier régulier attendu : ')}{path.name}")
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def directory_identity(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise Blocked('Stockage indisponible.')
    return [info.st_dev, info.st_ino]


def inside(root, relative):
    path = root / relative
    if not path.is_relative_to(root) or path.resolve() != path or '..' in path.parts:
        raise Blocked(_l('Chemin hors du dossier autorisé ou lien symbolique.'))
    return path


def page_hashes(archive, pages):
    hashes = []
    for page in pages:
        digest = hashlib.sha256()
        with archive.open(page) as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        hashes.append(digest.digest())
    return hashes


def pages_of(archive):
    return sorted((entry for entry in archive.infolist() if not entry.is_dir() and entry.file_size
                   and Path(entry.filename).suffix.lower() in volume_builder.IMAGES),
                  key=lambda entry: volume_builder.natural(entry.filename))


def plan(recipe, result, series, source_root, reading_root, output, signature):
    units, chapter_map = recipe['source_units'], result['chapters']
    numbers = [str(Decimal(str(n)).normalize()) for n in recipe['chapters']]
    sources = []
    page_index = 0
    with zipfile.ZipFile(output) as tome:
        tome_pages = pages_of(tome)
        for unit, original_signature, entry, number in zip(units, result['inputSignatures'], chapter_map, numbers, strict=True):
            if (Decimal(str(unit['number'])) != Decimal(number)
                    or Decimal(str(entry['label'])) != Decimal(number)
                    or entry['startPage'] != page_index + 1):
                raise Blocked(_l('Sommaire incompatible avec les archives sources.'))
            relative = Path(unit.get('folder', recipe['folder'])) / unit['file']
            link_name = unit.get('link_name', unit['file'])
            if Path(unit['file']).name != unit['file'] or Path(link_name).name != link_name:
                raise Blocked(_l('Nom de fichier invalide.'))
            source = inside(source_root, relative)
            if file_signature(source) != original_signature:
                raise Blocked(_l('Archive source modifiée depuis l’assemblage.'))
            with zipfile.ZipFile(source) as archive:
                source_pages = pages_of(archive)
                end = page_index + len(source_pages)
                if (not source_pages or len(source_pages) != entry['pageCount']
                        or page_hashes(archive, source_pages) != page_hashes(tome, tome_pages[page_index:end])):
                    raise Blocked(f"{_l('Pages du chapitre ')}{number}{_l(' différentes du tome.')}")
            sources.append((number, str(relative), link_name, original_signature))
            page_index = end
        if page_index != len(tome_pages) or page_index != result['totalPages']:
            raise Blocked(_l('Nombre total de pages incompatible.'))
    if file_signature(output) != signature:
        raise Blocked(_l('Tome modifié pendant la comparaison.'))
    return dict(series=series, output=str(output.relative_to(reading_root)), signature=signature,
                reading_identity=directory_identity(reading_root), sources_identity=directory_identity(source_root),
                volume=str(recipe['volume']), units=sources)


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS mm_original_retirement(
        job TEXT PRIMARY KEY, server TEXT NOT NULL, series TEXT NOT NULL, manifest TEXT NOT NULL,
        removed TEXT NOT NULL DEFAULT '[]', complete INTEGER NOT NULL DEFAULT 0)""")


def find_volume(reading, manifest):
    expected = manifest['signature']
    try:
        if directory_identity(reading) != manifest['reading_identity']:
            return None, 'unknown'
        original = inside(reading, manifest['output'])
        try:
            if file_signature(original) == expected:
                return original, 'available'
        except FileNotFoundError:
            pass
        for folder in reading.iterdir():
            if folder.is_symlink() or not folder.is_dir():
                continue
            for path in folder.glob('*.cbz'):
                if not path.is_symlink() and file_signature(path) == expected:
                    return path, 'available'
    except (OSError, ValueError):
        return None, 'unknown'
    return None, 'missing'


def coverage(database, server, series):
    with closing(database()) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_original_retirement'").fetchone():
            return {}
        rows = db.execute('SELECT manifest FROM mm_original_retirement WHERE server=? AND series=?',
                          (server, series)).fetchall()
    sources, reading = roots()
    covered = {}
    priority = {'missing': 0, 'unknown': 1, 'available': 2}
    for (raw,) in rows:
        manifest = json.loads(raw)
        _, status = find_volume(reading, manifest)
        if status == 'missing':
            try:
                if directory_identity(sources) != manifest['sources_identity']:
                    status = 'unknown'
            except (OSError, ValueError):
                status = 'unknown'
        for number, *_ in manifest['units']:
            key = Decimal(number)
            if key not in covered or priority[status] > priority[covered[key][0]]:
                covered[key] = (status, manifest['volume'])
    return covered


def remove_originals(database, job, manifest):
    sources, reading = roots()
    if directory_identity(sources) != manifest['sources_identity']:
        raise Blocked(_l('Stockage des originaux indisponible.'))
    output, status = find_volume(reading, manifest)
    if status != 'available' or str(output.relative_to(reading)) != manifest['output']:
        raise Blocked(_l('Tome indisponible à son emplacement de publication.'))
    with closing(database()) as db:
        removed = set(json.loads(db.execute('SELECT removed FROM mm_original_retirement WHERE job=?', (job,)).fetchone()[0]))
    for number, relative, link_name, signature in manifest['units']:
        if number in removed:
            continue
        source = inside(sources, relative)
        link = inside(reading, Path(manifest['series']) / link_name)
        if file_signature(output) != manifest['signature'] or directory_identity(sources) != manifest['sources_identity']:
            raise Blocked(_l('Tome ou stockage modifié pendant le nettoyage.'))
        # Only a missing file in the same accessible source directory is a safe retry.
        directory_identity(source.parent)
        try:
            current = file_signature(source)
        except FileNotFoundError:
            if link.exists() or link.is_symlink():
                raise Blocked(_l('Original absent et lien de lecture encore présent.'))
        else:
            if current != signature:
                raise Blocked(_l('Archive source modifiée pendant le nettoyage.'))
            has_link = link.exists() or link.is_symlink()
            if has_link and file_signature(link) != signature:
                raise Blocked(_l('Le lien de lecture appartient à un autre fichier.'))
            if source.stat().st_nlink != 1 + has_link:
                raise Blocked(_l('L’original possède un lien physique non identifié.'))
            if has_link:
                link.unlink()
            if file_signature(source) != signature or file_signature(output) != manifest['signature']:
                raise Blocked(_l('Archive modifiée avant l’effacement.'))
            source.unlink()
        removed.add(number)
        with closing(database()) as db, db:
            db.execute('UPDATE mm_original_retirement SET removed=? WHERE job=?',
                       (json.dumps(sorted(removed)), job))
