import copy
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from unittest.mock import MagicMock
from direct_reader import Reader, TICKETS, MAX_TICKETS


class DirectReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'reader.sqlite'
        self.database = lambda: sqlite3.connect(self.path)
        self.calls, self.images = [], []
        self.settings = {'suwayomi': {'url': 'http://suwayomi:4567'}}
        self.pages = ['/api/v1/chapter/11/page/0', '/api/v1/chapter/11/page/1']
        self.user = {'Id': 'alice'}
        TICKETS.clear()
        self.reader = self.make()

    def make(self):
        return Reader(self.database, self.settings, self.graph, self.image, self.inspect)

    def inspect(self, manga):
        return {'title': 'Série', 'chapters': copy.deepcopy([
            {'id': 12, 'name': 'Deux', 'chapterNumber': 2},
            {'id': 11, 'name': 'Un', 'chapterNumber': 1}])}

    def graph(self, service, query, variables):
        self.calls.append(query)
        return {'fetchChapterPages': {'chapter': {'name': 'Un'}, 'pages': self.pages}}

    def image(self, service, path, **kwargs):
        self.images.append(path)
        return 'image/png', b'page'

    def open(self):
        return self.reader.open({'mangaId': 7, 'chapterId': 11}, self.user)

    def save(self, opened, page=0, completed=False):
        body = {'ticket': opened['ticket'], 'page': page, 'completed': completed}
        self.reader.image(body, self.user)
        return self.reader.progress(body, self.user)

    def test_open_only_fetches_metadata_and_never_queues_downloads(self):
        result = self.open()
        self.assertEqual(result['pageCount'], 2)
        self.assertFalse(self.images)
        self.assertEqual(len(self.calls), 1)
        self.assertIn('fetchChapterPages', self.calls[0])
        self.assertNotIn('enqueue', self.calls[0].lower())
        self.assertNotIn('download', self.calls[0].lower())

    def test_chapter_must_belong_to_selected_manga(self):
        with self.assertRaises(ValueError):
            self.reader.open({'mangaId': 7, 'chapterId': 99}, self.user)
        self.assertFalse(self.calls)

    def test_images_are_fetched_individually(self):
        opened = self.open()
        self.reader.image({'ticket': opened['ticket'], 'page': 1}, self.user)
        self.assertEqual(self.images, ['http://suwayomi:4567/api/v1/chapter/11/page/1'])

    def test_live_suwayomi_rest_page_format_is_supported(self):
        self.pages = ['/api/v1/manga/7/chapter/1/page/0']
        self.save(self.open())
        self.assertEqual(self.images, ['http://suwayomi:4567/api/v1/manga/7/chapter/1/page/0'])

    def test_ticket_cannot_be_used_by_another_account_or_server(self):
        body = {'ticket': self.open()['ticket'], 'page': 0}
        with self.assertRaises(ValueError):
            self.reader.image(body, {'Id': 'bob'})
        self.settings['suwayomi']['url'] = 'http://other:4567'
        with self.assertRaises(ValueError):
            self.make().image(body, self.user)
        self.assertFalse(self.images)

    def test_expired_ticket_cannot_fetch_images_or_save(self):
        opened = self.open()
        TICKETS[opened['ticket']]['expires'] = 0
        with self.assertRaises(ValueError):
            self.save(opened)
        self.assertFalse(self.images)

    def test_page_bounds_and_types_are_checked(self):
        body = {'ticket': self.open()['ticket']}
        for value in [-1, 2, True, '0', None]:
            with self.assertRaises(ValueError):
                self.reader.image({**body, 'page': value}, self.user)

    def test_rejects_foreign_and_non_chapter_urls(self):
        for url in ['http://evil.test/api/v1/chapter/11/page/0', '/api/v1/manga/7',
                    '/api/v1/chapter/99/page/0', '/api/v1/chapter/11/page/0?key=secret']:
            self.pages = [url]
            with self.assertRaises(ValueError):
                self.open()
        self.assertFalse(TICKETS)

    def test_progress_requires_a_served_page_and_survives_new_reader(self):
        opened = self.open()
        with self.assertRaises(ValueError):
            self.reader.progress({'ticket': opened['ticket'], 'page': 1, 'completed': True}, self.user)
        self.save(opened, 1, True)
        self.reader = self.make()
        listing = self.reader.chapters({'mangaId': 7}, self.user)
        self.assertEqual(listing['resumeChapterId'], 12)
        self.assertTrue(listing['chapters'][0]['completed'])
        self.assertEqual(self.open()['page'], 1)
        self.assertFalse(self.reader.chapters({'mangaId': 7}, {'Id': 'bob'})['hasProgress'])

    def test_completion_requires_last_page(self):
        self.save(self.open(), 0, True)
        self.assertFalse(self.open()['completed'])

    def test_ticket_storage_is_bounded(self):
        with patch('direct_reader.MAX_TICKETS', 2):
            first = self.open()['ticket']
            self.open()
            self.open()
        self.assertEqual(len(TICKETS), 2)
        self.assertNotIn(first, TICKETS)

    def test_suwayomi_jpg_alias_is_normalized_by_http_client(self):
        import app
        response = MagicMock()
        response.headers.get_content_type.return_value = 'image/jpg'
        response.read.return_value = b'jpeg'
        with patch.object(app.CLIENT, 'open') as opened:
            opened.return_value.__enter__.return_value = response
            self.assertEqual(app.request(self.settings['suwayomi'], 'page', image=True),
                             ('image/jpeg', b'jpeg'))


if __name__ == '__main__':
    unittest.main()
