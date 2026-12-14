import unittest
from unittest.mock import patch
import test_volume_automation as fixtures
import volume_automation as auto
import wikipedia_contents as wiki


class WikipediaProviderPriorityTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.AutomationPrototypeTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.m,self.item=self.f.manager,self.f.item
        self.m.settings['assembly']={'wikipedia':True,'enabled':True,'accept_unconfirmed_edition':True}
        self.ref={'id':'wikipedia:123','name':'Wikipédia','origin':'chapter_table'}

    def prepare(self):
        row=dict(volume='1',chapters=['1','2'],origin='reference',closed=False,conflicts=[],gaps=False)
        with patch.object(auto,'inventory',return_value=(self.f.sources,self.f.entries,self.f.chosen,[])),patch.object(wiki,'contents',return_value=([row],self.ref,'')):
            return auto.prepare(self.m,self.item,force=True)

    def test_attached_omake_is_optional_only_with_opt_in(self):
        for entry in self.f.chosen.values():
            entry['manga_id'] = entry['unit']['manga_id']
        for enabled, kind, expected in [(False,None,False),(True,None,True),(True,'final',False),
                                        (True,'epilogue',False),(True,'ambiguous',False)]:
            self.m.settings['assembly']['optional_fractions'] = enabled
            row = wiki.parse('<table><tr><td>1 978-1</td></tr><tr><td><ul><li>Chapter 1</li><li>Chapter 2 + Omake</li></ul></td></tr></table>')[0]
            if kind:
                row['extra_kind'] = kind
            with patch.object(auto,'inventory',return_value=(self.f.sources,self.f.entries,self.f.chosen,[])), patch.object(wiki,'contents',return_value=([row],self.ref,'')):
                plan = auto.prepare(self.m,self.item,force=True)
            result = plan['volumes'][0]
            self.assertEqual(auto.accepts_unconfirmed_edition(self.m.settings,plan,result), expected)
            self.assertEqual(result['chapters'], ['1','2'])
    def test_wikipedia_overrides_wrong_volume_tags_and_automation_queues_complete_tome(self):
        for entry in self.f.chosen.values():entry.update(hint='9',volume_conflict=True,conflict=True)
        plan=self.prepare();row=plan['volumes'][0]
        self.assertEqual(row['conflicts'],[])
        self.assertEqual(row['provider_hint_differences'],['1','2'])
        with patch.object(auto,'prepare',return_value=plan),patch.object(self.m,'download_status',return_value={'queue':[]}),patch.object(auto.tome_jobs,'series_jobs',return_value=[]),patch.object(auto.tome_jobs,'enqueue') as enqueue:
            auto.process(self.m.settings,self.m,self.item,self.m.graph)
        self.assertEqual(enqueue.call_args.kwargs['approved_recipe']['chapters'],['1','2'])

    def test_undownloaded_alternative_tags_do_not_block_reference(self):
        self.f.entries['1'].append({'hint':'99','downloaded':False,'manga_id':999,'conflict':True})
        self.assertEqual(self.prepare()['volumes'][0]['conflicts'],[])

    def test_unlisted_extra_and_disabled_policy_prevent_automatic_assembly(self):
        for entry in self.f.chosen.values():
            entry['unit']['source'] = 'A'
        self.m.settings['assembly']['accept_unconfirmed_edition'] = False
        row = self.prepare()['volumes'][0]
        self.assertFalse(row['auto_ready'])
        self.m.settings['assembly']['accept_unconfirmed_edition'] = True
        for extra in ('1.5', '2.5'):
            self.f.entries[extra] = [dict(hint=None, manga_id=7)]
            plan = self.prepare()
            row = plan['volumes'][0]
            self.assertFalse(row['auto_ready'])
            self.assertFalse(auto.accepts_unconfirmed_edition(self.m.settings, plan, row))
            del self.f.entries[extra]

    def test_downloaded_fractional_chapter_remains_standalone(self):
        for entry in self.f.chosen.values():
            entry['unit']['source'] = 'A'
        self.f.entries['1.5'] = [dict(hint=None, manga_id=7)]
        self.f.chosen['1.5'] = dict(self.f.chosen['1'])
        plan = self.prepare()
        row = plan['volumes'][0]
        self.assertEqual(row['standalone_extras'], ['1.5'])
        self.assertEqual(row['chapters'], ['1', '2'])
        self.assertTrue(auto.accepts_unconfirmed_edition(self.m.settings, plan, row))

    def test_real_conflict_and_missing_file_still_block(self):
        self.f.chosen['1']['conflict']=True
        plan=self.prepare();self.assertIn('1',plan['volumes'][0]['conflicts'])
        self.assertFalse(auto.accepts_unconfirmed_edition(self.m.settings,plan,plan['volumes'][0]))
        self.f.chosen['1'].pop('conflict')
        self.f.chosen.pop('2')
        plan=self.prepare();self.assertEqual(plan['volumes'][0]['missing'],['2'])
        self.assertFalse(auto.accepts_unconfirmed_edition(self.m.settings,plan,plan['volumes'][0]))
