"""Compact series cards and opt-in orchestration of already approved tome contents."""
from i18n import literal as _l
import json
import re
from datetime import datetime, timezone
from functools import lru_cache
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urlsplit, parse_qsl
import admin_ui
import chapter_retirement
import publication_status
import tome_jobs
import volume_automation
import work_identity
from requests_manager import native_preview, LABELS, chapter_availability, chapter_coverage, native_volumes, registered_chapters, related_series_requests, series_target
from volume_workflow import number


def esc(value):
    return escape(str(value), quote=True)


def progress_snapshot(manager, item):
    """Read the worker's saved counts; polling must never submit or retry a batch."""
    related = related_series_requests(manager.database, item)
    downloaded = total = 0
    checked = []
    with manager.db() as db:
        for row in related:
            progress = db.execute('SELECT downloaded,total,checked FROM mm_download_progress WHERE request_id=?', (row['id'],)).fetchone()
            if progress:
                downloaded += progress[0]
                total += progress[1]
                checked.append(progress[2])
            else:
                total += len(json.loads(row['scope']))
    paused = any(manager.series_paused(r['manga_id']) for r in related)
    active = any(r['state'] in {'approved','queued','partial','unconfirmed'} for r in related)
    state = item['state']
    if active and state == 'downloaded':
        state = 'partial'
    return dict(requestId=item['id'], downloaded=downloaded, total=total, reason=item.get('reason', '') if state == 'pending' else '', checked=min(checked) if checked else '', paused=paused, active=active, status=_l('Téléchargements en pause') if paused else publication_status.series_status(manager, {**item, 'state': state}, related))


def connector_cards(manager, account, query=''):
    administrator = account.get('Policy', {}).get('IsAdministrator') is True
    with manager.db() as db:
        rows = [dict(row) for row in db.execute("""SELECT r.* FROM mm_requests r
            WHERE r.server=? AND r.state<>'withdrawn' AND (? OR EXISTS(
            SELECT 1 FROM mm_participants p WHERE p.request_id=r.id AND p.user_id=?))
            ORDER BY r.id DESC""", (manager.server, administrator, account['Id']))]
    cards = {}
    groups = publication_status.group_rows(manager, rows)
    for row in rows:
        if query.casefold() not in row['title'].casefold():
            continue
        key = series_target(manager.database, row), row['kind'] == 'webtoon'
        if key not in cards:
            cards[key] = dict(id=row['id'], title=row['title'], manga_id=row['manga_id'],
                              status=publication_status.series_status(manager, row, groups[row['id']]))
    return {'items': list(cards.values()), 'administrator': administrator}


def connector_card(settings, manager, item, account):
    administrator = account.get('Policy', {}).get('IsAdministrator') is True
    result = dict(id=item['id'], title=item['title'], kind=item['kind'], manga_id=item['manga_id'],
                  progress=progress_snapshot(manager, item), administrator=administrator)
    if administrator:
        related = {row['id'] for row in related_series_requests(manager.database, item)}
        result['watch'] = next((dict(id=w['id'], automatic=w['automatic'], detail=w['detail'])
                                for w in manager.watch_overview()['series'] if w['id'] in related), None)
    if item['kind'] == 'webtoon':
        return result
    config = automation(manager, item)
    plan = volume_automation.read(manager, item)
    jobs = tome_jobs.series_jobs(settings, manager.database, item['id'])
    imported = native_volumes(manager.database, item)
    volumes = {str(recipe['volume']): state for _, recipe, state, _ in jobs}
    volumes.update({str(volume): 'native' for volume in imported})
    result['assembly'] = dict(enabled=bool(settings.get('assembly', {}).get('enabled') and config['enabled']), detail=_l('Tomes d’origine importés sans assemblage.') if imported else config.get('detail') or plan.get('status', ''), volumes=[dict(volume=volume, state=state) for volume, state in volumes.items()])
    return result


