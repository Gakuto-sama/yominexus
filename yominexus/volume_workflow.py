"""Manual, read-only provider discovery. Plans never trigger assembly."""
from i18n import literal as _l
import json
import re
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation
from html import escape
from urllib.parse import quote, urlencode, urlsplit
from pathlib import Path
import i18n
import os
import time
from requests_manager import downloaded_series_folder
from requests_manager import chapter_availability, chapter_coverage, native_volume_number, registered_chapters, series_target, related_series_requests, verified_volume_units


# Verified publisher edition contents, keyed by the explicitly selected MangaDex work.
EDITORIAL_CONTENTS = {
    '4052eaa7-966e-43c8-9b28-d7a79052ca1b': {
        '1': ('Kadokawa Taïwan · ISBN 9789578531734',
              'https://taichunggov.ebook.hyread.com.tw/bookDetail.jsp?id=156217',
              ('1', '2', '3', '4', '5', '6')),
    },
}

def esc(value):
    return escape(str(value), quote=True)


def context(values, settings, database, graph):
    with database() as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM mm_requests WHERE id=? AND server=?",
                         (int(values.get("request_id", "0")), settings.get("suwayomi", {}).get("url", ""))).fetchone()
    if row is None or row["kind"] not in {"manga", "complement"}:
        raise ValueError(_l('Demande Manga introuvable. Les Webtoons restent en épisodes.'))
    item = dict(row)
    chapters = graph(settings.get("suwayomi", {}), """query LocalChapters($id:Int!){
        manga(id:$id){chapters{nodes{id name chapterNumber isDownloaded}}}}""",
        {"id": item["manga_id"]})["manga"]["chapters"]["nodes"]
    verified = verified_volume_units(database, item)
    chapters = [chapter for chapter in chapters if chapter['id'] not in verified
                and native_volume_number(chapter.get('name') or '') is None]
    selected = set(json.loads(item["scope"]))
    scope_numbers = {c['id']: number(c.get('chapterNumber')) for c in chapters if c['id'] in selected}
    registered = registered_chapters(database,item)
    if registered:
        by_number = {number(unit['number']):unit for unit in registered}
        chapters = [c for c in chapters if number(c.get('chapterNumber')) not in by_number]
        root = Path(os.environ.get('MANGA_ASSEMBLY_SOURCES','/sources')).resolve()
        for unit in registered:
            path = root / unit['folder'] / unit['file']
            chapters.append(dict(id=unit['chapter_id'], chapterNumber=format(number(unit['number']), 'f'), isDownloaded=path.is_file() and (not path.is_symlink()) and path.resolve().is_relative_to(root), name=_l('Chapitre ') + format(number(unit['number']), 'f'), origin_manga_id=unit['manga_id']))
    covered = chapter_coverage(database, item)
    available = chapter_availability(database, item, covered, chapters)
    for chapter in chapters:
        status, volume = covered.get(number(chapter['chapterNumber']), (None, None))
        if status:
            chapter.update(tome_status=status, tome_volume=volume)
        if status in {'missing', 'unknown'}:
            chapter['isDownloaded'] = available[chapter['id']]
    present = {c["id"] for c in chapters if c.get("isDownloaded") is True or c.get('tome_status') == 'available'}
    unknown = {c["id"] for c in chapters if not c.get("isDownloaded") and c.get('tome_status') == 'unknown'}
    present.update(key for key, chapter in scope_numbers.items() if covered.get(chapter, (None,))[0] == 'available')
    unknown.update(key for key, chapter in scope_numbers.items() if covered.get(chapter, (None,))[0] == 'unknown')
    ready = bool(selected) and any(c.get('isDownloaded') is True for c in chapters)
    block = ''
    if not selected:
        block = _l('Cette demande ne contient aucune sélection de chapitres.')
    elif unknown:
        block = _l('Vérification des tomes indisponible.')
    elif not ready:
        block = _l('Aucun chapitre téléchargé disponible pour préparer un tome.')
    else:
        try:
            remote = graph(settings.get('suwayomi', {}), '{downloadStatus{state queue{state chapter{id}}}}')['downloadStatus']
            related = related_series_requests(database, item)
            related_ids = {c['id'] for c in chapters} | selected
            for related_item in related:
                related_ids.update(json.loads(related_item['scope']))
            if any(q.get('chapter', {}).get('id') in related_ids for q in remote['queue']):
                block = _l('Des chapitres de cette série sont encore dans la file Suwayomi. Attendez la fin ou annulez les éléments restants dans Suwayomi.')
        except (OSError, ValueError, KeyError, TypeError):
            block = _l('La file Suwayomi ne peut pas être vérifiée. Réessayez avant de préparer les tomes.')
        root_value = os.environ.get('MANGA_ASSEMBLY_SOURCES')
        if not block and root_value:
            root = Path(root_value).resolve()
            folder = downloaded_series_folder(root, item['source_name'], item['title'])
            paths = list(folder.glob('*.cbz'))
            for related_item in related:
                if related_item['id'] == item['id']:
                    continue
                try:
                    paths.extend(downloaded_series_folder(root, related_item['source_name'], related_item['title']).glob('*.cbz'))
                except ValueError:
                    continue  # A requested provider may not have downloaded any file yet.
            paths += [root / unit['folder'] / unit['file'] for unit in registered]
            stamps = [p.stat().st_mtime for p in paths if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root)]
            remaining = max(0, 600 - (time.time() - max(stamps))) if stamps else 600
            if remaining > 0:
                block = _l('Téléchargement récent : attendez encore ') + str(max(1, int((remaining + 59) // 60))) + _l(' minute(s). La préparation demande dix minutes de stabilité après le dernier fichier téléchargé.')
    item['preparation_block'] = block
    ready = ready and not block
    return item, chapters, ready, len(selected - present - unknown)


def form(csrf, request_id, body):
    return ('<form method="post" action="/admin/volumes">'
            f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
            f'<input type="hidden" name="request_id" value="{request_id}">{body}</form>')


def series_cards(rows, database):
    groups = {}
    for key, title, source, edition, manga in rows:
        target = series_target(database,dict(id=key,title=title))
        group = groups.setdefault(target, dict(id=key,title=target,source=source,edition=edition,manga_id=manga,providers=set()))
        group['providers'].add(source)
    return [dict(item,source=' · '.join(sorted(item['providers']))) for item in groups.values()]


def start(values, settings, database, graph, csrf, chapter_panel='', inline=False):
    if not values.get("request_id"):
        return overview(settings, database, csrf, values.get('title', ''))
    item, chapters, ready, missing = context(values, settings, database, graph)
    body = '<article class="mm-panel">' + (_l('<h3 class="mm-workflow-step">Préparer les tomes</h3>') if inline else f"<h2>{esc(item['title'])}</h2><p>{esc(item['source_name'])} · {esc(item['edition'])}</p>")
    if not ready:
        body += '<p role="status">' + esc(item.get('preparation_block') or f"{_l('En attente : ')}{missing}{_l(' chapitre(s) non confirmé(s).')}") + '</p>'
        body += f"""<a href="/admin/volumes?request_id={item['id']}{_l('">Vérifier à nouveau</a>')}"""
    else:
        if not inline:
            body += _l('<p>Les chapitres téléchargés sont stables. Chaque tome sera vérifié avant assemblage.</p>')
        if missing:
            body += f"<p>{missing}{_l(' chapitre(s) de la demande ne sont pas téléchargés. Ils restent signalés dans les propositions de tomes.</p>')}"
        body += form(csrf, item['id'], f"""{_l('<label>Titre du manga<input name="query" maxlength="160" required value="')}{esc(item['title'])}{_l('"></label><button>Rechercher les tomes</button>')}""")
    return chapter_panel + body + ('</article>' if inline else _l('<p><a href="/volumes">Plans de tomes enregistrés</a></p></article>'))


def overview(settings, database, csrf, title=''):
    with database() as db:
        rows = db.execute("""SELECT id,title,source_name,edition,manga_id FROM mm_requests
            WHERE server=? AND kind IN ('manga','complement') AND instr(lower(title), lower(?)) > 0
            ORDER BY id DESC LIMIT 100""", (settings.get("suwayomi", {}).get("url", ""), title[:160])).fetchall()
        plans = db.execute("SELECT id,series,edition,volume FROM volume_plans ORDER BY series,edition,id LIMIT 100").fetchall()
    body = _l('<article class="mm-panel"><h2>Choisir une série</h2><form method="get" action="/admin/volumes">') + f"""{_l('<label>Titre<input name="title" maxlength="160" value="')}{esc(title)}{_l('"></label><button>Rechercher</button></form>')}"""
    if rows:
        body += '<div class="mm-tome-grid">'
        for card in series_cards(rows,database):
            key,title,source,edition,manga_id = (card[name] for name in ['id', 'title', 'source', 'edition', 'manga_id'])
            body += f'<section class="mm-tome-card"><img src="/admin/request-cover?manga_id={manga_id}" alt="" loading="lazy"><div><h3>{esc(title)}</h3><p>{esc(source)}' + (f' · {esc(edition)}' if edition else '') + '</p>'
            body += form(csrf, key, f'''<input type="hidden" name="query" value="{esc(title)}{_l('"><button>Rechercher les tomes</button>')}''') + f"""<p><a href="/admin/volumes?request_id={key}{_l('">Voir l’assemblage et son suivi</a></p></div></section>')}"""
        body += '</div>'
    else:
        body += _l('<p>Aucune demande manga correspondante.</p><a href="/admin/volumes">Toutes les séries</a>')
    body += _l('</article><article class="mm-panel"><h2>Plans de tomes enregistrés</h2><p>Un plan enregistré ne lance aucun assemblage.</p>')
    if plans:
        body += '<ul>' + ''.join((f"""<li><a href="/volumes?id={key}">{esc(title)} · {esc(edition)}{_l(' · Tome ')}{esc(volume)}</a></li>""" for key, title, edition, volume in plans)) + '</ul>'
    else:
        body += _l('<p>Aucun plan enregistré.</p>')
    return body + _l('<details><summary>Options avancées</summary><a href="/volumes">Créer un plan manuellement</a></details></article>')


def number(value):
    try:
        result = Decimal(str(value).replace(',', '.'))
    except InvalidOperation:
        return None
    return result if result.is_finite() and result >= 0 else None


def display_volumes(rows):
    """Show actual proposals only; absent reference data is not a missing tome."""
    return sorted(rows, key=lambda row: number(row['volume']))


def chapter_ranges(values):
    ordered = sorted({number(n) for n in values} - {None})
    groups = []
    for n in ordered:
        if groups and n == int(n) and groups[-1][-1] == int(groups[-1][-1]) and n == groups[-1][-1] + 1:
            groups[-1].append(n)
        else:
            groups.append([n])
    label = lambda n: format(n.normalize(), 'f')
    return ', '.join(label(g[0]) + ('–' + label(g[-1]) if len(g) > 1 else '') for g in groups)


def unknown_volume(item, volume, provider, csrf, opened=False):
    fields = ''.join(f'<input type="hidden" name="{k}" value="{esc(v)}">' for k,v in {
        'csrf':csrf, 'request_id':item['id'], 'provider_id':provider, 'volume':volume,
        'action':'validate_assemble', 'manual_contents':'yes'}.items())
    return (f'''<details class="mm-inline-volume mm-unknown-volume"{(' open' if opened else '')}{_l('><summary><strong>Tome ')}{esc(volume)}{_l('</strong><span>Sommaire à renseigner</span></summary><div class="mm-inline-volume-content"><p>Ce numéro est absent du découpage reçu. Cela ne signifie pas que ses chapitres sont absents de vos fichiers.</p><details><summary>Renseigner le sommaire</summary><form method="post" action="/admin/volumes">')}''' + fields + f"""{_l('<label>Édition<input name="edition" maxlength="160" required value="')}{esc(item.get('edition') or _l('Français'))}{_l('"></label><label>Chapitres du tome, un numéro par ligne<textarea name="chapters" required rows="4"></textarea></label><label>Référence du sommaire<textarea name="references" required maxlength="4000" placeholder="Lien de l’éditeur, ISBN ou référence vérifiable"></textarea></label><label class="mm-check"><input type="checkbox" name="confirmed" value="yes" required>Je confirme le sommaire complet et l’édition de ce tome.</label><button>Valider et assembler ce sommaire</button></form></details></div></details>')}""")


def proposals(data, chapters, editorial=None):
    local = {}
    hints = {}
    for c in chapters:
        n = number(c.get("chapterNumber"))
        if n is not None and (c.get("isDownloaded") is True or c.get('tome_status') in {'available', 'unknown'}):
            local[n] = local.get(n, 0) + 1
            match = re.search(r'\bVol(?:ume)?\.?\s*(\d+)\s+(?:Ch\.?|Chapitre)\s*(\d+(?:[.,]\d+)?)(?![\d.,])', c.get('name') or '', re.IGNORECASE)
            if match and number(match[2]) == n:
                hints[n] = number(match[1])
    rows, memberships = [], {}
    volumes = {number(v.get('volume')): v for v in data.get('volumes', {}).values()}
    for volume, (_, _, expected) in (editorial or {}).items():
        volumes[number(volume)] = {'volume': volume, 'chapters': {n: {'chapter': n} for n in expected}}
    for v in volumes.values():
        volume = number(v.get('volume'))
        if volume is None:
            continue
        expected = sorted({n for c in v.get("chapters", {}).values()
                           if (n := number(c.get("chapter"))) is not None})
        if not expected:
            continue
        for n in expected:
            memberships.setdefault(n, set()).add(volume)
        rows.append({"volume": str(volume), "chapters": [str(n) for n in expected],
                     "missing": [str(n) for n in expected if n not in local],
                     "duplicate": any(local.get(n, 0) > 1 for n in expected)})
    resolved = {n: v for n, v in hints.items() if local[n] == 1 and v in memberships.get(n, set())}
    for row in rows:
        volume = Decimal(row['volume'])
        row['chapters'] = [n for n in row['chapters'] if resolved.get(Decimal(n), volume) == volume]
        row['missing'] = [n for n in row['chapters'] if Decimal(n) not in local]
        conflicts = []
        for n in map(Decimal, row['chapters']):
            if len(memberships[n]) > 1 and n not in resolved:
                volumes = ', '.join(map(str, sorted(memberships[n])))
                conflicts.append(f"{_l('Chapitre ')}{n}{_l(' proposé par MangaDex dans les tomes ')}{volumes}.")
            if n in hints and hints[n] != volume:
                conflicts.append(f"{_l('Chapitre ')}{n}{_l(' indiqué au tome ')}{hints[n]}{_l(' par la source locale.')}")
        row['conflicts'] = conflicts
        row['ambiguous'] = bool(conflicts)
    return sorted((row for row in rows if row['chapters']), key=lambda r: Decimal(r['volume']))


def reference_matches(title, request):
    def fetch(host, path, payload=None):
        try:
            return request({'url': host, 'mode': 'none'}, path, payload, timeout=5)
        except (OSError, ValueError):
            return None

    with ThreadPoolExecutor(max_workers=3) as workers:
        ani = workers.submit(fetch, 'https://graphql.anilist.co', '', {'query': _l('query($title:String!){Media(search:$title,type:MANGA,isAdult:false){id title{romaji english native} volumes chapters}}'), 'variables': {'title': title}})
        wiki = workers.submit(fetch, 'https://en.wikipedia.org', 'w/api.php?' + urlencode({'action': 'opensearch', 'search': title, 'limit': 3, 'namespace': 0, 'format': 'json'}))
        editions = workers.submit(fetch, 'https://openlibrary.org', 'search.json?' + urlencode({
            'title': title, 'fields': 'key,title,publisher,isbn', 'limit': 3,
        }))
    rows = []
    media = ((ani.result() or {}).get('data') or {}).get('Media') or {}
    if type(media.get('id')) is int:
        titles = media.get('title') or {}
        label = ' / '.join(dict.fromkeys(t for t in titles.values() if t))
        totals = [f'{media[key]} {word}' for key, word in [('volumes', 'tomes'), ('chapters', 'chapitres')] if media.get(key)]
        rows.append(('AniList', ' · '.join([label, *totals]), f'https://anilist.co/manga/{media["id"]}'))
    result = wiki.result()
    if isinstance(result, list) and len(result) > 1 and isinstance(result[1], list):
        for page in result[1][:3]:
            if isinstance(page, str):
                rows.append((_l('Wikipédia'), page, 'https://en.wikipedia.org/wiki/' + quote(page.replace(' ', '_'), safe='')))
    for doc in (editions.result() or {}).get('docs', [])[:3]:
        key = doc.get('key', '')
        if re.fullmatch(r'/works/OL\d+W', key):
            label = ' · '.join([doc.get('title', ''), *(doc.get('publisher') or [])[:1], *(doc.get('isbn') or [])[:1]])
            rows.append((_l('Éditions (Open Library)'), label, 'https://openlibrary.org' + key))
    return rows


def workspace(values, settings, database, graph, request, administrator=False):
    """Structured tome workflow, shared with the connector's authenticated UI."""
    if not administrator:
        raise PermissionError
    if not isinstance(values, dict):
        raise ValueError(_l('Recherche de tomes invalide.'))
    query = str(values.get('query', '')).strip()[:160]
    if not values.get('request_id'):
        with database() as db:
            found = db.execute("""SELECT id,title,source_name,edition,manga_id FROM mm_requests
                WHERE server=? AND kind IN ('manga','complement') AND instr(lower(title),lower(?))>0
                ORDER BY id DESC LIMIT 100""", (settings.get('suwayomi', {}).get('url',''), query)).fetchall()
        items = [{key:value for key,value in card.items() if key!='providers'} for card in series_cards(found,database)]
        return dict(stage='series',query=query,items=items)
    item, chapters, ready, missing = context(values, settings, database, graph)
    identity = dict(request_id=item['id'], title=item['title'], manga_id=item['manga_id'])
    service = {'url':'https://api.mangadex.org','mode':'none'}
    if not values.get('provider_id'):
        data = request(service, 'manga?' + urlencode({'title':query or item['title'],'limit':10,'contentRating[]':['safe','suggestive']}, doseq=True))
        items = []
        for candidate in data.get('data', []):
            titles = candidate.get('attributes',{}).get('title',{})
            items.append(dict(id=candidate['id'], title=i18n.title(titles, candidate['id'])))
        return dict(stage='references',items=items,**identity)
    provider = str(uuid.UUID(str(values['provider_id'])))
    editorial = EDITORIAL_CONTENTS.get(provider,{})
    rows = proposals(request(service, f'manga/{provider}/aggregate'), chapters, editorial)
    import tome_jobs
    tome_jobs.initialize(database)
    jobs = [(recipe,state) for _,recipe,state,_ in tome_jobs.series_jobs(settings,database,item['id'])]
    for row in rows:
        matches = [(recipe,state) for recipe,state in jobs if number(recipe['volume']) == number(row['volume'])]
        row['state'] = matches[-1][1] if matches else ''
        row['present'] = [n for n in row['chapters'] if n not in row['missing']]
        by_number = {number(n): [c['id'] for c in chapters if number(c.get('chapterNumber')) == number(n)] for n in row['missing']}
        row['download_ids'] = [ids[0] for ids in by_number.values() if len(ids)==1 and any(c['id']==ids[0] and c.get('origin_manga_id',item['manga_id'])==item['manga_id'] for c in chapters)]
        row['reference'] = _l('Sommaire éditorial vérifié') if row['volume'] in editorial else _l('Découpage MangaDex proposé · édition à vérifier')
    if values.get('action') == 'assemble':
        if values.get('confirmed') is not True:
            raise ValueError(_l('Confirmez le sommaire pour cette édition.'))
        if not ready:
            raise ValueError(item.get('preparation_block') or _l('Préparation bloquée : attendez la fin des téléchargements et dix minutes de stabilité avant un tome complet.'))
        selected = [row for row in rows if number(row['volume']) == number(values.get('volume'))]
        if len(selected) != 1 or selected[0]['missing'] or selected[0]['ambiguous'] or selected[0]['duplicate']:
            raise ValueError(_l('Un sommaire complet et sans ambiguïté est requis.'))
        row = selected[0]
        if row['state'] and row['state'] != 'error':
            return dict(stage='volumes', items=rows, provider_id=provider, **identity)
        reference = editorial.get(row['volume'])
        form = dict(volume=row['volume'], chapters='\n'.join(row['chapters']), provider_id=provider, edition=item['edition'] or item['source_name'], references=' — '.join(reference[:2]) if reference else f"{_l('PROPOSITION À VÉRIFIER — https://mangadex.org/title/')}{provider}")
        recipe = tome_jobs.recipe_from_form(item,form,number,database)
        tome_jobs.enqueue(settings,database,graph,item['id'],row['volume'],approved_recipe=recipe)
        row['state'] = 'queued'
    elif values.get('action'):
        raise ValueError(_l('Action de tome inconnue.'))
    return dict(stage='volumes', items=rows, provider_id=provider, **identity)


def search(values, settings, database, graph, request, csrf, approved_recipes=(), inline=False):
    item, chapters, ready, missing = context(values, settings, database, graph)
    if not ready:
        return start(values, settings, database, graph, csrf, inline=inline)
    service = {"url": "https://api.mangadex.org", "mode": "none"}
    body = '<article class="mm-panel">' + ('' if inline else f'<h2>{esc(item["title"])}</h2>')
    if not values.get("provider_id"):
        query = values.get("query", "").strip()
        if not 1 <= len(query) <= 160:
            raise ValueError(_l('Renseignez un titre de 1 à 160 caractères.'))
        searched = query
        for candidate_query in dict.fromkeys((query, ' '.join(query.split(',', 1)[0].split()[-3:]))):
            searched = candidate_query
            data = request(service, "manga?" + urlencode({"title": searched, "limit": 10, "contentRating[]": ["safe", "suggestive"], "includes[]": "cover_art"}, doseq=True))
            if data.get('data'):
                break
        body += _l('<h3>Choisir la série sur MangaDex</h3>')
        body += form(csrf, item['id'], f"""{_l('<label>Titre ou titre alternatif<input name="query" maxlength="160" required value="')}{esc(query)}{_l('"></label><button>Rechercher</button>')}""")
        if searched != query:
            body += f"{_l('<p>Recherche élargie à « ')}{esc(searched)}{_l(' ». Vérifiez la fiche avant de la choisir.</p>')}"
        body += '<div class="mm-tome-grid">'
        for candidate in data.get("data", []):
            identifier = str(uuid.UUID(candidate["id"]))
            titles = candidate.get("attributes", {}).get("title", {})
            title = i18n.title(titles, identifier)
            cover = next((r.get('attributes', {}).get('fileName', '') for r in candidate.get('relationships', []) if r.get('type') == 'cover_art'), '')
            image = f'<img src="/admin/reference-cover?{esc(urlencode({"manga": identifier, "file": cover}))}" alt="" loading="lazy">' if cover else ''
            body += '<section class="mm-tome-card">' + image + '<div><h3>' + esc(title) + '</h3>'
            body += form(csrf, item['id'], f'''<input type="hidden" name="provider_id" value="{identifier}{_l('"><button>Choisir cette série</button>')}''')
            body += f"""{_l('<details><summary>Voir la référence MangaDex</summary><a href="https://mangadex.org/title/')}{identifier}{_l('" target="_blank" rel="noopener noreferrer">Ouvrir la fiche</a></details></div></section>')}"""
        body += '</div>'
        if not data.get("data"):
            body += _l('<p>Aucune série trouvée. Essayez un autre titre ou créez un plan manuellement.</p>')
    else:
        identifier = str(uuid.UUID(values["provider_id"]))
        data = request(service, f"manga/{identifier}/aggregate")
        editorial = EDITORIAL_CONTENTS.get(identifier, {})
        rows = proposals(data, chapters, editorial)
        jobs = {}
        if database:
            import tome_jobs
            for _,recipe,state,result in tome_jobs.series_jobs(settings,database,item['id']):
                key = (number(recipe['volume']), frozenset(number(n) for n in recipe['chapters']))
                jobs[key] = (state,result)
        def row_job(row):
            exact = jobs.get((number(row['volume']), frozenset(number(n) for n in row['chapters'])))
            return exact or next((value for (volume,_),value in jobs.items() if volume==number(row['volume']) and value[0]!='error'),None)
        complete_rows = [row for row in rows if not (row['missing'] or row['ambiguous'] or row['duplicate'])
                         and not (row_job(row) and row_job(row)[0] != 'error')]
        if len(complete_rows) > 1:
            body += form(csrf, item['id'], f'''<input type="hidden" name="provider_id" value="{identifier}{_l('"><input type="hidden" name="action" value="assemble_ready"><label class="mm-check"><input type="checkbox" name="confirmed" value="yes" required>Je confirme le sommaire des tomes complets pour cette édition</label><button>Assembler les ')}{len(complete_rows)}{_l(' tomes complets</button>')}''')
        listed = {number(chapter.get('chapterNumber')) for chapter in chapters}
        ids_by_number = {}
        for chapter in chapters:
            ids_by_number.setdefault(number(chapter.get('chapterNumber')), []).append(chapter['id'])
        if any(row['ambiguous'] for row in rows):
            # The unfiltered aggregate can mix different release conventions.
            # An English-only aggregate is a clue for review, never approval.
            try:
                english = request(service, f'manga/{identifier}/aggregate?' + urlencode({'translatedLanguage[]': 'en'}), timeout=5)
            except (OSError, ValueError):
                english = {}
            english_volumes = {}
            for row in proposals(english, []):
                for chapter in row['chapters']:
                    english_volumes.setdefault(number(chapter), set()).add(row['volume'])
            refs = reference_matches(item['title'], request)
            body += _l('<details><summary>Références pour vérifier l’édition</summary><p>Pistes à vérifier avant de corriger le sommaire.</p>')
            if refs:
                body += '<ul>' + ''.join(f'<li><a href="{esc(url)}" target="_blank" rel="noopener noreferrer">{esc(source)} · {esc(label)}</a></li>' for source, label, url in refs) + '</ul>'
            else:
                body += _l('<p>Aucune référence externe disponible pour ce titre.</p>')
            body += '</details>'
        displayed = display_volumes(rows)
        unknown = len(displayed) - len(rows)
        assigned = {number(n) for row in rows for n in row['chapters']}
        unassigned = {number(c['chapterNumber']) for c in chapters if c.get('isDownloaded')} - assigned - {None}
        body += f"""<h3 class="mm-workflow-step">{len(rows)}{_l(' découpages renseignés')}""" + (f" · {unknown}{_l(' à renseigner')}" if unknown else '') + '</h3>'
        if unknown:
            body += _l('<p>Les numéros intermédiaires sont affichés comme repères ; la référence ne fournit pas leur sommaire et ne confirme pas à elle seule l’édition.</p>')
        if unassigned:
            body += f"<p>{len(unassigned)}{_l(' chapitre(s) téléchargé(s), non réparti(s) dans ce découpage : ')}{esc(chapter_ranges(unassigned))}.</p>"
        body += ('' if inline else _l('<p class="mm-auth-note">Téléchargements confirmés par Suwayomi. Les fichiers seront vérifiés avant assemblage.</p>')) + '<div class="mm-tome-grid">'
        for row in displayed:
            if row.get('unknown_contents'):
                body += unknown_volume(item, row['volume'], identifier, csrf, str(values.get('volume','')) == row['volume'])
                continue
            official = editorial.get(row['volume'])
            approved = [recipe for recipe in approved_recipes
                        if recipe.get('provider_id') == identifier
                        and number(recipe.get('volume')) == number(row['volume'])
                        and {number(chapter) for chapter in recipe['chapters']} == {number(chapter) for chapter in row['chapters']}]
            to_download = [n for n in row['missing'] if number(n) in listed]
            unconfirmed = [n for n in row['missing'] if number(n) not in listed]
            missing_url = '/admin/volumes?' + urlencode({'mode': 'chapters', 'request_id': item['id'], 'title': item['title'], 'provider_id': identifier, 'wanted': ','.join(row['missing'])})
            ready = len(approved) == 1 and not (row['ambiguous'] or row['duplicate'] or row['missing'])
            status = (_l('Chapitres renseignés présents · sommaire à vérifier') if not official and (not ready) else _l('Tous les chapitres sont présents')) if not row['missing'] and (not (row['ambiguous'] or row['duplicate'])) else _l('À compléter') if to_download and (not (unconfirmed or row['ambiguous'] or row['duplicate'])) else _l('À vérifier')
            present_count = len(row['chapters']) - len(row['missing'])
            job = row_job(row)
            available = bool(job and job[0] == 'done' and job[1].get('jellyfin_item'))
            pending = bool(job and job[0] not in {'done', 'error'})
            status = _l('Disponible dans Jellyfin') if available else _l('Assemblage en cours') if pending else status
            if available or ready or (official and not (row['missing'] or row['ambiguous'] or row['duplicate'])):
                tone = 'ready'
            elif row['ambiguous'] or row['duplicate']:
                tone = 'conflict'
            elif row['missing']:
                tone = 'missing'
            else:
                tone = 'review'
            present = [n for n in row['chapters'] if n not in row['missing']]
            if inline:
                body += (f"""<details class="mm-inline-volume mm-volume-card mm-tome-{tone}{_l('"><summary><strong>Tome ')}{esc(row['volume'])}</strong><span>{esc(status)} · {present_count}{_l(' présent(s) sur ')}{len(row['chapters'])}{_l(' renseigné(s)</span></summary><div class="mm-inline-volume-content">')}""")
            else:
                body += (f"""<section class="mm-tome-result mm-volume-card mm-tome-{tone}{_l('"><div class="mm-volume-heading"><h3>Tome ')}{esc(row['volume'])}</h3><span class="mm-volume-state">{esc(status)}</span></div><p class="mm-volume-count"><strong>{present_count}/{len(row['chapters'])}{_l('</strong> chapitres téléchargés</p>')}""")
            for label, numbers, kind in [(_l('Téléchargés'), present, 'present'), (_l('Manquants'), row['missing'], 'missing')]:
                body += f'<div class="mm-chapter-group mm-chapters-{kind}"><h4>{label} · {len(numbers)}</h4>'
                body += '<ul class="mm-chapter-chips" aria-label="' + label + '">' + ''.join((f"""{_l('<li><span class="mm-sr-only">Chapitre </span>')}{esc(n)}</li>""" for n in numbers)) + '</ul>' if numbers else _l('<p>Aucun</p>')
                body += '</div>'
            if not official:
                body += _l('<p class="mm-auth-note">Découpage MangaDex proposé · édition et complétude à vérifier. Les chapitres renseignés ne prouvent pas le sommaire complet du tome.</p>')
            if official:
                edition, reference, _ = official
                body += f'''<p><a href="{esc(reference)}{_l('" target="_blank" rel="noopener noreferrer">Sommaire de référence · ')}{esc(edition)}</a></p>'''
            if row['duplicate']:
                body += _l('<p>Plusieurs entrées locales partagent un même numéro. Vérifiez la source avant d’assembler.</p>')
            if row['missing'] and not (available or pending):
                action_label = f"{_l('Obtenir les ')}{len(row['missing'])}{_l(' chapitres manquants')}" if len(row['missing']) > 1 else _l('Obtenir le chapitre manquant')
                body += f'<p><a class="mm-button" href="{esc(missing_url)}">{action_label}</a></p>'
                body += _l('<p class="mm-auth-note">Choisissez une source et vérifiez les chapitres avant téléchargement.</p>')
            if unconfirmed:
                body += f"<details><summary>{len(unconfirmed)}{_l(' numéros absents de cette source</summary><p>')}{esc(', '.join(unconfirmed))}{_l('</p><p>Vérifiez ces numéros dans le sommaire de votre édition.</p></details>')}"
            if row['conflicts'] and not row['missing']:
                body += f'''<p><a href="{esc(missing_url)}{_l('">Vérifier avec une autre source</a></p>')}'''
            if row['conflicts']:
                body += '<ul>' + ''.join(f'<li>{esc(conflict)}</li>' for conflict in row['conflicts']) + '</ul>'
                conflicting_numbers = {number(conflict.split()[1]) for conflict in row['conflicts']}
                hints = []
                for chapter in row['chapters']:
                    n = number(chapter)
                    matches = english_volumes.get(n, set())
                    if n in conflicting_numbers and len(matches) == 1:
                        hints.append(f"{_l('Chapitre ')}{chapter}{_l(' → tome ')}{next(iter(matches))}")
                if hints:
                    body += f"<p><strong>Piste MangaDex (anglais)</strong> {esc(' · '.join(hints))}{_l('. Vérifiez l’édition avant de corriger.</p>')}"
                if not row['duplicate']:
                    english_chapters = sorted(n for n, volumes in english_volumes.items() if volumes == {row['volume']})
                    if english_chapters:
                        body += (f'''{_l('<details><summary>Préparer un plan depuis MangaDex en anglais</summary><p>Vérifiez le sommaire pour votre édition. Les pages assemblées viennent des CBZ locaux.</p><form method="post" action="/admin/volumes"><input type="hidden" name="csrf" value="')}{esc(csrf)}"><input type="hidden" name="request_id" value="{item['id']}"><input type="hidden" name="action" value="validate_assemble"><input type="hidden" name="provider_id" value="{identifier}"><input type="hidden" name="series" value="{esc(item['title'])}"><input type="hidden" name="volume" value="{esc(row['volume'])}{_l('"><label>Édition<input name="edition" required maxlength="160" value="')}{esc(item['edition'] or item['source_name'])}{_l('"></label><label>Chapitres, un par ligne<textarea name="chapters" required>')}{esc(chr(10).join(map(str, english_chapters)))}{_l('</textarea></label><label>Référence<textarea name="references" required>')}{esc(f"{_l('PROPOSITION À VÉRIFIER — https://mangadex.org/title/')}{identifier}{_l(' (découpage anglais)')}")}{_l('</textarea></label><button>Valider et assembler le sommaire corrigé</button></form></details>')}''')
                    body += (f'''{_l('<details><summary>Corriger avec un sommaire de référence</summary><form method="post" action="/admin/volumes"><input type="hidden" name="csrf" value="')}{esc(csrf)}"><input type="hidden" name="request_id" value="{item['id']}"><input type="hidden" name="action" value="validate_assemble"><input type="hidden" name="provider_id" value="{identifier}"><input type="hidden" name="series" value="{esc(item['title'])}"><input type="hidden" name="volume" value="{esc(row['volume'])}{_l('"><label>Édition<input name="edition" required maxlength="160" value="')}{esc(item['edition'] or item['source_name'])}{_l('"></label><label>Sommaire corrigé, un chapitre par ligne<textarea name="chapters" required>')}{esc(chr(10).join(row['chapters']))}{_l('</textarea></label><label>Référence du sommaire<textarea name="references" required maxlength="4000" placeholder="Lien de l’éditeur ou ISBN et page du sommaire"></textarea></label><button>Valider et assembler le sommaire corrigé</button></form></details>')}''')
            if available:
                base = settings.get('assembly', {}).get('jellyfin_public', '').rstrip('/')
                target = urlsplit(base)
                if target.scheme in {'http', 'https'} and target.hostname and not (target.username or target.password or target.query or target.fragment):
                    url = base + '/web/#/details?' + urlencode({'id': job[1]['jellyfin_item']})
                    body += f'''<p><a class="mm-button" href="{esc(url)}{_l('" target="_blank" rel="noopener noreferrer">Lire le tome</a></p>')}'''
                body += _l('<a href="#suivi-tomes">Voir le suivi et la jaquette</a>')
            elif pending:
                body += _l('<p><a href="#suivi-tomes">Voir la progression de l’assemblage</a></p>')
            elif ready:
                body += form(csrf, item['id'], f'''<input type="hidden" name="action" value="assemble"><input type="hidden" name="volume" value="{esc(approved[0]['volume'])}{_l('"><button>Assembler le tome ')}{esc(row['volume'])}</button>''')
            elif not row['ambiguous'] and not row['duplicate']:
                body += (f'<form method="post" action="/admin/volumes"><input type="hidden" name="csrf" value="{esc(csrf)}">' + ''.join((f'<input type="hidden" name="{k}" value="{esc(v)}">' for k, v in {'request_id': item['id'], 'action': 'validate_assemble', 'provider_id': identifier, 'series': item['title'], 'edition': item['edition'] or item['source_name'], 'volume': row['volume'], 'manual_contents': 'yes', 'references': f'Sommaire {official[0]} — {official[1]}' if official else f'PROPOSITION A VERIFIER — https://api.mangadex.org/manga/{identifier}/aggregate'}.items())) + f"""{_l('<details><summary>Corriger le sommaire</summary><label>Un chapitre par ligne<textarea name="chapters" required>')}{esc(chr(10).join(row['chapters']))}</textarea></label>""" + (_l('<label class="mm-check"><input type="checkbox" name="confirmed" value="yes" required>Je confirme le sommaire complet et l’édition de ce tome.</label><button>Valider le sommaire corrigé et assembler</button></details>') if row['missing'] else _l('</details><label class="mm-check"><input type="checkbox" name="confirmed" value="yes" required>Je confirme le sommaire complet et l’édition de ce tome.</label><button>Valider et assembler</button>')) + '</form>')
            body += '</div></details>' if inline else '</section>'
        body += '</div>'
        if not rows:
            body += _l('<p>Aucun découpage exploitable. Ne pas déduire un nombre fixe de chapitres par tome.</p>')
    return body + (f"""<p><a href="/admin/series?request_id={item['id']}{_l('&amp;panel=tomes&amp;change_reference=1#tomes">Changer la référence</a></p></article>')}""" if inline else f"""<p><a href="/admin/volumes?request_id={item['id']}{_l('">Revenir à la recherche</a> · <a href="/volumes">Plans enregistrés / saisie manuelle</a></p></article>')}""")
