"""Prototype: plan tomes from the series' existing sources, preserving provenance."""
from i18n import literal as _l, text as translate_status
import i18n
import hashlib
import json
import os
import re
import time
import unicodedata
import uuid
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from html import escape
from zipfile import ZipFile, BadZipFile
from xml.etree import ElementTree
from yn_runtime.volume_rules import (label, separate_extras, associate_numberless_bonus,
                                     ready_to_assemble, published_contents_match,
                                     reliable_reference, continuous_boundaries, unavailable_fraction,
                                     decimal_layout, edition_option)
import tome_jobs
import chapter_retirement
import work_identity
from requests_manager import (review_page_count, LONG_UNIT_PAGES, related_series_requests, registered_chapters, series_target, native_volume_number,
                              downloaded_series_folder, chapter_archive_index, chapter_archive_matches,
                              native_preview, native_volumes, verified_volume_units)
from volume_workflow import number, display_volumes, chapter_ranges, unknown_volume


def key(manager, item, prefix='volume-auto-plan:'):
    return prefix + hashlib.sha256(json.dumps([manager.server, series_target(manager.database, item)]).encode()).hexdigest()


def read(manager, item):
    with manager.db() as db:
        row = db.execute('SELECT payload FROM settings WHERE id=?', (key(manager, item),)).fetchone()
    return json.loads(row[0]) if row else {}


def save(manager, item, plan):
    if plan.get('version') == 24 and 'file_snapshot' not in plan:
        plan['file_snapshot'] = file_snapshot(plan)
    with manager.db() as db:
        db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', (key(manager, item), json.dumps(plan)))
    return plan


def title_key(value):
    return ''.join(c for c in unicodedata.normalize('NFKC', value).casefold() if c.isalnum())


def source_picker(manager, item, params, search, csrf=''):
    """Inspect an alternative catalogue without requesting downloads or changing provenance."""
    base = {'request_id': str(item['id']), 'panel': 'tomes', 'choose_source': '1'}
    def link(values, text):
        return '<a class="mm-button secondary" href="/admin/series?' + escape(urlencode({**base, **values}), quote=True) + '#tomes">' + escape(text) + '</a>'
    body = '<details class="mm-assembly-sources"' + (' open' if params.get('choose_source') else '') + _l('><summary>Choisir une autre source</summary>')
    body += _l('<p>Consultez le découpage d’une autre source sans retélécharger les chapitres ni remplacer vos fichiers.</p>')
    if not params.get('choose_source'):
        return body + link({}, _l('Afficher les sources')) + '</details>'
    title = params.get('source_query', item['title']).strip()[:160] or item['title']
    body += '<form method="get" action="/admin/series#tomes">' + ''.join(('<input type="hidden" name="' + k + '" value="' + escape(v, quote=True) + '">' for k, v in base.items())) + _l('<label>Titre<input name="source_query" value="') + escape(title, quote=True) + _l('" maxlength="160" required></label><button>Rechercher les sources</button></form>')
    if params.get('source_manga'):
        manga_id = int(params['source_manga'])
        info = manager.inspect(manga_id, local=True)
        body += '<h3>' + escape(info['title']) + ' · ' + escape(info['source']) + '</h3>'
        rows = {}
        unassigned = 0
        for chapter in info['chapters']:
            volume = volume_hint(chapter)
            if volume:
                rows.setdefault(volume, set()).add(label(chapter['chapterNumber']))
            else:
                unassigned += 1
        if not rows:
            body += _l('<p>Cette source ne renseigne pas de numéro de tome exploitable dans les titres de ses chapitres.</p>')
        for volume in sorted(rows, key=number):
            body += _l('<details><summary>Tome ') + escape(volume) + _l('</summary><p>Chapitres indiqués : ') + escape(chapter_ranges(rows[volume])) + _l('</p><p>Découpage à vérifier avant de le reporter dans le sommaire manuel.</p></details>')
        if rows:
            body += '<form method="post" action="/admin/series"><input type="hidden" name="csrf" value="' + escape(csrf, quote=True) + '"><input type="hidden" name="action" value="autoSource"><input type="hidden" name="request_id" value="' + str(item['id']) + '"><input type="hidden" name="source_manga" value="' + str(manga_id) + _l('"><label><input type="checkbox" name="confirmed" value="yes" required> Même série, édition et numérotation que mes téléchargements</label><button>Utiliser ce découpage pour les tomes</button></form><p>Chaque sommaire restera à valider avant assemblage.</p>')
        body += _l('<details><summary>Voir les chapitres disponibles · ') + str(len(info['chapters'])) + '</summary><ul>' + ''.join(('<li>' + escape(c['name']) + '</li>' for c in info['chapters'])) + '</ul></details>'
        return body + link({'source_query': title}, _l('Revenir aux sources')) + '</details>'
    group = int(params.get('source_group', '0'))
    if not 0 <= group <= 1000:
        raise ValueError(_l('Groupe de sources invalide.'))
    matches, more, failures = search(title, group)
    for manga, source in matches[:30]:
        body += '<p><strong>' + escape(source) + '</strong> · ' + escape(manga['title']) + '</p>' + link({'source_manga': str(manga['id']), 'source_query': title}, _l('Consulter cette source'))
    if not matches:
        body += _l('<p>Aucune source trouvée dans ce groupe.</p>')
    if failures:
        body += '<p>' + str(failures) + _l(' source(s) n’ont pas répondu.</p>')
    if more is not None:
        body += link({'source_query':title, 'source_group':str(more)}, 'Autres sources')
    return body + '</details>'


def use_source(manager, item, manga_id, confirmed):
    if confirmed != 'yes':
        raise ValueError(_l('Confirmez la série, l’édition et la numérotation de cette source.'))
    info = manager.inspect(int(manga_id), local=True)
    entries = {}
    for chapter in info['chapters']:
        n = label(chapter['chapterNumber'])
        if n is not None:
            entries.setdefault(n, []).append(dict(hint=volume_hint(chapter), manga_id=info['id']))
    rows = source_contents(entries)
    if not rows:
        raise ValueError(_l('Cette source ne fournit aucun découpage par tome exploitable.'))
    # Store only a proposed contents list. Files and their original provenance stay intact.
    selection = {'manga_id':info['id'], 'name':info['source'], 'rows':rows}
    with manager.db() as db:
        db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', (key(manager, item, 'volume-source-choice:'), json.dumps(selection)))
    return prepare(manager,item,force=True)


def volume_hint(chapter):
    match = re.search(r'\b(?:vol(?:ume)?|tome)\.?\s*(\d+)\s+(?:ch(?:apitre)?\.?)\s*(\d+(?:[.,]\d+)?)', chapter.get('name', ''), re.I)
    return label(match[1]) if match and number(match[2]) == number(chapter['chapterNumber']) else None


def archive_hint(path, chapter_number):
    try:
        with ZipFile(path) as archive:
            info = archive.getinfo('ComicInfo.xml')
            if info.file_size > 128 * 1024:
                return None
            data = archive.read(info)
        if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
            return None
        metadata = ElementTree.fromstring(data)
        if number(metadata.findtext('Number')) != number(chapter_number):
            return None
        return label(metadata.findtext('Volume'))
    except (OSError, KeyError, BadZipFile, ElementTree.ParseError, RuntimeError, NotImplementedError):
        return None


