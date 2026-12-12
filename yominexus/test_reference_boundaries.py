import unittest

from requests_manager import native_volume_number
from volume_automation import reliable_reference
from wikipedia_contents import parse


class ReferenceTests(unittest.TestCase):
    def test_adjacent_volumes_and_incomplete_inputs(self):
        for end in (7, 8):
            row = dict(origin='reference', volume='1', chapters=list(map(str, range(1, end + 1))),
                       units=[{}] * end, providers=['Weeb Central'],
                       reference=dict(name='MangaDex', id='example', origin='catalogue'))
            following = dict(volume='2', chapters=[str(end + 1)])
            rows = [row, following]
            self.assertTrue(reliable_reference(row, rows, {}))
            self.assertFalse(reliable_reference(row, [row], {}))
            self.assertFalse(reliable_reference(row, rows, {'4.5': []}))
            for reason in ('conflicts', 'unit_review', 'missing', 'bonus_unidentified'):
                self.assertFalse(reliable_reference(dict(row, **{reason: [1]}), rows, {}))
            following['chapters'] = [str(end + 2)]
            self.assertFalse(reliable_reference(row, rows, {}))

    def test_empty_wiki_list_marker_does_not_duplicate_chapter_one(self):
        doc = ('<table><tr><td>1 978-1</td></tr><tr><td><ol><li class="mw-empty-elt"></li>'
               '<li value="1">A</li><li>B</li></ol></td></tr></table>')
        self.assertEqual(parse(doc)[0]['chapters'], ['1', '2'])

    def test_final_volume_requires_matching_completed_work(self):
        from unittest.mock import Mock
        from volume_automation import mark_final_volume
        manager = Mock()
        ref = dict(name='MangaDex', id='abc', origin='catalogue')
        attrs = dict(status='completed', lastChapter='10', lastVolume='2')
        manager.request.return_value = dict(data=dict(id='abc', attributes=attrs))
        for status, last, expected in [('ongoing','10',False), ('completed','11',False), ('completed','10',True)]:
            attrs.update(status=status, lastChapter=last)
            row = dict(origin='reference', volume='2', chapters=['9','10'], reference=ref,
                       providers=['A'], units=[{},{}])
            rows = [dict(volume='1', chapters=['8']), row]
            mark_final_volume(manager, ref, rows, {'9','10'})
            self.assertEqual(reliable_reference(row, rows, {}), expected)

    def test_worker_language_follows_each_request(self):
        import app, i18n
        with app.LocalizedPool(max_workers=1) as pool:
            for language, expected in [('en','Read in Jellyfin'), ('fr','Lire dans Jellyfin')]:
                with i18n.using(language):
                    self.assertEqual(list(pool.map(i18n.literal, ['Lire dans Jellyfin'])), [expected])

    def test_native_volume_and_chapter_names(self):
        self.assertEqual(native_volume_number('Vol. 02.cbz'), 2)
        self.assertIsNone(native_volume_number('Vol. 02 Chapter 10.cbz'))
