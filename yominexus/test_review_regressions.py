import json, os, sqlite3, tempfile, time, unittest
from pathlib import Path
from unittest.mock import Mock, patch
import app, volume_workflow as workflow, tome_jobs
from requests_manager import downloaded_series_folder, related_series_requests


class MultilingualSourceFolders(unittest.TestCase):
    def test_all_languages_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            series = root / 'Demo (ALL)' / 'Orbit'
            series.mkdir(parents=True)
            self.assertEqual(downloaded_series_folder(root, 'Demo', 'Orbit'), series)

    def test_multiple_candidates_still_require_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('Demo (ALL)', 'Demo (EN)'):
                (root / name / 'Orbit').mkdir(parents=True)
            with self.assertRaises(ValueError):
                downloaded_series_folder(root, 'Demo', 'Orbit')

class ReviewRegressions(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.database=lambda:sqlite3.connect(self.root/'test.sqlite')
        self.settings={'suwayomi':{'url':'test'},'komga':{'url':'komga'}}
        with self.database() as db:
            db.execute('CREATE TABLE mm_requests(id,title,manga_id,server,kind,approval,state,scope,source_name,edition)')
            db.execute('CREATE TABLE mm_series_targets(request_id,series)')
            db.executemany('INSERT INTO mm_requests VALUES(?,?,?,?,?,?,?,?,?,?)',[(1,'Series',7,'test','manga','manual','partial','[1,2]','A','fr'),(2,'Alternate',8,'test','complement','manual','partial','[101,102]','B','fr'),(3,'Unrelated',9,'test','manga','manual','partial','[201]','C','fr')])
            db.executemany('INSERT INTO mm_series_targets VALUES(?,?)',[(1,'Series'),(2,'Series'),(3,'Other')])
        self.chapters={7:[dict(id=1,chapterNumber=1,isDownloaded=True),dict(id=2,chapterNumber=2,isDownloaded=False)],8:[dict(id=101,chapterNumber=1,isDownloaded=False),dict(id=102,chapterNumber=2,isDownloaded=True)]}
        self.queue=[]
        for provider,title in [('A','Series'),('B','Alternate')]:
            folder=self.root/provider/title;folder.mkdir(parents=True)
            path=folder/'Chapitre 1.cbz';path.write_bytes(b'archive');os.utime(path,(time.time()-1000,)*2)
    def graph(self,service,query,variables=None):
        if 'downloadStatus' in query:return {'downloadStatus':{'queue':self.queue}}
        return {'manga':{'chapters':{'nodes':self.chapters[variables['id']]}}}
    def test_other_provider_download_blocks_same_series_but_unrelated_does_not(self):
        with patch.dict(os.environ,{'MANGA_ASSEMBLY_SOURCES':str(self.root)}):
            args=({'request_id':'1'},self.settings,self.database,self.graph)
            self.queue=[{'state':'DOWNLOADING','chapter':{'id':102}}]
            self.assertFalse(workflow.context(*args)[2])
            self.queue=[{'state':'DOWNLOADING','chapter':{'id':201}}]
            self.assertTrue(workflow.context(*args)[2])
            os.utime(self.root/'B'/'Alternate'/'Chapitre 1.cbz',None)
            self.assertFalse(workflow.context(*args)[2])
    def test_connector_cannot_enqueue_when_preparation_gate_is_closed(self):
        item=dict(id=1,title='Series',manga_id=7,preparation_block='Téléchargements actifs')
        with patch.object(workflow,'context',return_value=(item,self.chapters[7],False,1)), patch.object(tome_jobs,'enqueue') as enqueue:
            with self.assertRaisesRegex(ValueError,'Téléchargements actifs'):
                workflow.workspace(dict(request_id=1,provider_id='690832ed-f81b-49b1-b461-6e4f6a274f41',action='assemble',confirmed=True,volume='1'),self.settings,self.database,None,Mock(return_value={'volumes':{}}),True)
            enqueue.assert_not_called()
    def test_gallery_subtracts_chapters_downloaded_from_related_provider(self):
        manager=Mock();manager.local_chapters.side_effect=lambda mid:self.chapters[mid]
        with self.database() as db:db.execute('DELETE FROM mm_requests WHERE id=3')
        with patch.object(app,'database',self.database),patch.object(app,'requests_manager',return_value=manager):
            app.update_chapter_gallery(self.settings)
        with self.database() as db:
            self.assertEqual(db.execute('SELECT missing FROM mm_chapter_gallery WHERE request_id=1').fetchone()[0],'[]')
            self.assertEqual(db.execute('SELECT missing FROM mm_chapter_gallery WHERE request_id=2').fetchone()[0],'[]')
