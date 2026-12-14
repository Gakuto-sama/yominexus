"""Reconcile dedicated series and book covers without replacing custom artwork."""
from hashlib import sha256
from html import escape
from io import BytesIO
import json
import work_identity
from tome_jobs import jellyfin_item
import os
from pathlib import Path
import sqlite3
import time
from urllib.parse import urlencode, urlsplit
from zipfile import ZipFile, BadZipFile

from i18n import literal as _
from requests_manager import series_target, downloaded_series_folder
from tome_jobs import assembly_destination, indexed_mangadex_id

RETRY = (300, 900, 3600, 86400)
ERRORS = (OSError, ValueError, TypeError, KeyError, BadZipFile, sqlite3.Error)


def digest(data):
    return sha256(data).hexdigest()


def portrait(media, data):
    from PIL import Image, ImageOps
    try:
        with Image.open(BytesIO(data), formats=['JPEG','PNG','AVIF','WEBP']) as source:
            if source.width * source.height > 24000000 or source.width >= source.height:
                raise ValueError('Not a portrait cover')
            source.load()
            if source.format in ('AVIF', 'WEBP'):
                out = BytesIO()
                ImageOps.exif_transpose(source).convert('RGB').save(out, 'JPEG', quality=94)
                return 'image/jpeg', out.getvalue()
            return ('image/jpeg' if source.format == 'JPEG' else 'image/png'), data
    except Image.DecompressionBombError as error:
        raise ValueError('Oversized cover') from error