def connector_missing(manager, item, account):
    catalogue = manager.inspect(item['manga_id'], account=account)
    covered = chapter_coverage(manager.database, item)
    chapters = catalogue['chapters']
    available = chapter_availability(manager.database, item, covered, chapters)
    unknown = {chapter for chapter, (state, _) in covered.items() if state == 'unknown'}
    root, _ = chapter_retirement.roots()
    present = set()
    for unit in registered_chapters(manager.database, item):
        try:
            path = chapter_retirement.inside(root, Path(unit['folder']) / unit['file'])
            chapter_retirement.file_signature(path)
        except (OSError, ValueError):
            continue
        present.add(number(unit['number']))
    missing = [dict(id=c['id'], chapterNumber=c['chapterNumber'], name=c['name'], isDownloaded=False) for c in chapters
               if not available[c['id']] and number(c.get('chapterNumber')) not in unknown | present]
    selection = {key: catalogue[key] for key in ('id', 'title', 'source', 'language')}
    return dict(selection=dict(selection, chapters=missing), unavailable=bool(unknown), kind=item['kind'])


def automation_key(manager, item):
    return 'series-assembly:' + json.dumps([manager.server, series_target(manager.database, item)], ensure_ascii=False)


def automation(manager, item, enabled=None):
    key = automation_key(manager, item)
    with manager.db() as db:
        if enabled is not None:
            db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', (key, json.dumps({'enabled': enabled, 'request_id': item['id'], 'detail': _l('En attente des téléchargements et des sommaires validés.')})))
        row = db.execute('SELECT payload FROM settings WHERE id=?', (key,)).fetchone()
    result = json.loads(row[0]) if row else {'enabled': bool(manager.settings.get('assembly', {}).get('automatic')), 'detail': _l('En attente des téléchargements et des sommaires validés.')}
    if manager.settings.get('assembly', {}).get('automatic') is False:
        result['enabled'] = False
        result['detail'] = _l('Assemblage automatique désactivé dans les paramètres.')
    return result


def tick_assembly(settings, manager, graph):
    if settings.get('assembly', {}).get('automatic') is False:
        return
    if settings.get('assembly', {}).get('automatic'):
        with manager.db() as db:
            requests = db.execute("SELECT * FROM mm_requests WHERE server=? AND kind!='webtoon' AND approval IN ('manual','automatic') AND state NOT IN ('rejected','withdrawn') ORDER BY id", (manager.server,)).fetchall()
            for item in requests:
                db.execute('INSERT OR IGNORE INTO settings VALUES(?,?)', (automation_key(manager, dict(item)), json.dumps({'enabled': True, 'request_id': item['id']})))
    with manager.db() as db:
        rows = db.execute("SELECT id,payload FROM settings WHERE id LIKE 'series-assembly:%'").fetchall()
    queue_snapshot = lru_cache(maxsize=1)(manager.download_status)
    for key, raw in rows:
        config = json.loads(raw)
        if not config.get('enabled'):
            continue
        try:
            with manager.db() as db:
                row = db.execute('SELECT * FROM mm_requests WHERE id=? AND server=?', (config['request_id'], manager.server)).fetchone()
            if not row:
                continue
            item = dict(row)
            related = related_series_requests(manager.database, item)
            accepted = [r for r in related if r['approval'] in {'manual','automatic'} and r['state'] not in {'rejected','withdrawn'}]
            if not accepted or any(r['state'] != 'downloaded' or manager.series_paused(r['manga_id']) for r in accepted):
                detail = _l('En attente de la fin des téléchargements.')
            else:
                jobs = tome_jobs.series_jobs(settings, manager.database, item['id'])
                existing_volumes = {str(recipe['volume']) for _, recipe, _, _ in jobs}
                existing_volumes.update(map(str, native_volumes(manager.database, item)))
                candidates = []
                for source in accepted:
                    candidates.extend((source['id'], recipe) for recipe in tome_jobs.recipes(settings, manager.database, source['id']))
                if not candidates and not jobs and len({r['manga_id'] for r in accepted}) == 1 and any(
                        manager.auto_native_batch(source, queue_snapshot) for source in sorted(accepted, key=lambda r:r['id'])):
                    detail = _l('Tomes d’origine détectés automatiquement. Publication en cours.')
                elif not candidates:
                    detail = volume_automation.process(settings, manager, item, graph, queue_snapshot=queue_snapshot)
                else:
                    pending = [(owner, recipe) for owner, recipe in candidates
                               if str(recipe['volume']) not in existing_volumes]
                    if pending:
                        # Recheck the live identity before submitting saved recipes.
                        volume_automation.catalog_identity(manager, item)
                    submitted = 0
                    for owner, recipe in pending:
                        if str(recipe['volume']) in existing_volumes:
                            continue
                        tome_jobs.enqueue(settings, manager.database, graph, owner, recipe['volume'])
                        existing_volumes.add(str(recipe['volume']))
                        submitted += 1
                    detail = (f"{submitted}{_l(' tome(s) ajouté(s) à l’assemblage.')}" if submitted else _l('Assemblage et publication pris en charge.') if jobs else _l('Sommaire validé requis : ouvrez les réglages des tomes.'))
        except (ValueError, OSError, KeyError, TypeError) as error:
            detail = str(error)[:250] if isinstance(error, ValueError) else _l('Vérification indisponible ; nouvel essai automatique.')
        if config.get('detail') == detail:
            continue
        config['detail'] = detail
        with manager.db() as db:
            db.execute('UPDATE settings SET payload=? WHERE id=? AND payload=?', (json.dumps(config), key, raw))