def inventory(manager, item):
    sources, entries, warnings = [], {}, []
    root = Path(os.environ.get('MANGA_ASSEMBLY_SOURCES', '/sources')).resolve()
    canonical = {label(r['number']): r for r in registered_chapters(manager.database, item)}
    seen = set()
    related = related_series_requests(manager.database, item)
    for row in related:
        if row['approval'] not in {'manual', 'automatic'} or row['state'] in {'rejected', 'withdrawn'} or row['manga_id'] in seen:
            continue
        seen.add(row['manga_id'])
        chapters = manager.local_chapters(row['manga_id'])
        source = dict(manga_id=row['manga_id'], request_id=row['id'], name=row['source_name'],
                      language=row['language'], edition=row['edition'], present=sum(bool(c['isDownloaded']) for c in chapters), known=len(chapters))
        sources.append(source)
        try:
            try:
                folder = downloaded_series_folder(root, row['source_name'], row['title'])
            except ValueError:
                aliases = {r['title'] for r in related if r['manga_id'] == row['manga_id']
                           and r.get('source_id') == row.get('source_id')
                           and r['edition'] == row['edition'] and r['language'] == row['language']
                           and r['title'] != row['title']
                           and re.sub(r'\s+scan\s+vf$', '', r['title'], flags=re.I) == row['title']}
                if len(aliases) == 1:
                    folder = downloaded_series_folder(root, row['source_name'], aliases.pop())
                else:
                    from requests_manager import registered_scan_folder
                    folder = registered_scan_folder(root, row, canonical.values())
            source['folder'] = str(folder.relative_to(root))
            index = chapter_archive_index(folder)
        except ValueError:
            folder, index = None, ({}, {})
        urls = {c.get('realUrl', '').rstrip('/') for c in chapters}
        verified = verified_volume_units(manager.database, row)
        for chapter in chapters:
            if chapter['id'] in verified or native_volume_number(chapter.get('name') or '') is not None:
                continue
            n = label(chapter['chapterNumber'])
            if n is None:
                continue
            entry = dict(number=n, manga_id=row['manga_id'], chapter_id=chapter['id'], source=row['source_name'],
                         hint=volume_hint(chapter), downloaded=bool(chapter['isDownloaded']), unit=None,
                         name=chapter.get('name') or '')
            if entry['downloaded'] and folder:
                paths = chapter_archive_matches(index, chapter, urls)
                paths = [p for p in paths if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root)
                         and native_volume_number(p.name) is None]
                if len(paths) == 1:
                    from_archive = archive_hint(paths[0], n)
                    if from_archive and entry['hint'] and from_archive != entry['hint']:
                        warnings.append(_l('Titre et métadonnées de tome contradictoires pour le chapitre ') + n)
                        entry['conflict'] = True
                        entry['volume_conflict'] = True
                    entry['hint'] = entry['hint'] or from_archive
                    entry['unit'] = dict(number=n, manga_id=row['manga_id'], chapter_id=chapter['id'], source=row['source_name'],
                                         folder=str(paths[0].parent.relative_to(root)), file=paths[0].name)
                elif len(paths) > 1:
                    warnings.append(_l('Plusieurs archives pour le chapitre ') + n + ' chez ' + row['source_name'])
            entries.setdefault(n, []).append(entry)
    chosen = {}
    for n, options in entries.items():
        available = [e for e in options if e['unit']]
        record = canonical.get(n)
        preferred = [e for e in available if record and e['manga_id'] == record['manga_id'] and e['chapter_id'] == record['chapter_id']]
        if preferred:
            chosen[n] = preferred[0]
            unit = chosen[n]['unit']
            if (record.get('link_name') and record['link_name'] != unit['file']
                    and record.get('file') == unit['file'] and record.get('folder') == unit['folder']):
                unit['link_name'] = record['link_name']
        elif len(available) == 1:
            chosen[n] = available[0]
        elif available:
            # Keep all alternatives in the plan; no silent cross-provider substitution.
            warnings.append(_l('Origine ambiguë pour le chapitre ') + n)
    return sorted(sources, key=lambda s: s['manga_id']), entries, chosen, sorted(set(warnings))


def source_contents(entries):
    volumes, conflicts = {}, set()
    for n, options in entries.items():
        hints = {e['hint'] for e in options if e['hint']}
        if len(hints) > 1:
            conflicts.add(n)
        for v in hints:
            volumes.setdefault(v, set()).add(n)
    rows = []
    ordered = sorted(volumes, key=number)
    for index, v in enumerate(ordered):
        chapters = sorted(volumes[v], key=number)
        integers = [int(number(n)) for n in chapters if number(n) == int(number(n))]
        gaps = bool(integers and (max(integers) - min(integers) > 250 or set(range(min(integers), max(integers) + 1)) - {int(number(n)) for n in chapters if number(n) == int(number(n))}))
        gaps = gaps or any(number(chapters[0]) <= number(n) <= number(chapters[-1]) and n not in chapters for n in entries)
        starts = (number(v) == 1 and number(chapters[0]) == 1) if index == 0 else (number(v) == number(ordered[index-1]) + 1 and number(chapters[0]) == max(number(n) for n in volumes[ordered[index - 1]]) + 1)
        ends = index < len(ordered) - 1 and number(ordered[index+1]) == number(v) + 1 and min(number(n) for n in volumes[ordered[index + 1]]) == number(chapters[-1]) + 1
        providers = {e['manga_id'] for n in chapters for e in entries[n] if e['hint'] == v}
        rows.append(dict(volume=v, chapters=chapters, origin='source', closed=bool(starts and ends and (len(providers) == 1)), conflicts=sorted(conflicts.intersection(chapters), key=number), gaps=gaps))
    return rows


def chapter_unit_review(units):
    """Flag long purported chapters for review; page count never proves a volume."""
    root = Path(os.environ.get('MANGA_ASSEMBLY_SOURCES', '/sources')).resolve()
    review = []
    for unit in units:
        raw = root / unit['folder'] / unit['file']
        path = raw.resolve()
        if raw.is_symlink() or not path.is_relative_to(root):
            review.append(dict(file=unit['file'], reason=_l('Chemin de source à vérifier.')))
            continue
        if not path.is_file():
            continue  # The existing input validator handles missing files.
        try:
            with ZipFile(path) as archive:
                files = chapter_retirement.pages_of(archive)
                pages = review_page_count(archive, files)
            if pages >= LONG_UNIT_PAGES:
                review.append(dict(file=unit['file'], pages=len(files), estimated_pages=pages,
                                   reason=_l('Unité longue annoncée comme chapitre : vérifier sa nature avant assemblage.')))
        except (OSError, BadZipFile):
            review.append(dict(file=unit['file'], reason=_l('Archive à vérifier avant assemblage.')))
    return review


def identity_scope(manager, item):
    return [manager.settings.get('komga', {}).get('url'),
            manager.settings.get('assembly', {}).get('komga_library'),
            item.get('manga_id'), item.get('title'), item.get('edition')]


def catalog_identity(manager, item):
    settings = manager.settings
    library = settings.get('assembly', {}).get('komga_library')
    source_refs = work_identity.source_ids(manager.service, manager.graph,
        [r['manga_id'] for r in related_series_requests(manager.database, item)
         if r['approval'] in {'manual', 'automatic'} and r['state'] not in {'withdrawn', 'rejected'}])
    work_identity.validate(source_refs)
    if not library or not settings.get('komga', {}).get('url'):
        return {'mangadex': next(iter(source_refs), None)}
    title = series_target(manager.database, item)
    try:
        data = manager.request(settings['komga'], 'api/v1/series?' + urlencode({'search': title, 'size': 30}))
    except (OSError, ValueError, KeyError, TypeError):
        cached = read(manager, item)
        previous = cached.get('catalog_identity', {})
        confirmed = None
        if cached.get('identity_scope') == identity_scope(manager, item):
            confirmed = previous.get('mangadex')
        work_identity.validate(source_refs, confirmed)
        return {'komga_unavailable': True, 'mangadex': next(iter(source_refs), confirmed)}
    refs, identities = set(), []
    for series in data.get('content', []):
        metadata = series.get('metadata', {})
        if series.get('deleted') or series.get('libraryId') != library or title_key(metadata.get('title') or series.get('name', '')) != title_key(title):
            continue
        identities.append({'series_id': series.get('id'), 'title': metadata.get('title') or series.get('name'),
                           'summary': metadata.get('summary', ''), 'alternate_titles': metadata.get('alternateTitles', []),
                           'links': metadata.get('links', [])})
        series_refs = set()
        for link in metadata.get('links', []):
            url = urlsplit(link.get('url', ''))
            if url.scheme not in {'http','https'} or url.hostname not in {'mangadex.org','www.mangadex.org'}:
                continue
            match = re.fullmatch(r'/title/([0-9a-fA-F-]{36})(?:/[^/]*)?/?', url.path)
            if match:
                try:
                    identifier = str(uuid.UUID(match[1]))
                    refs.add(identifier)
                    series_refs.add(identifier)
                except ValueError: pass
        identities[-1]['mangadex_ids'] = series_refs
    if len(refs) > 1:
        raise ValueError(_l('Plusieurs références MangaDex dans le catalogue : vérification manuelle nécessaire.'))
    work_identity.validate(source_refs, next(iter(refs), None))
    refs.update(source_refs)
    if len(identities) > 1:
        if not refs or any(identity['mangadex_ids'] != refs for identity in identities):
            raise ValueError(_l('Plusieurs séries correspondantes dans Komga : association manuelle nécessaire.'))
        for host in ['anilist.co','kitsu.app','myanimelist.net']:
            urls = {link['url'].rstrip('/') for identity in identities for link in identity['links'] if urlsplit(link.get('url','')).hostname == host}
            if len(urls) > 1:
                raise ValueError(_l('Identifiants contradictoires dans Komga : association manuelle nécessaire.'))
        # Same external work in chapter and assembled-volume folders. Resolve identity
        # only; never choose a target folder, merge catalogues or alter reading data.
        links = {link.get('url'):link for identity in identities for link in identity['links'] if link.get('url')}
        return {'series_id':None,'series_ids':[i['series_id'] for i in identities], 'title':title,
                'links':list(links.values()),'mangadex':next(iter(refs)), 'shared_work_identity':True}
    result = {**(identities[0] if identities else {}), 'mangadex': next(iter(refs), None)}
    if source_refs:
        result['source_mangadex'] = True
    result.pop('mangadex_ids',None)
    return result


def known_reference(manager, item):
    return catalog_identity(manager, item).get('mangadex')


