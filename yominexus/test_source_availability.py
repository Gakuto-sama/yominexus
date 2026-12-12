"""A provider with zero chapters is different from a failed provider."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
import app
import i18n
import requests_manager
import series_ui
import test_requests_manager as fixtures


class SourceAvailabilityTests(unittest.TestCase):
    def test_graph_classifies_only_explicit_empty_chapters(self):
        with patch.object(app,'request',return_value={'errors':[{'message':'Exception while fetching data (/fetchChapters) : No chapters found'}]}):
            with self.assertRaises(requests_manager.NoChaptersAvailable):
                app.graph({},'mutation{fetchChapters(input:{mangaId:1}){chapters{id}}}')
        for error in ('Connection timed out','HTTP 503','Cloudflare challenge'):
            with self.subTest(error=error),patch.object(app,'request',return_value={'errors':[{'message':error}]}):
                with self.assertRaises(ValueError) as raised:
                    app.graph({},'mutation{fetchChapters(input:{mangaId:1}){chapters{id}}}')
                self.assertNotIsInstance(raised.exception,requests_manager.NoChaptersAvailable)

    def test_inspection_exposes_empty_chapters_without_hiding_network_errors(self):
        fixture=fixtures.WorkflowTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        manager=fixture.manager
        with patch.object(manager,'local_chapters',return_value=[]),patch.object(manager,'chapters',side_effect=requests_manager.NoChaptersAvailable()):
            result=manager.inspect(7,local=True)
        self.assertEqual(result['chapters'],[])
        self.assertEqual(fixture.enqueues,[])
        with i18n.using('en'),patch.object(manager,'chapters',side_effect=OSError('timeout')):
            with self.assertRaisesRegex(ValueError,'Chapters could not be loaded'):
                manager.inspect(7)

    def test_empty_source_page_offers_alternative_instead_of_download_form(self):
        manager=Mock()
        manager.inspect.return_value={'id':3786,'title':'BLAME!','source':'MangaDex','language':'en','chapters':[]}
        with i18n.using('en'),patch.object(app,'requests_manager',return_value=manager):
            html=app.admin_search_panel({'requests':True,'ui_language':'en'},{'manga':'3786','query':'blame'})
        self.assertIn('BLAME!',html)
        self.assertIn('has no chapters in the selected language',html)
        self.assertIn('Choose another source',html)
        self.assertIn('/admin/search?query=blame',html)
        self.assertNotIn('name="chapter_id"',html)
        self.assertNotIn('Action impossible',html)

    def test_general_english_sources_are_in_the_first_search_group(self):
        sources=[{'name':name,'id':name,'lang':'en'} for name in ['Niche','MANGA Plus by SHUEISHA','MangaFire','MangaDex','MangaPill','Weeb Central']]
        with i18n.using('en'):
            groups=app.source_groups(sources)
        self.assertEqual([s['name'] for s in groups[0]],['Weeb Central','MangaPill','MangaDex','MangaFire'])
        with i18n.using('en'),patch.object(app,'search_sources',return_value=[]),patch.object(app,'grouped_results',return_value=([],1,0)):
            html=app.admin_search_panel({'requests':True},{'query':'blame'})
        self.assertIn('Other sources',html)
        self.assertNotIn('Autres sources',html)

    def test_queue_and_view_controls_render_in_english(self):
        fixture=fixtures.WorkflowTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        with i18n.using('en'):
            queue=app.download_queue_panel({'nativeQueue':{'total':0,'state':'STOPPED','errors':0,'other':[]}})
            views=series_ui.collection(fixture.settings,fixture.manager,'csrf',{})
        for label in ('Pause','Resume','Retry failed downloads','Refresh','Queue empty'):
            self.assertIn(label,queue)
        for label in ('Cards','Covers','Compact grid','List'):
            self.assertIn('>'+label+'</a>',views)
        for untranslated in ('Actualiser','Breaking','Relaunching errors','Jaquettes','Grille compacte'):
            self.assertNotIn(untranslated,queue+views)

    def test_catalogue_has_no_duplicate_keys(self):
        pairs=json.loads((Path(__file__).parent/'locales/en.json').read_text(encoding='utf-8'),object_pairs_hook=list)
        keys=[key for key,_ in pairs]
        self.assertEqual(len(keys),len(set(keys)))


if __name__=='__main__':unittest.main()
