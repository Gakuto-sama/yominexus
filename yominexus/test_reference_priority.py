import unittest
from unittest.mock import patch
import volume_automation as auto
import wikipedia_contents as wiki
import test_volume_automation as fixtures


class ReferencePriorityTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.AutomationPrototypeTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.m,self.item=self.f.manager,self.f.item
        self.old=self.f.prepare()
        self.wiki_ref={'id':'wikipedia:123','name':'Wikipédia','origin':'chapter_table'}
        self.wiki_rows=[dict(volume='1',chapters=['1'],origin='reference',closed=False,conflicts=[],gaps=False),
                        dict(volume='2',chapters=['2'],origin='reference',closed=False,conflicts=[],gaps=False)]

    def refresh(self,sources=None):
        self.m.settings['assembly']={'wikipedia':True}
        with patch.object(auto,'inventory',return_value=(sources or self.f.sources,self.f.entries,self.f.chosen,[])),patch.object(wiki,'contents',return_value=(self.wiki_rows,self.wiki_ref,'')),patch.object(auto,'external_contents',side_effect=AssertionError('MangaDex must not override Wikipedia')):
            return auto.prepare(self.m,self.item,force=True)

    def test_confirmed_edition_survives_new_wikipedia_boundaries_and_cache_loss(self):
        row=self.old['volumes'][0]
        with patch.object(auto,'prepare',return_value=self.old):
            auto.approve(self.m,self.item,row['fingerprint'],'yes')
        auto.save(self.m,self.item,{})
        plan=self.refresh()
        first=next(r for r in plan['volumes'] if r['volume']=='1')
        self.assertEqual(first['chapters'],['1','2'])
        self.assertTrue(first['approved'])
        self.assertEqual(first['reference']['id'],self.old['reference']['id'])
        second=next(r for r in plan['volumes'] if r['volume']=='2')
        self.assertTrue(second['conflicts'])

    def test_a_saved_job_does_not_hide_later_volumes(self):
        saved = dict(volume='1', chapters=['1'], origin='reference', closed=False, conflicts=[], gaps=False)
        new = dict(saved, volume='2', chapters=['2'])
        with patch.object(auto, 'inventory', return_value=(self.f.sources,self.f.entries,self.f.chosen,[])), \
                patch.object(auto, 'registered_contents', return_value=([saved], {'id':'saved:test'}, '')), \
                patch.object(auto, 'external_contents', return_value=([new], self.f.reference, '')):
            plan = auto.prepare(self.m, self.item, force=True)
        self.assertEqual([r['volume'] for r in plan['volumes']], ['1', '2'])
        self.assertEqual(plan['volumes'][0]['reference']['id'], 'saved:test')

    def test_unconfirmed_proposal_yields_to_wikipedia(self):
        plan=self.refresh()
        self.assertEqual(plan['volumes'][0]['chapters'],['1'])
        self.assertFalse(plan['volumes'][0]['approved'])
        self.assertEqual(plan['volumes'][0]['reference']['name'],'Wikipédia')

    def test_changed_source_edition_does_not_inherit_manual_confirmation(self):
        with patch.object(auto,'prepare',return_value=self.old):
            auto.approve(self.m,self.item,self.old['volumes'][0]['fingerprint'],'yes')
        sources=[{**s,'edition':'Autre édition'} for s in self.f.sources]
        plan=self.refresh(sources)
        self.assertTrue(all(not r['approved'] for r in plan['volumes']))
