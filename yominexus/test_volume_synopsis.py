import json
import sqlite3
import tempfile
import unittest
from xml.etree import ElementTree
from pathlib import Path
from unittest.mock import Mock, patch
import volume_synopsis as synopsis
import tome_description
import assembly_settings


class VolumeSynopsisTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.cache=tome_description.Cache(lambda:sqlite3.connect(str(Path(self.tmp.name)/'cache.sqlite')))
        with self.cache.db() as db:db.execute('CREATE TABLE settings(id TEXT PRIMARY KEY,payload TEXT NOT NULL)')
        self.identity={'titles':['Blue Lock'],'volume':2,'authors':['Muneyuki Kaneshiro'],'isbns':[]}

    def test_native_volume_uses_matching_edition_before_wikipedia(self):
        manager = Mock(settings={'assembly': {'wikipedia': True}})
        archive = Mock()
        archive.infolist.return_value = [Mock(filename='page.jpg', **{'is_dir.return_value': False})] * 100
        metadata = ElementTree.fromstring(
            '<ComicInfo><Title>Chapitre 1</Title><Format>Volume</Format><GTIN>9789578531734</GTIN></ComicInfo>')
        edition = {'title': 'Alias Vol. 4', 'isbn_13': ['9789578531734'], 'publishers': ['Éditeur']}
        with patch('volume_automation.catalog_identity', return_value={'title': 'Alias'}), \
                patch.object(synopsis, 'fetch', return_value=edition), patch('wikipedia_contents.contents') as wiki:
            self.assertEqual(synopsis.identify_archive_volume(manager, {'title': 'Série'}, archive, metadata), 4)
            wiki.assert_not_called()
            metadata.find('Format').text = ''
            self.assertIsNone(synopsis.identify_archive_volume(manager, {'title': 'Série'}, archive, metadata))
            edition['number_of_pages'] = 100
            self.assertEqual(synopsis.identify_archive_volume(manager, {'title': 'Série'}, archive, metadata), 4)
            metadata.find('Format').text = 'Chapter'
            self.assertIsNone(synopsis.identify_archive_volume(manager, {'title': 'Série'}, archive, metadata))

    def test_native_volume_requires_exact_wikipedia_contents(self):
        manager = Mock(settings={'assembly': {'wikipedia': True}})
        archive = Mock()
        archive.infolist.return_value = [Mock(filename='page.jpg', **{'is_dir.return_value': False})] * 100
        metadata = ElementTree.fromstring(
            '<ComicInfo><Title>Chapitre 1</Title><Pages><Page Image="0" Bookmark="Chapitre 5"/>'
            '<Page Image="42" Bookmark="Chapitre 6"/></Pages></ComicInfo>')
        result = [{'volume': '2', 'chapters': ['5', '6']}]
        with patch('volume_automation.catalog_identity', return_value={}), \
                patch('wikipedia_contents.contents', return_value=(result, {}, '')):
            self.assertEqual(synopsis.identify_archive_volume(manager, {'title': 'Série'}, archive, metadata), 2)
            result[0]['chapters'].append('7')
            self.assertIsNone(synopsis.identify_archive_volume(manager, {'title': 'Série'}, archive, metadata))

    def test_exact_volume_matching_rejects_spinoffs_ranges_and_series(self):
        for title in ['Blue Lock T02','Blue Lock, Vol. 2','Blue Lock 2','Blue Lock (2)']:
            self.assertTrue(synopsis.matches(title,self.identity),title)
        for title in ['Blue Lock','Blue Lock Vol. 12','Blue Lock Episode Nagi Vol. 2','Blue Lock Omnibus 2','Blue Lock Vol. 2-3','Blue Lock Light Novel 2']:
            self.assertFalse(synopsis.matches(title,self.identity),title)
        self.assertFalse(synopsis.matches('Blue Lock Vol. 2',self.identity,['Un autre auteur']))
        self.assertTrue(synopsis.matches('Blue Lock Vol. 2',self.identity,['Kaneshiro Muneyuki']))

    def test_french_beats_english_regardless_of_provider_order(self):
        rows=[{'summary':'An English synopsis','language':'en','source':'Komga'}, {'summary':'Résumé français','language':'fr','source':'Open Library'}]
        self.assertEqual(synopsis.choose(rows)['language'],'fr')

    def test_fallback_is_english_then_explicit_romaji_then_japanese(self):
        rows=[{'summary':'日本語','language':'ja'},{'summary':'Romanized text','language':'ja-Latn'},{'summary':'English','language':'en'}]
        self.assertEqual(synopsis.choose(rows)['language'],'en')
        self.assertEqual(synopsis.choose(rows[:2])['language'],'ja-Latn')
        self.assertEqual(synopsis.choose(rows[:1])['language'],'ja')

    def test_language_classification_does_not_invent_romaji(self):
        self.assertEqual(synopsis.language('Ce jeune héros est dans une équipe avec ses amis pour la compétition.'),'fr')
        self.assertEqual(synopsis.language('The hero and his friends are in danger when their rival arrives.'),'en')
        self.assertEqual(synopsis.language('少年たちはサッカーを始める。'),'ja')
        self.assertEqual(synopsis.language('Shonen wa tabi ni deru.'),'und')
        self.assertEqual(synopsis.language('Shonen wa tabi ni deru.','ja-Latn'),'ja-Latn')
        self.assertEqual(synopsis.language('這是一個故事','zh'),'zh')
        self.assertEqual(synopsis.language('Le héros フリーレン est dans une équipe avec ses amis pour la compétition.'),'fr')
        self.assertEqual(synopsis.language('The hero and his friends are in danger when their rival arrives.','jpn'),'en')

    def test_repeated_series_synopsis_is_not_a_volume_candidate(self):
        row={'summary':'Résumé de série.','language':'fr'}
        self.assertEqual(synopsis.choose([row],['<p>Résumé de série.</p>']),{})

    def test_google_checks_work_number_author_and_language(self):
        items=[{'id':'correct','volumeInfo':{'title':'Blue Lock Vol. 2','authors':['Kaneshiro Muneyuki'],'language':'fr','description':'Une aventure propre au tome avec ses héros et leur équipe.'}},
               {'id':'wrong','volumeInfo':{'title':'Blue Lock Vol. 12','language':'fr','description':'Un résumé du mauvais tome qui ne doit pas être repris.'}}]
        with patch.object(synopsis,'fetch',return_value={'items':items}):rows=synopsis.google(self.cache,self.identity,'private-key')
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['language'],'fr')
        self.assertNotIn('private-key',json.dumps(rows))

    def test_google_without_key_never_makes_a_request(self):
        with patch.object(synopsis,'fetch') as fetch:self.assertEqual(synopsis.google(self.cache,self.identity,''),[])
        fetch.assert_not_called()

    def test_google_normalizes_apostrophes_and_tries_identified_aliases(self):
        from urllib.parse import urlsplit,parse_qs
        identity={'titles':['Boy’s Abyss','Shounen no Abyss'],'volume':1,'authors':[],'isbns':[]}
        french={'id':'french','volumeInfo':{'title':"Boy's Abyss - Tome 1",'language':'fr','description':'Le héros est dans une équipe avec ses amis pour la compétition.'}}
        with patch.object(synopsis,'fetch',side_effect=[{'items':[]},{'items':[french]}]) as fetch:
            rows=synopsis.google(self.cache,identity,'private')
        queries=[parse_qs(urlsplit(call.args[1]).query)['q'][0] for call in fetch.call_args_list]
        self.assertIn("Boy's Abyss",queries[0]);self.assertIn('Shounen no Abyss',queries[1])
        self.assertEqual(rows[0]['language'],'fr')

    def test_openlibrary_series_wide_work_is_never_used(self):
        with patch.object(synopsis,'fetch',side_effect=[{'docs':[{'title':'Blue Lock Vol. 2','key':'/works/OL1W'}]}, {'title':'Blue Lock','description':'A generic series synopsis with the characters and the world.'}]):
            self.assertEqual(synopsis.openlibrary(self.cache,self.identity),[])

    def test_openlibrary_edition_french_beats_work_english(self):
        responses=[{'docs':[{'title':'Blue Lock Vol. 2','key':'/works/OL1W'}]},
                   {'title':'Blue Lock Vol. 2','description':'The hero and his friends are in danger when their rival arrives.'},
                   {'entries':[{'title':'Blue Lock T02','key':'/books/OL2M','languages':[{'key':'/languages/fre'}], 'description':'Le héros est dans une équipe avec ses amis pour la compétition.'}]}]
        with patch.object(synopsis,'fetch',side_effect=responses):rows=synopsis.openlibrary(self.cache,self.identity)
        self.assertEqual(synopsis.choose(rows)['language'],'fr')

    def test_missing_google_key_still_uses_openlibrary(self):
        recipe={'title':'Series','volume':'2'};result={}
        row={'summary':'A synopsis of this volume and its characters.','language':'en','source':'Open Library'}
        with patch.object(synopsis,'openlibrary',return_value=[row]) as ol,patch.object(synopsis,'google') as google:
            selected=synopsis.lookup({},self.cache,recipe,result,{},'',{}, {})
        self.assertEqual(selected,row);ol.assert_called_once();google.assert_not_called()
        self.assertEqual(result['description_lookup_status']['google_books'],'key_required')

    def test_api_failure_preserves_existing_wikipedia_and_tries_next_source(self):
        recipe={'title':'Series','volume':'2'};result={}
        wiki={'summary':'The hero and his friends are in danger when their rival arrives.'}
        with patch.object(synopsis,'google',side_effect=OSError()),patch.object(synopsis,'openlibrary',return_value=[]):
            selected=synopsis.lookup({'tome_summaries':{'google_books_key':'private'}},self.cache,recipe,result,{},'',wiki,{'url':'https://en.wikipedia.org/wiki/Test'})
        self.assertEqual(selected['source'],'Wikipédia')
        self.assertEqual(result['description_lookup_status']['google_books'],'unavailable')

    def test_french_existing_summary_avoids_external_requests(self):
        with patch.object(synopsis,'openlibrary') as ol,patch.object(synopsis,'google') as google:
            row=synopsis.lookup({},self.cache,{'title':'Series','volume':'2'},{},{},'Ce héros est dans une équipe avec ses amis pour la compétition.',{}, {})
        self.assertEqual(row['language'],'fr');ol.assert_not_called();google.assert_not_called()

    def test_settings_preserve_destinations_and_never_render_key(self):
        settings={'assembly':{'enabled':True,'komga_library':'target'},'tome_summaries':{'google_books_key':'PRIVATE_KEY_THAT_MUST_STAY_SECRET'}}
        saved=assembly_settings.update(settings,{'action':'tome_summary_sources','enabled':'yes','open_library':'yes'},None)
        self.assertEqual(saved['assembly'],settings['assembly'])
        self.assertEqual(saved['tome_summaries']['google_books_key'],settings['tome_summaries']['google_books_key'])
        with patch.object(assembly_settings,'providers',side_effect=OSError()):html=assembly_settings.panel(saved,'csrf',None)
        self.assertNotIn('PRIVATE_KEY',html);self.assertIn('clé configurée',html)
        saved=assembly_settings.update(saved,{'action':'tome_summary_sources','clear_google_books_key':'yes'},None)
        self.assertEqual(saved['tome_summaries']['google_books_key'],'')

    def test_fresh_http_cache_does_not_touch_network(self):
        url='https://openlibrary.org/works/OL1W.json'
        import hashlib,time
        synopsis.store(self.cache,'synopsis-http:'+hashlib.sha256(url.encode()).hexdigest(),{'checked':time.time(),'data':{'title':'Cached'}})
        with patch.object(synopsis,'build_opener') as opener:self.assertEqual(synopsis.fetch(self.cache,url),{'title':'Cached'})
        opener.assert_not_called()

    def test_redirect_rejects_unexpected_host_before_following(self):
        from urllib.request import Request
        with self.assertRaises(ValueError):
            synopsis.Redirect().redirect_request(Request('https://www.googleapis.com/books?key=private'),None,302,'',{},'https://example.test/steal')

    def test_untrusted_attribution_is_escaped(self):
        html=tome_description.presentation('Source du résumé : Google Books — javascript:alert(1)')
        self.assertNotIn('href=',html)

    def test_aliases_require_the_existing_identified_work(self):
        identifier='12345678-1234-1234-1234-123456789012'
        manga={'data':{'id':identifier,'attributes':{'title':{'en':"Frieren: Beyond Journey's End"},'altTitles':[{'en':'Frieren'},{'ja':'葬送のフリーレン'}]}}}
        with patch.object(synopsis,'fetch',return_value=manga):
            titles=synopsis.aliases(self.cache,{'provider_id':identifier},['Frieren'])
            self.assertIn('葬送のフリーレン',titles)
            self.assertEqual(synopsis.aliases(self.cache,{'provider_id':identifier},['Another series']),['Another series'])
        identity={'titles':titles,'volume':2,'authors':[]}
        self.assertTrue(synopsis.matches("Frieren: Beyond Journey's End, Vol. 2",identity))
        self.assertTrue(synopsis.matches('葬送のフリーレン 2巻',identity))

    def test_english_alias_precedes_unrelated_languages_in_bounded_lookup(self):
        identifier='12345678-1234-1234-1234-123456789012'
        rows=[{'ja':'日本語'},{'ko':'한국어'},{'fr':"L'Atelier des Sorciers"},{'pl':'Atelier'},{'en':'Witch Hat Atelier'}]
        manga={'data':{'id':identifier,'attributes':{'title':{'ja-ro':'Tongari Boushi no Atelier'},'altTitles':rows}}}
        with patch.object(synopsis,'fetch',return_value=manga):
            titles=synopsis.aliases(self.cache,{'provider_id':identifier},["L'Atelier des Sorciers"])
        self.assertEqual(titles[1],'Witch Hat Atelier')
