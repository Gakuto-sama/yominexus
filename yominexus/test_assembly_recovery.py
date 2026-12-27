import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from tome_jobs import jellyfin_books_at_path, renamed_archive


class Recovery(unittest.TestCase):
    def test_pagination_and_duplicate(self):
        for first in ('other', 'expected'):
            def request(service, url, **kwargs):
                start = int(parse_qs(urlsplit(url).query)['StartIndex'][0])
                return dict(Items=[dict(Path=[first, 'expected'][start])], TotalRecordCount=2)
            books = jellyfin_books_at_path(dict(secret=''), 'lib', 'expected', request)
            self.assertEqual(len(books), 2 if first == 'expected' else 1)

    def test_rename_requires_unique_hardlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            folder = root / 'Provider (FR)' / 'New'
            folder.mkdir(parents=True)
            reading = root / 'Chapter 5.cbz'
            reading.touch()
            def find():
                return renamed_archive(root, 'New', dict(source='Provider'), reading, '5')
            (folder / 'Chapitre 6.cbz').hardlink_to(reading)
            (folder / 'Chapter 5.cbz').touch()
            self.assertIsNone(find())
            archive = folder / 'Chapitre 5.cbz'
            archive.hardlink_to(reading)
            self.assertEqual(find(), archive)
            (folder / 'Ch. 5.cbz').hardlink_to(reading)
            self.assertIsNone(find())

    def test_coarse_groups_require_closed_complete_reference(self):
        from volume_automation import coarse_provider_groups
        source = [dict(volume='1', chapters=list('123456'))]
        rows = [dict(volume=str(i+1), origin='reference', chapters=list(pair))
                for i, pair in enumerate(('12','34','56'))]
        chosen = {n: dict(manga_id=7) for n in '123456'}
        def accepted():
            return coarse_provider_groups(source, rows, dict(name='MangaDex', origin='titles'), chosen)
        self.assertFalse(accepted())
        rows[-1]['final_confirmed'] = True
        self.assertTrue(accepted())
        del chosen['4']
        self.assertFalse(accepted())
        chosen['4'] = dict(manga_id=7)
        rows[1]['conflicts'] = ['3']
        self.assertFalse(accepted())

    def test_cover_recovery_requires_unique_cross_id(self):
        from unittest.mock import Mock, patch
        from volume_automation import cover_provider
        manager = Mock()
        candidate = dict(id='new', type='manga', attributes=dict(title=dict(en='Series'), links=dict(al='123')))
        manager.request.return_value = dict(total=1, data=[candidate])
        identity = dict(mangadex='old', links=[dict(url='https://anilist.co/manga/123')])
        def resolve():
            return cover_provider(manager, dict(title='[Series]'), identity)
        with patch('work_identity.matches_mangadex_title', side_effect=lambda _, key, title: key=='new'):
            self.assertEqual(resolve(), 'new')
            manager.request.return_value = dict(total=2, data=[candidate, candidate])
            self.assertEqual(resolve(), 'old')
            identity['source_mangadex'] = 'old'
            self.assertEqual(resolve(), 'old')

    def test_one_borderline_book_requires_manual_confirmation(self):
        from requests_manager import automatic_run, manual_native_proposal
        counts = [(n, 115 if n == 13 else 175) for n in range(1, 15)]
        self.assertIsNone(manual_native_proposal(counts))
        self.assertFalse(automatic_run(counts, []))
        self.assertTrue(manual_native_proposal(counts[:-1])['uncertain'])
        counts[12] = (13, 30)
        self.assertTrue(manual_native_proposal(counts)['uncertain'])

    def test_renamed_source_keeps_unique_destination_only(self):
        import sqlite3
        from requests_manager import renamed_series_target
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE mm_requests(id,title,server,manga_id,source_id,language,edition,kind,state,approval)')
        db.execute('CREATE TABLE mm_series_targets(request_id,series)')
        db.execute("INSERT INTO mm_requests VALUES(1,'Series','s',42,'p','fr','','manga','downloaded','manual')")
        info = dict(title='Series Scan VF', sourceId='p', language='fr')
        self.assertEqual(renamed_series_target(db,'s',42,info,''), 'Series')
        self.assertIsNone(renamed_series_target(db,'s',43,info,''))
        self.assertIsNone(renamed_series_target(db,'s',42,info,'deluxe'))
        db.execute("INSERT INTO mm_requests VALUES(2,'Other','s',42,'p','fr','','manga','downloaded','manual')")
        self.assertIsNone(renamed_series_target(db,'s',42,info,''))

    def test_duplicate_chapter_assignment_scoped_to_exact_catalogue(self):
        from volume_automation import correct_catalogue_membership
        rows = [dict(volume='8', chapters=['33','34'], conflicts=['34']),
                dict(volume='9', chapters=['34','35'], conflicts=['34'])]
        correct_catalogue_membership('other', rows)
        self.assertEqual(rows[0]['conflicts'], ['34'])
        correct_catalogue_membership('b5b21ca1-bba5-4b9a-8cd1-6248f731650b', rows)
        self.assertEqual(rows[0]['chapters'], ['33'])
        self.assertEqual(rows[1]['chapters'], ['34','35'])
        self.assertEqual(rows[1]['conflicts'], [])
