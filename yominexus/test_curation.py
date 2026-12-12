import json,os,sqlite3,tempfile,time,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
import tome_jobs,volume_builder

class CurationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.sources=self.root/'sources';self.output=self.root/'reading';self.sources.mkdir();self.output.mkdir()
        self.database=lambda:sqlite3.connect(self.root/'db.sqlite')
        tome_jobs.initialize(self.database)
        self.cfg=dict(enabled=True,komga_library='lib',komga_root='/books',jellyfin_root='/media')
        self.settings=dict(assembly=self.cfg,suwayomi={'url':'source'},komga={'url':'komga'},jellyfin={'url':'jf','secret':'test'})
        self.source=self.sources/'original.cbz';self.source.write_bytes(b'original')
        (self.output/'Series').mkdir();self.tome=self.output/'Series'/'Tome 1.cbz'
        with zipfile.ZipFile(self.tome,'w') as z:z.writestr('1.png',b'image')
        recipe=dict(approved_in_ui=True,server='source',targets=dict(assembly=self.cfg,komga='komga'),folder='',source_units=[dict(file='original.cbz',link_name='Chapitre 1.cbz')])
        result=dict(relative='Series/Tome 1.cbz',totalPages=1,inputSignatures=[volume_builder.sig(self.source)],komga_book='tome',jellyfin_item='jf-book',withdrawal_manifest=['original.cbz'])
        with self.database() as db:db.execute('INSERT INTO mm_tome_jobs(id,request_id,recipe,state,result) VALUES(?,?,?,?,?)',('job',1,json.dumps(recipe),'done',json.dumps(result)))
        self.trash=[dict(id='chapter',libraryId='lib',url='/books/Series/Chapitre 1.cbz',deleted=True)]
        self.calls=[];self.missing_tome=False
    def request(self,service,path,payload=None,**kwargs):
        self.calls.append((path,kwargs))
        if path=='api/v1/books/tome':return dict(id='tome',libraryId='lib',url='/books/Series/Tome 1.cbz',deleted=self.missing_tome,media=dict(status='READY',pagesCount=1))
        if path=='Items/jf-book':return {'Path':'/media/Series/Tome 1.cbz'}
        if path.startswith('api/v1/books/list'):return dict(content=list(self.trash),last=True)
        if path.endswith('/empty-trash'):self.trash=[];return {}
        raise AssertionError(path)
    def tick(self,preview=False):
        with patch.dict(os.environ,{'MANGA_ASSEMBLY_SOURCES':str(self.sources),'MANGA_ASSEMBLY_OUTPUT':str(self.output)}):tome_jobs.curate_catalog(self.settings,self.database,self.request,dry_run=preview)
    def age(self):
        with self.database() as db:db.execute('UPDATE mm_komga_cleanup SET checked=0')
    def purges(self):return [p for p,k in self.calls if p.endswith('/empty-trash')]
    def test_two_checks_purge_only_replaced_records_and_keep_originals(self):
        before=self.source.read_bytes();self.tick();self.assertEqual(self.purges(),[])
        self.age();self.tick();self.assertEqual(len(self.purges()),1)
        self.assertEqual(self.source.read_bytes(),before);self.assertTrue(self.tome.exists())
        with self.database() as db:self.assertEqual(db.execute('SELECT count(*) FROM mm_komga_cleanup_journal').fetchone()[0],1)
        self.age();self.tick()
        with self.database() as db:self.assertEqual(db.execute('SELECT state FROM mm_komga_cleanup').fetchone()[0],'done')
    def test_unrelated_missing_book_prevents_whole_library_purge(self):
        self.trash.append(dict(id='other',libraryId='lib',url='/books/Unrelated/Missing.cbz',deleted=True))
        self.tick();self.age();self.tick();self.assertEqual(self.purges(),[])
        with self.database() as db:self.assertEqual(db.execute('SELECT state FROM mm_komga_cleanup').fetchone()[0],'blocked')
    def test_missing_original_or_replacement_prevents_purge(self):
        self.tick();self.source.unlink();self.age();self.tick();self.assertEqual(self.purges(),[])
    def test_completed_original_removal_journal_allows_cleanup(self):
        manifest = dict(output='Series/Tome 1.cbz', signature=volume_builder.sig(self.tome),
                        sources_identity=tome_jobs.chapter_retirement.directory_identity(self.sources),
                        reading_identity=tome_jobs.chapter_retirement.directory_identity(self.output),
                        units=[['1', 'original.cbz', 'Chapitre 1.cbz', volume_builder.sig(self.source)]])
        with self.database() as db:
            tome_jobs.chapter_retirement.initialize(db)
            db.execute("INSERT INTO mm_original_retirement(job,server,series,manifest,removed,complete) VALUES(?,?,?,?,?,1)",
                       ('job', 'source', 'Series', json.dumps(manifest), '["1"]'))
            db.execute("UPDATE mm_tome_jobs SET result=json_remove(result,'$.withdrawal_manifest')")
        self.source.unlink()
        self.tick()
        self.age()
        self.tick()
        self.assertEqual(len(self.purges()),1)

    def test_worker_calls_cleanup_only_when_enabled_and_chapters_are_retired(self):
        with patch.dict(os.environ, {'MANGA_DB':str(self.root/'db.sqlite')}), \
                patch.object(tome_jobs, '_tick'), patch.object(tome_jobs, 'withdraw_due_chapters'), \
                patch.object(tome_jobs, 'sync_reading_order'), patch.object(tome_jobs, 'sync_tome_covers'), \
                patch.object(tome_jobs, 'curate_catalog') as cleanup:
            for policy in ({}, {'mode':'keep', 'clean_komga_trash':True}, {'mode':'hide', 'clean_komga_trash':True}):
                self.settings['chapter_retirement'] = policy
                tome_jobs.tick(self.settings, self.database, None, self.request, None)
            cleanup.assert_called_once_with(self.settings, self.database, self.request)
    def test_replacement_unavailable_in_komga_prevents_purge(self):
        self.tick();self.missing_tome=True;self.age();self.tick();self.assertEqual(self.purges(),[])
    def test_preview_never_purges(self):
        self.tick(True);self.age();self.tick(True);self.assertEqual(self.purges(),[])
    def test_changed_trash_requires_new_stability_check(self):
        self.tick();self.trash=[];self.age();self.tick();self.assertEqual(self.purges(),[])
