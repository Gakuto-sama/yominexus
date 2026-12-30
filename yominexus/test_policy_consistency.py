import unittest
from unittest.mock import patch
from yn_runtime.native_rules import explicit_native_proposal
from yn_runtime.volume_rules import published_contents_match, ready_to_assemble, associate_numberless_bonus
import wikipedia_contents as wiki


class PolicyTests(unittest.TestCase):
    def test_explicit_volumes_do_not_use_decimal_sort_order(self):
        entries = [(1,'.900','Chapitre 0.9 - Vol.2.cbz',155,1),
                   (2,'.901','Chapitre 0.901 - Vol.1.cbz',150,2),
                   (3,'69','Chapitre 69.cbz',20,3),
                   (4,'69.5','Chapitre 69.5.cbz',15,4)]
        self.assertEqual(explicit_native_proposal(entries)['mapping'], {1:2,2:1})
        for name in ['Chapitre 0.9 - Vol.1.cbz','Chapitre 0.9 - Vol.3.cbz',
                     'Chapitre 0.9.cbz','Chapitre 0.9 - Vol.2 Ch.1.cbz']:
            self.assertIsNone(explicit_native_proposal([(1,'.9',name,155,1)]+entries[1:]))

    def test_approval_never_overrides_incomplete_inputs(self):
        row = dict(chapters=['5','6'],units=[{},{}])
        self.assertTrue(ready_to_assemble(row,True,False))
        for field in ('conflicts','missing','unit_review','unknown_contents'):
            self.assertFalse(ready_to_assemble(dict(row,**{field:['6']}),True,True))
        self.assertFalse(ready_to_assemble(dict(row,units=[{}]),True,True))

    def test_only_recorded_decimal_omissions_are_accepted(self):
        saved = dict(chapters=['1','2'],omitted_fractions=['2.5'])
        self.assertTrue(published_contents_match(saved,dict(chapters=['1','2','2.5'])))
        self.assertFalse(published_contents_match(saved,dict(chapters=['1','2','3'])))
        self.assertFalse(published_contents_match(dict(saved,omitted_fractions=['3']),dict(chapters=['1','2','3'])))

    def test_french_table_keeps_middle_bonus_in_position(self):
        html = ('<table><tr><td>1</td><td>978-123</td></tr><tr><td>Liste des chapitres :'
                '<ul><li>Chapitre 1 : A</li><li>Chapitre spécial : B</li><li>Chapitre 2 : C</li></ul></td></tr></table>')
        row = wiki.parse(html)[0]
        self.assertEqual(row['bonus_position'],1)
        chosen = {n:dict(manga_id=1,hint='1',unit=dict(number=n)) for n in ('1','1.5','2')}
        entries = {n:[c] for n,c in chosen.items()}
        self.assertFalse(associate_numberless_bonus(row,entries,chosen,set(),False))
        self.assertTrue(associate_numberless_bonus(row,entries,chosen,set(),True))
        self.assertEqual(row['chapters'],['1','1.5','2'])

    def test_no_spin_off_fallback(self):
        with patch.object(wiki,'fetch') as fetch:
            self.assertIsNone(wiki.manga_subsection('Mushoku Tensei: Roxy',dict(mangadex='bd6d0982-0091-4945-ad70-c028ed3c0917')))
            fetch.assert_not_called()
