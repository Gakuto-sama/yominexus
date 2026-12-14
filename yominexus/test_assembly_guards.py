"""Regression checks for planning, archive identity and catalogue outages."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

import test_volume_automation as fixtures
import tome_jobs
import volume_automation as auto
import volume_builder


class AssemblyGuards(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.AutomationPrototypeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.manager, self.item = fixture.manager, fixture.item
        self.manager.settings.update(assembly={'komga_library': 'lib'}, komga={'url': 'http://komga.test'})
        self.ref = fixture.reference['id']

    def test_auto_ready_requires_every_safety_check(self):
        row = dict(closed=True, providers=['A'], chapters=['1','2'], units=[{},{}])
        self.assertTrue(auto.source_ready(row))
        for key in ('missing','conflicts','gaps','unit_review','bonus_unidentified','provider_hint_differences'):
            self.assertFalse(auto.source_ready(dict(row, **{key:['2']})), key)
        self.assertFalse(auto.source_ready(dict(row, units=[{}])))

    def test_komga_outage_keeps_source_identity(self):
        with patch.object(self.manager,'request',side_effect=TimeoutError), patch.object(
                auto.work_identity,'source_ids',return_value={self.ref}):
            self.assertEqual(auto.catalog_identity(self.manager,self.item)['mangadex'], self.ref)

    def test_outage_without_verified_identity_never_guesses_by_title(self):
        with patch.object(self.manager,'request',side_effect=TimeoutError), patch.object(
                auto.work_identity,'source_ids',return_value=set()), patch.object(auto,'reference_from_titles') as search:
            rows, _, reason = auto.external_contents(self.manager,self.item)
            self.assertFalse(rows)
            self.assertIn('Komga',reason)
            search.assert_not_called()

    def test_komga_outage_scoped_to_library_and_edition(self):
        auto.save(self.manager,self.item,dict(identity_scope=auto.identity_scope(self.manager,self.item),
                                             catalog_identity={'mangadex':self.ref}))
        with patch.object(self.manager,'request',side_effect=TimeoutError), patch.object(
                auto.work_identity,'source_ids',return_value=set()):
            self.assertEqual(auto.catalog_identity(self.manager,self.item)['mangadex'],self.ref)
            other = dict(self.item,edition='different edition')
            self.assertIsNone(auto.catalog_identity(self.manager,other)['mangadex'])
            self.manager.settings['assembly']['komga_library']='another'
            self.assertIsNone(auto.catalog_identity(self.manager,self.item)['mangadex'])

    def test_edition_conflict_excluded_from_saved_contents(self):
        item = dict(self.item,edition='Standard')
        with self.manager.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS volume_plans(series TEXT,volume TEXT,chapters TEXT,references_text TEXT,edition TEXT)')
            for volume, edition in [('1',' standard '),('2','Deluxe')]:
                db.execute('INSERT INTO volume_plans(series,volume,chapters,references_text,edition) VALUES(?,?,?,?,?)',
                           (item['title'],volume,json.dumps([volume]),'source',edition))
        rows, _, _ = auto.registered_contents(self.manager,item)
        self.assertEqual([r['volume'] for r in rows],['1'])

    def test_replacement_and_download_refresh_cache_without_changing_approval(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, MANGA_ASSEMBLY_SOURCES=tmp):
            folder = Path(tmp)/'book'
            folder.mkdir()
            path = folder/'a.cbz'
            path.write_bytes(b'old')
            row = dict(volume='1',chapters=['1'],units=[dict(folder='book',file=path.name)])
            plan = dict(sources=[dict(folder='book')],volumes=[row])
            before = auto.file_snapshot(plan)
            approved = auto.contents_fingerprint(self.manager,self.item,[],row,{})
            path.write_bytes(b'new contents')
            updated = auto.file_snapshot(plan)
            self.assertNotEqual(before,updated)
            (folder/'b.cbz').touch()
            os.utime(folder,ns=(10**9,10**9))
            self.assertNotEqual(updated,auto.file_snapshot(plan))
            self.assertEqual(approved,auto.contents_fingerprint(self.manager,self.item,[],row,{}))

    def test_comicinfo_xml_names_are_never_translated(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(auto,'_l',return_value='Tome'):
            path = Path(tmp)/'c.cbz'
            with zipfile.ZipFile(path,'w') as archive:
                archive.writestr('ComicInfo.xml','<ComicInfo><Number>4</Number><Volume>2</Volume></ComicInfo>')
            self.assertEqual(auto.archive_hint(path,'4'),'2')

    def test_physical_duplicates_rejected_at_queue_and_build(self):
        def graph(*args):
            return {'manga':{'chapters':{'nodes':[dict(id=i,chapterNumber=i,isDownloaded=True) for i in (1,2)]}}}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,MANGA_ASSEMBLY_SOURCES=tmp):
            p,q,out = [Path(tmp)/name for name in ('a.cbz','b.cbz','out.cbz')]
            with zipfile.ZipFile(p,'w') as archive:
                archive.writestr('1.jpg',bytes.fromhex('ffd8ff') + bytes(32))
            os.utime(p,(time.time()-900,)*2)
            os.link(p,q)
            recipe = dict(manga_id=1,folder='.',chapters=['1','2'],
                          source_units=[dict(number=str(i),chapter_id=i,file=f.name) for i,f in enumerate((p,q),1)])
            with self.assertRaisesRegex(ValueError,'plusieurs chapitres'):
                tome_jobs.inputs(recipe,{'suwayomi':{}},graph)
            with self.assertRaisesRegex(ValueError,'plusieurs chapitres'):
                volume_builder.build_volume([p,q],out,'test','1',['1','2'])
            self.assertFalse(out.exists())
            self.assertTrue(p.samefile(q))
