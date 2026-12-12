import copy
import unittest
from unittest.mock import patch
import admin_ui
import app


class SeriesPageTests(unittest.TestCase):
    def test_series_sections_render_real_request_without_starting_downloads(self):
        from test_requests_manager import WorkflowTests
        fixture = WorkflowTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        group = fixture.create()['requestId']
        handler = object.__new__(app.App)
        with patch.object(app, 'database', fixture.database), patch.object(app, 'requests_manager', return_value=fixture.manager), patch.object(app, 'admin_chapter_panel', return_value='chapter-comparison'), patch.object(app.volume_workflow, 'start', return_value='volume-preparation'), patch.object(app.tome_jobs, 'panel', return_value='volume-tracking'):
            html = handler.page('/admin/series', {'request_id': str(group)}, fixture.settings)
            self.assertIn('value="approveAndSubmit"', html)
            self.assertIn('après validation', html)
            with fixture.manager.db() as db:
                db.execute("UPDATE mm_requests SET approval='manual',state='queued' WHERE id=?", (group,))
            html = handler.page('/admin/series', {'request_id': str(group)}, fixture.settings)
        for section in ('telechargements', 'chapitres', 'tomes', 'suivi'):
            self.assertIn('id="' + section + '"', html)
        self.assertIn('value="watchStart"', html)
        self.assertIn('Voir les tomes et leur contenu', html)
        self.assertNotIn('volume-tracking', html)
        self.assertIn('value="seriesPause"', html)
        self.assertIn('value="seriesRetry"', html)
        self.assertEqual(fixture.enqueues, [])