def reference_from_titles(manager, item, identity=None, *, recovery=False):
    wanted = {title_key(series_target(manager.database, item)), title_key(item['title'])}
    if identity is None:
        identity = catalog_identity(manager, item)
    anilist_ids = set()
    for alt in identity.get('alternate_titles', []):
        if isinstance(alt, dict) and alt.get('title'):
            wanted.add(title_key(alt['title']))
    # AniList identifies the work; it does not supply chapter boundaries per volume.
    if manager.settings.get('komf', {}).get('url'):
        import assembly_settings
        active = assembly_settings.providers(manager.settings, manager.request)
        if active.get('aniList', {}).get('enabled'):
            ids = anilist_ids
            for link in identity.get('links', []):
                url = urlsplit(link.get('url', ''))
                match = re.fullmatch(r'/manga/(\d+)(?:/[^/]*)?/?', url.path)
                if url.hostname == 'anilist.co' and match:
                    ids.add(int(match[1]))
            if len(ids) == 1:
                try:
                    result = manager.request({'url':'https://graphql.anilist.co','mode':'none'}, '',
                        {'query':'query($id:Int!){Media(id:$id,type:MANGA){title{romaji english native} synonyms}}', 'variables':{'id':next(iter(ids))}})
                    media = (result.get('data') or {}).get('Media') or {}
                    wanted.update(title_key(t) for t in [*(media.get('title') or {}).values(), *media.get('synonyms', [])] if t)
                except (OSError, ValueError, TypeError, AttributeError, KeyError):
                    # AniList aliases are optional. Keep the source titles.
                    pass
    try:
        metadata = manager.graph(manager.service, 'query AssemblyIdentity($id:Int!){manga(id:$id){title description}}', {'id':item['manga_id']})['manga']
        wanted.add(title_key(metadata.get('title') or item['title']))
        for alternative in re.findall(r'(?im)^(?:nom alternatif|titre alternatif|alternative title)\s*:\s*(.+)$', metadata.get('description') or ''):
            wanted.add(title_key(alternative.strip()))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    service = {'url': 'https://api.mangadex.org', 'mode': 'none'}
    query, _ = work_identity.split_edition(item['title'])
    wanted.add(title_key(query))
    data = manager.request(service, 'manga?' + urlencode({'title': query, 'limit': 100 if recovery else 20}))
    narrowed = False
    if recovery and '&' in query and len(anilist_ids) == 1 and data.get('total', 0) > 100:
        # A broad ampersand search may omit the exact work. Require the independent ID.
        alternative = ' '.join(query.replace('&', ' and ').split())
        data = manager.request(service, 'manga?' + urlencode({'title': alternative, 'limit': 100}))
        narrowed = True
    if recovery and (data.get('total') != len(data.get('data', [])) or len(anilist_ids) > 1):
        return None
    matches = []
    for manga in data.get('data', []):
        attrs = manga.get('attributes', {})
        if not work_identity.compatible_variant(attrs, item['title']):
            continue
        primary_titles = attrs.get('title', {}).values()
        titles = [*primary_titles, *(v for alt in attrs.get('altTitles', []) for v in alt.values())]
        if recovery:
            # Synonyms alone cannot overturn a link supplied by the catalogue.
            if not any(work_identity.title_key(t) == work_identity.title_key(item['title']) for t in titles):
                continue
            linked = (attrs.get('links') or {}).get('al')
            if narrowed and not linked:
                return None
            if linked and anilist_ids and str(linked) not in {str(n) for n in anilist_ids}:
                return None
            if any(tag.get('attributes', {}).get('name', {}).get('en') == 'Doujinshi'
                   for tag in attrs.get('tags', [])):
                continue
        if any(title_key(t) in wanted for t in titles):
            matches.append(manga)
    if len(matches) != 1:
        return None
    return str(uuid.UUID(matches[0]['id']))


def external_contents(manager, item, identity=None):
    if manager.settings.get('komf', {}).get('url'):
        import assembly_settings
        try:
            enabled = assembly_settings.providers(manager.settings, manager.request)
        except (OSError, ValueError, KeyError, TypeError):
            return ([], {}, _l('Komf indisponible : vérifiez les fournisseurs dans les paramètres.'))
        if not enabled.get('mangaDex', {}).get('enabled'):
            return ([], {}, _l('MangaDex désactivé dans Komf ; aucun sommaire externe demandé.'))
    service = {'url': 'https://api.mangadex.org', 'mode': 'none'}
    if identity is None:
        identity = catalog_identity(manager, item)
    provider = identity.get('mangadex')
    if not provider and identity.get('komga_unavailable'):
        return [], {}, _l('Komga indisponible. Recherche MangaDex par titre différée.')
    origin = 'catalogue' if provider else 'titles'
    rejected = None
    if provider and not work_identity.matches_mangadex_title(manager.request, provider, item['title']):
        rejected = provider
        provider = None
        if (identity.get('series_id') and not identity.get('source_mangadex')
                and not identity.get('komga_unavailable') and not item.get('edition')
                and not work_identity.split_edition(item['title'])[1]):
            provider = reference_from_titles(manager, item, identity, recovery=True)
        if (not provider or provider == rejected
                or not work_identity.matches_mangadex_title(manager.request, provider, item['title'])):
            return [], {'rejected_id': rejected}, _l('Le titre MangaDex ne correspond pas à la série. Vérifiez le lien Komga.')
        origin = 'titles'
    if work_identity.split_edition(item['title'])[1]:
        origin = 'edition_hint'
    provider = provider or reference_from_titles(manager, item, identity)
    if not provider:
        return ([], {}, _l('Référence externe absente ou ambiguë : validation manuelle nécessaire.'))
    aggregate = manager.request(service, f'manga/{provider}/aggregate')
    raw = aggregate.get('volumes', {})
    if not isinstance(raw, dict):
        return ([], {'id': provider}, _l('Aucun sommaire exploitable dans la référence trouvée.'))
    rows, memberships = [], {}
    for volume in raw.values():
        v = label(volume.get('volume'))
        if v is None or number(v) <= 0 or not isinstance(volume.get('chapters'), dict):
            continue
        chapters = sorted({n for chapter in volume['chapters'].values() if (n := label(chapter.get('chapter'))) is not None}, key=number)
        if not chapters or len(chapters) > 250:
            continue
        for n in chapters:
            memberships.setdefault(n, set()).add(v)
        rows.append(dict(volume=v, chapters=chapters, origin='reference', closed=False, conflicts=[], gaps=False))
    for row in rows:
        row['conflicts'] = [n for n in row['chapters'] if len(memberships[n]) > 1]
    correct_catalogue_membership(provider, rows)
    reference = {'id': provider, 'name': 'MangaDex', 'url': 'https://mangadex.org/title/' + provider, 'origin': origin}
    if rejected:
        reference['rejected_id'] = rejected
    return rows, reference, ''


def correct_catalogue_membership(provider, rows):
    if provider == 'b5b21ca1-bba5-4b9a-8cd1-6248f731650b':
        # Cross-language aggregate duplicates. Only resolve the observed memberships.
        source = 'https://api.mangadex.org/manga/' + provider + '/aggregate?translatedLanguage[]=en'
        for chapter, owner, volumes in [('34','9',{'8','9'}), ('51','13',{'13','14'}),
                ('52','13',{'13','14'}), ('113','27',{'26','27'}), ('114','27',{'26','27'}),
                ('118','28',{'27','28'}), ('121','29',{'27','28','29'}), ('122','29',{'28','29'})]:
            affected = [r for r in rows if chapter in r['chapters']]
            if len(affected) != len(volumes) or {r['volume'] for r in affected} != volumes:
                continue
            if not all(chapter in r['conflicts'] and len(r['chapters']) > 1 for r in affected):
                continue
            for r in affected:
                if r['volume'] != owner:
                    r['chapters'].remove(chapter)
                r['conflicts'].remove(chapter)
                r['membership_correction'] = source
        return
    # https://reincarnated-as-the-7th-prince.fandom.com/wiki/Manga_Chapter_023
    # Only repair the documented isolated misassignment in this exact edition.
    if provider != 'b5c415a8-2af4-44cd-8b2e-edb23800e2c8':
        return
    pair = [r for r in rows if r['volume'] in ('2', '3')]
    if len(pair) != 2 or any(r['conflicts'] for r in pair):
        return
    second, third = sorted(pair, key=lambda r: r['volume'])
    if (second['volume'] == '2' and third['volume'] == '3'
            and second['chapters'] == [*map(str, range(8,19)), '18.5', '19', '23']
            and third['chapters'] == [str(n) for n in range(20,30) if n != 23]):
        second['chapters'].remove('23')
        third['chapters'].insert(3, '23')
        for row in pair:
            row['membership_correction'] = 'https://reincarnated-as-the-7th-prince.fandom.com/wiki/Manga_Chapter_023'


def compatible_edition(current, saved):
    # Older plans have no edition. They remain suggestions, never approvals.
    def normalized(value):
        return ' '.join(unicodedata.normalize('NFKC', value or '').casefold().split())
    left, right = normalized(current), normalized(saved)
    return not left or not right or left == right