def synopsis(manager, item):
    # Provider text only: never invent a summary or import arbitrary HTML.
    key = 'series-summary:' + json.dumps([manager.server, item['manga_id']])
    with manager.db() as db:
        cached = db.execute('SELECT payload FROM settings WHERE id=?', (key,)).fetchone()
    if cached:
        return json.loads(cached[0])
    try:
        info = manager.graph(manager.service, 'query SeriesSummary($id:Int!){manga(id:$id){description}}', {'id': item['manga_id']})['manga']
        if not (info.get('description') or '').strip():
            info = manager.graph(manager.service,
                'mutation SeriesSummaryFetch($id:Int!){fetchMangaAndChapters(input:{id:$id,fetchManga:true,fetchChapters:false}){manga{description}}}',
                {'id': item['manga_id']})['fetchMangaAndChapters']['manga']
        text = re.sub(r'<[^>]+>', '', info.get('description') or '').strip()[:1800]
        if text:
            with manager.db() as db:
                db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', (key, json.dumps(text)))
        return text
    except (OSError, ValueError, KeyError, TypeError):
        return ''


def workflow_url(url, request_id, panel='tomes'):
    target = urlsplit(url)
    if target.path not in {'/admin/volumes', '/admin/requests'}:
        return url
    values = dict(parse_qsl(target.query, keep_blank_values=True))
    values.pop('csrf', None)
    panel = 'chapters' if values.pop('mode', '') == 'chapters' else panel
    values.update(request_id=str(request_id), panel=panel)
    if target.path == '/admin/requests':
        values = dict(request_id=str(request_id), panel='chapters', requested='1')
    return '/admin/series?' + urlencode(values) + ('#telechargements' if values['panel'] == 'chapters' else _l('#tomes'))


class InlineWorkflow(HTMLParser):
    """Keep existing workflow validation while making its navigation series-scoped."""
    def __init__(self, request_id, panel):
        super().__init__(convert_charrefs=False)
        self.request_id, self.panel, self.output, self.method = request_id, panel, [], ''

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == 'form':
            self.method = values.get('method', 'get').lower()
            if values.get('action', '').split('#')[0] == '/admin/volumes' and self.method == 'get':
                attrs = [(k, '/admin/series' if k == 'action' else v) for k, v in attrs]
        if tag == 'input' and values.get('name') == 'csrf' and self.method == 'get':
            return
        if tag == 'a':
            attrs = [(k, workflow_url(v, self.request_id, self.panel) if k == 'href' and v else v) for k, v in attrs]
        self.output.append('<' + tag + ''.join(' ' + k + ('="' + esc(v) + '"' if v is not None else '') for k, v in attrs) + '>')
        if tag == 'form':
            name = 'panel' if self.method == 'get' else 'return_panel'
            self.output.append(f'<input type="hidden" name="{name}" value="{self.panel}">')
            if self.method != 'get':
                self.output.append(f'<input type="hidden" name="return_series" value="{self.request_id}">')

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        self.output.append('</' + tag + '>')
        if tag == 'form':
            self.method = ''

    def handle_data(self, data):
        self.output.append(data)

    def handle_entityref(self, name):
        self.output.append('&' + name + ';')

    def handle_charref(self, name):
        self.output.append('&#' + name + ';')