def first_page(path):
    if not path or not path.is_file() or path.is_symlink():
        return ''
    with ZipFile(path) as z:
        for entry in z.infolist():
            if Path(entry.filename).suffix.lower() in {'.jpg','.jpeg','.png','.webp','.avif'}:
                return digest(z.read(entry)) if entry.file_size <= 16*1024**2 else ''
    return ''


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS mm_artwork_sync(
        key TEXT PRIMARY KEY, label TEXT, origin TEXT, owned TEXT,
        attempts INTEGER, due INTEGER, state TEXT, command TEXT DEFAULT '')""")


def command(database, action):
    if action not in ('missing','sync'):
        raise ValueError('Invalid action')
    with database() as db:
        initialize(db)
        db.execute("INSERT OR REPLACE INTO settings(id,payload) VALUES('artwork-command',?)", (json.dumps(action),))
        db.execute("""UPDATE mm_artwork_sync SET due=0,attempts=0,command=?
                   WHERE state!='protected' AND (?='sync' OR state!='ready')""", (action,action))


def panel(database, settings, csrf, form):
    with database() as db:
        initialize(db)
        rows = db.execute('SELECT label,origin,state FROM mm_artwork_sync ORDER BY label').fetchall()
    checked = ' checked' if settings.get('artwork_sync',True) else ''
    def button(action, label, prefix=''):
        return form(csrf,action,prefix + '<button>'+label+'</button>','/admin/settings')
    body = '<article class="mm-panel"><h2>'+_('Jaquettes et métadonnées')+'</h2>'
    body += button('artwork_save',_('Enregistrer'),'<label><input type="checkbox" name="enabled" value="yes"'+checked+'>'+_('Synchronisation automatique des jaquettes')+'</label>')
    body += '<p>'+_('Les images personnalisées sont conservées. Les vérifications se font en arrière-plan.')+'</p>'
    body += button('artwork_missing',_('Rechercher les jaquettes manquantes'))
    body += button('artwork_sync',_('Resynchroniser avec Jellyfin'))
    labels = {'ready':_('Synchronisée'), 'protected':_('Image existante conservée'), 'waiting':_('En attente de jaquette')}
    for name,origin,state in rows:
        body += '<p><strong>'+escape(name)+'</strong> · '+escape(origin or '–')+' · '+labels[state]+'</p>'
    return body+'</article>'


def provider(api, settings, series, volume):
    # Only use a known MangaDex identity or one confirmed by external catalogue IDs.
    mid = indexed_mangadex_id(settings, api.request, series['id'])
    md = {'url':'https://api.mangadex.org'}
    if not mid:
        links = {}
        for link in series.get('metadata',{}).get('links',[]):
            u = urlsplit(link.get('url',''))
            slug = u.path.strip('/').split('/')
            if len(slug)>=2 and slug[0]=='manga' and slug[1].isdigit():
                tag = {'anilist.co':'al','myanimelist.net':'mal'}.get(u.hostname)
                if tag:
                    links[tag] = slug[1]
        if not links:
            return None
        candidates = api.request(md,'manga?'+urlencode({'title':series['name'],'limit':10}))['data']
        valid = [x['id'] for x in candidates if all(str((x['attributes'].get('links') or {}).get(k))==v for k,v in links.items())]
        if len(valid)!=1:
            return None
        mid = valid[0]
    if not series.get('name') or not work_identity.matches_mangadex_title(api.request, mid, series['name']):
        return None
    language = settings.get('source_language') or settings.get('ui_language','fr')
    covers = []
    for offset in range(0,500,100):
        page = api.request(md,'cover?'+urlencode({'manga[]':mid,'limit':100,'offset':offset}))
        for x in page['data']:
            attr = x['attributes']
            if str(attr.get('volume'))==str(volume) and any(t.get('id')==mid and t.get('type')=='manga' for t in x['relationships']):
                covers.append(attr)
        if offset+100 >= page['total']:
            break
    for lang in dict.fromkeys((language,'ja','en')):
        names = {c['fileName'] for c in covers if c.get('locale')==lang}
        if len(names)==1:
            name = names.pop()
            if not name or Path(name).name!=name or '..' in name:
                return None
            return api.request({'url':'https://uploads.mangadex.org'},f'covers/{mid}/{name}.512.jpg',image=True)
    return None


def current(api, jf, item):
    return digest(api.request(jf,'Items/'+item+'/Images/Primary',image=True,jellyfin_token=jf['secret'])[1])


def reconcile(api, settings, data, owned):
    jf, kg = settings['jellyfin'], settings.get('komga',{})
    target, result = data['item'], data.get('result',{})
    token = jf['secret']
    def fetch(path):
        return api.request(jf,path,jellyfin_token=token)
    def lookup(path):
        return api.request(kg,'api/v1/'+path)
    item = jellyfin_item(jf,api.request,target)
    if item.get('Path')!=data['path'] or item.get('Type')!=data['kind']:
        raise ValueError('Target changed')
    if item.get('LockData') or 'Images' in (item.get('LockedFields') or []):
        return 'protected','Jellyfin',owned
    present = bool(item.get('ImageTags',{}).get('Primary'))
    previous = current(api,jf,target) if present else ''
    if owned and previous and previous!=owned:
        return 'protected','Jellyfin',owned
    if previous and not owned:
        if result:
            path = Path(os.environ['MANGA_PUBLICATION_ROOT'])/'lecture'/result['relative']
            if previous!=result.get('jellyfin_cover_sha256') and previous!=first_page(path):
                return 'protected','Jellyfin',owned
        else:
            # A folder with the same landscape image as its first book is an
            # auto-generated preview. Keep unrelated and portrait folder art.
            if not data.get('landscape'):
                return 'protected','Jellyfin',owned
            children = fetch('Items?ParentId='+target+'&IncludeItemTypes=Book&Recursive=true&Limit=5')['Items']
            if not any(x.get('ImageTags',{}).get('Primary') and current(api,jf,x['Id'])==previous for x in children):
                return 'protected','Jellyfin',owned
    base = data.get('komga')
    candidate = None
    origin = ''
    if base:
        record = lookup(base)
        if record.get('deleted') or record.get('libraryId')!=data['library'] or record.get('url')!=data['kg_path']:
            raise ValueError('Catalogue mismatch')
        thumbs = lookup(base+'/thumbnails')
        dedicated = any(x.get('selected') and x.get('type') in ('USER_UPLOADED','SIDECAR') for x in thumbs)
        if dedicated:
            candidate = api.request(kg,'api/v1/'+base+'/thumbnail',image=True)
            origin = 'Komga'
    if result and not candidate:
        series = lookup('series/'+result['komga_series'])
        if series.get('libraryId')!=data['library'] or record.get('seriesId')!=series['id']:
            raise ValueError('Series mismatch')
        candidate = provider(api, settings, series, data['volume'])
        origin = 'MangaDex'
    if not result and not candidate:
        try:
            candidate = portrait(*api.suwayomi_cover(settings['suwayomi'], data['manga']))
            origin = 'Suwayomi'
        except ERRORS:
            if base:
                candidate = provider(api, settings, record, 1)
                origin = 'MangaDex'
            if not candidate:
                children = fetch('Items?ParentId='+target+'&IncludeItemTypes=Book&Recursive=true&Fields=Path&Limit=100')['Items']
                first = [x for x in children if Path(x.get('Path','')).stem.split(' [')[0] in ('Tome 1','Volume 1')]
                if len(first)==1:
                    candidate = api.request(jf,'Items/'+first[0]['Id']+'/Images/Primary',image=True,jellyfin_token=token)
                    origin = 'Jellyfin'
    if not candidate:
        return 'waiting','',owned
    media,image = portrait(*candidate)
    if result and origin == 'MangaDex' and all(x.get('type') == 'GENERATED' for x in thumbs):
        fresh = lookup(base+'/thumbnails')
        if fresh != thumbs:
            return 'waiting','',owned
        api.upload_komga_book_image(kg, result['komga_book'], media, image)
    if base and not result and not dedicated and not thumbs:
        api.upload_komga_series_image(kg,record['id'],media,image)
    if previous != digest(image):
        # Recheck after network calls. Never write across a concurrent manual edit.
        fresh = jellyfin_item(jf,api.request,target)
        if fresh.get('Path')!=item['Path'] or fresh.get('LockData') or 'Images' in (fresh.get('LockedFields') or []):
            return 'protected','Jellyfin',owned
        if fresh.get('ImageTags',{}).get('Primary')!=item.get('ImageTags',{}).get('Primary'):
            return 'waiting','',owned
        api.upload_jellyfin_image(jf,target,token,media,image)
        if current(api,jf,target)!=digest(image):
            return 'waiting',origin,owned
    return 'ready',origin,digest(image)


def targets(api, settings):
    cfg = settings.get('assembly',{})
    root = Path(os.environ['MANGA_PUBLICATION_ROOT'])
    jf = settings['jellyfin']
    kg = settings.get('komga',{})
    web = api.webtoon_bridge(settings)
    with api.database() as db:
        db.row_factory = sqlite3.Row
        rows = [dict(r) for r in db.execute("""SELECT * FROM mm_requests WHERE server=?
            AND kind IN ('manga','complement','webtoon') AND state IN ('downloaded','partial')
            AND approval IN ('automatic','manual') ORDER BY id""",(settings['suwayomi']['url'],))]
        jobs = db.execute("SELECT recipe,result FROM mm_tome_jobs WHERE state='done'").fetchall() if db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='mm_tome_jobs'").fetchone() else []
    for vertical in (False,True):
        group = [r for r in rows if (r['kind']=='webtoon')==vertical]
        library = web.get('jellyfin_id') if vertical else cfg.get('jellyfin_library')
        if not library or not group:
            continue
        lib = (web.get('id') if web.get('server')==kg.get('url') else None) if vertical else cfg.get('komga_library')
        params = dict(ParentId=library,Fields='Path,PrimaryImageAspectRatio',Limit=500,StartIndex=0)
        folders = {}
        while True:
            page = api.request(jf,'Items?'+urlencode(params),jellyfin_token=jf['secret'])
            for item in page['Items']:
                if item.get('Type')=='Folder' and item.get('Path'):
                    path = item['Path']
                    folders[path] = item if path not in folders else None
            params['StartIndex'] += len(page['Items'])
            if not page['Items'] or params['StartIndex']>=page.get('TotalRecordCount',0):
                break
        for row in group:
            try:
                name = (downloaded_series_folder(root/'mangas',row['source_name'],row['title']).name
                        if vertical else series_target(api.database,row))
            except ERRORS:
                continue
            path = ('/webtoons' if vertical else cfg.get('jellyfin_root','/manga').rstrip('/'))+'/'+name
            item = folders.pop(path,None)
            if item:
                yield dict(item=item['Id'],kind='Folder',label=name,path=path,manga=row['manga_id'],
                           library=lib,landscape=(item.get('PrimaryImageAspectRatio') or 0)>1,
                           kg_path=('/webtoons' if vertical else cfg.get('komga_root','/manga').rstrip('/'))+'/'+name)
    for recipe, raw in jobs:
        r, result = json.loads(recipe),json.loads(raw)
        if (r.get('server')!=settings['suwayomi']['url'] or not cfg.get('komga_library')
                or assembly_destination(r.get('targets',{}).get('assembly'))!=assembly_destination(cfg)
                or not all(result.get(k) for k in ('relative','jellyfin_item','komga_book','komga_series'))):
            continue
        rel = Path(result['relative'])
        if rel.is_absolute() or '..' in rel.parts or len(rel.parts)!=2:
            continue
        yield dict(item=result['jellyfin_item'],kind='Book',label=r['title']+' · '+str(r['volume']),
                   path=cfg['jellyfin_root'].rstrip('/')+'/'+str(rel),volume=r['volume'],result=result,
                   komga='books/'+result['komga_book'],library=cfg['komga_library'],
                   kg_path=cfg['komga_root'].rstrip('/')+'/'+str(rel))


def tick(api,settings):
    if (not os.environ.get('MANGA_PUBLICATION_ROOT') or not settings.get('jellyfin',{}).get('secret')
            or not settings.get('suwayomi',{}).get('url')):
        return
    now = int(time.time())
    with api.database() as db:
        initialize(db)
        manual = db.execute("SELECT payload FROM settings WHERE id='artwork-command'").fetchone()
        saved = {k:(owned,n,due,cmd) for k,owned,n,due,cmd in db.execute(
            'SELECT key,owned,attempts,due,command FROM mm_artwork_sync')}
    enabled = settings.get('artwork_sync',True)
    if not enabled and not manual:
        return
    more = False
    budget = 12
    for data in targets(api,settings):
        key = digest(json.dumps([settings['jellyfin']['url'],data['item'],data['path']]).encode())
        owned,n,due,cmd = saved.get(key,('',0,0,''))
        if due>now or (not enabled and not cmd and key in saved):
            continue
        if not budget:
            more = True
            break
        budget -= 1
        try:
            if data['kind']=='Folder' and data['library']:
                params = urlencode(dict(library_id=data['library'],search=data['label'],size=100))
                records = api.request(settings['komga'],'api/v1/series?'+params)['content']
                matches = [r for r in records if r['url']==data['kg_path'] and r['libraryId']==data['library'] and not r.get('deleted')]
                if len(matches)==1:
                    data['komga']='series/'+matches[0]['id']
            state,origin,owned = reconcile(api,settings,data,owned)
        except ERRORS:
            state,origin = 'waiting',''
        delay = RETRY[min(n,3)] if state=='waiting' else 86400
        with api.database() as db:
            db.execute("INSERT OR REPLACE INTO mm_artwork_sync VALUES(?,?,?,?,?,?,?,'')",
                       (key,data['label'],origin,owned,n+1 if state=='waiting' else 0,now+delay,state))

    if manual and not more:
        with api.database() as db:
            db.execute("DELETE FROM settings WHERE id='artwork-command' AND payload=?", (manual[0],))