def registered_contents(manager, item):
    """Recover stored plans and executed recipes for this exact series, without approving them."""
    wanted = {title_key(item['title']), title_key(series_target(manager.database,item))}
    choices, references, omissions = {}, set(), {}
    def add(volume, chapters, reference):
        v = label(volume)
        nums = sorted({n for value in chapters if (n := label(value)) is not None},key=number)
        if v and 1 <= len(nums) <= 250:
            choices.setdefault(v,set()).add(tuple(nums))
            if reference:
                references.add(reference)
    with manager.db() as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'volume_plans' in tables:
            columns = {r[1] for r in db.execute('PRAGMA table_info(volume_plans)')}
            edition_column = 'edition' if 'edition' in columns else 'NULL'
            for title, volume, chapters, reference, edition in db.execute(
                    'SELECT series,volume,chapters,references_text,' + edition_column + ' FROM volume_plans'):
                if title_key(title) in wanted and compatible_edition(item.get('edition'), edition):
                    add(volume,json.loads(chapters),reference)
        if 'mm_tome_jobs' in tables:
            for raw in db.execute("SELECT recipe FROM mm_tome_jobs WHERE state!='error'"):
                recipe = json.loads(raw[0])
                if (recipe.get('server') == manager.server
                        and title_key(recipe.get('reading_series') or recipe.get('title','')) in wanted
                        and compatible_edition(item.get('edition'), recipe.get('edition'))):
                    add(recipe['volume'],recipe['chapters']+recipe.get('missing_chapters',[]),' ; '.join(recipe.get('sources',[])))
                    if recipe.get('omitted_fractions') and not recipe.get('missing_chapters'):
                        omissions[label(recipe['volume'])] = recipe['omitted_fractions']
    if not choices:
        return [], {}, ''
    rows = []
    for v, variants in choices.items():
        # Different stored editions must not be silently combined.
        if len(variants) != 1:
            continue
        rows.append(dict(volume=v,chapters=list(next(iter(variants))),origin='reference',closed=False,conflicts=[],gaps=False))
        if v in omissions:
            rows[-1]['omitted_fractions'] = omissions[v]
    identity = hashlib.sha256(json.dumps(sorted((r['volume'],r['chapters']) for r in rows)).encode()).hexdigest()
    return (rows, {'id': 'saved:' + identity, 'name': _l('Sommaires enregistrés'), 'references': sorted(references)}, _l('Sommaires enregistrés retrouvés ; vérifiez l’édition avant validation.'))


def contents_fingerprint(manager, item, sources, row, reference):
    signature = [manager.server, series_target(manager.database,item), row['volume'], row['chapters'], reference.get('id'),
                 [(s['manga_id'],s['language'],s['edition']) for s in sources]]
    return hashlib.sha256(json.dumps(signature,sort_keys=True).encode()).hexdigest()


def validated_contents(manager, item, sources, cached):
    """Only manual confirmations for the same series and source editions take priority."""
    candidates = [(r, r.get('reference', cached.get('reference', {}))) for r in cached.get('volumes', [])]
    with manager.db() as db:
        saved = db.execute("SELECT payload FROM settings WHERE id LIKE 'volume-auto-approved:%'").fetchall()
        for raw in saved:
            data = json.loads(raw[0])
            if data.get('plan_key') == key(manager,item):
                candidates.append((data,data.get('reference',{})))
        confirmed = {}
        for row,reference in candidates:
            fingerprint = contents_fingerprint(manager,item,sources,row,reference)
            if row.get('fingerprint') != fingerprint:
                continue
            if db.execute('SELECT 1 FROM settings WHERE id=?', ('volume-auto-approved:' + fingerprint,)).fetchone():
                confirmed[row['volume']] = dict(volume=row['volume'],chapters=row['chapters'],origin='reference',closed=False,conflicts=[],gaps=False,reference=reference)
    return confirmed


def mark_final_volume(manager, reference, rows, chosen):
    """Check declared publication boundaries only when the last candidate is on disk."""
    rows = [r for r in rows if r.get('reference', reference) == reference]
    if reference.get('name') != 'MangaDex' or not rows:
        return
    last = max(rows, key=lambda r: number(r['volume']))
    if len(last['chapters']) < 2 or not set(last['chapters']).issubset(chosen):
        return
    try:
        data = manager.request({'url': 'https://api.mangadex.org', 'mode': 'none'},
                               'manga/' + reference['id'])['data']
        attrs = data['attributes']
        if (data['id'] == reference['id'] and attrs.get('status') == 'completed'
                and label(attrs.get('lastVolume')) == last['volume']
                and label(attrs.get('lastChapter')) == last['chapters'][-1]):
            last['final_confirmed'] = True
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return


def file_snapshot(plan):
    """Stat source directories and selected inputs without reopening the archives."""
    root = Path(os.environ.get('MANGA_ASSEMBLY_SOURCES', '/sources')).resolve()
    paths = {Path(s['folder']) for s in plan.get('sources', []) if s.get('folder')}
    for row in plan.get('volumes', []):
        for unit in row.get('units', []):
            if unit.get('folder') and unit.get('file'):
                paths.add(Path(unit['folder']) / unit['file'])
    digest = hashlib.sha256()
    for relative in sorted(paths):
        try:
            path = root / relative
            if relative.is_absolute() or '..' in relative.parts or not path.resolve().is_relative_to(root):
                return 'invalid'
            stat = path.lstat()
            signature = [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]
        except (OSError, RuntimeError):
            signature = None
        digest.update(json.dumps([str(relative), signature]).encode())
    return digest.hexdigest()


def source_ready(row):
    return bool(row['closed'] and len(row['providers']) == 1 and row['chapters']
                and len(row['units']) == len(row['chapters'])
                and not any(row.get(k) for k in ('missing', 'conflicts', 'unit_review', 'gaps',
                                                 'bonus_unidentified', 'provider_hint_differences')))
def coarse_provider_groups(source, rows, reference, chosen):
    """Recognize season-like groups only against a complete, closed catalogue."""
    if (reference.get('name') != 'MangaDex' or reference.get('origin') not in ('titles', 'catalogue')
            or not source or len(rows) < 3 * len(source) or len({e.get('manga_id') for e in chosen.values()}) != 1
            or any(r.get('conflicts') or r.get('gaps') for r in source + rows)
            or any(r.get('origin') != 'reference' or r.get('reference', reference) != reference for r in rows)):
        return False
    ordered = sorted(rows, key=lambda r: number(r['volume']))
    if not ordered[-1].get('final_confirmed'):
        return False
    def core(groups):
        return [number(n) for r in groups for n in r['chapters'] if not number(n) % 1]
    chapters = core(ordered)
    return bool(chapters and chapters == list(range(1, len(chapters)+1))
                and chapters == core(sorted(source, key=lambda r: number(r['volume'])))
                and all(str(i) in chosen for i in range(1, len(chapters)+1))
                and all(r['volume'] == str(i) for i, r in enumerate(ordered, 1)))


