import unittest
from unittest.mock import patch
import app


class ReaderLibraryTests(unittest.TestCase):
    def setUp(self):
        app.find_komga_manga_book.cache_clear()
        self.addCleanup(app.find_komga_manga_book.cache_clear)
        self.libraries = [{'id': 'test', 'name': 'manga · Test'}, {'id': 'other', 'name': 'Manga'}]

    def test_explicit_library_is_used_even_when_its_name_is_not_manga(self):
        responses = [self.libraries,
            {'last': True, 'content': [{'id': 'old-series', 'libraryId': 'test', 'name': 'Example', 'deleted': True},
                                     {'id': 'series', 'libraryId': 'test', 'name': 'Example'}]},
            {'last': True, 'content': [{'id': 'old-book', 'url': 'file:/books/Example/Tome 1.cbz', 'deleted': True},
                                     {'id': 'book', 'url': 'file:/books/Example/Tome 1.cbz'}]}]
        with patch.object(app, 'request', side_effect=responses) as request:
            book = app.find_komga_manga_book((), 'Example', 'Tome 1.cbz', 1, 'test')
        self.assertEqual(book, 'book')
        self.assertIn('library_id=test', request.call_args_list[1].args[1])

    def test_unavailable_explicit_library_does_not_fall_back_to_another_one(self):
        with patch.object(app, 'request', return_value=self.libraries) as request:
            self.assertIsNone(app.find_komga_manga_book((), 'Example', 'Tome 1.cbz', 1, 'missing'))
        request.assert_called_once()

    def test_other_library_series_is_never_used(self):
        responses = [self.libraries, {'last': True, 'content': [
            {'id': 'series', 'libraryId': 'other', 'name': 'Example'}]}]
        with patch.object(app, 'request', side_effect=responses):
            self.assertIsNone(app.find_komga_manga_book((), 'Example', 'Tome 1.cbz', 1, 'test'))

    def test_reader_passes_configured_library_after_jellyfin_visibility_check(self):
        settings = {'jellyfin': {'url': 'jf'}, 'komga': {'url': 'kg'},
                    'assembly': {'enabled': True, 'komga_library': 'test'},
                    'manga_library': {'server': 'jf', 'id': 'jf-lib'}}
        responses = [{'Items': [{'Id': 'jf-lib', 'Name': 'Manga'}]}, {'Items': [{'Id': 'book'}]}]
        with patch.object(app, 'request', side_effect=responses), patch.object(app, 'find_komga_manga_book', return_value='kg-book') as find:
            self.assertEqual(app.komga_manga_book(settings, {'Id': 'book', 'Path': '/Example/Tome 1.cbz'}, 'user', 'token'), 'kg-book')
        self.assertEqual(find.call_args.args[-1], 'test')


if __name__ == '__main__':
    unittest.main()
