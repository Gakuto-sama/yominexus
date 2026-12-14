"""Assemble approved chapters without modifying sources or replacing outputs."""
from i18n import literal as _l
import os
from pathlib import Path
import re
import shutil
import xml.etree.ElementTree as ET
import zipfile

IMAGES = {'.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp', '.avif'}

def sig(path):
    stat = path.stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]

def natural(name):
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r'(\d+)', name)]


def volume_comicinfo(source, title, volume, page_count, chapters, notes):
    """Write supported ComicInfo 2.0 fields in schema order."""
    xml = ET.Element('ComicInfo')
    fields = [('Title', _l('Tome ') + str(volume)), ('Series', title), ('Number', str(volume)), ('Notes', notes or 'Regroupement local verifie. Images et fichiers sources conserves.'), ('Writer', source.findtext('Writer')), ('Penciller', source.findtext('Penciller')), ('Genre', source.findtext('Genre')), ('PageCount', str(page_count)), ('LanguageISO', source.findtext('LanguageISO'))]
    for name, value in fields:
        if value:
            ET.SubElement(xml, name).text = value
    manga = source.findtext('Manga')
    if manga in {'Yes', 'No', 'YesAndRightToLeft'}:
        ET.SubElement(xml, 'Manga').text = manga
    first_page = source.find('./Pages/Page[@Image="0"]')
    pages = ET.SubElement(xml, 'Pages')
    for chapter in chapters:
        index = chapter['startPage'] - 1
        attrs = {'Image': str(index), 'Bookmark': _l('Chapitre ') + chapter['label']}
        if index == 0 and first_page is not None and first_page.get('Type') == 'FrontCover':
            attrs['Type'] = 'FrontCover'
        ET.SubElement(pages, 'Page', attrs)
    return ET.tostring(xml, encoding='utf-8', xml_declaration=True)


def build_volume(inputs, destination, title, volume, labels, notes=None):
    """Stream original image bytes, verify the archive, then publish exclusively."""
    if not inputs or len(inputs) != len(labels):
        raise ValueError(_l('Une archive et un numero sont requis par chapitre.'))
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(_l('Le tome existe deja. Aucun ecrasement.'))
    destination.parent.mkdir(parents=True, exist_ok=True)
    pending = destination.with_name('.' + destination.name + '.pending')
    before = [sig(path) for path in inputs]
    if len({tuple(signature[:2]) for signature in before}) != len(before):
        raise ValueError(_l('Une archive est associée à plusieurs chapitres.'))
    checks, chapters = [], []
    page, total_bytes = 0, 0
    xml = None
    created = False
    try:
        with pending.open('xb') as handle:
            created = True
            with zipfile.ZipFile(handle, 'w', compression=zipfile.ZIP_STORED, allowZip64=True) as out:
                for source, label in zip(inputs, labels):
                    with zipfile.ZipFile(source) as archive:
                        if xml is None:
                            info = next((entry for entry in archive.infolist() if entry.filename.lower().endswith('comicinfo.xml')), None)
                            if info:
                                if info.file_size > 2 * 1024**2:
                                    raise ValueError('Metadonnees ComicInfo trop volumineuses.')
                                data = archive.read(info)
                                if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
                                    raise ValueError(_l('Declarations XML non autorisees.'))
                                xml = ET.fromstring(data)
                            else:
                                xml = ET.Element('ComicInfo')
                        images = sorted((entry for entry in archive.infolist() if not entry.is_dir() and Path(entry.filename).suffix.lower() in IMAGES and entry.file_size > 0), key=lambda entry: natural(entry.filename))
                        if not images:
                            raise ValueError(_l('Chapitre sans image.'))
                        total_bytes += sum(entry.file_size for entry in images)
                        if total_bytes > 8 * 1024**3 or page + len(images) > 20000:
                            raise ValueError(_l('Tome trop volumineux pour cet assemblage.'))
                        chapters.append({'label': str(label), 'startPage': page + 1, 'pageCount': len(images)})
                        for image in images:
                            name = '%06d%s' % (page, Path(image.filename).suffix.lower())
                            with archive.open(image) as src, out.open(name, 'w', force_zip64=True) as dst:
                                shutil.copyfileobj(src, dst, 1024 * 1024)
                            checks.append((name, image.CRC, image.file_size))
                            page += 1
                out.writestr('ComicInfo.xml', volume_comicinfo(xml, title, volume, page, chapters, notes))
        if before != [sig(path) for path in inputs]:
            raise ValueError(_l('Une source a change pendant l assemblage.'))
        with zipfile.ZipFile(pending) as check:
            if check.testzip() is not None or [(entry.filename, entry.CRC, entry.file_size) for entry in check.infolist() if entry.filename != 'ComicInfo.xml'] != checks:
                raise ValueError(_l('Le controle des images assemblees a echoue.'))
        with pending.open('rb') as handle:
            os.fsync(handle.fileno())
        pending.chmod(0o644)
        # Atomic publication: never overwrite an output created during assembly.
        os.link(pending, destination)
        pending.unlink()
        return {'chapters': chapters, 'originalImages': page, 'totalPages': page, 'imageBytesPreserved': True, 'inputSignatures': before}
    except Exception:
        if created and pending.exists():
            pending.unlink()
        raise