def prepare(manager, item, force=False):
    cached = read(manager, item)
    policy = bool(manager.settings.get('assembly', {}).get('wikipedia'))
    optional = bool(manager.settings.get('assembly', {}).get('optional_fractions'))
    infer_bonus = bool(manager.settings.get('assembly', {}).get('accept_unconfirmed_edition'))
    identity = catalog_identity(manager, item)
    if (not force and cached.get('version') == 24 and cached.get('optional_fractions') == optional
            and cached.get('catalog_identity') == identity and cached.get('identity_scope') == identity_scope(manager, item)
            and cached.get('wiki_language') == i18n.language(manager.settings)
            and cached.get('wikipedia') == policy and cached.get('infer_bonus') == infer_bonus
            and cached.get('checked', 0) > time.time() - 300
            and cached.get('file_snapshot') == file_snapshot(cached)):
        return cached
    sources, entries, chosen, warnings = inventory(manager, item)
    downloaded = set(chosen) | {n for n, options in entries.items() if any(e.get('downloaded') for e in options)}
    plan = dict(version=24, wiki_language=i18n.language(manager.settings), optional_fractions=optional, wikipedia=policy, infer_bonus=infer_bonus, checked=time.time(), sources=sources, volumes=[], warnings=warnings, detail='', reference={}, downloaded_numbers=sorted(downloaded, key=number))
    plan['identity_scope'] = identity_scope(manager, item)
    if identity.get('komga_unavailable'):
        warnings.append(_l('Komga indisponible. Nouvelle vérification au prochain passage.'))
    plan['catalog_identity'] = identity
    if not sources:
        plan['detail'] = _l('Aucune source téléchargée et validée pour cette série.')
        return save(manager, item, plan)
    rows = source_contents(entries)
    plan['source_rows'] = [dict(row) for row in rows]
    plan['native_volumes'] = list(map(str, native_volumes(manager.database, item)))
    selected_ids = {chapter for related in related_series_requests(manager.database, item)
                    if related['approval'] in {'manual', 'automatic'} for chapter in json.loads(related['scope'])}
    selected_non_native = any(entry.get('chapter_id') in selected_ids for options in entries.values() for entry in options)
    if not plan['native_volumes'] and len(sources) == 1 and chosen:
        # Run the long-unit guard before external references. A missing or
        # rejected table otherwise leaves no volume rows for review.
        units = [e['unit'] for e in chosen.values() if e.get('unit') and e['unit'].get('chapter_id') in selected_ids]
        if units and len(units) == len(selected_ids):
            review = chapter_unit_review(units)
            if review and all('pages' in check for check in review):
                plan['long_units'] = review
                plan['detail'] = _l('Fichiers longs détectés avant découpage. Vérifiez les tomes déjà complets dans la fiche.')
                if (item.get('kind') == 'manga' and item.get('state') == 'downloaded'
                        and len(review) < len(units) and len(selected_ids) <= 100
                        and (native_preview(manager.database, item) or {}).get('mapping')
                        and not tome_jobs.series_jobs(manager.settings, manager.database, item['id'])):
                    # Preserve the manual confirmation path before any chapter job starts.
                    return save(manager, item, plan)
                if len(review) == len(units):
                    plan['native_candidates'] = len(units)
                    if any(c['estimated_pages'] > c['pages'] for c in review):
                        plan['detail'] = _l('Doubles pages probables. Vérifiez les couvertures puis choisissez « Importer des tomes déjà complets ».')
                    return save(manager, item, plan)
                warnings.append(plan['detail'])
    if not selected_non_native and plan['native_volumes']:
        plan['detail'] = _l('Volumes natifs disponibles ; aucun réassemblage de chapitres nécessaire. Édition éditoriale non confirmée.')
        if item.get('fingerprint') and manager.edition_info(item).get('edition_name'):
            plan['detail'] = _l('Tomes d’origine importés sans assemblage.')
        return save(manager, item, plan)
    with manager.db() as db:
        selected = db.execute('SELECT payload FROM settings WHERE id=?', (key(manager, item, 'volume-source-choice:'),)).fetchone()
    if selected:
        selection = json.loads(selected[0])
        rows = selection['rows']
        for row in rows:
            row['origin'], row['closed'] = 'reference', False
        plan['reference'] = {'id':'suwayomi:'+str(selection['manga_id']), 'name':selection['name']}
        plan['detail'] = _l('Découpage repris de ') + selection['name'] + _l(' ; vérifiez et validez les sommaires avant assemblage.')
    elif policy or not rows or all(not r['closed'] or r['gaps'] or r['conflicts'] for r in rows):
        external, reference, detail = [], {}, ''
        if policy:
            import wikipedia_contents
            external, reference, detail = wikipedia_contents.contents(manager,item,plan.get('catalog_identity'))
        if not external:
            saved_rows, saved_reference, saved_detail = registered_contents(manager,item)
            saved_chapters = {n for r in saved_rows for n in r['chapters']}
            if saved_rows and downloaded <= saved_chapters:
                external,reference,detail = saved_rows,saved_reference,saved_detail
        if not external:
            wiki_detail = detail
            try:
                lookup = item
                if re.search(r'\s+scan\s+vf$', item['title'], re.I):
                    base = re.sub(r'\s+scan\s+vf$', '', item['title'], flags=re.I)
                    if series_target(manager.database, item) == base:
                        lookup = dict(item, title=base)
                external, reference, detail = external_contents(manager, lookup, identity)
            except (OSError, ValueError, KeyError, TypeError):
                detail = _l('Références externes indisponibles.')
            if not external and saved_rows:
                external, reference, detail = saved_rows, saved_reference, saved_detail
            elif saved_rows:
                # A previous job covers one volume, not the rest of the series.
                # Preserve its boundaries and reject any conflicting new assignment.
                saved_by_volume = {r['volume']: r for r in saved_rows}
                for candidate in external:
                    old = saved_by_volume.get(candidate['volume'])
                    if old and not published_contents_match(old, candidate):
                        candidate['conflicts'].append(_l('Sommaire enregistré différent'))
                    elif not old:
                        candidate['conflicts'].extend(sorted(saved_chapters.intersection(candidate['chapters']), key=number))
                seen = {r['volume'] for r in external}
                external.extend(dict(r, reference=saved_reference) for r in saved_rows if r['volume'] not in seen)
            if wiki_detail:
                warnings.append(wiki_detail)
        if external or not rows:
            rows, plan['reference'], plan['detail'] = external, reference, detail
    if work_identity.split_edition(item['title'])[1] and plan['reference'].get('name') == 'Wikipédia':
        plan['reference'] = dict(plan['reference'], origin='edition_hint')
    if plan['reference'].get('rejected_id') and plan['reference'].get('id'):
        warnings.append(_l('Lien Komga incompatible. Autre sommaire MangaDex utilisé sans modifier Komga.'))
    mark_final_volume(manager, plan['reference'], rows, chosen)
    coarse = coarse_provider_groups(plan['source_rows'], rows, plan['reference'], chosen)
    if coarse:
        warnings.append(_l('Groupes fournisseur écartés au profit du découpage complet de MangaDex.'))
    plan['reference_rows'] = [dict(row) for row in rows if row.get('origin') == 'reference']
    # Keep previously identified contents if a refresh becomes sparse or unavailable.
    # A disabled Wikipedia source is respected even when a cached plan exists.
    previous_reference = cached.get('reference', {})
    reusable = previous_reference and (policy or previous_reference.get('name') != 'Wikipédia') and not selected
    if previous_reference.get('name') == 'MangaDex' and previous_reference.get('id') != plan['reference'].get('id'):
        reusable = False
    if reusable and not rows and cached.get('volumes'):
        rows = [dict(volume=r['volume'], chapters=r['chapters'], origin=r['origin'], closed=False, conflicts=r.get('conflicts', []), gaps=r.get('gaps', False)) for r in cached.get('volumes', [])]
        plan['reference'] = previous_reference
        plan['detail'] = _l('Référence indisponible : sommaires précédemment identifiés conservés.')
    elif reusable and plan['reference'].get('id') == previous_reference.get('id'):
        by_volume = {r['volume']:r for r in rows}
        for old in cached.get('volumes', []):
            if old.get('included_extras'):
                old = dict(old, chapters=[n for n in old['chapters'] if n not in old['included_extras']])
            new = by_volume.get(old['volume'])
            if old.get('reference', previous_reference) != previous_reference or (new and new.get('reference', previous_reference) != previous_reference):
                continue
            if new and new.get('unnumbered_extra'):
                continue  # Re-evaluate the extra against current files, not a cached inference.
            if new is None or set(new['chapters']) < set(old['chapters']):
                restored = dict(volume=old['volume'],chapters=old['chapters'],origin=old['origin'],closed=False,conflicts=old.get('conflicts',[]),gaps=old.get('gaps',False))
                if new:
                    rows.remove(new)
                rows.append(restored)
                warnings.append(_l('Sommaire déjà identifié conservé pour le tome ') + old['volume'] + '.')
    confirmed = validated_contents(manager,item,sources,cached)
    if confirmed:
        rows = [r for r in rows if r['volume'] not in confirmed] + list(confirmed.values())
        plan['detail'] = _l('Sommaires validés conservés en priorité ; Wikipédia puis les autres références complètent les tomes non validés.')
        assigned = {n:volume for volume,row in confirmed.items() for n in row['chapters']}
        for row in rows:
            if row['volume'] not in confirmed:
                for n in row['chapters']:
                    if n in assigned:
                        row['conflicts'].append(_l('Chapitre ') + n + _l(' déjà associé au tome validé ') + assigned[n] + '.')
    langs = {s['language'].lower().replace('fr-fr', 'fr') for s in sources}
    assigned_numbers = {n for row in rows for n in row['chapters']}
    for row in sorted(rows, key=lambda r: number(r['volume'])):
        if not 1 <= len(row['chapters']) <= 250:
            continue
        if row.get('unnumbered_extra'):
            row['bonus_unidentified'] = not associate_numberless_bonus(row, entries, chosen, assigned_numbers, infer_bonus)
            ref = row.get('reference', plan['reference'])
            # Only "Chapter N + Omake/Bonus" has no separate extra_kind.
            if (optional and row['bonus_unidentified'] and row['unnumbered_extra'] == 1
                    and 'extra_kind' not in row and not row['conflicts']
                    and ref.get('name') == 'Wikipédia' and ref.get('origin') == 'chapter_table'
                    and all(n in chosen for n in row['chapters'])):
                row.update(bonus_unidentified=False, gaps=False, attached_bonus=True)
            if row['bonus_unidentified']:
                warnings.append(f"{_l('Tome ')}{row['volume']}{_l(' : bonus à identifier. Vérifiez le sommaire de cette édition.')}")
        layout = None
        if optional and row['volume'] not in confirmed and row['origin'] == 'reference':
            ref = row.get('reference', plan['reference'])
            layout = decimal_layout(row, plan['reference_rows'], ref, entries, chosen)
            if (ref.get('name') == 'Wikipédia' and ref.get('origin') == 'chapter_table'
                    and not row.get('unnumbered_extra') and not row.get('gaps') and not row.get('conflicts')
                    and any(r['volume'] == row['volume'] and r['chapters'] == row['chapters']
                            for r in plan['reference_rows'])):
                layout = [n for n in row['chapters'] if unavailable_fraction(n, entries, chosen)]
            if layout:
                row['omitted_fractions'] = layout
                row['chapters'] = [n for n in row['chapters'] if n not in layout]
        # Include unassigned extras up to the next integer, including a trailing .5.
        start, end = number(row['chapters'][0]), int(number(row['chapters'][-1])) + 1
        extras = sorted((n for n in entries if start <= number(n) < end
                         and n not in assigned_numbers), key=number)
        if layout is not None:
            extras = [n for n in extras if not unavailable_fraction(n, entries, chosen)]
        if (extras and all(n in chosen and not chosen[n].get('conflict') for n in extras)
                and (separate_extras(row, row.get('reference', plan['reference']), extras, infer_bonus)
                     or (layout is not None and all(number(n) % 1 for n in extras)))):
            included = []
            if layout is not None:
                for n in extras:
                    base = str(int(number(n)))
                    unit = chosen[n]['unit']
                    if (base in row['chapters'] and base in chosen
                            and unit['number'] == n
                            and unit['manga_id'] == chosen[base]['unit']['manga_id']
                            and chosen[n].get('hint') in (None, row['volume'])
                            and not chosen[n].get('volume_conflict')):
                        included.append(n)
            if included:
                row['included_extras'] = included
                row['chapters'] = sorted(row['chapters'] + included, key=number)
                assigned_numbers.update(included)
            if len(included) != len(extras):
                row['standalone_extras'] = [n for n in extras if n not in included]
        elif extras:
            row['gaps'] = True
            row['unassigned_extras'] = extras
            warnings.append(_l('Chapitres hors sommaire à vérifier : ') + ', '.join(extras))
        row['missing'] = [n for n in row['chapters'] if n not in chosen]
        row['units'] = [chosen[n]['unit'] for n in row['chapters'] if n in chosen]
        row['providers'] = sorted({u['source'] for u in row['units']})
        reference = row.get('reference',plan['reference'])
        authoritative = row['volume'] in confirmed or (reference.get('name') == 'Wikipédia' and reference.get('origin') == 'chapter_table')
        row['provider_hint_differences'] = []
        for n in row['chapters']:
            # Hints in another provider's catalogue (including undownloaded chapters)
            # cannot invalidate the file actually selected for this chapter.
            entry = chosen.get(n)
            if not entry:
                continue
            hint_difference = entry.get('hint') and entry['hint'] != row['volume']
            if coarse and row['origin'] == 'reference':
                hint_difference = False
            volume_difference = entry.get('volume_conflict')
            if authoritative and (hint_difference or volume_difference):
                row['provider_hint_differences'].append(n)
            elif hint_difference or volume_difference:
                row['conflicts'].append(n)
            if entry.get('conflict') and not volume_difference:
                row['conflicts'].append(n)
        if len(langs) > 1:
            row['conflicts'].append(_l('Langues différentes'))
        row['auto_ready'] = False
        row['reference'] = row.get('reference',plan['reference'])
        row['fingerprint'] = contents_fingerprint(manager,item,sources,row,row['reference'])
        with manager.db() as db:
            row['approved'] = bool(db.execute('SELECT 1 FROM settings WHERE id=?', ('volume-auto-approved:' + row['fingerprint'],)).fetchone())
            if row['approved']:
                approval = dict(checked=time.time(),volume=row['volume'],chapters=row['chapters'],fingerprint=row['fingerprint'],reference=row['reference'],plan_key=key(manager,item))
                db.execute('UPDATE settings SET payload=? WHERE id=?', (json.dumps(approval), 'volume-auto-approved:' + row['fingerprint']))
        alternatives = [r for r in plan['source_rows'] if r['volume'] == row['volume']
                        and r['closed'] and not r['gaps'] and not r['conflicts']
                        and set(r['chapters']) != set(row['chapters'])]
        row['content_alternatives'] = [dict(source=_l('Numérotation fournisseur'), chapters=r['chapters']) for r in alternatives]
        row['unit_review'] = chapter_unit_review(row['units'])
        if alternatives and not row['approved'] and not coarse:
            row['conflicts'].append(_l('Sommaires différents entre fournisseur et référence ; édition à vérifier.'))
        if row['origin'] == 'source':
            row['auto_ready'] = source_ready(row)
        if (not row['approved'] and row['volume'] not in confirmed
                and any(r['volume'] == row['volume'] and r['chapters'] == row['chapters']
                        for r in plan['reference_rows'])):
            row['auto_ready'] |= reliable_reference(row, plan['reference_rows'], entries)
        if (layout is not None and row['reference'].get('name') == 'MangaDex'
                and not row['approved'] and not row['unit_review']
                and not row['gaps'] and not row['conflicts'] and not row['missing']
                and len(row['providers']) == 1 and not row.get('provider_hint_differences')
                and (layout or row.get('standalone_extras') or any(number(n) % 1 for n in row['chapters'])
                     or any(number(n) % 1 for r in plan['reference_rows']
                            if number(r['volume']) == number(row['volume']) - 1 for n in r['chapters']))):
            row['decimal_policy'] = True
        plan['volumes'].append(row)
    if any(r['origin'] == 'reference' and (r['auto_ready'] or accepts_unconfirmed_edition(manager.settings, plan, r)) for r in plan['volumes']):
        plan['detail'] = _l('Les tomes complets au découpage vérifié sont prêts pour l’assemblage automatique.')
    if not rows and plan.get('long_units'):
        plan['detail'] = _l('Lot mixte possible. Vérifiez les tomes déjà complets avant de regrouper les chapitres.')
    if rows and not plan['detail']:
        plan['detail'] = (_l('Découpage des fournisseurs détecté.') if rows[0]['origin'] == 'source' else _l('Référence trouvée automatiquement. Vérifiez le sommaire complet et l’édition avant validation.'))
    return save(manager, item, plan)


