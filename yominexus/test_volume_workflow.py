import unittest
import json
import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import Mock
import volume_workflow as workflow


class VolumeWorkflowTests(unittest.TestCase):
    def test_missing_volume_numbers_are_display_only_and_never_invent_contents(self):
        data = {'volumes': {'1': {'volume':'1','chapters':{'1':{'chapter':'1'},'2':{'chapter':'2'}}}, '12': {'volume':'12','chapters':{'111':{'chapter':'111'}}}}}
        rows = workflow.proposals(data, [])
        self.assertEqual(len(rows),2)
        displayed = workflow.display_volumes(rows)
        self.assertEqual([r['volume'] for r in displayed],['1','12'])
        self.assertTrue(all('chapters' in row for row in displayed))

    def test_unknown_volume_form_requires_explicit_contents_reference_and_confirmation(self):
        html = workflow.unknown_volume({'id':7,'edition':''},'2','reference','csrf')
        self.assertIn('Sommaire à renseigner',html)
        self.assertIn('name="chapters" required',html)
        self.assertIn('name="references" required',html)
        self.assertIn('name="manual_contents" value="yes"',html)
        self.assertIn('name="confirmed" value="yes" required',html)
        self.assertNotIn('0/0',html)

    def test_downloaded_ranges_preserve_fractional_chapters(self):
        self.assertEqual(workflow.chapter_ranges(['3','4','5','5.5','6','7','9']), '3–5, 5.5, 6–7, 9')

    def render_volume(self, missing=(2,), saved=False, duplicate=False, legacy=False, inline=False):
        from unittest.mock import patch
        provider = '690832ed-f81b-49b1-b461-6e4f6a274f41'
        item = {'id': 9, 'title': 'Manga', 'manga_id': 1790, 'edition': 'fr', 'source_name': 'Source'}
        chapters = [{'id': n, 'chapterNumber': n, 'isDownloaded': n not in missing} for n in (1, 2)]
        if duplicate:
            chapters.append({'id': 3, 'chapterNumber': 2, 'isDownloaded': False})
        data = {'volumes': {'1': {'volume': '1', 'chapters': {str(n): {'chapter': str(n)} for n in (1, 2)}}}}
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = str(Path(temp.name)/'test.sqlite')
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        db.execute("CREATE TABLE mm_tome_jobs(request_id,recipe,state,result,updated,id TEXT DEFAULT 'job')")
        if saved:
            recipe = {'provider_id': '' if legacy else provider, 'source': 'Source', 'server': 'http://source', 'manga_id': 1790, 'volume': '1', 'chapters': ['1', '2']}
            db.execute('INSERT INTO mm_tome_jobs(request_id,recipe,state,result,updated) VALUES (?,?,?,?,?)', (9, json.dumps(recipe), 'done', json.dumps({'jellyfin_item': 'book'}), 'now'))
        db.commit()
        with patch.object(workflow, 'context', return_value=(item, chapters, True, 0)):
            return workflow.search({'request_id': '9', 'provider_id': provider},
                                   {'suwayomi': {'url': 'http://source'}, 'assembly': {'jellyfin_public': 'http://jellyfin'}},
                                   lambda: sqlite3.connect(path), None, Mock(return_value=data), 'csrf', inline=inline)

    def test_inline_status_uses_same_colors_as_automatic_tomes(self):
        self.assertIn('mm-inline-volume mm-volume-card mm-tome-missing', self.render_volume(inline=True))
        self.assertIn('mm-inline-volume mm-volume-card mm-tome-review', self.render_volume(inline=True, missing=()))
        self.assertIn('mm-inline-volume mm-volume-card mm-tome-ready', self.render_volume(inline=True, missing=(), saved=True))

    def test_missing_chapters_have_one_action_and_explicit_selection(self):
        html = self.render_volume()
        self.assertIn('Téléchargés · 1', html)
        self.assertIn('Manquants · 1', html)
        self.assertIn('Obtenir le chapitre manquant', html)
        self.assertIn('/admin/volumes?mode=chapters', html)
        self.assertIn('wanted=2', html)
        self.assertNotIn('/web/#/search', html)
        self.assertNotIn('>Télécharger les chapitres manquants<', html)
        self.assertLess(html.index('Valider le sommaire corrigé'), html.index('</details></form>'))

    def test_ambiguous_missing_number_uses_source_selection(self):
        html = self.render_volume(duplicate=True)
        self.assertNotIn('mmChapters=', html)
        self.assertIn('Choisissez une source', html)

    def test_available_volume_is_not_offered_for_reassembly(self):
        html = self.render_volume(missing=(), saved=True)
        self.assertIn('Disponible dans Jellyfin', html)
        self.assertIn('Lire le tome', html)
        self.assertNotIn('Valider et assembler', html)
        self.assertNotIn('>Assembler le tome', html)

    def test_legacy_available_volume_is_recognized_by_source_and_contents(self):
        html = self.render_volume(missing=(), saved=True, legacy=True)
        self.assertIn('Lire le tome', html)
        self.assertNotIn('Valider et assembler', html)

    def test_connector_workspace_rejects_non_administrator_before_any_lookup(self):
        provider = Mock()
        with self.assertRaises(PermissionError):
            workflow.workspace({}, {}, None, None, provider)
        provider.assert_not_called()

    def test_admin_missing_chapter_selection_stays_in_administration(self):
        from unittest.mock import patch
        import app
        values = {'action':'chapter_compare','same_edition':'yes','series':'series','manga':'1790','title':'MOMO','wanted':'51,52'}
        def compare(*args, **kwargs):
            kwargs['grid'].update(present=['50'], ambiguous=[])
            return 1, [{'id':294,'number':'51'},{'id':295,'number':'52'},{'id':296,'number':'53'}], 0
        with patch.object(app,'preview_complements',side_effect=compare):
            html = app.admin_chapter_panel({},9,values)
        self.assertIn('chapter_download',html)
        self.assertIn('name="chapter_id" value="294"',html)
        self.assertIn('name="chapter_id" value="295"',html)
        self.assertNotIn('name="chapter_id" value="296"',html)
        self.assertNotIn('/web/#/search',html)

    def test_connector_workspace_reports_missing_chapters_and_blocks_assembly(self):
        from unittest.mock import patch
        from contextlib import contextmanager
        import tempfile
        from pathlib import Path
        provider = '690832ed-f81b-49b1-b461-6e4f6a274f41'
        item = {'id':9, 'manga_id':1790, 'title':'Manga', 'edition':'fr', 'source_name':'Source'}
        data = {'volumes':{'1':{'volume':'1','chapters':{'1':{'chapter':'1'},'2':{'chapter':'2'}}}}}
        chapters = [{'id':1,'chapterNumber':1,'isDownloaded':True},{'id':2,'chapterNumber':2,'isDownloaded':False}]
        with tempfile.TemporaryDirectory() as folder:
            database = lambda: sqlite3.connect(str(Path(folder)/'db.sqlite'))
            values = {'request_id':9,'provider_id':provider}
            with patch.object(workflow,'context',return_value=(item,chapters,False,1)):
                result = workflow.workspace(values,{},database,None,Mock(return_value=data),True)
                self.assertEqual(result['stage'],'volumes')
                self.assertEqual(result['items'][0]['present'],['1'])
                self.assertEqual(result['items'][0]['download_ids'],[2])
                with self.assertRaisesRegex(ValueError,'Confirmez'):
                    workflow.workspace(dict(values,action='assemble'),{},database,None,Mock(return_value=data),True)
                with self.assertRaisesRegex(ValueError,'complet'):
                    workflow.workspace(dict(values,action='assemble',confirmed=True,volume='1'),{},database,None,Mock(return_value=data),True)

    def test_fractional_chapters_and_missing_downloads(self):
        data = {'volumes': {'1': {'volume': '1', 'chapters': {
            '1': {'chapter': '1'}, '1.5': {'chapter': '1.5'}, '2': {'chapter': '2'}}}}}
        rows = workflow.proposals(data, [{'chapterNumber': 1, 'isDownloaded': True},
                                         {'chapterNumber': 1.5, 'isDownloaded': False}])
        self.assertEqual(rows[0]['missing'], ['1.5', '2'])
        self.assertFalse(rows[0]['ambiguous'])

    def test_conflicting_volume_membership_and_duplicate_local_chapters(self):
        data = {'volumes': {str(n): {'volume': str(n), 'chapters': {'1': {'chapter': '1'}}}
                            for n in [1, 2]}}
        rows = workflow.proposals(data, [{'chapterNumber': 1, 'isDownloaded': True}] * 2)
        self.assertTrue(all(r['ambiguous'] and r['duplicate'] for r in rows))

    def test_non_numeric_volumes_are_not_invented(self):
        self.assertEqual(workflow.proposals({'volumes': {'none': {'volume': 'none'}}}, []), [])

    def test_search_rechecks_downloads_before_contacting_provider(self):
        from unittest.mock import patch
        provider = Mock()
        item = {'id': 1, 'title': 'Manga', 'source_name': 'Source', 'edition': 'fr'}
        with patch.object(workflow, 'context', return_value=(item, [], False, 1)):
            html = workflow.search({'request_id': '1'}, {}, None, None, provider, 'csrf')
            self.assertIn('En attente', html)
        provider.assert_not_called()

    def test_start_has_no_search_button_until_complete(self):
        from unittest.mock import patch
        item = {'id': 1, 'title': '<Manga>', 'edition': 'fr', 'source_name': 'Source'}
        with patch.object(workflow, 'context', return_value=(item, [], False, 2)):
            html = workflow.start({'request_id': '1'}, {}, None, None, 'csrf')
        self.assertIn('&lt;Manga&gt;', html)
        self.assertNotIn('<button>', html)
        self.assertIn('2 chapitre', html)


