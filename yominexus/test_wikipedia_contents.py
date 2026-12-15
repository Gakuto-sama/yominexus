import json
import time
import unittest
from unittest.mock import patch
import wikipedia_contents as wiki
import test_volume_automation as fixtures
import volume_automation as auto


def header(n):
    return f'<tr><td>{n}</td><td>November 1, 2020 ISBN 978-1-23-456789-0</td></tr>'


class WikipediaContentsTests(unittest.TestCase):
    def english_fixture(self):
        fixture = fixtures.AutomationPrototypeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.manager.settings['ui_language'] = 'en'
        return fixture

    def test_language_switch_uses_distinct_tables_and_cache(self):
        manager = self.english_fixture().manager
        item = {'title':'Series'}
        page = 'Series (manga)'
        html = header(1) + '<tr><td>Liste des chapitres&nbsp;:<ul><li>1. Été</li><li>2. Hiver</li></ul></td></tr>'
        responses = [
            {'query':{'pages':{'1':{'title':page,'pageid':1,'ns':0}}}},
            {'parse':{'sections':[dict(line='Liste des volumes',level='2',index='2')]}},
            {'parse':{'title':page,'pageid':1,'text':{'*':html}}},
            {'query':{'search':[{'title':'List of Series chapters'}]}},
            {'parse':{'title':'List of Series chapters','pageid':1,'text':{'*':header(1)+'<tr><td><ol><li>Summer</li></ol></td></tr>'}}}]
        with patch.object(wiki,'fetch',side_effect=responses) as fetch:
            for lang in ('fr','en','fr'):
                manager.settings['ui_language'] = lang
                rows,ref,_ = wiki.contents(manager,item)
                self.assertEqual(ref['language'],lang)
                self.assertEqual(ref['id'],'wikipedia:fr:1' if lang == 'fr' else 'wikipedia:1')
                self.assertEqual(rows[0]['chapter_titles']['1'],'Été' if lang == 'fr' else 'Summer')
            self.assertEqual(fetch.call_count,5)

    def test_fallback_only_when_preferred_source_unavailable(self):
        manager = self.english_fixture().manager
        for lang,other in [('fr','en'),('en','fr')]:
            manager.settings['ui_language'] = lang
            for error in ('Wikipédia indisponible', 'Table Wikipédia ambiguë'):
                with patch.object(wiki,'localized_contents',side_effect=[([],{},error),([{}],{},'')]) as lookup:
                    wiki.contents(manager,{'title':'Series'})
                    order = [c.args[-1] for c in lookup.call_args_list]
                    self.assertEqual(order,[lang,other] if 'indisponible' in error else [lang])

    def test_no_unrelated_article_or_arbitrary_numbered_list(self):
        page = {'title':'Other (manga)','ns':0,'pageid':1}
        identity = {'links':[{'url':'https://en.wikipedia.org/wiki/Other_(manga)'}]}
        with patch.object(wiki,'fetch',return_value={'query':{'pages':{'1':page}}}):
            self.assertIsNone(wiki.article('Series',identity,'en'))
        with self.assertRaises(ValueError):
            wiki.parse(header(1)+'<tr><td><ul><li>1. Autre liste</li></ul></td></tr>')

    def test_baki_original_alias_and_zero_padded_volumes(self):
        fixture = self.english_fixture()
        page = 'List of Baki the Grappler chapters'
        sections = [dict(level='2', line='<i>Baki the Grappler</i>', index='1'),
                    dict(level='2', line='<i>Baki</i>', index='2')]
        html = header('01') + '<tr><td><ul><li>001. "One"</li></ul></td></tr>'
        html += header('02') + '<tr><td><ul><li>002. "Two"</li></ul></td></tr>'
        search = {'query': {'search': [{'title': page}]}}
        payload = [search, search, {'parse': {'title': page, 'sections': sections}},
                   {'parse': {'title': page, 'pageid': 42, 'text': {'*': html}}}]
        with patch.object(wiki, 'fetch', side_effect=payload) as fetch:
            rows, ref, _ = wiki.contents(fixture.manager, {'title': 'Grappler Baki'})
        self.assertEqual(fetch.call_args.args[0]['section'], '1')
        self.assertEqual(ref['matched_title'], 'Baki the Grappler')
        self.assertEqual([row['volume'] for row in rows], ['1', '2'])

    def test_selects_exact_manga_section_and_keeps_numbered_extras(self):
        fixture = self.english_fixture()
        item = {'title':'Goblin Slayer'}
        page = 'List of Goblin Slayer volumes'
        sections = [dict(level='2', line='Light novels', index='1'),
                    dict(level='3', line='Goblin Slayer', index='2'),
                    dict(level='2', line='Manga', index='3'),
                    dict(level='3', line='<i>Goblin Slayer</i>', index='4', anchor='Goblin_Slayer_2'),
                    dict(level='3', line='Goblin Slayer: Year One', index='5')]
        html = header(1) + '<tr><td><ul><li>"Chapter 1"</li><li>"Chapter 2" + Omake</li></ul></td></tr>'
        html += header(2) + '<tr><td><ul><li>"Chapter 3"</li><li>"Chapter 3.5"</li></ul></td></tr>'
        html += header(3) + '<tr><td><ul><li>"Chapter 4"</li></ul></td></tr>'
        payload = [{'query': {'search': [{'title': page}]}},
                   {'parse': {'title': page, 'pageid': 42, 'sections': sections}},
                   {'parse': {'title': page, 'pageid': 42, 'text': {'*': html}}}]
        with patch.object(wiki, 'fetch', side_effect=payload) as fetch:
            rows, reference, _ = wiki.contents(fixture.manager,item)
        self.assertEqual(fetch.call_args.args[0]['section'], '4')
        self.assertTrue(reference['url'].endswith('#Goblin_Slayer_2'))
        self.assertEqual([r['chapters'] for r in rows], [['1','2'], ['3','3.5'], ['4']])
        self.assertEqual([r['gaps'] for r in rows], [True, False, False])
        with self.assertRaises(ValueError):
            wiki.manga_section(sections, ['An unknown manga'])

    def test_spy_family_title_and_mission_ranges(self):
        self.assertEqual(wiki.canonical('SPY x FAMILY'), wiki.canonical('Spy × Family'))
        self.assertEqual(wiki.canonical('ＨＵＮＴＥＲ Ｘ ＨＵＮＴＥＲ'), wiki.canonical('Hunter × Hunter'))
        html = header(1) + '<tr><td><ul><li>Mission: 1–5</li><li>Short Mission: 1</li></ul></td></tr>'
        html += header(2) + '<tr><td><ul><li>Mission: 6–11</li></ul></td></tr>'
        self.assertEqual([row['chapters'] for row in wiki.parse(html)],
                         [list(map(str, range(1, 6))), list(map(str, range(6, 12)))])

    def test_exact_komga_alias_is_usable_without_mangadex(self):
        fixture = self.english_fixture()
        item={'title':'Titre local'}
        page='List of Official English Title chapters'
        payload=[{'query':{'search':[]}},{'query':{'search':[{'title':page},{'title':'List of Official English Title Spin-off chapters'}]}},
                 {'parse':{'title':page,'pageid':4321,'text':{'*':header(1)+'<tr><td><ul><li>Chapters 1–5</li></ul></td></tr>'}}}]
        with patch.object(wiki,'fetch',side_effect=payload):
            rows,ref,_=wiki.contents(fixture.manager,item,{'alternate_titles':['Official English Title']})
        self.assertEqual(rows[0]['chapters'],['1','2','3','4','5'])
        self.assertEqual(ref['matched_title'],'Official English Title')

    def test_komga_catalogue_title_precedes_external_alias_lookup(self):
        fixture = self.english_fixture()
        item={'title':'SPY x FAMILY'}
        page='List of Spy × Family chapters'
        payload=[{'query':{'search':[]}},{'query':{'search':[{'title':page}]}},
                 {'parse':{'title':page,'pageid':4321,'text':{'*':header(1)+'<tr><td><ul><li>Mission: 1–5</li></ul></td></tr>'}}}]
        with patch.object(wiki,'fetch',side_effect=payload) as fetch, patch('volume_synopsis.aliases') as aliases:
            rows,ref,_=wiki.contents(fixture.manager,item,{'title':'Spy × Family','mangadex':'known-work'})
        self.assertEqual([call.args[0]['srsearch'] for call in fetch.call_args_list[:2]], ['SPY x FAMILY chapters', 'Spy × Family chapters'])
        self.assertEqual(ref['matched_title'],'Spy × Family')
        self.assertEqual(rows[0]['chapters'],['1','2','3','4','5'])
        aliases.assert_not_called()

    def test_explicit_ranges_do_not_invent_numbers_for_unnumbered_bonuses(self):
        html=header(1)+'<tr><td><ul><li>Chapters 1–5</li><li>Bonus chapter (1)</li></ul></td></tr>'
        html+=header(2)+'<tr><td><ul><li>Chapters 6-11</li></ul></td></tr>'
        rows=wiki.parse(html)
        self.assertEqual(rows[0]['chapters'],['1','2','3','4','5'])
        self.assertEqual(rows[1]['chapters'],['6','7','8','9','10','11'])
        self.assertEqual(rows[0]['chapter_titles'],{})

    def test_trailing_special_and_final_do_not_invent_numbers(self):
        for title, kind in [('Special Episode','bonus'),('Final Chapter. "End"','final'),
                            ('Epilogue','epilogue'),('Special Episode of My Life',None)]:
            html = header(1)+'<tr><td><ul><li>Chapters 1-5</li><li>'+title+'</li></ul></td></tr>'
            row = wiki.parse(html)[0]
            self.assertEqual(row.get('extra_kind'),kind)
            self.assertEqual(row['chapters'][-1],'5')

    def test_final_chapter_requires_unique_same_source_and_enabled_policy(self):
        main = dict(manga_id=7)
        end = dict(manga_id=7, name='Chapter 57', unit={'chapter_id':42})
        chosen = {'56':main, '57':end}
        for options, enabled, expected in [([end],True,True),([end,end],True,False),
                                          ([end],False,False),([],True,False)]:
            row = dict(chapters=['56'], volume='11', unnumbered_extra=1, extra_kind='final')
            self.assertEqual(auto.associate_numberless_bonus(
                row, {'57':options}, chosen, {'56'}, enabled), expected)
            self.assertEqual(row['chapters'], ['56','57'] if expected else ['56'])
        end['manga_id'] = 8
        self.assertFalse(auto.associate_numberless_bonus(row, {'57':[end]}, chosen, {'56'}, True))

    def test_reversed_or_oversized_ranges_are_rejected(self):
        for interval in ['8–2','1–999']:
            with self.assertRaises(ValueError):
                wiki.parse(header(1)+'<tr><td><ul><li>Chapters '+interval+'</li></ul></td></tr>')

    def test_foreign_title_uses_only_aliases_of_identified_work(self):
        import volume_synopsis
        fixture = self.english_fixture()
        title="L'Atelier des Sorciers";item={'title':title};page='List of Witch Hat Atelier chapters'
        payload=[{'query':{'search':[]}},{'query':{'search':[{'title':page},{'title':'List of Witch Hat Atelier Kitchen chapters'}]}},
                 {'parse':{'title':page,'pageid':4321,'text':{'*':header(1)+'<tr><td><ul><li>Chapters 1–5</li></ul></td></tr>'}}}]
        with patch.object(volume_synopsis,'aliases',return_value=[title,'Witch Hat Atelier']),patch.object(wiki,'fetch',side_effect=payload) as fetch:
            rows,ref,_=wiki.contents(fixture.manager,item,{'mangadex':'known-work'})
            again=wiki.contents(fixture.manager,item,{'mangadex':'known-work'})
        self.assertEqual(fetch.call_count,3)
        self.assertEqual(ref['matched_title'],'Witch Hat Atelier')
        self.assertEqual(rows[0]['chapters'],['1','2','3','4','5'])
        self.assertEqual(rows,again[0])

    def test_no_alias_lookup_without_identified_work(self):
        import volume_synopsis
        fixture = self.english_fixture()
        with patch.object(wiki,'fetch',return_value={'query':{'search':[]}}),patch.object(volume_synopsis,'aliases') as aliases:
            rows,_,_=wiki.contents(fixture.manager,{'title':'Unknown French name'})
        self.assertEqual(rows,[]);aliases.assert_not_called()

    def test_ordered_lists_and_explicit_numbers_keep_exact_boundaries(self):
        html = header(1)+'<tr><td><ol><li>A</li><li>B</li></ol></td></tr>'
        html += header(2)+'<tr><td><ul><li>003. "C"</li><li>004. "D"</li></ul></td></tr>'
        rows = wiki.parse(html)
        self.assertEqual([r['chapters'] for r in rows],[['1','2'],['3','4']])
        self.assertTrue(all(not r['closed'] for r in rows))

    def test_ambiguous_gap_is_rejected(self):
        with self.assertRaises(ValueError):
            wiki.parse(header(1)+'<tr><td><ol><li>A</li><li value="3">C</li></ol></td></tr>')

    def test_second_edition_is_not_mixed_into_first(self):
        html = header(1)+'<tr><td><ol><li>A</li><li>B</li></ol></td></tr>'
        html += header(2)+'<tr><td><ol start="3"><li>C</li></ol></td></tr>'
        html += header(1)+'<tr><td><ol><li>A</li></ol></td></tr>'
        self.assertEqual(len(wiki.parse(html)),2)

    def test_exact_identity_and_cache_avoid_repeated_calls(self):
        fixture = self.english_fixture()
        title=fixture.item['title']; page='List of '+title+' chapters'
        payload=[{'query':{'search':[{'title':page}]}},{'parse':{'title':page,'pageid':123,'text':{'*':header(1)+'<tr><td><ol><li>A</li></ol></td></tr>'}}}]
        with patch.object(wiki,'fetch',side_effect=payload) as fetch:
            rows,ref,_=wiki.contents(fixture.manager,fixture.item)
            again=wiki.contents(fixture.manager,fixture.item)
        self.assertEqual(fetch.call_count,2)
        self.assertEqual(ref['id'],'wikipedia:123')
        self.assertEqual(rows,again[0])

    def test_outage_preserves_previously_identified_contents(self):
        fixture = self.english_fixture()
        manager,item=fixture.manager,fixture.item
        old=fixture.prepare()
        with patch.object(auto,'inventory',return_value=(fixture.sources,fixture.entries,fixture.chosen,[])),patch.object(auto,'external_contents',side_effect=OSError('offline')):
            plan=auto.prepare(manager,item,force=True)
        self.assertEqual(plan['volumes'][0]['chapters'],old['volumes'][0]['chapters'])
        self.assertIn('conservés',plan['detail'])

    def test_stored_manual_plan_is_recovered_without_auto_approval(self):
        fixture = self.english_fixture()
        manager,item=fixture.manager,fixture.item
        with manager.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS volume_plans(series TEXT,volume TEXT,chapters TEXT,references_text TEXT)')
            db.execute('INSERT INTO volume_plans VALUES(?,?,?,?)',(item['title'],'1','["1","2"]','Référence vérifiée manuellement'))
        rows,ref,_=auto.registered_contents(manager,item)
        self.assertEqual(rows[0]['chapters'],['1','2'])
        self.assertFalse(rows[0]['closed'])
        self.assertEqual(ref['name'],'Sommaires enregistrés')