class AdministrationTests(unittest.TestCase):
    def setUp(self):
        self.settings = {'bridge': True, 'requests': True, 'mapping': {'book': 'komga-tome:one'},
                         'admin_access': {'username': 'owner'},
                         'setup_completed': True,
                         'jellyfin': {'url': 'http://jellyfin', 'mode': 'key', 'user': '', 'secret': 'PRIVATE_JELLYFIN'},
                         'suwayomi': {'url': 'http://suwayomi', 'mode': 'basic', 'user': 'reader', 'secret': 'PRIVATE_SOURCE'},
                         'connection_tests': {'jellyfin': 'verified', 'suwayomi': 'verified'}}

    def test_service_save_preserves_other_services_features_and_associations(self):
        before = copy.deepcopy(self.settings)
        result, key = admin_ui.update_connection(self.settings, {'service': 'jellyfin', 'url': 'http://jellyfin', 'mode': 'key'}, app.server_url)
        self.assertEqual(result['jellyfin']['secret'], 'PRIVATE_JELLYFIN')
        self.assertEqual(result['suwayomi'], before['suwayomi'])
        self.assertEqual(result['mapping'], before['mapping'])
        self.assertTrue(result['requests'])
        self.assertEqual(self.settings, before)
        self.assertNotIn('jellyfin', result['connection_tests'])

    def test_secret_is_not_forwarded_to_a_changed_server(self):
        result, _ = admin_ui.update_connection(self.settings, {'service': 'jellyfin', 'url': 'http://other', 'mode': 'key'}, app.server_url)
        self.assertEqual(result['jellyfin']['secret'], '')

    def test_secret_clear_and_explicit_replacement(self):
        form = {'service': 'jellyfin', 'url': 'http://jellyfin', 'mode': 'key', 'secret': 'replacement'}
        result, _ = admin_ui.update_connection(self.settings, form, app.server_url)
        self.assertEqual(result['jellyfin']['secret'], 'replacement')
        result, _ = admin_ui.update_connection(self.settings, {**form, 'clear': 'on'}, app.server_url)
        self.assertEqual(result['jellyfin']['secret'], '')

    def test_unsupported_services_modes_and_credentials_in_url_are_rejected(self):
        for form in [{'service': 'unknown', 'mode': 'key'}, {'service': 'jellyfin', 'mode': 'none'},
                     {'service': 'jellyfin', 'mode': 'key', 'url': 'http://admin:secret@host'}]:
            with self.assertRaises(ValueError):
                admin_ui.update_connection(self.settings, form, app.server_url)

    def test_no_service_secret_is_rendered(self):
        html = admin_ui.connections(self.settings, 'csrf')
        self.assertNotIn('PRIVATE_JELLYFIN', html)
        self.assertNotIn('PRIVATE_SOURCE', html)
        self.assertEqual(html.count('type="password" value=""'), 4)

    def test_empty_configuration_has_no_enabled_features(self):
        html = admin_ui.page('/admin/setup', {}, {}, 'csrf', {})
        self.assertNotIn('checked', html)
        self.assertIn('Créer votre compte', html)
        self.assertNotIn('value="features"', html)
        self.assertNotIn('mm-sidebar', html)

    def test_home_and_guided_setup_are_separate(self):
        home = admin_ui.page('/admin', {}, self.settings, 'csrf', {})
        guide = admin_ui.page('/admin/setup', {}, self.settings, 'csrf', {})
        self.assertNotIn('Votre espace de lecture commence ici', home)
        self.assertNotIn('mm-setup-step"', home)
        self.assertNotIn('name="bridge"', home)
        self.assertIn('href="/admin?activity=1#activite">Voir l’activité', home)
        with patch.object(admin_ui, 'recent_activity', return_value='<ol>Opération récente</ol>'):
            expanded = admin_ui.page('/admin', {'activity': '1'}, self.settings, 'csrf', {'database': None})
        self.assertIn('Opération récente', expanded)
        self.assertIn('href="/admin#activite">Masquer l’activité', expanded)
        self.assertEqual(guide.count('class="mm-panel mm-setup-step"'), 4)
        self.assertIn('mm-step-number">03</span><div><h2>Gestion des utilisateurs', guide)
        self.assertIn('mm-step-number">04</span><div><h2>Activer les fonctionnalités', guide)
        self.assertIn('action="/admin/setup"', guide)
        self.assertIn('value="features"', guide)
        self.assertIn('href="/admin/settings?tab=users"', guide)
        self.assertNotIn('Votre espace de lecture commence ici', guide)

    def test_installation_hides_management_until_completed(self):
        settings = {**self.settings, 'setup_completed': False}
        guide = admin_ui.page('/admin/setup', {}, settings, 'csrf', {})
        self.assertIn('Terminer et ouvrir mon administration', guide)
        self.assertNotIn('href="/admin/users"', guide)
        self.assertNotIn('href="/admin/settings?tab=users"', guide)
        self.assertNotIn('href="/admin/backup"', guide)

    def test_settings_tab_loads_only_its_content_and_keeps_setup_routes(self):
        helpers = {'service_health': lambda _: self.fail('Inactive diagnostic must not load')}
        html = admin_ui.page('/admin/settings', {'tab': 'backup'}, self.settings, 'csrf', helpers)
        sidebar = html.split('</aside>', 1)[0]
        self.assertNotIn('href="/admin/connections"', sidebar)
        self.assertNotIn('href="/admin/libraries"', sidebar)
        self.assertNotIn('Gestion des utilisateurs', sidebar)
        self.assertIn('href="/admin/settings?tab=users"', html)
        self.assertIn('href="/admin/settings?tab=backup" aria-current="page"', html)
        self.assertIn('href="/admin/backup"', html)
        self.assertNotIn('name="current_password"', html)
        legacy = admin_ui.page('/admin/connections', {}, self.settings, 'csrf', helpers)
        self.assertIn('href="/admin/settings?tab=connections" aria-current="page"', legacy)
        self.assertIn('action="/admin/connections"', legacy)

    def test_chapter_retirement_modes_are_exclusive(self):
        self.assertEqual(app.assembly_settings.chapter_retirement.mode(self.settings), 'hide')
        for mode, flags in {'keep': (False, False), 'hide': (True, False), 'delete': (False, True)}.items():
            saved = app.assembly_settings.update(self.settings, {
                'action': 'chapter_retirement', 'retirement_mode': mode, 'delay_hours': '24',
                'confirm_delete_originals': 'yes' if mode == 'delete' else ''}, None)
            policy = saved['chapter_retirement']
            self.assertEqual((policy['enabled'], policy['delete_originals']), flags)
            self.assertEqual(policy['delay_hours'], 24)
            self.assertEqual(app.assembly_settings.chapter_retirement.mode(saved), mode)

    def test_feature_activation_depends_on_live_service_health(self):
        import re
        helpers = {'service_health': lambda _: {'jellyfin': {'state': 'up'}, 'suwayomi': {'state': 'down'}}}
        guide = admin_ui.page('/admin/setup', {}, self.settings, 'csrf', helpers)
        self.assertIn('mm-service-down', guide)
        self.assertRegex(guide, r'name="requests"[^>]*disabled')
        self.assertRegex(guide, r'<button disabled[^>]*>Enregistrer les fonctionnalités')
        helpers['service_health'] = lambda _: {'jellyfin': {'state': 'up'}, 'suwayomi': {'state': 'up'}}
        guide = admin_ui.page('/admin/setup', {}, self.settings, 'csrf', helpers)
        self.assertNotRegex(guide, r'name="requests"[^>]*disabled')
        self.assertNotRegex(guide, r'<button disabled[^>]*>Enregistrer les fonctionnalités')

    def test_rendered_values_are_escaped(self):
        self.settings['suwayomi']['user'] = '\"><script>alert(1)</script>'
        html = admin_ui.connections(self.settings, 'csrf')
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;script&gt;', html)

    def test_explicit_empty_manga_selection_does_not_fall_back_to_personal_library_name(self):
        settings = {**self.settings, 'manga_library': {}}
        views = {'Items': [{'Id': 'library', 'Name': 'Manga'}]}
        with patch.object(app, 'request', return_value=views):
            self.assertIsNone(app.komga_manga_book(settings, {'Path': '/Series/Tome.cbz', 'Id': 'book'}, 'user', 'token'))

    def test_library_choices_only_include_real_book_libraries(self):
        folders = [{'ItemId': 'books-one', 'Name': 'Mes livres', 'CollectionType': 'books'},
                   {'ItemId': 'playlists', 'Name': 'Playlists', 'CollectionType': 'playlists'},
                   {'ItemId': 'movies', 'Name': 'Films', 'CollectionType': 'movies'},
                   {'Name': 'Livres non indexés', 'CollectionType': 'books'}]
        with patch.object(app, 'request', return_value=folders) as request:
            self.assertEqual(app.jellyfin_libraries(self.settings['jellyfin']), {'books-one': 'Mes livres'})
            self.assertEqual(request.call_args.args[1], 'Library/VirtualFolders')


