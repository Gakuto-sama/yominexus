import json
import unittest
from decimal import Decimal
from unittest.mock import patch
import admin_ui
import series_ui
import test_requests_manager as fixtures


class SeriesControlsTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.WorkflowTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.manager = self.fixture.manager
        self.group = self.fixture.create()['requestId']
        self.item = self.manager.accessible(self.group, self.fixture.admin)

    def test_connector_cards_obey_jellyfin_request_access_and_hide_webtoon_tomes(self):
        owner = self.fixture.user
        stranger = {**owner, 'Id': 'other-jellyfin-account'}
        self.assertEqual([row['id'] for row in series_ui.connector_cards(self.manager, owner)['items']], [self.group])
        self.assertEqual(series_ui.connector_cards(self.manager, stranger)['items'], [])
        card = series_ui.connector_card(self.fixture.settings, self.manager, self.item, owner)
        self.assertIn('assembly', card)
        self.assertNotIn('watch', card)
        webtoon = series_ui.connector_card(self.fixture.settings, self.manager, {**self.item, 'kind': 'webtoon'}, owner)
        self.assertNotIn('assembly', webtoon)

    def test_connector_selection_uses_verified_availability_instead_of_suwayomi_cache(self):
        chapters = [dict(id=11, chapterNumber=1, name='Chapitre 1', isDownloaded=True),
                    dict(id=12, chapterNumber=2, name='Chapitre 2', isDownloaded=False),
                    dict(id=13, chapterNumber=3, name='Chapitre 3', isDownloaded=False)]
        catalogue = dict(id=self.item['manga_id'], title='Manga', source='Source', language='fr', chapters=chapters)
        coverage = {Decimal(1): ('missing', '1'), Decimal(2): ('available', '2'), Decimal(3): ('unknown', '3')}
        with patch.object(self.manager, 'inspect', return_value=catalogue), patch('series_ui.chapter_coverage', return_value=coverage):
            payload = series_ui.connector_missing(self.manager, self.item, self.fixture.admin)
        self.assertTrue(payload['unavailable'])
        self.assertEqual(payload['selection']['chapters'], [dict(chapters[0], isDownloaded=False)])
        self.assertTrue(chapters[0]['isDownloaded'])

    def test_pause_dequeues_only_series_and_blocks_background_then_resume(self):
        with self.manager.db() as db:
            db.execute("UPDATE mm_requests SET state='approved',approval='manual' WHERE id=?", (self.group,))
        self.manager.submit(self.group, self.fixture.admin)
        queue = [{'state': 'QUEUED', 'chapter': {'id': n}} for n in (1, 2, 999)]
        commands = []
        original = self.manager.graph
        def graph(service, query, variables=None):
            if 'dequeueChapterDownloads' in query:
                commands.append(variables['ids'])
                queue[:] = [q for q in queue if q['chapter']['id'] not in variables['ids']]
                return {}
            return original(service, query, variables)
        self.manager.graph = graph
        with patch.object(self.manager, 'download_status', side_effect=lambda: {'state': 'STARTED', 'queue': queue}):
            self.manager.series_download_action('seriesPause', self.group, self.fixture.admin)
            self.assertEqual(commands, [[1, 2]])
            self.assertEqual(queue[0]['chapter']['id'], 999)
            with self.assertRaises(ValueError):
                self.manager.submit(self.group, self.fixture.admin)
            self.manager.refresh(self.group, self.fixture.admin)
            self.assertEqual(len(self.fixture.enqueues), 1)
            self.manager.series_download_action('seriesResume', self.group, self.fixture.admin)
        self.assertFalse(self.manager.series_paused(7))
        self.assertEqual(self.fixture.enqueues, [[1, 2], [1, 2]])

    def test_non_admin_cannot_pause_series(self):
        with self.assertRaises(PermissionError):
            self.manager.series_download_action('seriesPause', self.group, self.fixture.user)

    def test_retry_errors_keeps_other_series_and_active_chapters(self):
        with self.manager.db() as db:
            db.execute("UPDATE mm_requests SET state='queued',approval='manual' WHERE id=?", (self.group,))
        remote = {'queue': [{'state': 'ERROR', 'chapter': {'id': 1}}, {'state': 'DOWNLOADING', 'chapter': {'id': 2}}, {'state': 'ERROR', 'chapter': {'id': 999}}]}
        with patch.object(self.manager, 'download_status', return_value=remote), patch.object(self.manager, 'graph') as graph:
            self.manager.series_download_action('seriesRetry', self.group, self.fixture.admin)
        self.assertEqual(graph.call_count, 2)
        self.assertTrue(all(call.args[2] == {'ids': [1]} for call in graph.call_args_list))

    def test_automation_waits_downloads_then_enqueues_only_approved_registry(self):
        series_ui.automation(self.manager, self.item, True)
        with patch.object(series_ui.tome_jobs, 'recipes', return_value=[{'volume': '1'}]) as recipes, patch.object(series_ui.tome_jobs, 'series_jobs', return_value=[]), patch.object(series_ui.tome_jobs, 'enqueue') as enqueue:
            series_ui.tick_assembly(self.fixture.settings, self.manager, self.manager.graph)
            recipes.assert_not_called()
            enqueue.assert_not_called()
            with self.manager.db() as db:
                db.execute("UPDATE mm_requests SET approval='manual',state='downloaded' WHERE id=?", (self.group,))
            series_ui.tick_assembly(self.fixture.settings, self.manager, self.manager.graph)
            enqueue.assert_called_once()
            self.assertEqual(enqueue.call_args.args[3:], (self.group, '1'))
            enqueue.reset_mock()
            recipes.return_value = [{'volume': '1'}, {'volume': '2'}]
            with patch.object(series_ui, 'native_volumes', return_value=[1]):
                series_ui.tick_assembly(self.fixture.settings, self.manager, self.manager.graph)
            enqueue.assert_called_once()
            self.assertEqual(enqueue.call_args.args[3:], (self.group, '2'))
            series_ui.automation(self.manager, self.item, False)
            enqueue.reset_mock()
            series_ui.tick_assembly(self.fixture.settings, self.manager, self.manager.graph)
            enqueue.assert_not_called()

    def test_menu_groups_business_modules_and_keeps_configuration(self):
        html = admin_ui.shell('Fiches', '', '', '/admin/series')
        nav = html.split('<nav aria-label="Administration">')[1].split('</nav>')[0]
        self.assertIn('Fiches manga et demandes', nav)
        self.assertIn('href="/admin/series" aria-current=page', nav)
        self.assertNotIn('<details', nav)
        for label in ('Demandes et téléchargements', 'Compléter la série', 'Séries suivies', 'Trouver les chapitres manquants', 'Assembler les tomes'):
            self.assertNotIn(label, nav)
        for path in ('setup', 'settings'):
            self.assertIn('/admin/' + path, nav)
        for path in ('connections', 'libraries', 'users', 'activity'):
            self.assertNotIn('/admin/' + path, nav)

    def test_provider_summary_is_escaped_and_cached(self):
        with patch.object(self.manager, 'graph', return_value={'manga': {'description': '<p>Résumé & histoire</p>'}}) as graph:
            self.assertEqual(series_ui.synopsis(self.manager, self.item), 'Résumé & histoire')
            series_ui.synopsis(self.manager, self.item)
            graph.assert_called_once()

    def test_missing_local_summary_initializes_metadata_without_fetching_chapters(self):
        with patch.object(self.manager, 'graph', side_effect=[{'manga': {'description': None}}, {'fetchMangaAndChapters': {'manga': {'description': 'Résumé de la source'}}}]) as graph:
            self.assertEqual(series_ui.synopsis(self.manager, self.item), 'Résumé de la source')
        self.assertIn('fetchManga:true,fetchChapters:false', graph.call_args.args[1])

    def test_inline_workflow_keeps_get_post_and_links_on_series(self):
        html = ('<form method="get" action="/admin/volumes#completer-chapitres">'
                '<input name="csrf" value="secret"><input name="request_id" value="5"><button>Voir</button></form>'
                '<form method="post" action="/admin/volumes"><input name="csrf" value="secret"></form>'
                '<a href="/admin/volumes?request_id=5&amp;mode=chapters&amp;wanted=1%2C2">Compléter</a>')
        adapted = series_ui.inline_workflow(html, 5, 'tomes')
        self.assertIn('action="/admin/series"', adapted)
        self.assertIn('name="panel" value="tomes"', adapted)
        self.assertIn('name="return_series" value="5"', adapted)
        self.assertEqual(adapted.count('name="csrf"'), 1)
        self.assertIn('panel=chapters', adapted)
        self.assertIn('wanted=1%2C2', adapted)

    def test_completed_complement_returns_to_original_series(self):
        url = series_ui.workflow_url('/admin/requests?request_id=99', 5, 'chapters')
        self.assertIn('request_id=5', url)
        self.assertIn('requested=1', url)
        self.assertNotIn('99', url)

    def test_expanded_chapter_page_reuses_comparison_inside_card(self):
        import app
        handler = object.__new__(app.App)
        fragment = '<form method="get" action="/admin/volumes"><input name="request_id" value="1"><button>Voir les chapitres disponibles</button></form>'
        with patch.object(app, 'requests_manager', return_value=self.manager), patch.object(app, 'admin_chapter_panel', return_value=fragment) as panel:
            html = handler.page('/admin/series', {'request_id': str(self.group), 'panel': 'chapters', 'action': 'chapter_compare', 'manga': '9', 'series': 'komga'}, self.fixture.settings)
        self.assertTrue(panel.call_args.kwargs['inline'])
        self.assertEqual(panel.call_args.args[2]['action'], 'chapter_compare')
        self.assertIn('id="telechargements" class="is-expanded"', html)
        self.assertIn('Voir les chapitres disponibles', html)
        self.assertIn('action="/admin/series"', html)
        self.assertIn('Fermer la recherche', html)
        self.assertEqual(html.count('<main'), 1)
        self.assertEqual(self.fixture.enqueues, [])

    def test_volume_redirect_reopens_matching_block(self):
        import app
        from unittest.mock import Mock
        handler = object.__new__(app.App)
        handler._series_return = {'request_id': 5, 'panel': 'tomes'}
        handler.path = '/admin/volumes'
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.wfile = Mock()
        handler.send(303, '', headers={'Location': '/admin/volumes?request_id=5&provider_id=reference'})
        location = next(call.args[1] for call in handler.send_header.call_args_list if call.args[0] == 'Location')
        self.assertIn('/admin/series?', location)
        self.assertIn('panel=tomes', location)
        self.assertIn('provider_id=reference', location)

    def test_progress_poll_reads_updated_worker_counts_without_triggering_downloads(self):
        import app
        handler = object.__new__(app.App)
        with self.manager.db() as db:
            db.execute("INSERT INTO mm_download_progress(request_id,downloaded,total,checked) VALUES(?,12,60,'2026-12-02 17:02:47')", (self.group,))
        with patch.object(app, 'requests_manager', return_value=self.manager), patch.object(self.manager, 'graph', side_effect=AssertionError('poll is database-only')), patch.object(self.manager, 'submit', side_effect=AssertionError('poll cannot submit')):
            _, body = handler.page('/admin/series-progress', {'request_id':str(self.group)}, self.fixture.settings)
            self.assertEqual(json.loads(body)['downloaded'],12)
            with self.manager.db() as db:
                db.execute("UPDATE mm_download_progress SET downloaded=60,checked='2026-12-02 17:09:42' WHERE request_id=?", (self.group,))
                db.execute("UPDATE mm_requests SET state='downloaded' WHERE id=?", (self.group,))
            _, body = handler.page('/admin/series-progress', {'request_id':str(self.group)}, self.fixture.settings)
        data = json.loads(body)
        self.assertEqual((data['downloaded'],data['total']), (60,60))
        self.assertFalse(data['active'])
        self.assertEqual(data['checked'],'2026-12-02 17:09:42')
