import unittest
from unittest.mock import patch
import test_volume_automation as fixtures
import volume_automation as auto
import assembly_settings
import tome_jobs


class TomeAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.AutomationPrototypeTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.manager,self.item=self.fixture.manager,self.fixture.item
        self.plan=self.fixture.prepare()
        self.plan['reference']={'id':'wikipedia:123','name':'Wikipédia','origin':'chapter_table','url':'https://en.wikipedia.org/wiki/Test'}
        self.row=self.plan['volumes'][0]
        self.row['reference']=self.plan['reference']
        self.settings={'assembly':{'enabled':True,'accept_unconfirmed_edition':True}}

    def process(self):
        with patch.object(auto,'prepare',return_value=self.plan),patch.object(self.manager,'download_status',return_value={'queue':[]}),patch.object(auto.tome_jobs,'series_jobs',return_value=[]),patch.object(auto.tome_jobs,'enqueue') as enqueue:
            auto.process(self.settings,self.manager,self.item,self.manager.graph)
        return enqueue

    def test_split_warning_does_not_change_assembly(self):
        import i18n
        self.settings['assembly']['optional_fractions'] = True
        self.row['omitted_fractions'] = ['1.1','1.2','2.1','2.2']
        before = self.process().call_args.kwargs['approved_recipe']
        auto.save(self.manager, self.item, self.plan)
        for lang, text in [('fr','Fractionnement possible'), ('en','Possible split chapters')]:
            with i18n.using(lang):
                self.assertIn(text, auto.panel(self.manager, self.item, 'csrf'))
        self.assertEqual(self.plan, auto.read(self.manager, self.item))
        self.assertEqual(before, self.process().call_args.kwargs['approved_recipe'])
        self.assertTrue(before['optional_fractions'])
        self.assertEqual(before['chapters'], ['1','2'])

    def test_split_pattern_spans_volumes_and_ignores_isolated_extras(self):
        rows = [dict(volume='9', chapters=['3','3,5','4','4.5']),
                dict(volume='10', chapters=['5'], omitted_fractions=['5.5'])]
        self.assertEqual(auto.possible_split_volumes(dict(volumes=rows)), ['9','10'])
        for values in (['3.5','7.5'], ['1.1','1.2'], ['1.5','1,5','2.5'], ['1','2','3']):
            self.assertEqual(auto.possible_split_volumes(dict(volumes=[dict(volume='1', chapters=values)])), [])
    def test_explicit_option_accepts_complete_wikipedia_without_claiming_edition_confirmation(self):
        enqueue=self.process()
        recipe=enqueue.call_args.kwargs['approved_recipe']
        self.assertEqual(recipe['approval_basis'],'unconfirmed_edition_policy')
        self.assertFalse(recipe['edition_confirmed'])
        self.assertFalse(recipe['approved_in_ui'])
        self.assertEqual(tome_jobs.publication_series(recipe),recipe['reading_series'])
        other=dict(recipe,source='Une autre source')
        self.assertEqual(tome_jobs.publication_series(other),tome_jobs.publication_series(recipe))
        with self.manager.db() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM settings WHERE id=?',('volume-auto-approved:'+self.row['fingerprint'],)).fetchone())

    def test_option_never_bypasses_missing_files_conflicts_or_sparse_mangadex(self):
        for field,value in [('missing',['2']),('conflicts',['1']),('units',[])]:
            old=self.row[field];self.row[field]=value
            self.process().assert_not_called()
            self.row[field]=old
        self.plan['reference']={'name':'MangaDex','id':'partial'}
        self.row['reference']=self.plan['reference']
        self.process().assert_not_called()

    def test_manual_mode_and_incomplete_card_keep_validation_and_target_missing_chapters(self):
        self.settings['assembly']['accept_unconfirmed_edition']=False
        self.process().assert_not_called()
        self.row['missing']=['2'];self.row['units']=self.row['units'][:1]
        self.plan['downloaded_numbers']=['1']
        auto.save(self.manager,self.item,self.plan)
        html=auto.panel(self.manager,self.item,'csrf')
        self.assertIn('mm-tome-missing',html)
        self.assertIn('wanted=2',html)
        self.assertIn('Trouver les 1 chapitres manquants',html)
        self.assertIn('disabled',html)
        self.assertNotIn('Complétude non confirmée',html)

    def test_settings_option_is_explicit_and_does_not_change_other_destinations(self):
        original={'assembly':{'enabled':True,'komga_library':'library','wikipedia':True}}
        saved=assembly_settings.update(original,{'automatic_volumes':'yes','wikipedia':'yes','accept_unconfirmed_edition':'yes'},None)
        self.assertTrue(saved['assembly']['accept_unconfirmed_edition'])
        self.assertEqual(saved['assembly']['komga_library'],'library')

    def test_optional_fractions_setting_is_independent(self):
        import assembly_settings
        saved = assembly_settings.update({'assembly': {'enabled': True}}, {'optional_fractions':'yes'}, None)
        self.assertFalse(saved['assembly']['accept_unconfirmed_edition'])
        with patch.object(assembly_settings, 'providers', side_effect=OSError()):
            html = assembly_settings.panel(saved, 'csrf', None)
        self.assertIn('name="optional_fractions" value="yes" checked', html)
        self.assertFalse(assembly_settings.update(saved, {}, None)['assembly']['optional_fractions'])
    def test_running_tome_is_reported_before_missing_future_chapters(self):
        future={**self.row,'volume':'2','missing':['9'],'chapters':['9'],'units':[]}
        self.plan['volumes'].append(future)
        with patch.object(auto,'prepare',return_value=self.plan),patch.object(self.manager,'download_status',return_value={'queue':[]}),patch.object(auto.tome_jobs,'series_jobs',return_value=[('job',{'volume':self.row['volume']},'indexing',{})]):
            detail=auto.process(self.settings,self.manager,self.item,self.manager.graph)
        self.assertIn('en cours d’assemblage',detail)
        self.assertNotIn('manquants',detail)

    def test_completed_tomes_are_reported_alongside_incomplete_future_tomes(self):
        self.plan['volumes'].append({**self.row,'volume':'2','missing':['9'],'chapters':['9'],'units':[]})
        with patch.object(auto,'prepare',return_value=self.plan),patch.object(self.manager,'download_status',return_value={'queue':[]}),patch.object(auto.tome_jobs,'series_jobs',return_value=[('job',{'volume':self.row['volume']},'done',{})]):
            detail=auto.process(self.settings,self.manager,self.item,self.manager.graph)
        self.assertIn('1 tome(s) disponible(s)',detail)
        self.assertIn('autres tomes incomplets',detail)
