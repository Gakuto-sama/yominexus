import copy
import json
import sqlite3
import tempfile
import os
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch
import tome_jobs


class JobRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.database = lambda: sqlite3.connect(str(Path(self.temp.name) / 'jobs.sqlite'))
        tome_jobs.initialize(self.database)
        self.settings = {'assembly': {'enabled': True, 'automatic': True, 'komga_library': 'lib', 'jellyfin_root': '/media'},
                         'suwayomi': {'url': 'source'}, 'komga': {'url': 'kg'}, 'jellyfin': {'url': 'jf'}}
        saved = copy.deepcopy(self.settings['assembly'])
        saved['automatic'] = False
        self.recipe = {'id': 'job', 'title': 'Example', 'reading_series': 'Example', 'manga_id': 1,
                       'server': 'source', 'volume': '1', 'chapters': ['1'], 'folder': '.',
                       'targets': {'assembly': saved, 'komga': 'kg', 'komf': '', 'jellyfin': 'jf'}}
        self.result = {'relative': 'Example/Volume 1.cbz', 'scan_requested': True, 'totalPages': 1}
        with self.database() as db:
            db.execute('INSERT INTO mm_tome_jobs(id,request_id,recipe,state,result) VALUES(?,?,?,?,?)',
                       ('job', 1, json.dumps(self.recipe), 'indexing', json.dumps(self.result)))

    def tick(self, settings, request):
        with patch.object(tome_jobs.volume_builder, 'build_volume', side_effect=AssertionError('unexpected reconstruction')):
            tome_jobs._tick(settings, self.database, Mock(), request, Mock())
        with self.database() as db:
            return db.execute('SELECT state,detail FROM mm_tome_jobs').fetchone()

    def test_policy_toggle_reaches_indexing_without_rebuilding(self):
        request = Mock(return_value={'content': [], 'last': True})
        self.assertEqual(self.tick(self.settings, request)[0], 'indexing')
        request.assert_called_once()

    def test_waiting_for_komga_yields_to_another_job(self):
        with self.database() as db:
            db.execute("UPDATE mm_tome_jobs SET updated='2000-01-01'")
            db.execute("""INSERT INTO mm_tome_jobs(id,request_id,recipe,state,result,updated)
                          SELECT 'next',2,recipe,state,result,'2001-01-01' FROM mm_tome_jobs""")
        self.tick(self.settings, Mock(return_value={'content': [], 'last': True}))
        with self.database() as db:
            self.assertEqual(db.execute('SELECT id FROM mm_tome_jobs ORDER BY updated,id LIMIT 1').fetchone()[0], 'next')

    def test_real_destination_changes_still_block_before_network_calls(self):
        for section, field in [('assembly', 'komga_library'), ('assembly', 'jellyfin_root'),
                               ('assembly', 'future_destination'), ('komga', 'url'),
                               ('jellyfin', 'url'), ('suwayomi', 'url'), ('komf', 'url')]:
            with self.subTest(section=section, field=field):
                settings = copy.deepcopy(self.settings)
                settings.setdefault(section, {})[field] = 'changed'
                with self.database() as db:
                    db.execute("UPDATE mm_tome_jobs SET state='indexing',detail=''")
                request = Mock()
                state, detail = self.tick(settings, request)
                self.assertEqual(state, 'error')
                self.assertIn('services ont changé', detail)
                request.assert_not_called()

    def test_transient_index_failure_can_resume_without_reassembly(self):
        state, _ = self.tick(self.settings, Mock(side_effect=OSError('unavailable')))
        self.assertEqual(state, 'error')
        with patch.object(tome_jobs, 'inputs', return_value=([], [])):
            self.assertEqual(tome_jobs.retry_saved_job(self.settings, self.database, None, 1, '1'), 'job')
        request = Mock(return_value={'content': [], 'last': True})
        self.assertEqual(self.tick(self.settings, request)[0], 'indexing')
        with self.database() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM mm_tome_jobs').fetchone()[0], 1)

    def test_quarantined_job_cannot_be_retried_or_offered_in_the_panel(self):
        self.result.update(resume_state='indexing', content_review={'status': 'quarantined'})
        with self.database() as db:
            db.execute("UPDATE mm_tome_jobs SET state='error',result=?", (json.dumps(self.result),))
        with self.assertRaisesRegex(ValueError, 'hors quarantaine'):
            tome_jobs.retry_saved_job(self.settings, self.database, None, 1, '1')
        with patch.object(tome_jobs, 'inputs', return_value=([], [])):
            with self.assertRaisesRegex(ValueError, 'en quarantaine'):
                tome_jobs.enqueue(self.settings, self.database, None, 1, '1', approved_recipe=self.recipe)
        with patch.object(tome_jobs, 'recipes', return_value=[]):
            html = tome_jobs.panel(self.settings, self.database, None, 'csrf', 1)
        self.assertNotIn('Reprendre après correction', html)

    def test_saved_automatic_job_exposes_retry_without_a_registry_recipe(self):
        self.tick(self.settings, Mock(side_effect=OSError('unavailable')))
        with patch.object(tome_jobs, 'recipes', return_value=[]):
            html = tome_jobs.panel(self.settings, self.database, None, 'csrf', 1)
        self.assertIn('Reprendre après correction', html)
        self.assertIn('name="action" value="retry"', html)

    def test_ambiguous_failed_jobs_require_review(self):
        self.tick(self.settings, Mock(side_effect=OSError('unavailable')))
        with self.database() as db:
            db.execute('INSERT INTO mm_tome_jobs(id,request_id,recipe,state,result) VALUES(?,?,?,?,?)',
                       ('other', 1, json.dumps(self.recipe), 'error', json.dumps({'resume_state': 'indexing'})))
        with self.assertRaisesRegex(ValueError, 'unique'):
            tome_jobs.retry_saved_job(self.settings, self.database, None, 1, '1')

    def test_unknown_resume_step_is_never_treated_as_completed(self):
        with self.database() as db:
            db.execute("UPDATE mm_tome_jobs SET state='error',result=?", (json.dumps({'resume_state': 'done'}),))
        with self.assertRaises(ValueError):
            tome_jobs.retry_saved_job(self.settings, self.database, None, 1, '1')
        with patch.object(tome_jobs, 'inputs', return_value=([], [])):
            with self.assertRaisesRegex(ValueError, 'Étape de reprise inconnue'):
                tome_jobs.enqueue(self.settings, self.database, None, 1, '1', approved_recipe=self.recipe)
        with self.database() as db:
            self.assertEqual(db.execute('SELECT state FROM mm_tome_jobs').fetchone()[0], 'error')


