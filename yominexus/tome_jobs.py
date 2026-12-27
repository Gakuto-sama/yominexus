"""Persistent, explicit tome jobs. No source removal and no global cron calls."""
from i18n import literal as _l
from yn_runtime.catalogue import indexed_mangadex_id, jellyfin_volume_term, reading_sort
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid
import zipfile
from decimal import Decimal
from html import escape
from urllib.error import HTTPError
import volume_builder
import chapter_retirement
import tome_description
from requests_manager import chapter_file_number, downloaded_series_folder, native_volume_number, reading_series_name, registered_chapters, series_target, verified_volume_units


def canonical_publication(recipe):
    return bool(recipe.get('reading_series') or recipe.get('approved_in_ui'))


def publication_series(recipe):
    if canonical_publication(recipe):
        return reading_series_name(recipe.get('reading_series') or recipe['title'])
    return re.sub(r'[^\w .-]', '_', recipe['title']+' - '+recipe['source'])[:120]


def initialize(database):
    with closing(database()) as db, db:
        db.execute('''CREATE TABLE IF NOT EXISTS mm_tome_jobs(id TEXT PRIMARY KEY,
            request_id INTEGER NOT NULL, recipe TEXT NOT NULL, state TEXT NOT NULL,
            result TEXT NOT NULL DEFAULT '{}', detail TEXT NOT NULL DEFAULT '',
            updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')


def assembly_destination(config):
    # Planning policies do not change the already-approved publication target.
    # Keep every other field, including unknown future destination settings.
    return {key: value for key, value in (config or {}).items()
            if key not in {'automatic', 'wikipedia', 'accept_unconfirmed_edition', 'optional_fractions'}}


def same_targets(saved, current):
    if saved is None:
        return False
    return ({**saved, 'assembly': assembly_destination(saved.get('assembly'))} ==
            {**current, 'assembly': assembly_destination(current.get('assembly'))})


def series_jobs(settings, database, request_id):
    initialize(database)
    with closing(database()) as db:
        db.row_factory = sqlite3.Row
        item = db.execute('SELECT * FROM mm_requests WHERE id=? AND server=?',
                          (int(request_id),settings.get('suwayomi',{}).get('url',''))).fetchone() if db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_requests'").fetchone() else None
        target = series_target(database,item) if item else None
        rows = db.execute('SELECT id,recipe,state,result,request_id FROM mm_tome_jobs ORDER BY updated,id').fetchall()
    output = []
    for key, raw, state, result, owner in rows:
        recipe = json.loads(raw)
        if item:
            matches = recipe.get('server')==item['server'] and recipe.get('reading_series',reading_series_name(recipe.get('title','')))==target
        else:
            matches = owner==int(request_id)
        if matches:
            output.append((key,recipe,state,json.loads(result)))
    return output


def recipes(settings, database, request_id):
    initialize(database)
    with closing(database()) as db, db:
        row = db.execute('SELECT manga_id,title,source_name,server FROM mm_requests WHERE id=?', (int(request_id),)).fetchone()
    if not row or row[3] != settings.get('suwayomi', {}).get('url'):
        raise ValueError(_l('Demande introuvable pour ce serveur.'))
    path = Path(os.environ.get('MANGA_ASSEMBLY_REGISTRY', '/assembly-config/registry.json'))
    if not path.is_file():
        return []
    registry = json.loads(path.read_text())
    entries = [x for x in registry.get('series', []) if x.get('manga_id') == row[0] and x.get('source_name') == row[2]]
    output = []
    for entry in entries:
        for volume in entry.get('volumes', []):
            if not (volume.get('verified') and volume.get('published') and volume.get('auto_approved')):
                continue
            recipe = dict(volume, title=row[1], manga_id=row[0], server=row[3], source=row[2], folder=entry['folder'], provider_id=entry.get('provider_id',''))
            recipe['id'] = hashlib.sha256(json.dumps([row[3],row[0],entry['folder'],str(volume['volume']),volume['chapters']],sort_keys=True).encode()).hexdigest()[:24]
            output.append(recipe)
    return output


def set_jellyfin_volume_title(item, series, label):
    locked = item.get('LockedFields') or []
    if item.get('LockData') or 'Name' in locked:
        return False
    item['Name'] = series + ' · ' + label
    item['LockedFields'] = [*locked, 'Name']
    return True


def renamed_archive(root, title, unit, reading, number):
    """Only trust a renamed download when the existing reading link proves identity."""
    folder = downloaded_series_folder(root, unit['source'], title)
    if reading.is_symlink() or not reading.is_file():
        return None
    candidates = [p for p in folder.iterdir() if chapter_file_number(p.name) == Decimal(str(number))
                  and not p.is_symlink() and p.is_file() and p.samefile(reading)]
    return candidates[0] if len(candidates) == 1 else None


def inputs(recipe, settings, graph, database=None):
    import work_identity
    work_identity.validate(work_identity.source_ids(settings['suwayomi'], graph,
        [recipe['manga_id']] + [u['manga_id'] for u in recipe.get('source_units', []) if u.get('manga_id')]), recipe.get('provider_id'))
    data = graph(settings['suwayomi'], '''query LocalChapters($id:Int!){manga(id:$id){chapters{nodes{id chapterNumber isDownloaded}}}}''', {'id':recipe['manga_id']})
    chapters = data['manga']['chapters']['nodes']
    units = {Decimal(str(u['number'])):u for u in recipe.get('source_units', [])}
    catalogues = {recipe['manga_id']:chapters}
    verified = {}
    root = Path(os.environ.get('MANGA_ASSEMBLY_SOURCES', '/sources')).resolve()
    folder = (root / recipe['folder']).resolve()
    if not folder.is_relative_to(root):
        raise ValueError(_l('Dossier source hors de la bibliothèque autorisée.'))
    files, ids = [], []
    for number in recipe['chapters']:
        unit = units.get(Decimal(str(number)), {})
        manga_id = unit.get('manga_id', recipe['manga_id'])
        if manga_id not in catalogues:
            catalogues[manga_id] = graph(settings['suwayomi'], '''query LocalChapters($id:Int!){manga(id:$id){chapters{nodes{id chapterNumber isDownloaded}}}}''', {'id':manga_id})['manga']['chapters']['nodes']
        matches = [c for c in catalogues[manga_id] if Decimal(str(c['chapterNumber']).replace(',', '.')) == Decimal(str(number))
                   and (not unit.get('chapter_id') or c['id']==unit['chapter_id'])]
        if len(matches) != 1 or matches[0].get('isDownloaded') is not True:
            raise ValueError(_l('Chapitre manquant ou numérotation ambiguë : ') + str(number))
        if database is not None and manga_id not in verified:
            verified[manga_id] = verified_volume_units(database, {'server': recipe['server'], 'manga_id': manga_id})
        filename = unit.get('file')
        if not filename or Path(filename).name != filename:
            raise ValueError(_l('Archive de chapitre non associée : ') + str(number))
        if native_volume_number(filename) is not None or matches[0]['id'] in verified.get(manga_id, {}):
            raise ValueError(_l('Cette archive est déjà un tome et doit être publiée telle quelle.'))
        unit_folder = root / unit.get('folder', recipe['folder'])
        raw_path = unit_folder / filename
        path = raw_path.resolve()
        if (database and not raw_path.exists() and not raw_path.is_symlink()
                and unit_folder.resolve().is_relative_to(root) and unit.get('source')
                and unit.get('chapter_id') and recipe.get('reading_series')):
            with closing(database()) as db:
                db.row_factory = sqlite3.Row
                rows = db.execute('SELECT * FROM mm_chapter_files WHERE server=? AND series=?',
                                  (recipe['server'], recipe['reading_series'])).fetchall()
            records = [r for r in rows
                       if not r['retired'] and r['manga_id'] == manga_id
                       and r['chapter_id'] == unit['chapter_id'] and r['file'] == filename
                       and r['folder'] == unit.get('folder') and r['source'] == unit['source']]
            if len(records) == 1:
                output = Path(os.environ.get('MANGA_ASSEMBLY_OUTPUT','/assembled')).resolve()
                reading = output / recipe['reading_series'] / records[0]['link_name']
                if reading.resolve().is_relative_to(output):
                    title = graph(settings['suwayomi'], 'query CurrentTitle($id:Int!){manga(id:$id){title}}',
                                  {'id':manga_id})['manga']['title']
                    recovered = renamed_archive(root, title, unit, reading, number)
                    if recovered:
                        raw_path, unit_folder, path = recovered, recovered.parent, recovered.resolve()
                        unit = dict(unit, file=recovered.name, folder=str(unit_folder.relative_to(root)),
                                    link_name=records[0]['link_name'])
                        recipe['source_units'] = [unit if Decimal(str(u['number'])) == Decimal(str(number))
                                                  else u for u in recipe['source_units']]
        if raw_path.is_symlink() or not unit_folder.resolve().is_relative_to(root) or not path.is_relative_to(unit_folder.resolve()) or not path.is_file():
            raise ValueError(_l('Archive importée introuvable : ') + str(number))
        if time.time() - path.stat().st_mtime < 600:
            raise ValueError(_l('Téléchargement récent : attendre dix minutes de stabilité.'))
        try:
            with zipfile.ZipFile(path) as archive:
                images=[i for i in archive.infolist() if not i.is_dir() and Path(i.filename).suffix.lower() in volume_builder.IMAGES]
                if not images or len(images)>10000 or sum(i.file_size for i in images)>2*1024**3:
                    raise ValueError('Archive vide ou trop volumineuse.')
                if len(images) >= 120:
                    raise ValueError(_l('Nature de l’unité à vérifier : ') + filename + ' contient ' + str(len(images)) + _l(' images. Un tome d’origine doit être confirmé puis publié sans réassemblage.'))
                for image in images:
                    if not 0 < image.file_size <= 64*1024**2:
                        raise ValueError('Page vide ou trop volumineuse.')
                    with archive.open(image) as page:header=page.read(32)
                    if not (header.startswith((b'\xff\xd8\xff',b'\x89PNG\r\n\x1a\n',b'GIF87a',b'GIF89a',b'BM')) or header[:4]==b'RIFF' and header[8:12]==b'WEBP' or header[4:8]==b'ftyp' and any(v in header for v in [b'avif',b'avis'])):
                        raise ValueError(_l('Format image invalide dans ') + filename)
        except zipfile.BadZipFile as error:
            raise ValueError('Archive CBZ invalide : '+filename) from error
        files.append(path); ids.append(matches[0]['id'])
    if len({tuple(volume_builder.sig(path)[:2]) for path in files}) != len(files):
        raise ValueError(_l('Une archive est associée à plusieurs chapitres.'))
    return files, ids


def recipe_from_form(item, form, number, database=None):
    if item.get('kind') == 'webtoon':
        raise ValueError(_l('Les Webtoons sont organisés en épisodes.'))
    raw_numbers = [form.get('volume', ''), *form.get('chapters', '').split()]
    if any(not re.fullmatch(r'\d{1,7}(?:[.,]\d{1,8})?', n) for n in raw_numbers):
        raise ValueError(_l('Les numéros de tome et de chapitre doivent être numériques.'))
    volume = number(form.get('volume'))
    chapters = [number(line.strip()) for line in form.get('chapters', '').splitlines() if line.strip()]
    reference = form.get('references', '').strip()
    if volume is None or None in chapters or not 1 <= len(chapters) <= 250 or len(set(chapters)) != len(chapters):
        raise ValueError(_l('Indique un numéro de tome et un sommaire sans doublons.'))
    if not reference or len(reference) > 4000 or not form.get('edition', '').strip():
        raise ValueError(_l('Indique l’édition et la référence du sommaire.'))
    title, source = item['title'], item['source_name']
    root = Path(os.environ.get('MANGA_ASSEMBLY_SOURCES', '/sources')).resolve()
    folder = downloaded_series_folder(root, source, title)
    matches = {}
    for path in folder.glob('*.cbz'):
        chapter = chapter_file_number(path.name)
        if chapter is not None and not path.is_symlink():
            matches.setdefault(chapter, []).append(path.name)
    registry = {number(unit['number']):unit for unit in registered_chapters(database,item)}
    for n, unit in registry.items():
        matches[n] = [unit['file']]
    ambiguous = [str(n) for n in chapters if len(matches.get(n, [])) > 1]
    if ambiguous:
        raise ValueError(_l('Plusieurs CBZ correspondent aux chapitres : ') + ', '.join(ambiguous))
    missing = [str(n) for n in chapters if n not in matches]
    if missing:
        raise ValueError(_l('CBZ absents pour les chapitres : ') + ', '.join(missing) + _l('. Complète les chapitres ou corrige le sommaire avant d’assembler.'))
    chapters = [n for n in chapters if n in matches]
    if not chapters:
        raise ValueError(_l('Aucun CBZ correspondant au sommaire.'))
    chapters = [format(n.normalize(), 'f') for n in sorted(chapters)]
    return dict(title=series_target(database, item) if database else title, source=source, manga_id=item['manga_id'], server=item['server'], volume=format(volume.normalize(), 'f'), chapters=chapters, folder=str(folder.relative_to(root)), source_units=[dict({'number': n, 'file': matches[number(n)][0]}, **{key: registry[number(n)][key] for key in ['folder', 'manga_id', 'chapter_id', 'source', 'link_name']}) if number(n) in registry else {'number': n, 'file': matches[number(n)][0]} for n in chapters], reading_series=series_target(database, item) if database else reading_series_name(title), edition=form['edition'].strip(), provider_id=str(uuid.UUID(form['provider_id'])) if form.get('provider_id') else '', sources=[reference], approved_in_ui=True, missing_chapters=missing)


def enqueue(settings, database, graph, request_id, volume, reenrich=False, approved_recipe=None):
    initialize(database)
    candidates = [approved_recipe] if approved_recipe else [r for r in recipes(settings,database,request_id) if str(r['volume']) == str(volume)]
    if reenrich:
        allowed = {key for key,recipe,_,_ in series_jobs(settings,database,request_id) if Decimal(str(recipe['volume']))==Decimal(str(volume))}
        with closing(database()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            matches = [(key, json.loads(raw), state, json.loads(result)) for key, raw, state, result in
                       db.execute('SELECT id,recipe,state,result FROM mm_tome_jobs')
                       if key in allowed
                       and Decimal(str(json.loads(raw)['volume'])) == Decimal(str(volume))
                       and json.loads(raw).get('server') == settings.get('suwayomi', {}).get('url')]
            if len(matches) != 1:
                raise ValueError(_l('Un tome assemblé unique est requis pour relancer les métadonnées.'))
            key, approved, state, previous = matches[0]
            if state != 'done':
                return key
            if not settings.get('komf', {}).get('url') or not (approved.get('provider_id') or previous.get('komga_series')):
                raise ValueError(_l('Une référence MangaDex ou une série Komga indexée est nécessaire, avec une connexion Komf.'))
            targets = {'assembly': settings['assembly'], 'komga': settings['komga']['url'], 'komf': settings.get('komf',{}).get('url',''), 'jellyfin': settings['jellyfin']['url']}
            if not same_targets(approved.get('targets'), targets):
                raise ValueError(_l('Les destinations ont changé depuis cet assemblage.'))
            for field in ['komf_accepted', 'metadata_warning', 'metadata_verified', 'provider_cover']:
                previous.pop(field, None)
            db.execute("UPDATE mm_tome_jobs SET state='metadata',result=?,detail='',updated=CURRENT_TIMESTAMP WHERE id=?", (json.dumps(previous), key))
            return key
    if len(candidates) != 1:
        raise ValueError(_l('Sommaire complet et approuvé requis avant assemblage.'))
    recipe = candidates[0]
    if approved_recipe:
        recipe['id'] = hashlib.sha256(json.dumps([recipe['server'], recipe['manga_id'], recipe['folder'], recipe['volume'], recipe['chapters'], recipe.get('missing_chapters', [])]).encode()).hexdigest()[:24]
    inputs(recipe,settings,graph,database)
    if not settings.get('assembly', {}).get('enabled'):
        raise ValueError(_l('La sortie d’assemblage doit être configurée.'))
    recipe['targets'] = {'assembly': settings['assembly'], 'komga': settings['komga']['url'], 'komf': settings.get('komf',{}).get('url',''), 'jellyfin': settings['jellyfin']['url']}
    with closing(database()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        for key, raw, state in db.execute('SELECT id,recipe,state FROM mm_tome_jobs'):
            existing = json.loads(raw)
            same_series = (existing.get('reading_series',reading_series_name(existing.get('title','')))) == recipe.get('reading_series',reading_series_name(recipe.get('title','')))
            if existing.get('server') != recipe.get('server') or not same_series or Decimal(str(existing['volume'])) != Decimal(str(recipe['volume'])):
                continue
            same_contents = {Decimal(str(n)) for n in existing['chapters']} == {Decimal(str(n)) for n in recipe['chapters']}
            if state != 'error':
                if not same_contents:
                    raise ValueError(_l('Ce tome est déjà en cours ou disponible avec un autre sommaire. Vérifiez son suivi.'))
                return key
            if same_contents:
                recipe['id'] = key
        db.execute("INSERT OR IGNORE INTO mm_tome_jobs(id,request_id,recipe,state) VALUES(?,?,?,'queued')", (recipe['id'],int(request_id),json.dumps(recipe)))
        old = db.execute('SELECT state,result,recipe FROM mm_tome_jobs WHERE id=?',(recipe['id'],)).fetchone()
        if old[0] == 'error':
            previous=json.loads(old[1]); approved=json.loads(old[2])
            if previous.get('content_review', {}).get('status') == 'quarantined':
                raise ValueError(_l('Cet assemblage est en quarantaine ; vérifiez ses originaux avant toute nouvelle demande.'))
            if not same_targets(approved.get('targets'), recipe['targets']):
                raise ValueError(_l('Les destinations ont changé. Une nouvelle validation est nécessaire.'))
            resume=previous.get('resume_state','queued')
            if resume not in {'queued', 'indexing', 'metadata', 'metadata_check', 'jellyfin'}:
                raise ValueError(_l('Étape de reprise inconnue ; vérification manuelle nécessaire.'))
            if resume == 'queued' and previous.get('relative'):
                raise ValueError(_l('Le fichier déjà préparé doit être contrôlé avant reprise.'))
            db.execute("UPDATE mm_tome_jobs SET state=?,detail='',updated=CURRENT_TIMESTAMP WHERE id=?",(resume,recipe['id']))
    return recipe['id']


def retry_saved_job(settings, database, graph, request_id, volume):
    """Explicitly retry one failed, persisted job without reconstructing its recipe."""
    try:
        wanted = Decimal(str(volume))
        if not wanted.is_finite() or wanted <= 0:
            raise ValueError(_l('Numéro de tome invalide.'))
    except ArithmeticError as error:
        raise ValueError(_l('Numéro de tome invalide.')) from error
    candidates = [recipe for _, recipe, state, result in series_jobs(settings, database, request_id)
                  if state == 'error' and Decimal(str(recipe['volume'])) == wanted
                  and result.get('resume_state') in {'queued', 'indexing', 'metadata', 'metadata_check', 'jellyfin'}
                  and result.get('content_review', {}).get('status') != 'quarantined']
    if len(candidates) != 1:
        raise ValueError(_l('Une tâche échouée unique et hors quarantaine est requise pour reprendre ce tome.'))
    return enqueue(settings, database, graph, request_id, volume, approved_recipe=dict(candidates[0]))


def tome_contents(result):
    return '\n'.join((f"{_l('Chapitre ')}{chapter['label']} — page {chapter['startPage']}" for chapter in result.get('chapters', [])))


def update(database, job, state, result, detail=''):
    with closing(database()) as db, db:
        db.execute('UPDATE mm_tome_jobs SET state=?,result=?,detail=?,updated=CURRENT_TIMESTAMP WHERE id=?', (state,json.dumps(result),detail,job))
        if state == 'done' and db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_reading_order_clock'").fetchone():
            db.execute('DELETE FROM mm_reading_order_clock')


JELLYFIN_SERVICE_USERS = {}


def jellyfin_item(service, request, item_id):
    """Read a full DTO with an explicit admin when an API key has no user."""
    from urllib.parse import urlencode
    key = (service.get('url'), hashlib.sha256(service.get('secret','').encode()).hexdigest())
    cached = JELLYFIN_SERVICE_USERS.get(key)
    user = cached[0] if cached and time.time()-cached[1]<300 else None
    path = 'Items/'+item_id
    if user:
        path += '?'+urlencode({'UserId':user})
    try:
        return request(service,path,jellyfin_token=service['secret'])
    except HTTPError as error:
        if error.code != 400 or user:
            raise
    users = request(service,'Users',jellyfin_token=service['secret'])
    admins = [u for u in users if u.get('Policy',{}).get('IsAdministrator') and not u.get('Policy',{}).get('IsDisabled')]
    if not admins:
        raise ValueError(_l('Un compte administrateur Jellyfin actif est requis pour vérifier les tomes.'))
    user = admins[0]['Id']
    result = request(service,'Items/'+item_id+'?'+urlencode({'UserId':user}),jellyfin_token=service['secret'])
    JELLYFIN_SERVICE_USERS[key] = (user,time.time())
    return result


def sync_reading_order(settings,database,request):
    cfg = settings.get('assembly',{})
    if not cfg.get('enabled') or not cfg.get('komga_library') or not cfg.get('jellyfin_library'):
        return
    initialize(database)
    key = hashlib.sha256(json.dumps([settings.get('suwayomi'),settings.get('komga',{}).get('url'),settings.get('jellyfin',{}).get('url'),cfg],sort_keys=True).encode()).hexdigest()
    with closing(database()) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS mm_reading_order_clock(id TEXT PRIMARY KEY,checked REAL NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS mm_reading_order_journal(id TEXT PRIMARY KEY,original TEXT NOT NULL)')
        previous = db.execute('SELECT checked FROM mm_reading_order_clock WHERE id=?',(key,)).fetchone()
        if previous and time.time()-previous[0]<300:
            return
        db.execute('INSERT OR REPLACE INTO mm_reading_order_clock VALUES(?,?)',(key,time.time()))
        jobs = db.execute("SELECT recipe,result FROM mm_tome_jobs WHERE state='done'").fetchall()
        rows = db.execute('SELECT series,link_name,number FROM mm_chapter_files WHERE server=? AND retired=0',
                          (settings.get('suwayomi',{}).get('url',''),)).fetchall() if db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_chapter_files'").fetchone() else []
    root = Path(os.environ.get('MANGA_ASSEMBLY_OUTPUT','/assembled')).resolve()
    targets = {}
    for series,filename,number in rows:
        relative = Path(series)/filename
        path = root/relative
        if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root):
            targets[str(relative)] = (Decimal(number), reading_sort(number, _l('Chapitre ') + number))
    for raw,res in jobs:
        recipe,result = json.loads(raw),json.loads(res)
        if recipe.get('server')!=settings.get('suwayomi',{}).get('url') or not canonical_publication(recipe):
            continue
        if assembly_destination(recipe.get('targets',{}).get('assembly')) != assembly_destination(cfg):
            continue
        relative = result.get('relative','')
        path = root/relative
        if not relative or not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root):
            continue
        first = min(Decimal(str(n)) for n in recipe['chapters'])
        targets[relative] = (first, reading_sort(first, _l('Tome ') + str(recipe['volume']), True))
    if not targets:
        return
    def journal(service,identifier,fields):
        with closing(database()) as db, db:
            db.execute('INSERT OR IGNORE INTO mm_reading_order_journal VALUES(?,?)',
                       (key+':'+service+':'+identifier,json.dumps(fields)))
    kg = settings['komga']
    for page in range(100):
        books = request(kg,'api/v1/books/list?size=100&page='+str(page),
                        {'condition':{'allOf':[{'libraryId':{'operator':'is','value':cfg['komga_library']}},{'deleted':{'operator':'isFalse'}}]}})
        for book in books.get('content',[]):
            prefix = cfg.get('komga_root','/books').rstrip('/')+'/'
            relative = book.get('url','').removeprefix(prefix) if book.get('url','').startswith(prefix) else ''
            if book.get('libraryId')!=cfg['komga_library'] or relative not in targets:
                continue
            number,_ = targets[relative]
            meta = book.get('metadata',{})
            if Decimal(str(meta.get('numberSort',-1)))!=number or not meta.get('numberSortLock'):
                journal('komga',book['id'],{k:meta.get(k) for k in ['numberSort','numberSortLock']})
                request(kg,'api/v1/books/'+book['id']+'/metadata',{'numberSort':float(number),'numberSortLock':True},method='PATCH')
        if books.get('last',True):
            break
    jf = settings['jellyfin']
    from urllib.parse import urlencode
    for offset in range(0,10000,200):
        data = request(jf,'Items?'+urlencode(dict(ParentId=cfg['jellyfin_library'],Recursive='true',IncludeItemTypes='Book',Fields='Path,SortName',StartIndex=offset,Limit=200)),jellyfin_token=jf['secret'])
        for book in data.get('Items',[]):
            prefix = cfg.get('jellyfin_root','/media/assembled').rstrip('/')+'/'
            relative = book.get('Path','').removeprefix(prefix) if book.get('Path','').startswith(prefix) else ''
            if relative not in targets:
                continue
            _,sort = targets[relative]
            item = jellyfin_item(jf,request,book['Id'])
            if item.get('ForcedSortName')!=sort and item.get('SortName')!=sort:
                journal('jellyfin',book['Id'],{k:item.get(k) for k in ['ForcedSortName','SortName']})
                item['ForcedSortName'] = sort
                request(jf,'Items/'+book['Id'],item,jellyfin_token=jf['secret'])
        if offset+len(data.get('Items',[]))>=data.get('TotalRecordCount',0) or not data.get('Items'):
            break


def sync_tome_covers(settings,database,request):
    if not settings.get('artwork_sync', True):
        return
    cfg=settings.get('assembly',{})
    if not cfg.get('enabled'):return
    initialize(database)
    key=hashlib.sha256(json.dumps([settings.get('komga',{}).get('url'),cfg],sort_keys=True).encode()).hexdigest()
    with closing(database()) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS mm_cover_sync_clock(id TEXT PRIMARY KEY,checked REAL NOT NULL)')
        last=db.execute('SELECT checked FROM mm_cover_sync_clock WHERE id=?',(key,)).fetchone()
        if last and time.time()-last[0]<60:return
        db.execute('INSERT OR REPLACE INTO mm_cover_sync_clock VALUES(?,?)',(key,time.time()))
        jobs=db.execute("SELECT recipe,result FROM mm_tome_jobs WHERE state='done'").fetchall()
    for raw,res in jobs:
        recipe,result=json.loads(raw),json.loads(res)
        if recipe.get('server')!=settings.get('suwayomi',{}).get('url') or assembly_destination(recipe.get('targets',{}).get('assembly')) != assembly_destination(cfg):continue
        digest=result.get('cover_sha256')
        if not result.get('provider_cover') or not digest or not result.get('komga_book'):continue
        kg=settings['komga'];base='api/v1/books/'+result['komga_book']
        book=request(kg,base)
        if book.get('deleted') or book.get('libraryId')!=cfg['komga_library'] or book.get('url')!=cfg['komga_root'].rstrip('/')+'/'+result['relative']:continue
        thumbnails=request(kg,base+'/thumbnails')
        # Preserve any selected dedicated/manual cover. Only replace a generated page.
        if not any(t.get('selected') and t.get('type')=='GENERATED' for t in thumbnails):continue
        for thumbnail in thumbnails:
            if thumbnail.get('type')!='USER_UPLOADED':continue
            _,data=request(kg,base+'/thumbnails/'+thumbnail['id'],image=True)
            if hashlib.sha256(data).hexdigest()==digest:
                request(kg,base+'/thumbnails/'+thumbnail['id']+'/selected',method='PUT')
                break


def tick(settings, database, graph, request, upload_image):
    import fcntl
    lockpath = Path(os.environ.get('MANGA_DB', '/data/settings.sqlite')).parent / 'tome-jobs.lock'
    with lockpath.open('a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return
        _tick(settings,database,graph,request,upload_image)
        maintenance_tasks = (withdraw_due_chapters, sync_reading_order, sync_tome_covers)
        if settings.get('chapter_retirement', {}).get('clean_komga_trash') and chapter_retirement.mode(settings) != 'keep':
            maintenance_tasks += (curate_catalog,)
        for maintenance in maintenance_tasks:
            try:
                maintenance(settings,database,request)
            except (OSError,ValueError,KeyError,TypeError,sqlite3.Error,zipfile.BadZipFile):
                pass  # A catalogue service failure must never interrupt assembly.



def record_retirement_error(database, job, message):
    with closing(database()) as db, db:
        if message:
            db.execute("UPDATE mm_tome_jobs SET result=json_set(result,'$.retirement_error',?) WHERE id=?",
                       (message, job))
        else:
            db.execute("UPDATE mm_tome_jobs SET result=json_remove(result,'$.retirement_error') WHERE id=?", (job,))


def withdraw_due_chapters(settings, database, request):
    import errno
    policy = settings.get('chapter_retirement', {})
    mode = chapter_retirement.mode(settings)
    purge = mode == 'delete'
    cfg = settings.get('assembly', {})
    if not cfg.get('enabled'):
        return
    with closing(database()) as db:
        rows = db.execute("SELECT id,recipe,result,unixepoch(updated) FROM mm_tome_jobs WHERE state='done'").fetchall()
    for job, raw, saved, updated in rows:
        recipe, result = json.loads(raw), json.loads(saved)
        published = result.get('published_at')
        if not purge and published and result.get('withdrawal_manifest'):
            try:
                restore_missing_tome_links(settings, database, request, job, recipe, result)
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
                pass
        if mode == 'keep':
            continue
        if purge:
            published = published or updated
            with closing(database()) as db, db:
                chapter_retirement.initialize(db)
                journal = db.execute('SELECT manifest,complete FROM mm_original_retirement WHERE job=?', (job,)).fetchone()
            if journal and journal[1]:
                continue
        if not published or recipe.get('missing_chapters'):
            continue
        remove_now = purge and not recipe.get('optional_fractions') and not recipe.get('inferred_bonus') and time.time() >= published + policy.get('delay_hours', 24)*3600
        if not remove_now and result.get('withdrawal_done'):
            continue
        if not canonical_publication(recipe) or recipe.get('server') != settings.get('suwayomi', {}).get('url'):
            continue
        root = Path(os.environ.get('MANGA_ASSEMBLY_OUTPUT','/assembled')).resolve()
        name = publication_series(recipe)
        message = None
        try:
            output = root / result['relative']
            if output.parent != root / name or output.parent.is_symlink() or output.is_symlink() or not output.is_file():
                raise chapter_retirement.Blocked(_l('Tome absent ou déplacé dans le dossier de lecture.'))
            komga, jellyfin = settings['komga'], settings['jellyfin']
            token = jellyfin['secret']
            targets = recipe.get('targets', {})
            if targets.get('komga') != komga['url'] or targets.get('jellyfin') != jellyfin['url'] or assembly_destination(targets.get('assembly')) != assembly_destination(cfg):
                raise chapter_retirement.Blocked(_l('Les destinations configurées ont changé depuis l’assemblage.'))
            book = request(komga,'api/v1/books/'+result['komga_book'])
            item = jellyfin_item(jellyfin, request, result['jellyfin_item'])
            if book.get('deleted') or book.get('libraryId') != cfg['komga_library'] or book.get('url') != cfg['komga_root'].rstrip('/')+'/'+result['relative']:
                raise chapter_retirement.Blocked(_l('Komga ne trouve plus le tome dans la bibliothèque prévue.'))
            if book.get('media',{}).get('status') != 'READY' or book['media'].get('pagesCount') != result['totalPages']:
                raise chapter_retirement.Blocked(_l('Komga ne confirme pas encore que toutes les pages du tome sont lisibles.'))
            if item.get('Path') != cfg['jellyfin_root'].rstrip('/')+'/'+result['relative']:
                raise chapter_retirement.Blocked(_l('Jellyfin ne confirme pas le tome à son emplacement de publication.'))
            signature = chapter_retirement.file_signature(output)
            if signature != result.get('published_signature') and (not remove_now or result.get('published_signature')):
                raise chapter_retirement.Blocked(_l('Le fichier du tome a changé depuis sa publication.'))
            with zipfile.ZipFile(output) as archive:
                pages = sum(not entry.is_dir() and Path(entry.filename).suffix.lower() in volume_builder.IMAGES
                            for entry in archive.infolist())
                if pages != result['totalPages'] or archive.testzip() is not None:
                    raise chapter_retirement.Blocked(_l('Le tome ne passe plus le contrôle de ses pages.'))
            if remove_now:
                sources, reading = chapter_retirement.roots()
                if journal:
                    manifest = json.loads(journal[0])
                else:
                    manifest = chapter_retirement.plan(recipe, result, name, sources, reading, output, signature)
                    with closing(database()) as db, db:
                        db.execute('INSERT INTO mm_original_retirement(job,server,series,manifest) VALUES(?,?,?,?)',
                                   (job, recipe['server'], name, json.dumps(manifest)))
                chapter_retirement.remove_originals(database, job, manifest)
                request(komga, 'api/v1/libraries/'+cfg['komga_library']+'/scan', method='POST')
                request(jellyfin, 'Library/Refresh', method='POST', jellyfin_token=token)
                with closing(database()) as db, db:
                    db.execute('UPDATE mm_original_retirement SET complete=1 WHERE job=?', (job,))
            else:
                withdraw_chapter_links(settings,database,request,job,recipe,result,output,name)
        except chapter_retirement.Blocked as error:
            message = str(error)
        except zipfile.BadZipFile:
            message = _l('Le tome ou un chapitre source ne peut pas être lu comme archive CBZ.')
        except OSError as error:
            message = (_l('Accès en écriture refusé dans le dossier des chapitres ou de lecture.') if error.errno in {errno.EACCES, errno.EPERM, errno.EROFS} else _l('Un fichier ou un service de lecture est momentanément inaccessible.'))
        except (ValueError, KeyError, TypeError, sqlite3.Error):
            message = _l('Le journal du tome ou la réponse du service de lecture est incomplet.')
        record_retirement_error(database, job, message)
        if message:
            continue
        return


def restore_missing_tome_links(settings, database, request, job, recipe, result):
    """Restore only verified originals in the existing reading directory."""
    cfg = settings['assembly']
    targets = recipe.get('targets', {})
    if (assembly_destination(targets.get('assembly')) != assembly_destination(cfg) or targets.get('komga') != settings['komga']['url']
            or targets.get('jellyfin') != settings['jellyfin']['url']
            or recipe.get('server') != settings['suwayomi']['url']):
        return
    root = Path(os.environ.get('MANGA_ASSEMBLY_OUTPUT', '/assembled')).resolve()
    folder = root / publication_series(recipe)
    output = root / result['relative']
    if (output.parent != folder or folder.is_symlink() or not folder.is_dir()
            or output.exists() or output.is_symlink()):
        return
    sources = Path(os.environ.get('MANGA_ASSEMBLY_SOURCES', '/sources')).resolve()
    pairs = []
    for unit, signature in zip(recipe['source_units'], result['inputSignatures'], strict=True):
        filename = unit['file']
        link_name = unit.get('link_name', filename)
        if any(Path(name).name != name or name in ('', '.', '..') for name in (filename, link_name)):
            return
        source = sources / unit.get('folder', recipe['folder']) / filename
        link = folder / link_name
        if (link == output or link.is_symlink() or source.is_symlink()
                or not source.resolve().is_relative_to(sources) or volume_builder.sig(source) != signature
                or (link.exists() and not link.samefile(source))):
            return
        pairs.append((source, link))
    for source, link in pairs:
        if not link.exists():
            os.link(source, link, follow_symlinks=False)
    request(settings['komga'], 'api/v1/libraries/'+cfg['komga_library']+'/scan', method='POST')
    request(settings['jellyfin'], 'Library/Refresh', method='POST', jellyfin_token=settings['jellyfin']['secret'])
    with closing(database()) as db, db:
        for unit in recipe['source_units']:
            db.execute('UPDATE mm_chapter_files SET retired=0 WHERE server=? AND series=? AND number=? AND folder=? AND file=?',
                       (recipe['server'], folder.name, str(Decimal(str(unit['number'])).normalize()),
                        unit.get('folder', recipe['folder']), unit['file']))
        result.pop('withdrawal_manifest', None)
        result.pop('withdrawal_done', None)
        result['published_at'] = time.time()
        db.execute('UPDATE mm_tome_jobs SET result=?, detail=? WHERE id=?', (json.dumps(result), _l('Tome absent. Liens des chapitres restaurés, réindexation demandée.'), job))


def extend_published(settings, database, graph, job, old, result, row):
    """Append one referenced extra without changing existing page positions or book paths."""
    targets = {'assembly':settings['assembly'], 'komga':settings['komga']['url'],
               'komf':settings.get('komf',{}).get('url',''), 'jellyfin':settings['jellyfin']['url']}
    if (old.get('approval_basis') != 'unconfirmed_edition_policy' or old.get('approved_in_ui')
            or not same_targets(old.get('targets'), targets) or old['server'] != settings['suwayomi']['url']
            or not result.get('published_signature') or not result.get('withdrawal_done')
            or old['sources'] != [row['reference'].get('url')] or old.get('missing_chapters')
            or row.get('provider_hint_differences') or not row.get('inferred_bonus')
            or row['chapters'][-1] != row['inferred_bonus'] or row['chapters'][:-1] != old['chapters']
            or row['units'][:-1] != old['source_units'] or result.get('content_review')):
        return False
    root = Path(os.environ.get('MANGA_ASSEMBLY_OUTPUT','/assembled')).resolve()
    output = root / result['relative']
    if (output.parent != root / publication_series(old) or not output.resolve().is_relative_to(root)
            or output.is_symlink() or output.stat().st_nlink != 1
            or volume_builder.sig(output) != result['published_signature']):
        return False
    recipe = dict(old, chapters=row['chapters'], source_units=row['units'],
                  inferred_bonus=row['inferred_bonus'], plan_fingerprint=row['fingerprint'])
    files, ids = inputs(recipe, settings, graph, database)
    if ids[:-1] != result['chapter_ids'] or [volume_builder.sig(p) for p in files[:-1]] != result['inputSignatures']:
        return False
    backup = output.with_name('.'+output.name+'.before-extra.bak')
    if backup.exists() or backup.is_symlink():
        return False
    staged = output.with_name('.'+uuid.uuid4().hex+'.staged')
    built = volume_builder.build_volume(files, staged, recipe['title'], str(recipe['volume']), recipe['chapters'],
                                        notes=_l('Sources conservées. Référence : ') + ' '.join(recipe['sources']))
    try:
        def images(archive):
            return [(i.filename,i.CRC,i.file_size) for i in archive.infolist() if i.filename != 'ComicInfo.xml']
        with zipfile.ZipFile(output) as before, zipfile.ZipFile(staged) as after:
            original = images(before)
            if not original or original != images(after)[:len(original)] or before.testzip():
                return False
        if built['chapters'][:-1] != result['chapters']:
            return False
        updated = dict(result, **built, chapter_ids=ids, output_bytes=staged.stat().st_size,
                       previous_archive=backup.name, published_signature=volume_builder.sig(staged))
        for field in ('scan_requested','jellyfin_scan','withdrawal_done','published_at'):
            updated.pop(field,None)
        swapped = False
        try:
            with closing(database()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                saved = db.execute("SELECT recipe,result FROM mm_tome_jobs WHERE id=? AND state='done'",(job,)).fetchone()
                if (not saved or json.loads(saved[0]) != old or json.loads(saved[1]) != result
                        or volume_builder.sig(output) != result['published_signature']):
                    return False
                os.link(output,backup)
                os.replace(staged,output)
                swapped = True
                db.execute("UPDATE mm_tome_jobs SET recipe=?,result=?,state='indexing',detail='',updated=CURRENT_TIMESTAMP WHERE id=?",
                           (json.dumps(recipe),json.dumps(updated),job))
        except Exception:
            if swapped:
                os.replace(backup,output)
            raise
        return True
    finally:
        staged.unlink(missing_ok=True)


def withdraw_chapter_links(settings,database,request,job,recipe,result,output,name):
    cfg = settings['assembly']
    komga, jellyfin = settings['komga'], settings['jellyfin']
    token = jellyfin['secret']
    if [Decimal(str(unit['number'])) for unit in recipe['source_units']] != [Decimal(str(chapter)) for chapter in recipe['chapters']]:
        raise chapter_retirement.Blocked(_l('Les chapitres du tome ne correspondent pas au journal.'))
    source_root = Path(os.environ.get('MANGA_ASSEMBLY_SOURCES','/sources')).resolve()
    source_folder = (source_root / recipe['folder']).resolve()
    if not source_folder.is_relative_to(source_root):
        raise chapter_retirement.Blocked(_l('Dossier source hors de la bibliothèque autorisée.'))
    links = []
    for unit, signature in zip(recipe['source_units'], result['inputSignatures'], strict=True):
        filename = unit['file']
        if Path(filename).name != filename:
            raise chapter_retirement.Blocked(_l('Nom de chapitre invalide.'))
        source = source_root / unit.get('folder', recipe['folder']) / filename
        if not source.resolve().is_relative_to(source_root):
            raise chapter_retirement.Blocked(_l('Chapitre source hors du dossier autorisé.'))
        link_name = unit.get('link_name',filename)
        if Path(link_name).name != link_name:
            raise chapter_retirement.Blocked(_l('Nom de lien publié invalide.'))
        published = output.parent / link_name
        if source.is_symlink() or volume_builder.sig(source) != signature:
            raise chapter_retirement.Blocked(_l('L’archive d’un chapitre source a changé.'))
        if published.exists() or published.is_symlink():
            if published == output or published.is_symlink() or not published.samefile(source):
                raise chapter_retirement.Blocked(_l('Le lien dans la bibliothèque ne pointe pas vers l’archive source attendue.'))
            links.append((published, source))
    result['withdrawal_manifest'] = [unit['file'] for unit in recipe['source_units']]
    with closing(database()) as db, db:
        db.execute('UPDATE mm_tome_jobs SET result=? WHERE id=?', (json.dumps(result), job))
    with closing(database()) as db, db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_chapter_files'").fetchone():
            for unit, chapter_id in zip(recipe['source_units'], result['chapter_ids'], strict=True):
                filename = unit['file']
                changed = db.execute('INSERT INTO mm_chapter_files(server,series,number,folder,file,link_name,manga_id,chapter_id,source,retired)\n                    VALUES(?,?,?,?,?,?,?,?,?,1) ON CONFLICT(server,series,number) DO UPDATE SET retired=1\n                    WHERE folder=excluded.folder AND file=excluded.file', (recipe['server'], name, str(Decimal(str(unit['number'])).normalize()), unit.get('folder', recipe['folder']), filename, unit.get('link_name', filename), unit.get('manga_id', recipe['manga_id']), unit.get('chapter_id', chapter_id), unit.get('source', recipe['source']))).rowcount
                if not changed:
                    raise chapter_retirement.Blocked(_l('La provenance enregistrée a changé avant le retrait des liens.'))
    for path, source in links:
        if (volume_builder.sig(output) != result['published_signature']
                or path.is_symlink() or source.is_symlink() or not path.samefile(source)):
            raise chapter_retirement.Blocked(_l('Le tome ou le lien de lecture a changé pendant le retrait.'))
        path.unlink()
    request(komga, 'api/v1/libraries/'+cfg['komga_library']+'/scan', method='POST')
    request(jellyfin, 'Library/Refresh', method='POST', jellyfin_token=token)

    result['withdrawal_done'] = True
    with closing(database()) as db, db:
        db.execute('UPDATE mm_tome_jobs SET result=? WHERE id=?', (json.dumps(result), job))

def curate_catalog(settings, database, request, dry_run=False):
    """Komga only purges a whole library: proceed solely for a proven closed set."""
    cfg = settings.get('assembly',{})
    library = cfg.get('komga_library')
    if not cfg.get('enabled') or not library:
        return
    initialize(database)
    with closing(database()) as db, db:
        db.execute('''CREATE TABLE IF NOT EXISTS mm_komga_cleanup(library TEXT PRIMARY KEY,
            state TEXT NOT NULL,detail TEXT NOT NULL,plan TEXT NOT NULL,checked REAL NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS mm_komga_cleanup_journal(id TEXT PRIMARY KEY,
            library TEXT NOT NULL,plan TEXT NOT NULL,created REAL NOT NULL)''')
        previous = db.execute('SELECT state,plan,checked FROM mm_komga_cleanup WHERE library=?',(library,)).fetchone()
        if not dry_run and previous and time.time()-previous[2] < (15 if previous[0] in {'waiting','purging'} else 0 if previous[0]=='preview' else 300):
            return
        jobs = db.execute("SELECT id,recipe,result FROM mm_tome_jobs WHERE state='done'").fetchall()
        chapter_retirement.initialize(db)
        retired = {job: json.loads(raw) for job, raw in
                   db.execute('SELECT job,manifest FROM mm_original_retirement WHERE complete=1')}
    def record(state,detail,plan):
        with closing(database()) as db, db:
            if state=='purging':
                key = hashlib.sha256(json.dumps(plan,sort_keys=True).encode()).hexdigest()
                db.execute('INSERT OR IGNORE INTO mm_komga_cleanup_journal VALUES(?,?,?,?)',
                           (key,library,json.dumps(plan),time.time()))
            db.execute('INSERT OR REPLACE INTO mm_komga_cleanup VALUES(?,?,?,?,?)',
                       (library,state,detail,json.dumps(plan),time.time()))
    plan = {'books':[], 'outputs':{}, 'jobs':[]}
    try:
        root = Path(os.environ.get('MANGA_ASSEMBLY_OUTPUT','/assembled')).resolve()
        sources = Path(os.environ.get('MANGA_ASSEMBLY_SOURCES','/sources')).resolve()
        if not root.is_dir() or not sources.is_dir():
            raise ValueError(_l('Montage de lecture ou sources inaccessible : nettoyage suspendu.'))
        for page in range(100):
            data = request(settings['komga'],'api/v1/books/list?size=100&page='+str(page),
                {'condition':{'allOf':[{'libraryId':{'operator':'is','value':library}},{'deleted':{'operator':'isTrue'}}]}})
            for book in data['content']:
                if book.get('libraryId') != library or book.get('deleted') is not True:
                    raise ValueError(_l('Komga a retourné une entrée hors de la corbeille Manga.'))
                plan['books'].append(book)
            if data.get('last') is True:
                break
        else:
            raise ValueError(_l('Corbeille trop volumineuse pour un contrôle complet.'))
        pending = {book['url'] for book in plan['books']}
        for key, raw, result_raw in jobs:
            recipe, result = json.loads(raw),json.loads(result_raw)
            journal = retired.get(key)
            if not canonical_publication(recipe) or recipe.get('missing_chapters') or not (result.get('withdrawal_manifest') or journal):
                continue
            if recipe.get('targets',{}).get('assembly',{}).get('komga_library') != library or recipe.get('server') != settings.get('suwayomi',{}).get('url'):
                continue
            if recipe.get('targets',{}).get('komga') != settings.get('komga',{}).get('url'):
                continue
            relative = Path(result['relative'])
            units = recipe['source_units']
            candidates = [(unit, cfg.get('komga_root','/books').rstrip('/')+'/' +
                           str(relative.parent / unit.get('link_name',unit['file']))) for unit in units]
            if not any(url in pending for _, url in candidates):
                continue
            output = root / relative
            if output.is_symlink() or not output.resolve().is_relative_to(root) or not output.is_file():
                raise ValueError(_l('Un tome de remplacement est absent : nettoyage suspendu.'))
            signature = volume_builder.sig(output)
            if result.get('published_signature') and result['published_signature'] != signature:
                raise ValueError(_l('Le tome a changé depuis sa publication : nettoyage suspendu.'))
            if journal and (journal['output'] != str(relative) or journal['signature'] != signature
                            or journal['reading_identity'] != chapter_retirement.directory_identity(root)
                            or journal['sources_identity'] != chapter_retirement.directory_identity(sources)):
                raise ValueError(_l('Le journal de retrait ne correspond plus au tome ou à son stockage.'))
            old = json.loads(previous[1]) if previous else {}
            if old.get('outputs',{}).get(str(relative)) != signature:
                with zipfile.ZipFile(output) as archive:
                    images = [i for i in archive.infolist() if not i.is_dir() and Path(i.filename).suffix.lower() in volume_builder.IMAGES]
                    if len(images)!=result['totalPages'] or archive.testzip() is not None:
                        raise ValueError(_l('Le tome de remplacement ne passe pas la vérification d’intégrité.'))
            book = request(settings['komga'],'api/v1/books/'+result['komga_book'])
            expected = cfg.get('komga_root','/books').rstrip('/')+'/'+str(relative)
            if book.get('deleted') or book.get('libraryId')!=library or book.get('url')!=expected or book.get('media',{}).get('status')!='READY' or book['media'].get('pagesCount')!=result['totalPages']:
                raise ValueError(_l('Le tome de remplacement n’est pas confirmé dans Komga.'))
            jf = settings['jellyfin']
            item = jellyfin_item(jf,request,result['jellyfin_item'])
            if item.get('Path')!=cfg.get('jellyfin_root','/media/assembled').rstrip('/')+'/'+str(relative):
                raise ValueError(_l('Le tome de remplacement n’est pas confirmé dans Jellyfin.'))
            plan['outputs'][str(relative)] = signature
            plan['jobs'].append(key)
            if len(units)!=len(result['inputSignatures']):
                raise ValueError(_l('Journal des originaux incomplet.'))
            verified_removed = {(path, link): sig for _, path, link, sig in journal['units']} if journal else {}
            for (unit, url), sig in zip(candidates,result['inputSignatures'],strict=True):
                if url not in pending:
                    continue
                relative_source = Path(unit.get('folder',recipe['folder'])) / unit['file']
                source = chapter_retirement.inside(sources, relative_source)
                link_name = unit.get('link_name',unit['file'])
                if Path(link_name).name!=link_name or not source.parent.is_dir():
                    raise ValueError(_l('Un original est absent ou modifié : nettoyage suspendu.'))
                try:
                    original_signature = chapter_retirement.file_signature(source)
                except FileNotFoundError:
                    original_signature = verified_removed.get((str(relative_source), link_name))
                if original_signature != sig:
                    raise ValueError(_l('Un original est absent ou modifié : nettoyage suspendu.'))
                link = output.parent / link_name
                if link.exists() or link.is_symlink():
                    raise ValueError(_l('Un chapitre à nettoyer est encore présent dans le dossier de lecture.'))
                pending.remove(url)
        if pending:
            raise ValueError(_l('La corbeille contient une entrée étrangère aux chapitres remplacés : aucune purge.'))
        if not plan['books']:
            old_count = len(json.loads(previous[1]).get('books',[])) if previous else 0
            detail = f"{_l('Nettoyage terminé · ')}{old_count}{_l(' fiches remplacées retirées.')}" if old_count else _l('Catalogue propre · aucune fiche de chapitre à retirer.')
            record('done',detail,plan)
            return
        ids = sorted(b['id'] for b in plan['books'])
        if dry_run:
            record('preview', str(len(ids)) + _l(' fiches remplacées vérifiées · aucune purge effectuée.'), plan)
            return
        old = json.loads(previous[1]) if previous else {}
        if not previous or previous[0] not in {'waiting','purging'} or ids!=sorted(b['id'] for b in old.get('books',[])) or plan['outputs']!=old.get('outputs'):
            record('waiting', str(len(ids)) + _l(' fiches de chapitres vérifiées · second contrôle en attente.'), plan)
            return
        # Retain the metadata journal before asking Komga to discard its records.
        record('purging', str(len(ids)) + _l(' fiches remplacées · purge Komga demandée.'), plan)
        request(settings['komga'],'api/v1/libraries/'+library+'/empty-trash',method='POST')
    except (OSError,ValueError,KeyError,TypeError,zipfile.BadZipFile) as error:
        record('blocked', str(error)[:300] if isinstance(error, ValueError) else _l('Vérification impossible · nettoyage suspendu.'), plan)


def retire_covered_links(output, source_signatures, journal):
    """Move verified chapter links out of the scanned series, reversibly."""
    archive = Path(journal).resolve()
    if archive.is_relative_to(output.parent.parent.resolve()):
        raise ValueError(_l('La sauvegarde des liens doit être hors du dossier scanné.'))
    archive.mkdir(parents=True, exist_ok=True)
    signatures = {tuple(signature) for signature in source_signatures}
    moved = []
    for path in output.parent.glob('*.cbz'):
        if path == output or path.is_symlink() or tuple(volume_builder.sig(path)) not in signatures:
            continue
        if path.stat().st_nlink < 2 or (archive / path.name).exists():
            raise ValueError(_l('Le lien de chapitre ne peut pas être archivé en toute sécurité.'))
        moved.append(path)
    try:
        for path in moved:
            path.rename(archive / path.name)
    except OSError:
        for path in moved:
            saved = archive / path.name
            if saved.exists():
                saved.rename(path)
        raise
    return sorted(path.name for path in archive.iterdir() if tuple(volume_builder.sig(path)) in signatures)


def jellyfin_books_at_path(jellyfin, library, expected, request):
    from urllib.parse import urlencode
    matches = []
    offset = 0
    while True:
        params = dict(ParentId=library, Recursive='true', IncludeItemTypes='Book',
                      Fields='Path,ProviderIds', Limit=1000, StartIndex=offset)
        data = request(jellyfin, 'Items?' + urlencode(params), jellyfin_token=jellyfin['secret'])
        batch = data.get('Items', [])
        matches.extend(book for book in batch if book.get('Path') == expected)
        offset += len(batch)
        if offset >= data.get('TotalRecordCount', offset) or len(matches) > 1:
            return matches
        if not batch:
            return []


def _tick(settings, database, graph, request, upload_image, *, request_id=None):
    initialize(database)
    if not settings.get('assembly', {}).get('enabled'):
        return
    with closing(database()) as db, db:
        row = db.execute("SELECT id,recipe,state,result FROM mm_tome_jobs WHERE state NOT IN ('done','error') AND (? IS NULL OR request_id=?) ORDER BY updated,id LIMIT 1", (request_id,request_id)).fetchone()
    if not row:
        return
    job,raw,state,raw_result = row
    recipe,result = json.loads(raw),json.loads(raw_result)
    cfg = settings['assembly']
    try:
        targets = {'assembly':cfg,'komga':settings['komga']['url'],'komf':settings.get('komf',{}).get('url',''),'jellyfin':settings['jellyfin']['url']}
        if not same_targets(recipe.get('targets'), targets) or recipe['server'] != settings['suwayomi']['url']:
            raise ValueError(_l('Les services ont changé depuis la validation. Traitement suspendu.'))
        root = Path(os.environ.get('MANGA_ASSEMBLY_OUTPUT','/assembled')).resolve()
        # Publication follows the canonical series, independently of how its
        # contents were approved. Keep the historical folder for legacy recipes.
        name = publication_series(recipe)
        relative = Path(result.get('relative', str(Path(name) / (_l('Volume ') + str(recipe['volume']) + ' [' + job + '].cbz'))))
        output = root / relative
        if not output.resolve().is_relative_to(root):
            raise ValueError(_l('Sortie hors du dossier autorisé.'))
        if state == 'queued':
            files,ids = inputs(recipe,settings,graph,database)
            if recipe != json.loads(raw):
                with closing(database()) as db, db:
                    if db.execute("UPDATE mm_tome_jobs SET recipe=? WHERE id=? AND recipe=? AND state='queued'",
                                  (json.dumps(recipe),job,raw)).rowcount != 1:
                        return
            if output.exists():
                raise ValueError(_l('Une archive existe déjà sans journal confirmé. Aucun écrasement.'))
            output.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
            missing = recipe.get('missing_chapters', [])
            volume = str(recipe['volume']) + (' (partiel)' if missing else '')
            notes = (_l('Tome partiel. Chapitres omis : ') + ', '.join(missing) + '. ' if missing else '')
            result=volume_builder.build_volume(files, output, recipe['title'], volume, recipe['chapters'], notes=notes + _l('Sources conservées. Référence : ') + ' '.join(recipe.get('sources', [])))
            result.update(relative=str(relative),chapter_ids=ids,output_bytes=output.stat().st_size)
            update(database,job,'indexing',result)
            return
        komga=settings['komga']
        if state == 'indexing':
            if not result.get('scan_requested'):
                request(komga,'api/v1/libraries/'+cfg['komga_library']+'/scan',method='POST')
                result['scan_requested']=True;update(database,job,'indexing',result);return
            books=[]
            for page in range(100):
                data=request(komga,'api/v1/books/list?size=100&page='+str(page), {'libraryIds':[cfg['komga_library']]})
                books=[b for b in data.get('content',[]) if b.get('url') == cfg.get('komga_root','/books').rstrip('/')+'/'+str(relative)]
                if books or data.get('last', True) or not data.get('content'):
                    break
            else:
                raise ValueError(_l('Catalogue trop volumineux pour cette recherche. Réduisez la bibliothèque de destination.'))
            if not books or books[0].get('media',{}).get('status') != 'READY':
                return
            book=books[0]
            if book.get('media',{}).get('pagesCount') != result['totalPages']:
                raise ValueError(_l('Le nombre de pages Komga ne correspond pas au fichier assemblé.'))
            result.update(komga_book=book['id'],komga_series=book['seriesId'])
            update(database,job,'metadata',result);return
        if state == 'metadata':
            import work_identity
            komf_enabled = bool(settings.get('komf', {}).get('url'))
            provider_id = recipe.get('provider_id')
            if not provider_id and result.get('komga_series'):
                try:
                    provider_id = indexed_mangadex_id(settings, request, result['komga_series'])
                except (OSError, ValueError, KeyError, TypeError):
                    provider_id = ''
            if provider_id:
                try:
                    work_identity.validate(work_identity.source_ids(settings['suwayomi'], graph,
                        [recipe['manga_id']] + [u['manga_id'] for u in recipe.get('source_units', []) if u.get('manga_id')]), provider_id)
                    matched = work_identity.matches_mangadex_title(request, provider_id, recipe['title'])
                    warning = _l('Titre MangaDex incompatible. Métadonnées et jaquette externes ignorées.')
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    matched = False
                    warning = _l('Identité MangaDex non vérifiée. Enrichissement suspendu.')
                if not matched:
                    result.update(metadata_warning=warning, metadata_verified=False,
                                  provider_cover=False, komf_accepted=False, skip_external=True)
                    for field in ('metadata_summary','tome_description','description_series_summaries'):
                        result.pop(field, None)
                    update(database,job,'jellyfin',result)
                    return
                result.pop('skip_external',None)
                if not recipe.get('provider_id'):
                    recipe['provider_id'] = provider_id
                    with closing(database()) as db, db:
                        db.execute("UPDATE mm_tome_jobs SET recipe=? WHERE id=? AND state='metadata'",
                                   (json.dumps(recipe), job))
            if not komf_enabled or not provider_id:
                result['metadata_warning'] = (_l('Fiche MangaDex absente de la validation.') if settings.get('komf', {}).get('url') else _l('Komf non configuré ; métadonnées existantes conservées.'))
                update(database,job,'metadata_check',result);return
            # Persist intent first: a timeout may happen after Komf accepted the task.
            update(database,job,'metadata_check',result)
            result['enrichment_requested_at']=time.time()
            try:
                request(settings['komf'],'komga/identify',{'seriesId':result['komga_series'],'libraryId':cfg['komga_library'],'provider':'MANGADEX','providerSeriesId':provider_id},timeout=60)
                result['komf_accepted']=True
            except (OSError,ValueError):
                result['metadata_warning']=_l('Réponse Komf non confirmée ; vérifier les métadonnées avant une relance.')
            update(database,job,'metadata_check',result);return
        if state == 'metadata_check':
            series=request(komga,'api/v1/series/'+result['komga_series'])
            book=request(komga,'api/v1/books/'+result['komga_book'])
            result['metadata_title']=series.get('metadata',{}).get('title','')
            result['metadata_summary']=series.get('metadata',{}).get('summary','')
            result['metadata_verified']=bool(result.get('komf_accepted') and result['metadata_summary'])
            result['book_metadata']=book.get('metadata',{})
            tome_description.enrich_komga(settings,database,graph,request,recipe,result,book)
            try:
                thumbnails=request(komga,'api/v1/books/'+result['komga_book']+'/thumbnails')
                result['provider_cover']=any(t.get('selected') and t.get('type') == 'USER_UPLOADED' for t in thumbnails)
                if (result.get('komf_accepted') and not result['provider_cover']
                        and not any(t.get('selected') and t.get('type')=='SIDECAR' for t in thumbnails)
                        and time.time()-result.get('enrichment_requested_at',0)<90):
                    update(database,job,'metadata_check',result)
                    return
                media,image=request(komga,'api/v1/books/'+result['komga_book']+'/thumbnail',image=True)
                sidecar=output.with_suffix('.png' if media=='image/png' else '.jpg')
                # A generated first-page sidecar would permanently outrank Komf covers.
                if result['provider_cover'] and not sidecar.exists():
                    with sidecar.open('xb') as target:target.write(image)
                    sidecar.chmod(0o644)
                    result['cover_file']=str(sidecar.relative_to(root))
                    result['cover_sha256']=hashlib.sha256(image).hexdigest()
            except (OSError,ValueError):
                result['provider_cover']=False
            update(database,job,'jellyfin',result);return
        jellyfin=settings['jellyfin'];token=jellyfin['secret']
        if state == 'jellyfin':
            if not result.get('jellyfin_scan'):
                request(jellyfin,'Library/Refresh',method='POST',jellyfin_token=token)
                result['jellyfin_scan']=True;update(database,job,'jellyfin',result);return
            expected=cfg.get('jellyfin_root','/media/assembled').rstrip('/')+'/'+str(relative)
            books=jellyfin_books_at_path(jellyfin,cfg['jellyfin_library'],expected,request)
            if len(books)!=1:return
            item=jellyfin_item(jellyfin,request,books[0]['Id'])
            label = f"{jellyfin_volume_term(settings, request)} {recipe['volume']}"
            item['ForcedSortName'] = reading_sort(min(Decimal(str(n)) for n in recipe['chapters']), label, True)
            if recipe.get('missing_chapters'):
                label += ' (partiel)'
            set_jellyfin_volume_title(item, recipe['title'], label)
            item.setdefault('ProviderIds',{}).update(SuwayomiMangaId=str(recipe['manga_id']),YomiNexusServer=recipe['server'],YomiNexusChapters=json.dumps(result['chapter_ids']))
            item['Overview']=tome_description.jellyfin_overview(item,recipe,result,tome_contents(result))
            if result.get('description_jellyfin_written')==item['Overview']:
                item['LockedFields']=list(dict.fromkeys([*(item.get('LockedFields') or []),'Overview']))
            request(jellyfin,'Items/'+item['Id'],item,jellyfin_token=token)
            try:
                if result.get('skip_external'):
                    # Let Jellyfin use its local CBZ cover and keep existing artwork.
                    raise ValueError(result.get('metadata_warning'))
                media,image=request(komga,'api/v1/books/'+result['komga_book']+'/thumbnail',image=True)
                replace_owned_cover=False
                if result.get('provider_cover') and result.get('jellyfin_cover_sha256'):
                    _,current_image=request(jellyfin,'Items/'+item['Id']+'/Images/Primary',image=True,jellyfin_token=token)
                    replace_owned_cover=hashlib.sha256(current_image).hexdigest()==result['jellyfin_cover_sha256']
                if (settings.get('artwork_sync', True) and not item.get('LockData')
                        and 'Images' not in (item.get('LockedFields') or [])
                        and (not item.get('ImageTags',{}).get('Primary') or replace_owned_cover)):
                    upload_image(jellyfin,item['Id'],token,media,image)
                    result['jellyfin_cover_sha256']=hashlib.sha256(image).hexdigest()
                result['jellyfin_cover']=True
            except (OSError,ValueError):result['jellyfin_cover']=False
            with closing(database()) as db, db:
                current=json.loads(db.execute("SELECT payload FROM settings WHERE id='main'").fetchone()[0])
                current.setdefault('mapping',{})[item['Id']]='komga-tome:' + result['komga_book']
                db.execute("UPDATE settings SET payload=? WHERE id='main'",(json.dumps(current),))
            result['jellyfin_item']=item['Id']
            result['published_signature'] = volume_builder.sig(output)
            result.setdefault('published_at', time.time())
            update(database, job, 'done', result, _l('Tome disponible dans Jellyfin.') if result.get('metadata_verified') else _l('Tome disponible dans Jellyfin. Métadonnées complémentaires non confirmées.'))
    except Exception as error:
        result['resume_state'] = state
        update(database,job,'error',result,str(error)[:300])
def panel(settings, database, graph, csrf, request_id):
    initialize(database)
    rows = recipes(settings,database,request_id)
    rows.extend(recipe for _,recipe,_,_ in series_jobs(settings,database,request_id))
    rows = list({recipe['id']: recipe for recipe in rows}.values())
    rows.sort(key=lambda recipe: Decimal(str(recipe['volume'])))
    if not rows:
        return _l('<article class="mm-panel"><h2>Assemblage</h2><p>Aucun sommaire complet approuvé pour cette source. Les propositions partielles ne peuvent pas être assemblées.</p></article>')
    labels={'queued': _l('Assemblage en attente'), 'indexing': 'Indexation Komga', 'metadata': 'Enrichissement Komf', 'metadata_check': _l('Vérification des métadonnées'), 'jellyfin': 'Import Jellyfin', 'done': _l('Disponible dans Jellyfin'), 'error': _l('À vérifier')}
    body=_l('<article class="mm-panel"><h2>Suivi des tomes</h2><div class="mm-tome-grid mm-tome-tracking">')
    for recipe in rows:
        with closing(database()) as db, db:
            job=db.execute('SELECT state,detail,result FROM mm_tome_jobs WHERE id=?',(recipe['id'],)).fetchone()
        body+=_l('<section class="mm-tome-result mm-tracking-card"><div class="mm-tracking-heading"><h3>Tome ') + escape(str(recipe['volume'])) + '</h3><span>' + str(len(recipe['chapters'])) + _l(' chapitres</span></div>')
        if recipe.get('missing_chapters'):
            body += _l('<p>Tome partiel · chapitres omis : ') + escape(', '.join(recipe['missing_chapters'])) + '</p>'
        if job:
            result=json.loads(job[2]);body+='<p class="mm-tracking-status">'+labels.get(job[0],job[0])+'</p>'
            if result.get('retirement_error') and chapter_retirement.mode(settings) != 'keep':
                body += '<p role="status">Nettoyage suspendu · ' + escape(result['retirement_error']) + '</p>'
            if job[0] == 'done' and result.get('published_at') and chapter_retirement.mode(settings) == 'hide' and canonical_publication(recipe) and not recipe.get('missing_chapters'):
                if result.get('withdrawal_done'):
                    body += _l('<p>Chapitres inclus retirés de la bibliothèque.</p>')
                else:
                    body += _l('<p>Retrait des doublons en attente de vérification du tome.</p>')
            if job[0] == 'error':
                body += '<p role="status">' + escape(job[1]) + '</p>'
            body += _l('<details><summary>Détails du tome</summary>')
            if job[0] != 'error' and job[1]:
                body += '<p>' + escape(job[1]) + '</p>'
            if result.get('chapters'):
                body += _l('<p>Sommaire généré à partir des chapitres assemblés.</p><ul>') + ''.join((f"{_l('<li>Chapitre ')}{escape(str(chapter['label']))} · page {int(chapter['startPage'])}</li>" for chapter in result['chapters'])) + '</ul>'
            if result.get('jellyfin_item'):
                from urllib.parse import quote, urlencode, urlsplit
                base = settings.get('assembly', {}).get('jellyfin_public', '').rstrip('/')
                body += '<p>' + (_l('Jaquette fournisseur') if result.get('provider_cover') else _l('Jaquette extraite du CBZ') if result.get('jellyfin_cover') else _l('Jaquette à vérifier')) + '</p>'
                target = urlsplit(base)
                if result.get('jellyfin_cover') and target.scheme in {'http','https'} and target.hostname and not (target.username or target.password or target.query or target.fragment):
                    image = base + '/Items/' + quote(result['jellyfin_item'], safe='') + '/Images/Primary?maxWidth=144'
                    body += f'<img src="{escape(image, quote=True)}" alt="Jaquette du tome" width="72" loading="lazy">'
                if (settings.get('komf',{}).get('url') and job[0] == 'done'
                        and (recipe.get('provider_id') or result.get('komga_series'))
                        and (not result.get('metadata_verified') or not result.get('provider_cover'))):
                    body+=f'<form method="post" action="/admin/volumes"><input type="hidden" name="csrf" value="{escape(csrf,quote=True)}"><input type="hidden" name="action" value="reenrich"><input type="hidden" name="request_id" value="{int(request_id)}"><input type="hidden" name="volume" value="{escape(str(recipe["volume"]),quote=True)}"><button>Relancer l’enrichissement</button></form>'
            body += '</details>'
            if (job[0] == 'error' and result.get('resume_state') in {'queued', 'indexing', 'metadata', 'metadata_check', 'jellyfin'}
                    and result.get('content_review', {}).get('status') != 'quarantined'):
                body+=f'''<form method="post" action="/admin/volumes"><input type="hidden" name="csrf" value="{escape(csrf, quote=True)}"><input type="hidden" name="action" value="retry"><input type="hidden" name="request_id" value="{int(request_id)}"><input type="hidden" name="volume" value="{escape(str(recipe['volume']), quote=True)}{_l('"><button>Reprendre après correction</button></form>')}'''
        else:
            try:inputs(recipe,settings,graph,database);ready=True
            except (OSError,ValueError,KeyError,TypeError) as e:ready=False;body+='<p>'+escape(str(e))+'</p>'
            if ready:
                body+=f'''<form method="post" action="/admin/volumes"><input type="hidden" name="csrf" value="{escape(csrf, quote=True)}"><input type="hidden" name="action" value="assemble"><input type="hidden" name="request_id" value="{int(request_id)}"><input type="hidden" name="volume" value="{escape(str(recipe['volume']), quote=True)}{_l('"><button>Assembler le tome ')}{escape(str(recipe['volume']))}</button></form>'''
        body+='</section>'
    with closing(database()) as db:
        cleanup = db.execute('SELECT detail FROM mm_komga_cleanup WHERE library=?',
            (settings.get('assembly',{}).get('komga_library'),)).fetchone() if db.execute("SELECT 1 FROM sqlite_master WHERE name='mm_komga_cleanup'").fetchone() else None
    return body+'</div>'+('<p class="mm-auth-note">Nettoyage Komga : '+escape(cleanup[0])+'</p>' if cleanup else '')+'</article>'
