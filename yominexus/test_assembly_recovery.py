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

    def test_complement_must_match_published_link(self):
        import requests_manager as rm
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / 'Provider (FR)' / 'Series Scan VF'
            source.mkdir(parents=True)
            reading = root / 'Series'
            reading.mkdir()
            file = source / 'Chapitre 195.cbz'
            file.write_bytes(b'archive')
            link = reading / file.name
            link.hardlink_to(file)
            record = dict(series='Series', manga_id=2, source='Provider', retired=0,
                          number='195', folder=str(source.relative_to(root)), file=file.name, link_name=link.name)
            item = dict(manga_id=1, server='test', title='Series', source_name='Provider')
            catalogue = [dict(id=10, chapterNumber=195, isDownloaded=False)]
            with patch('requests_manager.registered_chapters', return_value=[record]), patch('chapter_retirement.roots', return_value=(root,root)), patch.dict('os.environ', MANGA_ASSEMBLY_OUTPUT=str(root)):
                self.assertTrue(rm.chapter_availability(None,item,{},catalogue)[10])
                self.assertEqual(rm.registered_scan_folder(root,dict(item,manga_id=2),[record]), source)
                link.unlink()
                link.write_bytes(b'other archive')
                self.assertFalse(rm.chapter_availability(None,item,{},catalogue)[10])
                with self.assertRaises(ValueError):
                    rm.registered_scan_folder(root,dict(item,manga_id=2),[record])

    def test_ambiguous_article_requires_verified_chapter_list(self):
        import wikipedia_contents as wiki
        from unittest.mock import Mock, patch
        manager = Mock(settings=dict(ui_language='fr'))
        item = dict(title='Chainsaw Man')
        identity = dict(mangadex='a77742b1-befd-49a4-bff5-1ad4e6b0ef7b')
        for page in ('wikipedia:72111079','wikipedia:other'):
            result = ([{}],dict(id=page,origin='chapter_table'),'')
            with patch.object(wiki,'localized_contents',side_effect=[([],{},'Plusieurs œuvres sur Wikipédia'),result]):
                self.assertEqual(bool(wiki.contents(manager,item,identity)[0]),page=='wikipedia:72111079')

    def test_worker_row_with_only_a_covered_complement(self):
        import sqlite3
        from unittest.mock import Mock, patch
        import requests_manager as rm
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT 1 id, 'test' server, 'Series' title, 'Provider' source_name, 42 manga_id, '[9]' scope").fetchone()
        manager = Mock()
        manager.local_chapters.return_value = [dict(id=9, chapterNumber=195, isDownloaded=False)]
        with tempfile.TemporaryDirectory() as tmp, patch('requests_manager.chapter_retirement.coverage', return_value={195:('available',None)}), patch('requests_manager.series_target',return_value='Series'), patch('requests_manager.registered_chapters', return_value=[]):
            root = Path(tmp).resolve()
            (root / 'Provider' / 'Series').mkdir(parents=True)
            self.assertEqual(rm.Manager.publish_manga(manager,row,root,root),{})