def inline_workflow(html, request_id, panel):
    parser = InlineWorkflow(int(request_id), panel)
    parser.feed(html)
    return ''.join(parser.output)


def card(settings, manager, item, csrf, params=None, workflow='', notice=''):
    params = params or {}
    panel = params.get('panel', '')
    webtoon = item['kind'] == 'webtoon'
    if webtoon and panel == 'tomes':
        panel = ''
    related = related_series_requests(manager.database, item)
    progress = progress_snapshot(manager, item)
    def control(action, label, owner=None):
        marker = f' data-series-active-action="{action}"' if action in {'seriesPause','seriesResume','seriesRetry'} else ''
        hidden = ' hidden' if marker and (not (progress['active'] or progress['paused']) or (action == 'seriesResume') != progress['paused']) else ''
        return (f'<form method="post" action="/admin/series"{marker}{hidden}><input type="hidden" name="csrf" value="{esc(csrf)}">'
                f'<input type="hidden" name="request_id" value="{int(owner or item["id"])}">'
                f'<button name="action" value="{action}">{label}</button></form>')
    chapter_url = workflow_url('/admin/volumes?' + urlencode(dict(mode='chapters', title=item['title'], action='chapter_sources')), item['id'])
    tome_url = workflow_url('/admin/volumes', item['id'])
    summary = synopsis(manager, item)
    body = _l('<p><a href="/admin/series">← Fiches manga et demandes</a></p><article class="mm-series-card">')
    body += f'<header class="mm-series-intro"><div class="mm-series-poster"><img src="/admin/request-cover?manga_id={item["manga_id"]}" alt="">'
    watch = next((w for w in manager.watch_overview()['series'] if w['id'] in {r['id'] for r in related}), None)
    body += '<div class="mm-series-watch" id="suivi">'
    if watch:
        body += control('watchStop' if watch['automatic'] else 'watchStart', _l('Arrêter le suivi') if watch['automatic'] else _l('Suivre la série'), watch['id'])
        checked = datetime.fromtimestamp(watch['checked'], timezone.utc).strftime(_l('%d/%m/%Y à %H:%M UTC')) if watch['checked'] else _l('Pas encore vérifiée')
        body += f"""<div class="mm-watch-info"><strong>{(_l('Suivi actif') if watch['automatic'] else _l('Suivi désactivé'))}{_l('</strong><span>Dernière vérification : ')}{esc(checked)}</span>"""
        if watch['checked']:
            body += f"<span>{watch['new_count']}{_l(' nouveau(x) chapitre(s) · ')}{esc(watch['detail'])}</span>"
        body += '</div>'
    else:
        body += _l('<button disabled>Suivre la série</button><small>Disponible après validation de la demande.</small>')
    body += '</div></div><div>'
    if not webtoon and item.get('fingerprint'):
        edition = manager.edition_info(item)
        if edition:
            body += '<p>' + ' · '.join(esc(edition[k]) for k in ('work_title', 'publisher', 'edition_name')
                                       if edition.get(k)) + '</p>'
    excerpt = summary[:500].rsplit(' ', 1)[0] + '…' if len(summary) > 500 else summary
    body += '<p class="mm-series-synopsis">' + esc(excerpt or _l('Résumé indisponible.')) + '</p>'
    if len(summary) > 500:
        body += _l('<details><summary>Lire le résumé complet</summary><p class="mm-series-synopsis">') + esc(summary) + '</p></details>'
    body += '</div></header>'
    if notice:
        body += '<p class="mm-alert" role="status">' + esc(notice) + '</p>'
    if params.get('requested'):
        body += _l('<p class="mm-alert" role="status">Demande de chapitres enregistrée. Elle suit vos règles de validation.</p>')
    layout = ' mm-series-blocks--single' if webtoon else ''
    body += '<div class="mm-series-blocks' + layout + (' has-expanded-workflow' if panel else '') + '"><section id="telechargements"' + (' class="is-expanded"' if panel == 'chapters' else '') + _l('><h2>Chapitres et téléchargements</h2>')
    downloaded, total = progress['downloaded'], progress['total']
    body += f'''<div data-series-progress="{item['id']}"><p data-series-count aria-live="polite">{downloaded} / {total}{_l(' chapitres téléchargés dans les demandes</p><progress aria-label="Chapitres téléchargés" value="')}{downloaded}" max="{max(1, total)}"></progress>'''
    body += '<p class="mm-series-state" data-series-status>' + esc(progress['status']) + '</p><small data-series-freshness>' + (_l('Vérifié le ') + esc(progress['checked']) + ' UTC' if progress['checked'] else _l('Progression en attente de vérification.')) + '</small></div><div class="mm-home-actions">'
    if progress['reason']:
        body += '<p role="status">' + esc(progress['reason']) + '</p>'
    body += control('seriesPause', _l('Mettre en pause')) + control('seriesResume', _l('Reprendre')) + control('seriesRetry', _l('Relancer les erreurs'))
    body += control('refresh', _l('Actualiser'))
    for row in related:
        if row['state'] in {'pending','rejected'}:
            body += control('approveAndSubmit', _l('Valider et télécharger · ') + esc(row['source_name']), row['id'])
    body += '</div>'
    if panel == 'chapters':
        body += f"""<a class="mm-button secondary" id="chapitres" href="/admin/series?request_id={item['id']}{_l('#telechargements">Fermer la recherche</a>')}"""
    else:
        body += f'''<a class="mm-button secondary" id="chapitres" href="{esc(chapter_url)}{_l('">Trouver les chapitres manquants</a>')}'''
    if panel == 'chapters':
        if params.get('action') == 'chapter_compare':
            other_url = workflow_url('/admin/volumes?' + urlencode(dict(mode='chapters', title=item['title'], action='chapter_sources', wanted=params.get('wanted', ''), provider_id=params.get('provider_id', ''))), item['id'])
            body += f'''<p><a class="mm-button secondary" href="{esc(other_url)}{_l('">Autre source</a></p>')}'''
        body += '<div class="mm-inline-workflow">' + inline_workflow(workflow, item['id'], panel) + '</div>'
    body += _l('<details><summary>Détail des chapitres et des demandes</summary>')
    covered = chapter_coverage(manager.database, item)
    for row in related:
        body += '<h3>' + esc(row['source_name']) + '</h3><p>' + esc(publication_status.status(manager, row)) + '</p>'
        try:
            scope = set(json.loads(row['scope']))
            chapters = [c for c in manager.local_chapters(row['manga_id']) if c['id'] in scope]
            available = chapter_availability(manager.database, item, covered, chapters)
            body += '<ul class="mm-chapter-status">'
            for chapter in chapters:
                status, volume = covered.get(number(chapter.get('chapterNumber')), (None, None))
                label = _l('Téléchargé') if available[chapter['id']] else _l('À télécharger')
                if status == 'available':
                    label = f"{_l('Disponible dans le tome ')}{volume}"
                elif status == 'unknown':
                    label = _l('Vérification indisponible')
                body += '<li>' + esc(chapter['name']) + ' · ' + esc(label) + '</li>'
            body += '</ul>'
        except (OSError, ValueError, KeyError, TypeError):
            body += _l('<p>Détail temporairement indisponible.</p>')
    body += '</details></section>'
    if not webtoon:
        body += '<section id="tomes"' + (' class="is-expanded"' if panel == 'tomes' else '') + _l('><h2>Assembler les tomes</h2>')
        config = automation(manager, item)
        body += '<p class="mm-series-state">' + (_l('Assemblage automatique activé') if config['enabled'] else _l('Assemblage automatique désactivé')) + '</p>'
        if config['enabled'] and panel != 'tomes':
            body += '<p>' + esc(config['detail']) + '</p>'
        if settings.get('assembly', {}).get('automatic') is False:
            body += _l('<p><a href="/admin/settings?tab=assembly#assemblage-automatique">Activer l’assemblage automatique dans les paramètres</a></p>')
        elif settings.get('assembly', {}).get('enabled'):
            body += control('assemblyStop' if config['enabled'] else 'assemblyStart', _l('Désactiver l’assemblage automatique') if config['enabled'] else _l('Activer l’assemblage et la publication'))
        else:
            body += _l('<p>Configurez d’abord la sortie d’assemblage dans Bibliothèques et lecture.</p>')
        body += _l('<details class="mm-assembly-help"><summary>Conditions de l’assemblage automatique</summary><p>Sources déjà utilisées, découpage fournisseur cohérent ou sommaire validé, archives stables, assemblage vérifié et publication. Les cas incomplets restent à valider. Les tâches déjà lancées se poursuivent après désactivation.</p></details>')
        jobs = tome_jobs.series_jobs(settings, manager.database, item['id'])
        imported = native_volumes(manager.database, item)
        if imported:
            body += '<ul class="mm-volume-states">' + ''.join((f"{_l('<li><span>Tome ')}{volume}{_l('</span><strong>Importé tel quel</strong></li>')}" for volume in imported)) + '</ul>'
        if chapter_retirement.mode(settings) != 'keep' and panel != 'tomes':
            for _, recipe, _, result in jobs:
                if result.get('retirement_error'):
                    body += _l('<p role="status">Tome ') + esc(recipe['volume']) + ' · Nettoyage suspendu · ' + esc(result['retirement_error']) + '</p>'
        if jobs and panel != 'tomes':
            states = {'done': _l('Publié'), 'queued': _l('En attente'), 'indexing': 'Indexation', 'metadata': _l('Métadonnées'), 'metadata_check': _l('Vérification'), 'jellyfin': 'Publication', 'error': _l('À vérifier')}
            body += '<ul class="mm-volume-states">' + ''.join((_l('<li><span>Tome ') + esc(r['volume']) + '</span><strong>' + esc(states.get(state, _l('En préparation'))) + '</strong></li>' for _, r, state, _ in jobs)) + '</ul>'
        if panel == 'tomes':
            body += f"""<p><a href="/admin/series?request_id={item['id']}{_l('#tomes">Fermer le détail des tomes</a></p>')}"""
            quarantined = manager.native_reclassification_ready(item) if jobs else False
            if ((not jobs or quarantined) and not imported and settings.get('assembly', {}).get('enabled') and
                    item['kind'] == 'manga' and (item['state'] == 'downloaded' or quarantined)):
                count = len(set(json.loads(item['scope'])))
                if 1 <= count <= 100:
                    proposal = native_preview(manager.database, item)
                    token = ''
                    if proposal and (quarantined or proposal.get('uncertain')):
                        body += '<p>'+esc(_l('Tailles hétérogènes. Vérifiez les fichiers avant tout import groupé.'))+'</p>'
                    else:
                        if proposal:
                            count = proposal['count']
                            token = f'<input type="hidden" name="mixed_token" value="{proposal["token"]}">'
                            notice = _l('Lot mixte possible. Tomes proposés de {first} à {last} ({minimum} pages minimum). Les {rest} fichiers de {start} à {end} resteront des chapitres ({maximum} pages maximum).').format(**proposal)
                            body += '<p role="status">'+esc(notice)+'</p>'
                        body += (f'''{_l('<details><summary>Importer des tomes déjà complets</summary><form method="post" action="/admin/series"><input type="hidden" name="csrf" value="')}{esc(csrf)}">{token}<input type="hidden" name="request_id" value="{item['id']}{_l('"><input type="hidden" name="action" value="confirmNativeVolumes"><label>Œuvre<input name="work_title" maxlength="160" value="')}{esc(work_identity.split_edition(item['title'])[0])}{_l('"></label><label>Éditeur<input name="publisher" maxlength="160"></label><label>Édition<input name="edition_name" maxlength="160"></label><label class="mm-check"><input type="checkbox" name="confirmed" value="yes" required>J’ai vérifié que les ')}{count}{_l(' fichiers proposés sont des tomes complets et que leurs numéros correspondent.</label><button>Importer les tomes tels quels</button></form></details>')}''')
            body += '<div class="mm-inline-workflow">' + inline_workflow(workflow, item['id'], panel) + '</div>'
        else:
            body += f'''<p><a href="{esc(tome_url)}{_l('">Voir les tomes et leur contenu →</a></p>')}'''
        body += '</section>'
    body += '</div></article>'
    body += '<script src="/admin/series-progress.js" defer></script>'
    return admin_ui.shell(item['title'], '', body, '/admin/series', settings=settings, show_services=False)