if __name__ == '__main__':
    unittest.main()
from unittest.mock import MagicMock, patch

class PreparationGateTests(unittest.TestCase):
    def test_partial_request_requires_empty_queue_and_ten_minutes_stability(self):
        import os, time
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / 'Provider' / 'Series'
            folder.mkdir(parents=True)
            archive = folder / 'Chapitre 1.cbz'
            archive.write_bytes(b'archive')
            os.utime(archive, (time.time()-1000, time.time()-1000))
            item = dict(id=1,kind='manga',title='Series',source_name='Provider',manga_id=7,scope='[1,2]')
            connection = MagicMock()
            connection.__enter__.return_value.execute.return_value.fetchone.return_value = item
            queue = []
            def graph(service, query, variables=None):
                if 'downloadStatus' in query:
                    return {'downloadStatus': {'queue': queue}}
                self.assertIn('query LocalChapters', query)
                return {'manga': {'chapters': {'nodes': [dict(id=1,isDownloaded=True,chapterNumber=1),dict(id=2,isDownloaded=False,chapterNumber=2)]}}}
            with patch.object(workflow,'registered_chapters',return_value=[]), patch.object(workflow,'related_series_requests',return_value=[item]), patch.dict(os.environ,{'MANGA_ASSEMBLY_SOURCES':temp}):
                args = ({'request_id':'1'},{'suwayomi':{'url':'test'}},lambda:connection,graph)
                self.assertTrue(workflow.context(*args)[2])
                queue.append({'state':'DOWNLOADING','chapter':{'id':2}})
                self.assertFalse(workflow.context(*args)[2])
                queue.clear()
                os.utime(archive,None)
                result = workflow.context(*args)
                self.assertFalse(result[2])
                self.assertIn('dix minutes',result[0]['preparation_block'])
