import json
import os
import time
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile
import volume_automation as auto
import test_requests_manager as fixtures


class AutomationPrototypeTests(unittest.TestCase):
    def test_long_unit_is_flagged_for_review_without_classifying_it_as_volume(self):
        root = Path(self.fixture.temp.name) / 'unit-review'
        folder = root / 'source'
        folder.mkdir(parents=True)
        for name, count in [('chapter.cbz', 40), ('ambiguous.cbz', 195)]:
            with zipfile.ZipFile(folder / name, 'w') as archive:
                for n in range(count):
                    archive.writestr(f'{n:04}.png', b'image')
        with patch.dict(os.environ, {'MANGA_ASSEMBLY_SOURCES': str(root)}):
            review = auto.chapter_unit_review([dict(folder='source', file='chapter.cbz'), dict(folder='source', file='ambiguous.cbz')])
        self.assertEqual(len(review), 1)
        self.assertEqual(review[0]['pages'], 195)
        self.assertNotIn('volume', review[0])

    def test_approved_contents_do_not_override_uncertain_unit_type(self):
        plan = self.prepare()
        plan['volumes'][0].update(approved=True, unit_review=[{'file':'1.cbz','pages':195,'reason':'Nature à vérifier'}])
        with patch.object(auto, 'prepare', return_value=plan), \
                patch.object(self.manager, 'download_status', return_value={'queue': []}), \
                patch.object(auto.tome_jobs, 'series_jobs', return_value=[]), \
                patch.object(auto.tome_jobs, 'enqueue') as enqueue:
            detail = auto.process({'assembly': {'enabled': True}}, self.manager, self.item, self.manager.graph)
        self.assertIn('nature des unités', detail)
        enqueue.assert_not_called()

    def test_unselected_volume_zero_does_not_trigger_chapter_plan(self):
        entries = {'0':[dict(chapter_id=999, number='0', hint=None, manga_id=7)]}
        with patch.object(auto, 'inventory', return_value=(self.sources, entries, {}, [])), \
                patch.object(auto, 'native_volumes', return_value=[1]), \
                patch.object(auto, 'external_contents') as external:
            plan = auto.prepare(self.manager, self.item, force=True)
        self.assertEqual(plan['volumes'], [])
        self.assertEqual(plan['native_volumes'], ['1'])
        external.assert_not_called()

    def test_complete_volume_review_is_not_hidden_by_other_missing_volumes(self):
        plan = self.prepare()
        plan['volumes'].append(dict(plan['volumes'][0], volume='2', missing=['3']))
        with patch.object(auto, 'prepare', return_value=plan), \
                patch.object(self.manager, 'download_status', return_value={'queue': []}), \
                patch.object(auto.tome_jobs, 'series_jobs', return_value=[]), \
                patch.object(auto.tome_jobs, 'enqueue') as enqueue:
            detail = auto.process({'assembly': {'enabled': True}}, self.manager, self.item, self.manager.graph)
        self.assertIn('Tome(s) 1', detail)
        self.assertIn('validation manuelle', detail)
        enqueue.assert_not_called()

    def test_differing_closed_source_contents_are_preserved_and_blocked(self):
        self.entries = {str(n): [dict(number=str(n), hint='1' if n<=4 else '2', manga_id=7)] for n in range(1,6)}
        with patch.dict(self.manager.settings, {'assembly': {'wikipedia': True}}), \
                patch('wikipedia_contents.contents', return_value=([], {}, '')):
            plan = self.prepare()
        row = plan['volumes'][0]
        self.assertEqual(row['content_alternatives'][0]['chapters'], ['1','2','3','4'])
        self.assertTrue(row['conflicts'])
        self.assertEqual(plan['source_rows'][0]['chapters'], ['1','2','3','4'])

    def test_numberless_bonus_requires_explicit_same_edition_and_unique_archive(self):
        base = {'volume':'1', 'chapters':['4'], 'gaps':True, 'unnumbered_extra':1}
        principal = {'manga_id':7}
        bonus = {'manga_id':7, 'name':'Chapitre 4.5 Ch.4.5', 'unit':{'file':'extra.cbz'}}
        chosen = {'4':principal, '4.5':bonus}
        entries = {'4.5':[bonus]}
        self.assertFalse(auto.associate_numberless_bonus(dict(base), entries, chosen, {'4'}))
        inferred = dict(base)
        self.assertTrue(auto.associate_numberless_bonus(inferred, entries, chosen, {'4'}, allow_inference=True))
        self.assertEqual(inferred['inferred_bonus'], '4.5')
        self.assertFalse(auto.associate_numberless_bonus(dict(base), {'4.5':[bonus], '4.7':[bonus]},
                                                         chosen, {'4'}, allow_inference=True))
        self.assertFalse(auto.associate_numberless_bonus(dict(base), {}, chosen, {'4'}, allow_inference=True))
        bonus['name'] = 'Bonus du tome 1'
        self.assertFalse(auto.associate_numberless_bonus(dict(base), entries, chosen, {'4','4.5'}))
        self.assertFalse(auto.associate_numberless_bonus(dict(base), {'4.5':[bonus, dict(bonus, unit=None)]}, chosen, {'4'}))
        self.assertFalse(auto.associate_numberless_bonus(dict(base), entries, {'4':{'manga_id':8}, '4.5':bonus}, {'4'}))
        row = dict(base)
        self.assertTrue(auto.associate_numberless_bonus(row, entries, chosen, {'4'}))
        self.assertEqual(row['chapters'], ['4','4.5'])
        self.assertFalse(row['gaps'])

    def setUp(self):
        self.fixture = fixtures.WorkflowTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.manager = self.fixture.manager
        self.group = self.fixture.create()['requestId']
        with self.manager.db() as db:
            db.execute("UPDATE mm_requests SET approval='manual',state='downloaded' WHERE id=?", (self.group,))
        self.item = self.manager.accessible(self.group, self.fixture.admin)
        self.sources = [dict(manga_id=7, request_id=self.group, name='Source A', language='fr', edition='Français', present=2, known=2),
                        dict(manga_id=8, request_id=2, name='Source B', language='fr', edition='Français', present=2, known=2)]
        self.chosen = {str(n): {'unit': dict(number=str(n), manga_id=7 if n==1 else 8, chapter_id=n, source='Source A' if n==1 else 'Source B', folder='a' if n==1 else 'b', file=f'{n}.cbz')} for n in (1, 2)}
        self.entries = {n: [dict(number=n, hint=None, manga_id=e['unit']['manga_id'])] for n, e in self.chosen.items()}
        self.reference = dict(id='5d1fc77e-706a-4fc5-bea8-486c9be0145d', url='https://mangadex.org/title/5d1fc77e-706a-4fc5-bea8-486c9be0145d')

    def prepare(self):
        rows = [dict(volume='1', chapters=['1','2'], origin='reference', closed=False, conflicts=[], gaps=False)]
        with patch.object(auto, 'inventory', return_value=(self.sources, self.entries, self.chosen, [])), patch.object(auto, 'external_contents', return_value=(rows, self.reference, '')):
            return auto.prepare(self.manager, self.item, force=True)

    def test_manual_fraction_exception_is_scoped_and_rechecked(self):
        self.reference['name'] = 'MangaDex'
        plan = self.prepare()
        row = plan['volumes'][0]
        row.update(chapters=['1','2','2.1','2.2'], missing=['2.1','2.2'], unassigned_extras=['1.5'])
        token, kept = auto.edition_option(plan, row)
        self.assertEqual(kept, ['1','2'])
        for change in (dict(missing=['2']), dict(conflicts=['x']), dict(unit_review=['x']), dict(unassigned_extras=['3'])):
            self.assertIsNone(auto.edition_option(plan, dict(row, **change)))
        self.assertIsNone(auto.edition_option(dict(plan, downloaded_numbers=['2.1']), row))
        with patch.object(auto, 'prepare', return_value=plan):
            with self.assertRaises(ValueError):
                auto.approve(self.manager, self.item, token, None)
            row['unassigned_extras'] = []
            with self.assertRaises(ValueError):
                auto.approve(self.manager, self.item, token, 'yes')
            row['unassigned_extras'] = ['1.5']
            auto.approve(self.manager, self.item, token, 'yes')
        saved = auto.validated_contents(self.manager, self.item, self.sources, {})
        self.assertEqual(saved['1']['chapters'], kept)
        self.assertEqual(saved['1']['reference']['omitted_fractions'], ['2.1','2.2'])
    def test_special_not_downloaded_is_optional_but_broken_files_are_not(self):
        for n in ('44.5', '44,5'):
            self.assertEqual(auto.label(n), '44.5')
            self.assertTrue(auto.unavailable_fraction(n, {}, {}))
            self.assertTrue(auto.unavailable_fraction(n, {n:[dict(downloaded=False)]}, {}))
            self.assertFalse(auto.unavailable_fraction(n, {n:[dict(downloaded=True)]}, {}))
            self.assertFalse(auto.unavailable_fraction(n, {}, {n: {}}))
        self.assertFalse(auto.unavailable_fraction('44', {}, {}))
    def test_decimal_layout_in_both_directions(self):
        ref = dict(self.reference, name='MangaDex', origin='catalogue')
        self.manager.settings.setdefault('assembly', {})['optional_fractions'] = True
        self.chosen['2']['unit'].update(source='Source A', manga_id=7)
        self.chosen['2']['manga_id'] = 7
        self.chosen['1']['manga_id'] = 7
        for listed, present in [(True, False), (True, True), (False, True)]:
            chapters = ['1','2'] + (['2.5'] if listed else [])
            rows = [dict(volume=str(i), chapters=c, origin='reference', closed=False, conflicts=[], gaps=False)
                    for i,c in enumerate([chapters, ['3','4']], 1)]
            if present:
                self.chosen['2.5'] = dict(hint=None, manga_id=7, unit=dict(self.chosen['1']['unit'], number='2.5'))
                self.entries['2.5'] = [self.chosen['2.5']]
            with patch.object(auto, 'read', return_value={}), patch.object(auto, 'inventory', return_value=(self.sources,self.entries,self.chosen,[])), patch.object(auto, 'external_contents', return_value=(rows,ref,'')):
                plan = auto.prepare(self.manager, self.item, force=True)
            row = plan['volumes'][0]
            self.assertTrue(auto.accepts_unconfirmed_edition(self.manager.settings, plan, row), row)
            self.assertEqual(row['chapters'], ['1','2','2.5'] if present else ['1','2'])
            self.assertEqual(row.get('included_extras', []), ['2.5'] if not listed else [])
        self.assertIsNone(auto.decimal_layout(dict(rows[0], chapters=['1','2','2.5']), rows, ref, self.entries, {}))
    def test_external_reference_requires_manual_validation_then_keeps_both_sources(self):
        plan = self.prepare()
        row = plan['volumes'][0]
        self.assertFalse(row['auto_ready'])
        settings = {'assembly': {'enabled': True}}
        with patch.object(self.manager, 'download_status', return_value={'queue': []}), patch.object(auto.tome_jobs, 'series_jobs', return_value=[]), patch.object(auto.tome_jobs, 'enqueue') as enqueue:
            detail = auto.process(settings, self.manager, self.item, self.manager.graph)
            self.assertIn('validation manuelle', detail)
            enqueue.assert_not_called()
            with patch.object(auto, 'prepare', return_value=plan):
                auto.approve(self.manager, self.item, row['fingerprint'], 'yes')
            auto.process(settings, self.manager, self.item, self.manager.graph)
        recipe = enqueue.call_args.kwargs['approved_recipe']
        self.assertEqual([u['manga_id'] for u in recipe['source_units']], [7, 8])
        self.assertEqual(recipe['chapters'], ['1', '2'])
        self.assertEqual(recipe['missing_chapters'], [])

    def test_missing_archive_or_conflicting_number_is_never_enqueued(self):
        for conflict in (False, True):
            with self.subTest(conflict=conflict):
                plan = self.prepare()
                row = plan['volumes'][0]
                row['auto_ready'] = True
                row['missing'] = [] if conflict else ['2']
                row['conflicts'] = ['1'] if conflict else []
                auto.save(self.manager, self.item, plan)
                with patch.object(self.manager, 'download_status', return_value={'queue': []}), patch.object(auto.tome_jobs, 'series_jobs', return_value=[]), patch.object(auto.tome_jobs, 'enqueue') as enqueue:
                    auto.process({}, self.manager, self.item, self.manager.graph)
                enqueue.assert_not_called()

    def test_validated_multisource_recipe_passes_real_archive_checks_and_deduplicates(self):
        import volume_builder
        root = Path(self.fixture.temp.name) / 'archives'
        for n, folder in [(1,'a'),(2,'b')]:
            path = root / folder / f'{n}.cbz'
            path.parent.mkdir(parents=True)
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('001.png', b'\x89PNG\r\n\x1a\n' + bytes([n]) * 32)
            os.utime(path, (time.time()-1000, time.time()-1000))
        # Planning and execution must see the same physical archives.
        with patch.dict(os.environ, {'MANGA_ASSEMBLY_SOURCES':str(root)}):
            plan = self.prepare()
        with patch.object(auto, 'prepare', return_value=plan):
            auto.approve(self.manager, self.item, plan['volumes'][0]['fingerprint'], 'yes')
        settings = {**self.fixture.settings, 'assembly': {'enabled':True}, 'komga': {'url':'http://komga.test'}, 'jellyfin': {'url':'http://jellyfin.test'}}
        def graph(service, query, variables):
            n = 1 if variables['id'] == 7 else 2
            return {'manga': {'chapters': {'nodes':[dict(id=n, chapterNumber=n, isDownloaded=True)]}}}
        with patch.dict(os.environ, {'MANGA_ASSEMBLY_SOURCES':str(root)}), patch.object(self.manager, 'download_status', return_value={'queue': []}):
            auto.process(settings, self.manager, self.item, graph)
            auto.process(settings, self.manager, self.item, graph)
            jobs = auto.tome_jobs.series_jobs(settings, self.manager.database, self.group)
            self.assertEqual(len(jobs),1)
            recipe = jobs[0][1]
            files, ids = auto.tome_jobs.inputs(recipe, settings, graph)
            self.assertEqual(ids, [1,2])
            result = volume_builder.build_volume(files, root/'tome.cbz', 'Series', '1', ['1','2'])
            self.assertEqual(result['totalPages'],2)
            self.assertTrue(all(path.is_file() for path in files))

    def test_unrelated_queue_does_not_block_and_existing_volume_is_not_rebuilt(self):
        plan = self.prepare()
        plan['volumes'][0]['auto_ready'] = True
        auto.save(self.manager, self.item, plan)
        with patch.object(self.manager, 'download_status', return_value={'queue': [{'chapter': {'id': 999}}]}), patch.object(auto.tome_jobs, 'series_jobs', return_value=[('job', {'volume': '1'}, 'done', {})]), patch.object(auto.tome_jobs, 'enqueue') as enqueue:
            self.assertEqual(auto.process({}, self.manager, self.item, self.manager.graph), 'Tomes déjà pris en charge.')
        enqueue.assert_not_called()

    def test_validation_rejects_stale_contents_and_missing_confirmation(self):
        plan = self.prepare()
        with self.assertRaises(ValueError):
            auto.approve(self.manager, self.item, plan['volumes'][0]['fingerprint'], None)
        with patch.object(auto, 'prepare', return_value=plan), self.assertRaises(ValueError):
            auto.approve(self.manager, self.item, 'old-snapshot', 'yes')

    def test_only_bounded_contiguous_single_source_groups_can_run_without_review(self):
        def entry(n, v):return dict(number=str(n), manga_id=7, hint=str(v))
        rows = auto.source_contents({str(n): [entry(n, v)] for n, v in [(1,1),(2,1),(3,2),(4,2)]})
        self.assertTrue(rows[0]['closed'])
        self.assertFalse(rows[1]['closed'])
        gapped = auto.source_contents({'1': [entry(1,1)], '3': [entry(3,1)], '4': [entry(4,2)]})
        self.assertTrue(gapped[0]['gaps'])
        self.assertIsNone(auto.volume_hint({'name':'Tome 1 Chapitre 2', 'chapterNumber':3}))
        self.assertEqual(auto.volume_hint({'name':'Vol. 2 Ch. 9', 'chapterNumber':9}), '2')

    def test_three_existing_sources_are_used_without_searching_for_new_sources(self):
        groups = [self.group]
        for manga in (8,9):
            groups.append(self.manager.create({'id':manga, 'kind':'manga', 'chapters':[1]}, self.fixture.user)['requestId'])
        root = Path(self.fixture.temp.name) / 'sources'
        for manga, group, name in zip((7,8,9), groups, ('Source A','Source B','Source C')):
            with self.manager.db() as db:
                db.execute("UPDATE mm_requests SET source_name=?,approval='manual',state='downloaded' WHERE id=?", (name,group))
            folder = root / name / self.item['title']
            folder.mkdir(parents=True)
            with zipfile.ZipFile(folder/'Chapitre 1.cbz','w') as archive:
                archive.writestr('ComicInfo.xml', f'<ComicInfo><Web>https://example.test/{manga}/1</Web></ComicInfo>')
        def chapters(manga):return [dict(id=manga*100, chapterNumber=1, name='Chapitre 1', isDownloaded=True, realUrl=f'https://example.test/{manga}/1')]
        with patch.dict(os.environ, {'MANGA_ASSEMBLY_SOURCES':str(root)}), patch.object(self.manager,'local_chapters',side_effect=chapters), patch.object(self.manager,'graph',side_effect=AssertionError('no source search')):
            sources, _, chosen, warnings = auto.inventory(self.manager, self.item)
        self.assertEqual([s['manga_id'] for s in sources], [7,8,9])
        self.assertEqual(chosen, {})  # Same number from three sources needs a canonical choice.
        self.assertTrue(warnings)

    def test_comicinfo_volume_requires_matching_chapter_and_safe_xml(self):
        path = Path(self.fixture.temp.name) / 'chapter.cbz'
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('ComicInfo.xml', '<ComicInfo><Number>9</Number><Volume>2</Volume></ComicInfo>')
        self.assertEqual(auto.archive_hint(path, '9'), '2')
        self.assertIsNone(auto.archive_hint(path, '10'))
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('ComicInfo.xml', '<!DOCTYPE x [<!ENTITY x "2">]><ComicInfo><Number>9</Number><Volume>&x;</Volume></ComicInfo>')
        self.assertIsNone(auto.archive_hint(path, '9'))

    def test_seventh_prince_isolated_chapter_only(self):
        rows = [dict(volume='2',chapters=[*map(str,range(8,19)),'18.5','19','23'],conflicts=[]),
                dict(volume='3',chapters=[str(n) for n in range(20,30) if n!=23],conflicts=[])]
        auto.correct_catalogue_membership('different',rows)
        self.assertIn('23',rows[0]['chapters'])
        auto.correct_catalogue_membership('b5c415a8-2af4-44cd-8b2e-edb23800e2c8',rows)
        self.assertEqual(rows[0]['chapters'][-2:], ['18.5','19'])
        self.assertEqual(rows[1]['chapters'],list(map(str,range(20,30))))
    def test_existing_catalogue_reference_avoids_title_research(self):
        provider = 'b0b721ff-c388-4486-aa0f-c2b0bb321512'
        self.manager.settings.update(assembly={'komga_library':'test-library'}, komga={'url':'http://komga.test'})
        catalogue = {'content':[{'libraryId':'test-library','metadata':{'title':self.item['title'],'links':[{'url':'https://mangadex.org/title/'+provider}]}}]}
        aggregate = {'volumes':{'1':{'volume':'1','chapters':{'1':{'chapter':'1'}}}}}
        def graph(service, query, variables):
            self.assertIn('query WorkIdentity', query)
            return {'manga': {}}
        work = dict(data=dict(id=provider, type='manga', attributes=dict(title={'en':self.item['title']})))
        with patch.object(self.manager, 'request', side_effect=[catalogue, work, aggregate]) as request, patch.object(self.manager,'graph',side_effect=graph):
            rows, reference, _ = auto.external_contents(self.manager,self.item)
        self.assertEqual(reference['id'],provider)
        self.assertEqual(reference['origin'],'catalogue')
        self.assertEqual(len(rows),1)
        self.assertNotIn('manga?', request.call_args_list[1].args[1])

    def test_explicit_alternative_title_finds_frieren_without_matching_fan_work(self):
        item = {**self.item,'title':'Frieren'}
        provider = 'b0b721ff-c388-4486-aa0f-c2b0bb321512'
        data = {'data':[{'id':provider,'attributes':{'title':{'ja-ro':'Sousou no Frieren'}}},
                        {'id':'9906dfa8-52c9-40ac-8eef-1099a85c8611','attributes':{'title':{'en':'Sousou no Frieren Anthology'}}}]}
        with patch.object(self.manager,'graph',return_value={'manga':{'title':'Frieren','description':'Nom alternatif: Sousou no Frieren'}}), patch.object(self.manager,'request',return_value=data):
            self.assertEqual(auto.reference_from_titles(self.manager,item),provider)

    def test_recover_wrong_komga_link_even_when_anilist_is_unavailable(self):
        item = dict(self.item, title='Kimetsu no Yaiba', edition='')
        bad = '00000000-0000-4000-8000-000000000001'
        good = '00000000-0000-4000-8000-000000000002'
        identity = dict(series_id='one', mangadex=bad, links=[{'url':'https://anilist.co/manga/123'}])
        def work(mid, title):
            return dict(id=mid, type='manga', attributes=dict(title={'en':title}, altTitles=[{'ja-ro':item['title']}]))
        main = work(good, 'Demon Slayer')
        colored = work(bad, 'Demon Slayer (Official Colored)')
        with patch.dict(self.manager.settings, {'komf':{'url':'test'}}), patch(
                'assembly_settings.providers', return_value={'aniList':{'enabled':True}, 'mangaDex':{'enabled':True}}), patch.object(
                self.manager,'graph',return_value={'manga':{}}), patch.object(self.manager,'request',side_effect=[
                    dict(data=colored), PermissionError('403'), dict(data=[main,colored],total=2),
                    dict(data=main), dict(volumes={'1':dict(volume='1',chapters={'1':dict(chapter='1')})})]):
            rows, ref, _ = auto.external_contents(self.manager,item,identity)
        self.assertEqual((ref['id'],ref['rejected_id'],rows[0]['chapters']), (good,bad,['1']))

    def test_recovery_refuses_ambiguous_incomplete_or_derivative_results(self):
        item = dict(self.item, title='Series')
        main = dict(id='00000000-0000-4000-8000-000000000001', attributes=dict(title={'en':'Series'}))
        other = dict(main,id='00000000-0000-4000-8000-000000000002')
        fan = dict(main,attributes=dict(title={'en':'Series (Doujinshi)'},altTitles=[{'ja-ro':'Series'}]))
        for data in [dict(total=2,data=[main,other]),dict(total=2,data=[main]),dict(total=1,data=[fan])]:
            with patch.object(self.manager,'graph',return_value={'manga':{}}), patch.object(self.manager,'request',return_value=data):
                self.assertIsNone(auto.reference_from_titles(self.manager,item,{},recovery=True))

    def test_ampersand_retry_requires_matching_anilist_link(self):
        item = dict(self.item, title='Devil & Devil')
        mid = '00000000-0000-4000-8000-000000000001'
        identity = dict(links=[{'url':'https://anilist.co/manga/30652'}])
        for linked in ('30652', '999', None):
            attrs = dict(title={'en':'Devil Devil'}, links={'al':linked})
            with patch.dict(self.manager.settings, {'komf':{'url':'test'}}), patch(
                    'assembly_settings.providers', return_value={'aniList':{'enabled':True}}), patch.object(
                    self.manager,'graph',return_value={'manga':{}}), patch.object(self.manager,'request',side_effect=[
                        {}, dict(total=458,data=[]),dict(total=1,data=[dict(id=mid,attributes=attrs)])]) as req:
                found = auto.reference_from_titles(self.manager,item,identity,recovery=True)
                self.assertEqual(found,mid if linked == '30652' else None)
                self.assertIn('Devil+and+Devil',req.call_args.args[1])

    def test_recovery_never_overrides_source_id_or_explicit_edition(self):
        for flag, edition in [(True,''),(False,'Deluxe')]:
            with patch.object(auto.work_identity,'matches_mangadex_title',return_value=False), patch.object(auto,'reference_from_titles') as lookup:
                rows, _, _ = auto.external_contents(self.manager,dict(self.item,edition=edition),
                    dict(series_id='one',mangadex='bad',source_mangadex=flag))
                self.assertFalse(rows)
                lookup.assert_not_called()

    def test_promotional_alias_does_not_make_the_main_series_ambiguous(self):
        item = {**self.item, 'title': 'Redo of Healer'}
        main = {'id': '631f996b-3541-470c-9f18-ed02a447c64f', 'attributes': {
            'title': {'ja-ro': 'Kaifuku Jutsushi no Yarinaoshi'},
            'altTitles': [{'en': 'Redo of Healer'}],
        }}
        promo = {'id': 'ae3f5ff2-8b3b-42a4-a2bf-3d12ebde8504', 'attributes': {
            'title': {'ja-ro': 'Kaifuku Jutsushi no Yarinaoshi (Promo)'},
            'altTitles': [{'en': 'Redo of Healer'}],
        }}
        other = {**main, 'id': '9906dfa8-52c9-40ac-8eef-1099a85c8611'}
        with patch.object(self.manager, 'graph', return_value={'manga': {}}), patch.object(
            self.manager, 'request', side_effect=[{'data': [promo, main]}, {'data': [promo, main, other]}]
        ):
            self.assertEqual(auto.reference_from_titles(self.manager, item), main['id'])
            self.assertIsNone(auto.reference_from_titles(self.manager, item))