def approve(manager, item, fingerprint, confirmed):
    if confirmed != 'yes':
        raise ValueError(_l('Confirmez le sommaire complet, l’édition et la numérotation.'))
    plan = prepare(manager, item, force=True)
    row = next((r for r in plan['volumes'] if r['fingerprint'] == fingerprint), None)
    if fingerprint.startswith('edition-'):
        for candidate in plan['volumes']:
            option = edition_option(plan, candidate)
            if option and option[0] == fingerprint:
                row = candidate
                reference = dict(row['reference'], omitted_fractions=list(row['missing']))
                row.update(reference=reference, chapters=option[1], missing=[])
                fingerprint = contents_fingerprint(manager, item, plan['sources'], row, reference)
                row['fingerprint'] = fingerprint
                break
    if row is None:
        raise ValueError(_l('La proposition a changé. Vérifiez le nouveau sommaire.'))
    if row.get('unit_review'):
        raise ValueError(_l('Vérifiez la nature des unités avant de valider le sommaire : un volume peut être annoncé comme chapitre.'))
    if row['conflicts']:
        raise ValueError(_l('Numérotation contradictoire : corrigez le sommaire dans les options manuelles.'))
    with manager.db() as db:
        db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', ('volume-auto-approved:' + fingerprint, json.dumps({'checked': time.time(), 'volume': row['volume'], 'chapters': row['chapters'], 'fingerprint': fingerprint, 'reference': row.get('reference', plan.get('reference', {})), 'plan_key': key(manager, item)})))
        manager.event(db, item['id'], 'manga-manager-admin', 'volumePlanApproved', _l('Prototype · tome ') + row['volume'] + _l(' · sommaire et édition confirmés'))
    row['approved'] = True
    save(manager, item, plan)


def accepts_unconfirmed_edition(settings, plan, row):
    """An explicit policy can waive edition confirmation, never missing files or conflicts."""
    reference = row.get('reference',plan.get('reference',{}))
    policy = settings.get('assembly', {})
    wiki = reference.get('name') == 'Wikipédia' and reference.get('origin') == 'chapter_table'
    allowed = (wiki and policy.get('accept_unconfirmed_edition')
               and (not (row.get('omitted_fractions') or row.get('attached_bonus'))
                    or policy.get('optional_fractions')))
    if reference.get('name') == 'MangaDex' and row.get('decimal_policy'):
        allowed = policy.get('optional_fractions')
    return bool(allowed
                and row.get('chapters') and not row.get('conflicts') and not row.get('gaps')
                and not row.get('unit_review') and not row.get('bonus_unidentified')
                and not row.get('missing') and len(row.get('units',[])) == len(row['chapters']))


def cover_provider(manager, item, identity):
    """Recover a bad catalogue link only with a unique, independent AniList match."""
    current = identity.get('mangadex') or ''
    ids = {m[1] for link in identity.get('links', [])
           if (m := re.fullmatch(r'https://anilist\.co/manga/(\d+)(?:/[^/]*)?/?', link.get('url') or ''))}
    if (not current or len(ids) != 1 or identity.get('source_mangadex') or item.get('edition')
            or work_identity.split_edition(item['title'])[1]):
        return current
    try:
        if work_identity.matches_mangadex_title(manager.request, current, item['title']):
            return current
        service = {'url': 'https://api.mangadex.org', 'mode': 'none'}
        query = item['title'].strip('[]【】 ')
        data = manager.request(service, 'manga?' + urlencode(dict(title=query, limit=100)), timeout=8)
        if data.get('total') != len(data['data']):
            return current
        matches = [m['id'] for m in data['data'] if m.get('type') == 'manga'
                   and str((m['attributes'].get('links') or {}).get('al')) in ids
                   and work_identity.compatible_variant(m['attributes'], item['title'])
                   and any(work_identity.title_key(t) == work_identity.title_key(query)
                           for t in m['attributes']['title'].values())]
        if len(matches) == 1 and work_identity.matches_mangadex_title(manager.request, matches[0], item['title']):
            return matches[0]
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        pass
    return current