COLLECTION_VIEWS = {
    'cards': 'Cartes',
    'posters': 'Jaquettes',
    'compact': 'Grille compacte',
    'list': 'Liste',
}


def collection(settings, manager, csrf, params):
    query = params.get('query', '').strip()[:100]
    view = params.get('view', 'cards')
    if view not in COLLECTION_VIEWS:
        view = 'cards'
    body = _l('<form class="mm-series-search" action="/admin/series"><label>Rechercher une fiche<input type="search" name="query" value="') + esc(query) + '"></label>'
    body += f'''<input type="hidden" name="view" value="{view}{_l('"><button>Rechercher</button></form>')}'''
    body += _l('<div class="mm-home-actions"><a class="mm-button" href="/admin/search">Nouvelle demande</a><a href="/admin/requests">File globale et demandes détaillées</a></div>')
    body += _l('<nav class="mm-series-views" aria-label="Affichage des fiches">')
    for key, label in COLLECTION_VIEWS.items():
        url = '/admin/series?' + urlencode(dict(view=key, **({'query': query} if query else {})))
        current = ' aria-current="true"' if key == view else ''
        body += f'<a href="{esc(url)}"{current}>{_l(label)}</a>'
    body += f'</nav><div class="mm-series-gallery mm-series-gallery--{view}">'
    with manager.db() as db:
        rows = [dict(r) for r in db.execute('SELECT * FROM mm_requests WHERE server=? AND state<>\'withdrawn\' ORDER BY id DESC', (manager.server,))]
        editions = {key: json.loads(value) for key, value in db.execute(
            "SELECT id,payload FROM settings WHERE id LIKE 'native-edition:%'")}
    seen = set()
    groups = publication_status.group_rows(manager, rows)
    for item in rows:
        edition = editions.get('native-edition:' + item.get('fingerprint', ''), {})
        display = ' · '.join(filter(None, (edition.get('work_title') or item['title'],
                                           edition.get('publisher'), edition.get('edition_name'))))
        target = (series_target(manager.database, item), item['kind'] == 'webtoon')
        if target in seen or query.casefold() not in (display + ' ' + item['title']).casefold():
            continue
        seen.add(target)
        url = '/admin/series?' + urlencode({'request_id': item['id']})
        state = publication_status.series_status(manager, item, groups[item['id']])
        body += f'<article class="mm-series-entry"><a href="{url}" class="mm-series-entry-link">'
        body += f'<img class="mm-series-entry-cover" loading="lazy" decoding="async" src="/admin/request-cover?manga_id={item["manga_id"]}" alt="">'
        body += f'<div class="mm-series-entry-info"><h2>{esc(display)}</h2><p>{esc(item["source_name"])}</p><p class="mm-series-entry-state">{esc(state)}</p></div></a></article>'
    if not seen:
        body += _l('<p>Aucune fiche correspondante. Créez une nouvelle demande pour ajouter une série.</p>')
    body += '</div>'
    return admin_ui.shell(_l('Fiches manga et demandes'), _l('Vos séries, leurs téléchargements et leurs tomes.'), body, '/admin/series', settings=settings, show_services=False)