class ServiceIndicatorTests(unittest.TestCase):
    def test_connected_future_function_stays_orange(self):
        settings={name:{'url':'http://test'} for name in admin_ui.NAMES}
        health={name:{'state':'up','label':'API joignable'} for name in admin_ui.NAMES}
        html=admin_ui.service_requirements('/admin/volumes',settings,health)
        self.assertEqual(html.count('mm-service-up'),2)
        self.assertEqual(html.count('mm-service-pending'),2)
        self.assertIn('Fonction à raccorder',html)

    def test_failed_connection_is_red_even_for_future_function(self):
        html=admin_ui.service_requirements('/admin/users',{'jellyfin':{'url':'http://test'}},{'jellyfin':{'state':'down','label':'Accès refusé'}})
        self.assertIn('mm-service-down',html)
        self.assertIn('Accès refusé',html)

    def test_health_is_cached_and_invalidated_by_configuration_change(self):
        app.SERVICE_HEALTH_CACHE.clear()
        with patch.object(app,'test_connection') as check:
            settings={'jellyfin':{'url':'http://one'}}
            self.assertEqual(app.service_health(settings)['jellyfin']['state'],'up')
            app.service_health(settings)
            self.assertEqual(check.call_count,1)
            settings={'jellyfin':{'url':'http://two'}}
            app.service_health(settings)
            self.assertEqual(check.call_count,2)
        app.SERVICE_HEALTH_CACHE.clear()


if __name__ == '__main__':
    unittest.main()

class BrowserNavigationTests(unittest.TestCase):
    def test_tome_search_redirects_to_reloadable_page_without_upstream_lookup(self):
        import io
        from urllib.parse import urlencode, parse_qs, urlsplit
        from unittest.mock import Mock
        handler = object.__new__(app.App)
        handler.path = '/admin/volumes'
        payload = urlencode(dict(csrf='unit-csrf',request_id='2',query='Pumpkin Night')).encode()
        handler.headers = {'Content-Length':str(len(payload))}
        handler.prepare_csrf = lambda: app.CSRF_CONTEXT.set('unit-csrf')
        handler.rfile = io.BytesIO(payload)
        handler.authorized = Mock(return_value=True)
        handler.send = Mock()
        with patch.object(app,'load',return_value={}), patch.object(app,'requests_manager'), patch.object(app.volume_workflow,'search') as search:
            handler.do_POST()
        search.assert_not_called()
        self.assertEqual(handler.send.call_args.args[0],303)
        query = parse_qs(urlsplit(handler.send.call_args.kwargs['headers']['Location']).query)
        self.assertEqual(query,dict(request_id=['2'],query=['Pumpkin Night']))

    def test_reloaded_tome_search_uses_query_from_url(self):
        from unittest.mock import Mock
        handler = object.__new__(app.App)
        values = dict(request_id='2',query='Pumpkin Night')
        with patch.object(app,'requests_manager'), patch.object(app.volume_workflow,'search',return_value='search-results') as search, patch.object(app.tome_jobs,'panel',return_value='tracking'), patch.object(app,'service_health',return_value={}), patch.object(app.admin_ui,'shell',side_effect=lambda title,subtitle,body,*args,**kwargs:body):
            self.assertEqual(handler.page('/admin/volumes',values,{}),'search-results<div id="suivi-tomes">tracking</div>')
        self.assertEqual(search.call_args.args[0],values)