def process(settings, manager, item, graph, *, queue_snapshot=None):
    plan = prepare(manager, item)
    sources = plan.get('sources', [])
    if any(manager.series_paused(s['manga_id']) for s in sources):
        return _l('Téléchargements en pause ; assemblage en attente.')
    remote = (queue_snapshot or manager.download_status)()
    if remote is None:
        return _l('File Suwayomi non vérifiable ; assemblage en attente.')
    # Suwayomi IDs are global; only this series' known chapter IDs matter.
    queued_ids = {entry.get('chapter', {}).get('id') for entry in remote.get('queue', [])}
    if queued_ids and any(c['id'] in queued_ids for s in sources for c in manager.local_chapters(s['manga_id'])):
        return _l('Des chapitres de cette série sont encore dans la file Suwayomi.')
    jobs = tome_jobs.series_jobs(settings, manager.database, item['id'])
    existing = {label(r['volume']) for _, r, _, _ in jobs}
    existing.update(map(str, native_volumes(manager.database, item)))
    submitted, waiting = 0, []
    artwork_provider = None
    checked_live_queue = queue_snapshot is None
    for row in plan.get('volumes', []):
        previous = [job for job in jobs if label(job[1]['volume']) == row['volume']]
        if row['volume'] in existing and not (
                len(previous) == 1 and previous[0][2] == 'done' and row.get('inferred_bonus')
                and row['chapters'][:-1] == previous[0][1]['chapters']
                and accepts_unconfirmed_edition(settings, plan, row)):
            continue
        if row.get('unit_review'):
            waiting.append(_l('Tome ') + row['volume'] + _l(' : nature des unités à vérifier ; assemblage automatique bloqué.'))
            continue
        with manager.db() as db:
            approved = bool(db.execute('SELECT 1 FROM settings WHERE id=?', ('volume-auto-approved:' + row['fingerprint'],)).fetchone())
        policy_accepted = accepts_unconfirmed_edition(settings, plan, row)
        if not ready_to_assemble(row, approved, policy_accepted):
            continue
        units = row['units']
        if not checked_live_queue:
            live = manager.download_status()
            if live is None:
                return _l('File Suwayomi non vérifiable ; assemblage en attente.')
            active_ids = {entry.get('chapter', {}).get('id') for entry in live.get('queue', [])}
            if active_ids and any(c['id'] in active_ids for s in sources for c in manager.local_chapters(s['manga_id'])):
                return _l('Des chapitres de cette série sont encore dans la file Suwayomi.')
            checked_live_queue = True
        reference = row.get('reference',plan.get('reference',{}))
        recipe = dict(title=series_target(manager.database, item), reading_series=series_target(manager.database, item), source=' · '.join(row['providers']), manga_id=units[0]['manga_id'], server=manager.server, folder=units[0]['folder'], volume=row['volume'], chapters=row['chapters'], source_units=units, edition=item['edition'] or _l('Français'), sources=[reference.get('url') or _l('Numérotation de tomes des fournisseurs Suwayomi')], provider_id=plan.get('catalog_identity', {}).get('mangadex') or '' if reference.get('name') != 'MangaDex' else reference['id'], approved_in_ui=True, missing_chapters=[], automation_prototype=True, plan_fingerprint=row['fingerprint'], approval_basis='manual' if approved else 'unconfirmed_edition_policy' if policy_accepted else 'verified_reference' if row['origin'] == 'reference' else 'source_numbering', edition_confirmed=bool(approved))
        if reference.get('name') != 'MangaDex' and recipe['provider_id']:
            if artwork_provider is None:
                artwork_provider = cover_provider(manager, item, plan['catalog_identity'])
            recipe['provider_id'] = artwork_provider
        recipe['approved_in_ui'] = bool(approved)
        omitted = row.get('omitted_fractions') or reference.get('omitted_fractions')
        if row.get('included_extras'):
            recipe['included_extras'] = row['included_extras']
        if row.get('attached_bonus'):
            recipe['attached_bonus'] = True
        if row.get('membership_correction'):
            recipe['sources'].append(row['membership_correction'])
        if omitted or row.get('decimal_policy') or row.get('standalone_extras') or row.get('included_extras') or row.get('attached_bonus') or row.get('membership_correction'):
            recipe['optional_fractions'] = True
            recipe['omitted_fractions'] = omitted or []
        if row.get('inferred_bonus') and not approved:
            recipe['inferred_bonus'] = row['inferred_bonus']
        try:
            if previous:
                job, old, _, result = previous[0]
                if approved or not tome_jobs.extend_published(settings, manager.database, graph, job, old, result, row):
                    waiting.append(_l('Tome ') + row['volume'] + _l(' : complément à vérifier.'))
                    continue
            else:
                tome_jobs.enqueue(settings, manager.database, graph, item['id'], row['volume'], approved_recipe=recipe)
            submitted += 1
        except ValueError as error:
            waiting.append(_l('Tome ') + row['volume'] + ' : ' + str(error))
    if submitted:
        return f"{submitted}{_l(' tome(s) ajouté(s) à l’assemblage automatique.')}"
    if waiting:
        return waiting[0]
    active=sum(state not in {'done','error'} for _,_,state,_ in jobs)
    if active:
        return f"{active}{_l(' tome(s) en cours d’assemblage.')}"
    if any(state == 'error' for _, _, state, _ in jobs):
        return _l('Un assemblage est à vérifier dans l’historique ; aucune relance automatique.')
    pending = [r for r in plan.get('volumes', []) if r['volume'] not in existing]
    review = [r['volume'] for r in pending if not r['missing'] and not r['conflicts']
              and not ready_to_assemble(r, r['approved'], accepts_unconfirmed_edition(settings,plan,r))]
    if review:
        return _l('Tome(s) ') + ', '.join(review) + _l(' : chapitres présents ; validation manuelle du sommaire nécessaire. Édition à vérifier.')
    if any(r['conflicts'] for r in pending):
        return _l('Numérotation ambiguë : vérifiez les propositions.')
    if any(r['missing'] for r in pending):
        complete=sum(state=='done' for _,_,state,_ in jobs)
        return (f"{complete}{_l(' tome(s) disponible(s) ; autres tomes incomplets.')}" if complete else _l('Sommaires prêts ; chapitres ou archives manquants.'))
    return _l('Tomes déjà pris en charge.') if existing else plan.get('detail') or _l('Aucun découpage de tome exploitable.')


def possible_split_volumes(plan):
    """Display hint only. Look for repeated subdivisions across volume boundaries."""
    fractions = {}
    owners = {}
    for row in plan.get('volumes', []):
        values = set(row.get('chapters', []))
        for field in ('omitted_fractions', 'standalone_extras', 'unassigned_extras'):
            values.update(row.get(field, []))
        values.update(row.get('reference', {}).get('omitted_fractions', []))
        for value in values:
            n = number(value)
            if n is not None and n >= 1 and n % 1:
                base = int(n)
                fractions.setdefault(base, set()).add(n)
                owners.setdefault(base, set()).add(row['volume'])
    flagged = set()
    for base, parts in fractions.items():
        if base + 1 not in fractions:
            continue
        if base + 2 in fractions:
            flagged.update((base, base + 1, base + 2))
        elif len(parts) >= 2 and len(fractions[base + 1]) >= 2:
            flagged.update((base, base + 1))
    return sorted({v for base in flagged for v in owners[base]}, key=number)