class ArchiveSafetyTests(unittest.TestCase):
    def graph(self, service, query, variables):
        if 'WorkIdentity' in query:
            return {'manga': {}}
        return {'manga': {'chapters': {'nodes': [{'id': 1, 'chapterNumber': 1, 'isDownloaded': True}]}}}

    def test_bad_missing_or_unstable_archives_never_create_a_job(self):
        for case in ['missing', 'invalid_zip', 'invalid_image', 'unstable']:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                database = lambda: sqlite3.connect(str(root / 'jobs.sqlite'))
                archive = root / 'chapter.cbz'
                if case == 'invalid_zip':
                    archive.write_bytes(b'not a complete ZIP archive')
                elif case != 'missing':
                    with zipfile.ZipFile(archive, 'w') as z:
                        z.writestr('1.png', b'not an image' if case == 'invalid_image' else b'\x89PNG\r\n\x1a\nimage')
                if archive.exists() and case != 'unstable':
                    os.utime(archive, (time.time() - 1000, time.time() - 1000))
                recipe = {'server': 'source', 'manga_id': 1, 'folder': '.', 'volume': '1', 'chapters': ['1'],
                          'source_units': [{'number': '1', 'file': archive.name}]}
                with patch.dict(os.environ, {'MANGA_ASSEMBLY_SOURCES': temporary}):
                    with self.assertRaises(ValueError):
                        tome_jobs.enqueue({'suwayomi': {}}, database, self.graph, 1, '1', approved_recipe=recipe)
                with database() as db:
                    self.assertEqual(db.execute('SELECT count(*) FROM mm_tome_jobs').fetchone()[0], 0)
                self.assertEqual(list(root.glob('*.pending')), [])

    def test_crc_damage_detected_during_build_never_publishes_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = lambda: sqlite3.connect(str(root / 'jobs.sqlite'))
            source = root / 'chapter.cbz'
            with zipfile.ZipFile(source, 'w', compression=zipfile.ZIP_STORED) as z:
                z.writestr('1.png', b'\x89PNG\r\n\x1a\n' + b'x' * 16384)
            with zipfile.ZipFile(source) as z:
                info = z.getinfo('1.png')
                offset = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
            data = bytearray(source.read_bytes())
            data[offset + 8192] ^= 1
            source.write_bytes(data)
            os.utime(source, (time.time() - 1000, time.time() - 1000))
            settings = {'assembly': {'enabled': True}, 'suwayomi': {'url': 'source'},
                        'komga': {'url': 'kg'}, 'jellyfin': {'url': 'jf'}}
            recipe = {'title': 'Example', 'reading_series': 'Example', 'approved_in_ui': True,
                      'server': 'source', 'manga_id': 1, 'folder': '.', 'volume': '1', 'chapters': ['1'],
                      'source_units': [{'number': '1', 'file': source.name}]}
            output = root / 'output'
            with patch.dict(os.environ, {'MANGA_ASSEMBLY_SOURCES': temporary, 'MANGA_ASSEMBLY_OUTPUT': str(output)}):
                key = tome_jobs.enqueue(settings, database, self.graph, 1, '1', approved_recipe=recipe)
                tome_jobs._tick(settings, database, self.graph, Mock(), Mock())
            with database() as db:
                state, detail = db.execute('SELECT state,detail FROM mm_tome_jobs WHERE id=?', (key,)).fetchone()
            self.assertEqual(state, 'error')
            self.assertIn('CRC', detail)
            self.assertEqual(list(output.rglob('*.cbz')), [])
            self.assertTrue(source.is_file())


if __name__ == '__main__':
    unittest.main()