class CompletionDesignTests(unittest.TestCase):
    def test_tome_link_opens_sources_directly_with_context_and_reloadable_forms(self):
        with patch.object(app,'request',return_value={'content':[{'id':'series','name':'Pumpkin Night'}]}), patch.object(app,'search_sources',return_value=[]), patch.object(app,'grouped_results',return_value=([({'id':17,'title':'Pumpkin Night'},'Provider')],None,0)) as search:
            html = app.admin_chapter_panel({'komga':{'url':'http://komga.test'}},2,dict(title='Pumpkin Night',wanted='30,31',provider_id='reference'))
        search.assert_called_once()
        self.assertIn('2 chapitre(s) à compléter',html)
        self.assertIn('Voir les chapitres disponibles',html)
        self.assertIn('method="get"',html)
        self.assertIn('name="mode" value="chapters"',html)
        self.assertIn('name="wanted" value="30,31"',html)
        self.assertNotIn('name="same_edition"',html)
        self.assertNotIn('Rechercher les chapitres manquants',html)

    def test_comparison_keeps_final_confirmation_and_preselects_only_missing(self):
        def compare(*args,**kwargs):
            kwargs['grid'].update(present=['30'])
            return 1,[dict(id=31,number='31'),dict(id=32,number='32')],0
        with patch.object(app,'preview_complements',side_effect=compare):
            html=app.admin_chapter_panel({},2,dict(action='chapter_compare',title='Pumpkin Night',series='series',manga='17',wanted='30,31'))
        self.assertIn('Demander les chapitres sélectionnés',html)
        self.assertIn('name="chapter_id" value="31"',html)
        self.assertNotIn('name="chapter_id" value="32"',html)
        self.assertIn('name="same_edition" value="yes" required',html)
        self.assertNotIn('name="edition"',html)
        self.assertIn('method="post"',html)

class ChapterGalleryTests(unittest.TestCase):
    def test_partial_and_uncached_series_appear_without_network_requests(self):
        import sqlite3,tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'gallery.sqlite'
            def database(): return sqlite3.connect(path)
            with database() as db:
                db.execute('CREATE TABLE mm_requests(id,title,manga_id,server,kind,approval,state)')
                db.execute('CREATE TABLE mm_download_progress(request_id,downloaded)')
                db.executemany('INSERT INTO mm_requests VALUES(?,?,?,?,?,?,?)',[(1,'Vinland Saga',7,'test','manga','manual','downloaded'),(2,'Pumpkin Night',8,'test','manga','manual','partial'),(3,'Rejected',9,'test','manga','manual','rejected')])
            with patch.object(app,'database',side_effect=database),patch.object(app,'request',side_effect=AssertionError('no network')):
                html=app.chapter_gallery({'suwayomi':{'url':'test'}})
            self.assertIn('Vinland Saga',html)
            self.assertIn('Pumpkin Night',html)
            self.assertNotIn('Rejected',html)
            self.assertEqual(html.count('Chapitres à vérifier'),2)
            self.assertIn('/admin/series?request_id=1#chapitres',html)
            self.assertIn('/admin/series?request_id=2#chapitres',html)

class UnifiedRequestsPageTests(unittest.TestCase):
    def test_administration_renders_queue_inside_requests_even_when_empty(self):
        from unittest.mock import Mock
        manager=Mock()
        manager.download_workspace.return_value=dict(items=[],more=False,nativeQueue=dict(state='STOPPED',total=0,errors=0,other=[]))
        handler=object.__new__(app.App)
        with patch.object(app,'requests_manager',return_value=manager),patch.object(app,'service_health',return_value={}),patch.object(app.admin_ui,'shell',side_effect=lambda title,subtitle,body,*a,**kw:body):
            html=handler.page('/admin/requests',{}, {})
        self.assertIn('Téléchargements en cours',html)
        self.assertIn('File vide',html)
        self.assertIn('value="queuePause"',html)
        self.assertIn('Aucune demande pour le moment',html)