def panel(manager, item, csrf, show_volumes=True):
    esc = lambda value: escape(str(value), quote=True)
    plan = read(manager, item)
    def control(action, text, fields=''):
        return (f'<form method="post" action="/admin/series"><input type="hidden" name="csrf" value="{esc(csrf)}">'
                f'<input type="hidden" name="request_id" value="{item["id"]}"><input type="hidden" name="action" value="{action}">{fields}<button>{text}</button></form>')
    body = _l('<div class="mm-auto-plan"><h3 class="mm-workflow-step">Tomes depuis vos téléchargements <span class="mm-prototype-label">Prototype</span></h3>')
    if plan:
        body += '<p>' + esc(translate_status(plan.get('detail', ''))) + _l('</p><details><summary>Sources prises en compte · ') + str(len(plan.get('sources', []))) + '</summary><ul>'
        for source in plan.get('sources', []):
            body += '<li>' + esc(source['name']) + ' · ' + str(source['present']) + ' / ' + str(source['known']) + _l(' chapitres</li>')
        body += '</ul></details>'
        assigned = {n for row in plan.get('volumes', []) for n in row['chapters']}
        unassigned = set(plan.get('downloaded_numbers', [])) - assigned
        if plan.get('native_candidates'):
            body += '<p>'+esc(_l('{count} tomes possibles à confirmer.').format(count=plan['native_candidates']))+'</p>'
        elif unassigned and show_volumes:
            body += '<p>' + str(len(unassigned)) + _l(' chapitre(s) téléchargé(s), non réparti(s) dans le découpage : ') + esc(chapter_ranges(unassigned)) + '.</p>'
        if plan.get('reference', {}).get('url'):
            body += _l('<details><summary>Référence des sommaires · ') + esc(_l('Wikipédia') if plan['reference'].get('name') == 'Wikipédia' else plan['reference'].get('name', _l('Référence'))) + '</summary><a target="_blank" rel="noopener noreferrer" href="' + esc(plan['reference']['url']) + _l('">Voir la référence</a><p>Édition et numérotation à vérifier avant validation.</p></details>')
        elif plan.get('reference',{}).get('references'):
            body += _l('<details><summary>Références des sommaires enregistrés</summary><ul>') + ''.join(('<li>' + esc(r) + '</li>' for r in plan['reference']['references'])) + '</ul></details>'
        body += '<p><a href="/admin/series?request_id=' + str(item['id']) + _l('&amp;panel=tomes&amp;change_reference=1#tomes">Choisir une autre référence</a></p>')
        if plan.get('warnings'):
            body += _l('<details><summary>Points à vérifier</summary><ul>') + ''.join(('<li>' + esc(translate_status(w)) + '</li>' for w in plan['warnings'])) + '</ul></details>'
        split_volumes = possible_split_volumes(plan)
        if split_volumes and show_volumes:
            body += ('<p class="mm-split-warning" role="note"><strong>⚠ '
                     + _l('Fractionnement possible · tomes concernés : ')
                     + esc(', '.join(split_volumes)) + '</strong><br>'
                     + _l('Plusieurs chapitres consécutifs ont des subdivisions décimales. Vérifiez que le récit est complet. Cet avertissement ne bloque pas l’assemblage.')
                     + '</p>')
        body += '<div class="mm-auto-volumes">'
        published = {label(recipe['volume']): recipe for _, recipe, state, result in
                     tome_jobs.series_jobs(manager.settings, manager.database, item['id'])
                     if state == 'done' and not recipe.get('missing_chapters')
                     and result.get('jellyfin_item') and recipe.get('chapters')
                     and [c['label'] for c in result.get('chapters', [])] == recipe['chapters']} if show_volumes else {}
        for row in (display_volumes(plan.get('volumes', [])) if show_volumes else []):
            if row['volume'] in plan.get('native_volumes', []):
                body += '<p><strong>' + _l('Tome ') + esc(row['volume']) + '</strong> · ' + _l('Tomes d’origine importés sans assemblage.') + '</p>'
                continue
            saved = published.get(row['volume'])
            if published_contents_match(saved, row):
                body += '<p><strong>' + _l('Tome ') + esc(row['volume']) + '</strong> · ' + _l('Disponible dans Jellyfin') + ' · ' + esc(chapter_ranges(saved['chapters'])) + '</p>'
                if row.get('conflicts'):
                    body += '<p>' + esc(' · '.join(map(str,row['conflicts']))) + '</p>'
                if saved.get('omitted_fractions'):
                    body += '<p>' + _l('Exclus de cette édition après validation : ') + esc(', '.join(saved['omitted_fractions'])) + '</p>'
                continue
            if row.get('unknown_contents'):
                body += unknown_volume(item, row['volume'], plan.get('reference',{}).get('id',''), csrf)
                continue
            policy_accepted = accepts_unconfirmed_edition(manager.settings,plan,row)
            reference = row.get('reference',plan.get('reference',{}))
            ready = ready_to_assemble(row, row['approved'], policy_accepted)
            tone = 'review' if row.get('unit_review') else 'conflict' if row['conflicts'] else 'missing' if row['missing'] else 'ready' if ready else 'review'
            state = (_l('Bloqué · nature des unités à vérifier') if row.get('unit_review') else _l('Bloqué · conflit de numérotation') if row['conflicts'] else _l('Incomplet · assemblage bloqué') if row['missing'] else _l('Bonus à identifier') if row.get('bonus_unidentified') else _l('Complet · prêt pour l’assemblage') if ready else _l('Chapitres présents · édition à confirmer'))
            body += f"""<details class="mm-inline-volume mm-tome-{tone}{_l('"><summary><strong>Tome ')}{esc(row['volume'])}</strong><span>{esc(state)} · {len(row['chapters']) - len(row['missing'])} / {len(row['chapters'])}{_l(' chapitres présents</span></summary><div class="mm-inline-volume-content">')}"""
            body += _l('<p>Sommaire ') + (_l('trouvé sur ') + esc(_l('Wikipédia') if reference.get('name') == 'Wikipédia' else reference.get('name', _l('la source'))) if row['origin'] == 'reference' else _l('fourni par la source')) + ' : ' + esc(', '.join(row['chapters'])) + '</p>'
            if row['approved']:
                body += _l('<p>Sommaire validé pour cette édition · conservé en priorité.</p>')
            if row.get('attached_bonus'):
                body += '<p>' + _l('Bonus indiqué avec un chapitre : fichier séparé facultatif. Présence des pages bonus non vérifiée.') + '</p>'
            if row.get('omitted_fractions'):
                body += '<p>' + _l('Décimaux non téléchargés, non inclus : ') + esc(', '.join(row['omitted_fractions'])) + '</p>'
            if row.get('included_extras'):
                body += '<p>' + _l('Chapitres hors sommaire intégrés au tome : ') + esc(', '.join(row['included_extras'])) + '</p>'
            if row.get('standalone_extras'):
                body += '<p>' + _l('Fichiers conservés séparément : ') + esc(', '.join(row['standalone_extras'])) + '</p>'
            if reference.get('omitted_fractions'):
                body += '<p>' + _l('Exclus de cette édition après validation : ') + esc(', '.join(reference['omitted_fractions'])) + '</p>'
            if row.get('provider_hint_differences'):
                body += _l('<details><summary>Découpage de référence prioritaire sur les indications du fournisseur</summary><p>Numéros de tome fournisseur écartés pour les chapitres ') + esc(chapter_ranges(row['provider_hint_differences'])) + _l('. Les numéros de chapitre et les fichiers restent inchangés.</p></details>')
            if policy_accepted and not row['approved']:
                body += _l('<p>Accepté pour l’automatisation par votre réglage · édition non confirmée.</p>')
            elif row['origin']=='reference' and not row['approved'] and not row['auto_ready']:
                body += _l('<p>Édition à confirmer.') + (_l(' Le regroupement MangaDex peut être partiel.') if reference.get('name') == 'MangaDex' else '') + '</p>'
            if row['missing']:
                known = {n for n in row['missing'] if n in plan.get('downloaded_numbers', [])}
                absent = set(row['missing']) - known
                if absent:
                    body += _l('<p>Chapitres renseignés non disponibles : ') + esc(chapter_ranges(absent)) + '</p>'
                    missing_url = '/admin/series?' + urlencode(dict(request_id=item['id'],panel='chapters',action='chapter_sources',title=item['title'],wanted=','.join(sorted(absent,key=number)))) + '#telechargements'
                    body += '<p><a class="mm-button" href="' + esc(missing_url) + _l('">Trouver les ') + str(len(absent)) + _l(' chapitres manquants</a></p>')
                if known:
                    body += _l('<p>Téléchargements déclarés, fichiers à vérifier ou associer : ') + esc(chapter_ranges(known)) + '</p>'
                body += _l('<button type="button" disabled>Assemblage bloqué · chapitres ou fichiers manquants</button>')
            body += _l('<details><summary>Provenance des chapitres</summary><ul>') + ''.join((_l('<li>Chapitre ') + esc(u['number']) + ' · ' + esc(u['source']) + '</li>' for u in row['units'])) + '</ul></details>'
            if row.get('unit_review'):
                body += _l('<p>La numérotation du fournisseur ne suffit pas à prouver qu’une unité est un chapitre. Vérifiez le contenu et la couverture.</p><ul>')
                body += ''.join('<li>' + esc(check['file']) + ' · ' + esc(str(check.get('pages', '?'))) + ' images · ' + esc(check['reason']) + '</li>' for check in row['unit_review']) + '</ul>'
            if row['conflicts']:
                if row.get('content_alternatives'):
                    body += _l('<p>Référence (') + esc(reference.get('name', _l('sommaire sélectionné'))) + _l(') : chapitres ') + esc(chapter_ranges(row['chapters'])) + '.</p>'
                    for alternative in row['content_alternatives']:
                        body += '<p>' + esc(alternative['source']) + _l(' : chapitres ') + esc(chapter_ranges(alternative['chapters'])) + _l('. Vérifiez le découpage de cette édition avant de choisir une référence.</p>')
                body += _l('<p>À corriger : ') + esc(', '.join(row['conflicts'])) + '</p>'
            elif (option := edition_option(plan, row)):
                token, kept = option
                fields = '<input type="hidden" name="fingerprint" value="' + token + '">'
                fields += '<p>' + _l('Sommaire proposé pour mon édition : ') + esc(', '.join(kept)) + '</p>'
                if row.get('unassigned_extras'):
                    fields += '<p>' + _l('Fichiers conservés séparément : ') + esc(', '.join(row['unassigned_extras'])) + '</p>'
                fields += '<label class="mm-check"><input type="checkbox" name="confirmed" value="yes" required>'
                fields += _l('Je confirme que mon édition est complète sans ces chapitres : ') + esc(', '.join(row['missing'])) + '</label>'
                body += control('autoValidate', _l('Valider ce tome sans les décimaux absents'), fields)
            elif not row.get('unit_review') and not row['approved'] and not row['auto_ready'] and not policy_accepted:
                fields = f'''<input type="hidden" name="fingerprint" value="{esc(row['fingerprint'])}{_l('"><label class="mm-check"><input type="checkbox" name="confirmed" value="yes" required>Je confirme le sommaire complet de ce tome, la même édition et la même numérotation pour les sources utilisées.</label>')}'''
                body += control('autoValidate', _l('Valider ce sommaire'), fields)
            body += '</div></details>'
        body += '</div>'
    else:
        body += _l('<p>Les sources déjà utilisées seront reprises automatiquement.</p>')
    body += control('autoAnalyse', _l('Actualiser l’analyse') if plan else _l('Analyser mes téléchargements'))
    return body + '</div>'
