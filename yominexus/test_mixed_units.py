from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import requests_manager as rm
import test_requests_manager as fixtures


class MixedTests(unittest.TestCase):
    def test_long_run_and_short_tail(self):
        proposal = rm.mixed_units([(i,149) for i in range(1,43)]+[(i,26) for i in range(374,387)])
        self.assertEqual((proposal['count'],proposal['rest']), (42,13))
        self.assertIsNone(rm.mixed_units([(1,120),(2,121)]))
        self.assertIsNone(rm.mixed_units([(1,25),(2,26)]))
        for units in [[(1,120),(2,25)],[(1,120),(4,110)],[(1,190),(3,160),(20,21)]]:
            self.assertTrue(rm.mixed_units(units)['uncertain'])

    def test_mixed_approval_never_relabels_the_tail(self):
        f=fixtures.WorkflowTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        m=f.manager
        group=f.create(chapters=[1,2,3])['requestId']
        with m.db() as db:
            db.execute("UPDATE mm_requests SET approval='manual',state='downloaded' WHERE id=?",(group,))
        item=m.accessible(group,f.admin)
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        sources,reading=root/'mangas',root/'lecture'
        folder=sources/item['source_name']/item['title']
        folder.mkdir(parents=True)
        reading.mkdir()
        catalog=[]
        for i,(n,count) in enumerate([(1,120),(2,140),(374,23)],1):
            title=f'Chapitre {n}'
            catalog.append(dict(id=i,name=title,chapterNumber=n,isDownloaded=True))
            with ZipFile(folder/(title+'.cbz'),'w') as archive:
                for p in range(count):
                    archive.writestr(f'{p}.png', b'page')
        m.settings['assembly']={'enabled':True}
        self.enterContext(patch.dict(os.environ, MANGA_PUBLICATION_ROOT=str(root),
            MANGA_ASSEMBLY_SOURCES=str(sources),MANGA_ASSEMBLY_OUTPUT=str(reading)))
        self.enterContext(patch.object(m,'local_chapters',return_value=catalog))
        m.publish_manga(item,sources,reading)
        proposal=rm.native_preview(m.database,item)
        for token in ('','stale'):
            with self.assertRaises(ValueError):
                m.confirm_native_volume_batch(item,'yes',{'mixed_token':token})
        self.assertFalse(rm.verified_volume_units(m.database,item))
        m.confirm_native_volume_batch(item,'yes',{'mixed_token':proposal['token']})
        m.publish_manga(item,sources,reading)
        self.assertEqual(rm.native_volumes(m.database,item),[1,2])
        self.assertEqual(len(rm.registered_chapters(m.database,item)),1)
        self.assertTrue((reading/item['title']/'Chapitre 374.cbz').samefile(folder/'Chapitre 374.cbz'))

    def test_double_pages_only_trigger_review_with_portrait_cover_and_consistent_spreads(self):
        from PIL import Image
        from io import BytesIO
        def page(size):
            stream = BytesIO()
            Image.effect_noise(size, 90).convert('RGB').save(stream,'WEBP',lossless=True)
            return stream.getvalue()
        portrait,spread = page((260,400)),page((512,400))
        for first,inside,n,expected in [(portrait,spread,90,True),(portrait,portrait,105,False),
                                        (spread,spread,95,False),(portrait,spread,25,False),
                                        (portrait,b'bad',94,False)]:
            data=BytesIO()
            with ZipFile(data,'w') as archive:
                for i in range(n):
                    archive.writestr(f'{i:03}.jpg',inside if i else first)
            with ZipFile(data) as archive:
                estimate=rm.review_page_count(archive,archive.infolist())
                self.assertEqual(estimate >= rm.LONG_UNIT_PAGES,expected)

    def test_native_automation_preserves_short_tail_and_requires_continuity(self):
        self.assertTrue(rm.automatic_run([(1,160),(2,172),(3,180),(374,22)], []))
        for batch in [[(1,180)],[(1,180),(2,175),(4,190)],[(1,160),(2,172),(3,180),(4,22)]]:
            self.assertFalse(rm.automatic_run(batch, []))
        self.assertFalse(rm.automatic_run([(5,170)], [1,2,3]))

    def test_automatic_retroactive_publication_and_next_volume(self):
        import series_ui
        from io import BytesIO
        from PIL import Image
        def page(size):
            stream = BytesIO()
            Image.new('RGB',size).save(stream,'PNG')
            return stream.getvalue()
        portrait,spread = page((26,40)),page((52,40))
        f=fixtures.WorkflowTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        m=f.manager
        group=f.create(chapters=[1,2,3])['requestId']
        with m.db() as db:
            db.execute("UPDATE mm_requests SET approval='manual',state='downloaded' WHERE id=?",(group,))
        item=m.accessible(group,f.admin)
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        sources,reading=root/'mangas',root/'lecture'
        folder=sources/item['source_name']/item['title']
        folder.mkdir(parents=True)
        reading.mkdir()
        catalog=[]
        for i,(n,count) in enumerate([(1,90),(2,95),(3,93),(4,91)],1):
            title=f'Chapitre {n}'
            catalog.append(dict(id=i,name=title,chapterNumber=n,isDownloaded=True))
            with ZipFile(folder/(title+'.cbz'),'w') as archive:
                for p in range(count):
                    archive.writestr(f'{p:03}.png', spread if p else portrait)
        m.settings['assembly']={'enabled':True,'automatic':True}
        self.enterContext(patch.dict(os.environ, MANGA_PUBLICATION_ROOT=str(root),
            MANGA_ASSEMBLY_SOURCES=str(sources),MANGA_ASSEMBLY_OUTPUT=str(reading)))
        self.enterContext(patch.object(m,'local_chapters',return_value=catalog))
        m.publish_manga(item,sources,reading)
        self.enterContext(patch.object(m,'download_status',return_value={'queue':[]}))
        self.enterContext(patch.object(series_ui.volume_automation,'process',return_value='idle'))
        series_ui.automation(m,item,False)
        series_ui.tick_assembly(m.settings,m,None)
        self.assertFalse(rm.verified_volume_units(m.database,item))
        series_ui.automation(m,item,True)
        series_ui.tick_assembly(m.settings,m,None)
        m.publish_manga(item,sources,reading)
        self.assertEqual(rm.native_volumes(m.database,item),[1,2,3])
        with patch.object(m,'local_chapters',return_value=catalog):
            next_id=f.create(chapters=[4])['requestId']
        with m.db() as db:
            db.execute("UPDATE mm_requests SET approval='manual',state='downloaded' WHERE id=?",(next_id,))
        following=m.accessible(next_id,f.admin)
        m.publish_manga(following,sources,reading)
        series_ui.tick_assembly(m.settings,m,None)
        m.publish_manga(following,sources,reading)
        series_ui.tick_assembly(m.settings,m,None)
        self.assertEqual(rm.native_volumes(m.database,item),[1,2,3,4])
        self.assertEqual(len(rm.verified_volume_units(m.database,item)),4)

    def test_backfill_before_completed_jobs_preserves_bonus(self):
        f=fixtures.WorkflowTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        m=f.manager
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root/'Series').mkdir()
        (root/'Series/Volume 4.cbz').touch()
        with ZipFile(root/'bonus.cbz','w') as archive:
            archive.writestr('001.png',b'page')
        row=dict(scope='[1,2,3,4,5]',manga_id=7)
        records=[dict(manga_id=7,chapter_id=i,number=n,retired=i==4,folder='',file='bonus.cbz')
                 for i,n in enumerate(['1','2','3','176','176.5'],1)]
        recipe=dict(volume=4,manga_id=7)
        result=dict(relative='Series/Volume 4.cbz',withdrawal_done=True,chapter_ids=[4])
        jobs=[('key',recipe,'done',result)]
        with patch.object(rm.chapter_retirement,'roots',return_value=(root,root)), patch.object(
                rm,'series_target',return_value='Series'), patch.object(rm,'registered_chapters',return_value=records):
            self.assertEqual(m._remaining_native_ids(row,jobs),{1,2,3})
            self.assertFalse(m._remaining_native_ids(row,[('key',recipe,'running',result)]))
            recipe['volume']=3
            self.assertFalse(m._remaining_native_ids(row,jobs))

    def test_decimal_native_approval(self):
        f=fixtures.WorkflowTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        m=f.manager
        group=f.create(chapters=[1,2,3])['requestId']
        with m.db() as db:
            db.execute("UPDATE mm_requests SET approval='manual',state='downloaded' WHERE id=?",(group,))
        item=m.accessible(group,f.admin)
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        sources,reading=root/'mangas',root/'lecture'
        folder=sources/item['source_name']/item['title']
        folder.mkdir(parents=True)
        reading.mkdir()
        catalog=[]
        for i,(n,count) in enumerate([(0.9,120),(0.901,140),(69,23)],1):
            title=f'Chapitre {n}' + ({1:' - Vol.2',2:' - Vol.1'}.get(i,''))
            catalog.append(dict(id=i,name=title,chapterNumber=n,isDownloaded=True))
            with ZipFile(folder/(title+'.cbz'),'w') as archive:
                for p in range(count):
                    archive.writestr(f'{p}.png', b'page')
        m.settings['assembly']={'enabled':True}
        self.enterContext(patch.dict(os.environ, MANGA_PUBLICATION_ROOT=str(root),
            MANGA_ASSEMBLY_SOURCES=str(sources),MANGA_ASSEMBLY_OUTPUT=str(reading)))
        self.enterContext(patch.object(m,'local_chapters',return_value=catalog))
        m.publish_manga(item,sources,reading)

        proposal = rm.native_preview(m.database,item)
        self.assertEqual(proposal['mapping'],{1:2,2:1})
        self.assertIsNone(rm.registered_counts(m.database,item))
        with self.assertRaises(ValueError):
            m.confirm_native_volume_batch(item,'yes',{'mixed_token':'stale'})
        m.confirm_native_volume_batch(item,'yes',{'mixed_token':proposal['token']})
        m.publish_manga(item,sources,reading)
        self.assertEqual(rm.native_volumes(m.database,item),[1,2])
        self.assertTrue((reading/item['title']/'Tome 1.cbz').samefile(folder/'Chapitre 0.901 - Vol.1.cbz'))
        self.assertTrue((reading/item['title']/'Chapitre 69.cbz').is_file())
