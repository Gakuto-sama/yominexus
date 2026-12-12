import unittest
from unittest.mock import Mock,patch
import tome_description as desc
import wikipedia_contents as wiki


class TomeDescriptionTests(unittest.TestCase):
    def setUp(self):
        self.recipe={'title':'Series','volume':'2','manga_id':7,'chapters':['5','6']}
        self.result={'chapters':[{'label':'5','startPage':1},{'label':'6','startPage':20}],'metadata_summary':'Résumé général'}

    def test_book_synopsis_wins_and_toc_has_french_titles_and_pages(self):
        text=desc.compose(self.recipe,self.result,'Résumé propre au tome',{'summary':'Wikipedia narrative'},{'url':'https://en.wikipedia.org/wiki/Test'},{'5':'Le départ'})
        self.assertIn('Résumé propre au tome',text)
        self.assertNotIn('Wikipedia narrative',text)
        self.assertIn('Chapitre 5 — Le départ',text)
        self.assertNotIn('page 1',text)

    def test_wiki_synopsis_has_language_and_attribution(self):
        text=desc.compose(self.recipe,self.result,wiki={'summary':'A volume-specific synopsis.'},reference={'url':'https://en.wikipedia.org/wiki/Test'})
        self.assertIn('Résumé\n',text)
        self.assertIn('CC BY-SA 4.0',text)
        self.assertNotIn('Résumé général',text)

    def test_compact_contents_are_a_safe_list_in_jellyfin(self):
        text=desc.compose(self.recipe,self.result,wiki={'chapter_titles':{'5':'<Départ>'}},reference={'url':'https://example.test'})
        html=desc.presentation(text)
        self.assertIn('<ul><li>Chapitre 5 — &lt;Départ&gt;</li><li>Chapitre 6</li></ul>',html)
        for unwanted in ['assemblés','titre anglais','page 1','Référence du sommaire']:
            self.assertNotIn(unwanted,html)

    def test_publisher_matches_exact_work_volume_and_language(self):
        import publisher_summary,json
        data={'@graph':[{'@type':'Book','name':'Blue Lock T02','inLanguage':'fr','description':'Résumé spécifique au deuxième tome.'}]}
        html='<script type="application/ld+json">'+json.dumps(data)+'</script>'
        self.assertTrue(publisher_summary.parse(html,'Blue Lock','2'))
        self.assertFalse(publisher_summary.parse(html,'Blue Lock','3'))
        self.assertFalse(publisher_summary.parse(html,'Blue Lock - Episode Nagi','2'))

    def test_personal_overview_and_locks_are_preserved(self):
        for item in [{'Overview':'Mon résumé personnel'},{'Overview':'Résumé général','LockedFields':['Overview']}]:
            self.assertEqual(desc.jellyfin_overview(item,self.recipe,self.result,'Chapitre 5'),item['Overview'])

    def test_legacy_series_overview_is_replaced_and_repeat_is_idempotent(self):
        self.result['tome_description']='Tome 2\n\nSommaire\nChapitre 5 — Le départ'
        item={'Overview':'Résumé général\n\nSommaire\nChapitre 5'}
        text=desc.jellyfin_overview(item,self.recipe,self.result,'Chapitre 5')
        self.assertEqual(text,desc.presentation(self.result['tome_description']))
        item.update(Overview=text,LockedFields=['Overview'])
        self.assertEqual(desc.jellyfin_overview(item,self.recipe,self.result,'Chapitre 5'),text)

    def test_source_names_are_cleaned_without_inventing_titles(self):
        self.assertEqual(desc.chapter_title('Chapitre 86 - Vol.9 Ch.86 - Fierté'),'Fierté')
        self.assertEqual(desc.chapter_title('Chapitre 1 Ch.1'),'')

    def test_translated_source_series_summary_is_not_mistaken_for_personal_overview(self):
        self.result['description_series_summaries']=['Résumé général français']
        self.result['tome_description']='Résumé propre au tome et sommaire'
        item={'Overview':'Résumé général français\n\nSommaire\nChapitre 5'}
        self.assertEqual(desc.jellyfin_overview(item,self.recipe,self.result,'Chapitre 5'),desc.presentation(self.result['tome_description']))
        item={'Overview':'Résumé général français\nMa note personnelle'}
        self.assertEqual(desc.jellyfin_overview(item,self.recipe,self.result,'Chapitre 5'),item['Overview'])

    def test_wikipedia_parser_retains_volume_synopsis_and_chapter_titles(self):
        html='<tr><td>1 November 1, 2020 ISBN 978-1-23-456789-0</td></tr><tr><td><ol><li>The Beginning (始まり)</li></ol><p>'+('A volume-specific synopsis. '*5)+'</p></td></tr>'
        rows=wiki.parse(html)
        self.assertEqual(rows[0]['chapter_titles']['1'],'The Beginning')
        self.assertIn('volume-specific',rows[0]['summary'])

    def test_wikipedia_plain_summary_row_stays_bound_to_previous_volume(self):
        synopsis='An explicitly described event in this volume, with characters and their journey. '*5
        html='<tr><td>1 November 1, 2020 ISBN 978-1-23-456789-0</td></tr><tr><td><ol><li>The Beginning</li></ol></td></tr><tr><td>'+synopsis+'</td></tr>'
        self.assertIn('explicitly described',wiki.parse(html)[0]['summary'])

    def test_locked_komga_book_is_not_overwritten(self):
        book={'metadata':{'summary':'Description personnelle','summaryLock':True}}
        request=Mock()
        with patch.object(desc,'wiki_volume',return_value=({},{})),patch.object(desc,'local_titles',return_value={}):
            desc.enrich_komga({},None,None,request,self.recipe,self.result,book)
        request.assert_not_called()

    def test_wikipedia_summary_requires_exact_volume_contents(self):
        rows=[{'volume':'2','chapters':['5','6','7'],'summary':'Wrong edition'}]
        with patch.object(wiki,'contents',return_value=(rows,{'name':'Wikipédia'},'')):
            self.assertEqual(desc.wiki_volume({'assembly':{'wikipedia':True}},None,self.recipe)[0],{})
