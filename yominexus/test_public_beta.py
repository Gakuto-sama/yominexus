import unittest

from requests_manager import attach_native_ids
from volume_automation import separate_extras


class PublicationTests(unittest.TestCase):
    def test_native_id(self):
        row = dict(manga_id=7, server='demo')
        book = {'ProviderIds': {'Other': 'a'}}
        self.assertTrue(attach_native_ids(book, row, 42))
        self.assertEqual(book['ProviderIds']['YomiNexusChapters'], '[42]')
        self.assertEqual(book['ProviderIds']['Other'], 'a')
        self.assertFalse(attach_native_ids(book, row, 42))
        for protected in [dict(LockData=True), dict(LockedFields=['ProviderIds']),
                          dict(ProviderIds={'MangaManagerChapters': '[8]'})]:
            self.assertFalse(attach_native_ids(protected, row, 42))

    def test_decimal_chapters_stay_separate(self):
        ref = dict(name='Wikipédia', origin='chapter_table')
        for n in (19, 26):
            row = dict(chapters=[str(n), str(n+1)])
            extra = [str(n + .5)]
            self.assertTrue(separate_extras(row, ref, extra, True))
            self.assertFalse(separate_extras(row, ref, extra, False))
            self.assertFalse(separate_extras(row, ref, [str(n + 1.5)], True))
            self.assertFalse(separate_extras(row, {}, extra, True))
            for changes in [dict(gaps=True), dict(unnumbered_extra=True), dict(chapters=['18', '20'])]:
                self.assertFalse(separate_extras({**row, **changes}, ref, extra, True))