class DisconnectedClientTests(unittest.TestCase):
    def test_cancelled_browser_request_does_not_trigger_second_error_response(self):
        from unittest.mock import Mock
        handler=object.__new__(app.App);handler.path='/admin/activity'
        handler.send_response=Mock();handler.send_header=Mock();handler.end_headers=Mock(side_effect=BrokenPipeError())
        handler.send(200,'page')
        self.assertTrue(handler.close_connection)
        handler.send_response.assert_called_once_with(200)

class ContainerSearchTests(unittest.TestCase):
    def test_search_uses_shared_sources_without_creating_request(self):
        from unittest.mock import Mock
        manager=Mock()
        with patch.object(app,'search_sources',return_value=['allowed']) as sources,patch.object(app,'grouped_results',return_value=([({'id':7,'title':'A <title>'},'Provider')],None,0)) as search,patch.object(app,'requests_manager',return_value=manager):
            html=app.admin_search_panel({'requests':True,'suwayomi':{}},{'query':'A title'})
        sources.assert_called_once();search.assert_called_once()
        self.assertEqual(search.call_args.args[1],['allowed'])
        self.assertIn('A &lt;title&gt;',html)
        self.assertIn('Choisir les chapitres',html)
        manager.handle.assert_not_called()
    def test_chapter_selection_keeps_destination_explicit_and_downloaded_chapters_disabled(self):
        from unittest.mock import Mock
        manager=Mock();manager.inspect.return_value=dict(title='Series',source='Provider',language='fr',chapters=[dict(id=1,name='One',chapterNumber=1,isDownloaded=True),dict(id=2,name='Two',chapterNumber=2,isDownloaded=False)])
        with patch.object(app,'requests_manager',return_value=manager):html=app.admin_search_panel({'requests':True},{'manga':'7'})
        self.assertIn('name="kind" required',html)
        self.assertIn('value="manga"',html);self.assertIn('value="webtoon"',html)
        self.assertNotIn('name="chapter_id" value="1"',html)
        self.assertIn('name="chapter_id" value="2"',html)
        self.assertIn('data-select="50"',html)
        self.assertIn('/admin/chapter-selection.js',html)
        manager.handle.assert_not_called()
    def test_request_post_uses_existing_manager_and_redirects_to_series(self):
        import io
        from urllib.parse import urlencode
        from unittest.mock import Mock
        handler=object.__new__(app.App);handler.path='/admin/search'
        payload=urlencode(dict(csrf='unit-csrf',manga='7',kind='manga',chapter_id=['2','3']),doseq=True).encode()
        handler.prepare_csrf=lambda:app.CSRF_CONTEXT.set('unit-csrf')
        handler.headers={'Content-Length':str(len(payload))};handler.rfile=io.BytesIO(payload)
        handler.authorized=Mock(return_value=True);handler.send=Mock()
        manager=Mock();manager.handle.return_value={'requestId':1}
        with patch.object(app,'load',return_value={'requests':True}),patch.object(app,'requests_manager',return_value=manager):handler.do_POST()
        manager.handle.assert_called_once_with('create',dict(id=7,kind='manga',chapters=[2,3]),app.REQUEST_ADMIN)
        self.assertEqual(handler.send.call_args.args[0],303)
        self.assertEqual(handler.send.call_args.kwargs['headers']['Location'],'/admin/series?request_id=1')
    def test_following_card_keeps_three_distinct_readable_facts(self):
        from unittest.mock import Mock
        manager=Mock();manager.watch_overview.return_value={'series':[dict(id=1,manga_id=7,title='Series',source='Provider',automatic=True,sourceCoverage=dict(present=3,known=5),publication='Publication terminée selon le fournisseur',collection='Collection officielle : à confirmer',detail='Aucun nouveau chapitre')]}
        with patch.object(app,'requests_manager',return_value=manager):html=app.following_panel({})
        self.assertIn('mm-follow-card',html);self.assertIn('3 / 5 chapitres présents',html)
        self.assertIn('Terminée selon la source',html);self.assertIn('Collection officielle',html)
        self.assertIn('Comment fonctionne le suivi',html)
