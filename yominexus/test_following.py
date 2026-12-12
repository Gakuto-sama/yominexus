import json, time, unittest
from decimal import Decimal
from unittest.mock import patch
import test_requests_manager as fixtures

class FollowingTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.WorkflowTests('test_shared_request_preserves_names_and_does_not_download_manually')
        self.fixture.setUp(); self.addCleanup(self.fixture.doCleanups)
        self.manager=self.fixture.manager
        self.group=self.fixture.create(account=self.fixture.admin,chapters=[1])['requestId']
        with self.manager.db() as db: db.execute("UPDATE mm_requests SET approval='manual',state='partial' WHERE id=?",(self.group,))
        self.old=[dict(id=1,name='1',chapterNumber=1,isDownloaded=True),dict(id=2,name='2',chapterNumber=2,isDownloaded=False)]
        self.fresh=self.old+[dict(id=121,name='3',chapterNumber=3,isDownloaded=False)]
        self.complete=False; self.provider_fail=False; self.commands=[]
        original=self.manager.graph
        def graph(service,query,variables=None):
            self.commands.append((query,variables))
            if 'WatchInfo' in query:return {'manga':{'status':'COMPLETED' if self.complete else 'ONGOING','sourceId':'src'}}
            if 'mutation Watch(' in query:
                if self.provider_fail:raise OSError('provider down')
                return {'fetchChapters':{'chapters':self.fresh}}
            if 'LocalChapters' in query:return {'manga':{'chapters':{'nodes':self.old}}}
            if 'fetchChapters' in query:return {'fetchChapters':{'chapters':self.fresh}}
            return original(service,query,variables)
        self.manager.graph=graph
    def action(self,action,account=None):
        return self.manager.handle('list',dict(action=action,requestId=self.group),account or self.fixture.admin)
    def tick(self):
        with self.manager.db() as db:db.execute('DELETE FROM mm_watch_clock')
        self.manager.tick_watches(self.fixture.admin)
    def test_check_only_reports_novel_chapters_without_download(self):
        self.action('watchCheck');self.tick()
        self.assertEqual(self.fixture.enqueues,[])
        self.assertIn('disponible',self.action('watchOverview')['series'][0]['detail'])
        self.assertEqual(self.action('watchOverview')['series'][0]['new_count'],1)
    def test_follow_requests_only_future_chapters_and_keeps_old_cancelled_backlog(self):
        self.fixture.automatic(allUsers=True)
        self.action('watchStart');self.tick()
        self.assertEqual(self.fixture.enqueues,[[121]],self.action('watchOverview'))
        with self.manager.db() as db:
            row=db.execute('SELECT scope FROM mm_requests ORDER BY id DESC LIMIT 1').fetchone()
            self.assertEqual(json.loads(row[0]),[121])
        self.tick();self.assertEqual(self.fixture.enqueues,[[121]])
    def test_complete_with_missing_chapters_stays_followed(self):
        self.complete=True;self.action('watchStart');self.tick()
        self.assertTrue(self.action('watchOverview')['series'][0]['automatic'])
    def test_follow_keeps_covered_chapter_out_of_queue_and_downloads_new_chapter(self):
        self.fixture.automatic(allUsers=True)
        self.fresh.append(dict(id=122,name='4',chapterNumber=4,isDownloaded=False))
        self.action('watchStart')
        with patch('requests_manager.chapter_coverage', return_value={Decimal(3):('available','1')}):
            self.tick()
        self.assertEqual(self.fixture.enqueues,[[122]],self.action('watchOverview'))

    def test_follow_suspends_when_tome_storage_is_unavailable(self):
        self.fixture.automatic(allUsers=True)
        self.action('watchStart')
        with patch('requests_manager.chapter_coverage', return_value={Decimal(1):('unknown','1')}):
            self.tick()
        self.assertEqual(self.fixture.enqueues,[])
        self.assertIn('indisponible',self.action('watchOverview')['series'][0]['detail'])
    def test_suwayomi_cached_flag_does_not_count_a_missing_tome_as_downloaded(self):
        self.complete=True
        self.fresh=[dict(c,isDownloaded=True) for c in self.old]
        self.action('watchStart')
        with patch('requests_manager.chapter_coverage', return_value={Decimal(2):('missing','1')}):
            self.tick()
        row=self.action('watchOverview')['series'][0]
        self.assertTrue(row['automatic'])
        self.assertEqual(row['sourceCoverage'],dict(present=1,known=2))
    def test_complete_and_fully_downloaded_disables_following(self):
        self.complete=True;self.fresh=[dict(c,isDownloaded=True) for c in self.old]
        self.action('watchStart');self.tick()
        row=self.action('watchOverview')['series'][0]
        self.assertFalse(row['automatic']);self.assertIn('Tous les chapitres connus de cette source',row['detail'])
        self.assertEqual(row['sourceCoverage'],dict(present=2,known=2))
        self.assertIn('selon le fournisseur',row['publication'])
        self.assertEqual(row['collection'],'Collection officielle : à confirmer')
    def test_error_backoff_and_stop_prevent_scans(self):
        self.provider_fail=True;self.action('watchStart');self.tick()
        with self.manager.db() as db:
            row=db.execute('SELECT due,seen FROM mm_watch').fetchone()
        self.assertGreater(row['due'],time.time()+43000)
        self.assertEqual(set(json.loads(row['seen'])),{1,2})
        self.action('watchStop');n=len(self.commands);self.tick();self.assertEqual(n,len(self.commands))
    def test_non_administrators_cannot_control_shared_queue_or_following(self):
        for action in ['watchOverview','watchStart','watchCheck','watchStop','nativeQueue','queuePause','queueResume','queueRetryErrors']:
            with self.subTest(action=action),self.assertRaises(PermissionError):self.action(action,self.fixture.user)
    def test_native_queue_commands_target_suwayomi(self):
        calls=[]
        remote={'state':'STOPPED','queue':[dict(state='ERROR',chapter={'id':9,'name':'C'},manga={'id':7,'title':'M'})]}
        def graph(service,query,variables=None):
            calls.append((query,variables));return {'downloadStatus':remote} if 'downloadStatus' in query else {}
        self.manager.graph=graph
        for action in ['queuePause','queueResume','queueRetryErrors']:self.action(action)
        text=' '.join(c[0] for c in calls)
        for command in ['stopDownloader','startDownloader','dequeueChapterDownloads','enqueueChapterDownloads']:self.assertIn(command,text)
        self.assertTrue(all(c[1]['ids']==[9] for c in calls if c[1]))
    def test_paused_queue_does_not_get_restarted_by_following(self):
        self.fixture.automatic(allUsers=True)
        self.action('watchStart')
        with self.manager.db() as db:db.execute('INSERT OR REPLACE INTO mm_queue_control VALUES(?,1)',(self.manager.server,))
        self.tick()
        self.assertEqual(self.fixture.enqueues,[])
        self.assertTrue(self.action('watchOverview')['series'][0]['automatic'])
    def test_unified_workspace_links_queue_by_chapter_and_keeps_unmatched(self):
        remote={'state':'STARTED','queue':[dict(state='DOWNLOADING',progress=.5,chapter={'id':1,'name':'One'},manga={'id':7,'title':'Series'}),dict(state='ERROR',progress=0,chapter={'id':999,'name':'Other'},manga={'id':99,'title':'Other series'})]}
        self.manager.native_queue=lambda action='nativeQueue':{'nativeQueue':remote}
        data=self.manager.download_workspace(self.fixture.admin)
        self.assertEqual(data['nativeQueue']['total'],2)
        self.assertEqual(data['nativeQueue']['errors'],1)
        self.assertEqual(data['items'][0]['liveQueue'][0]['chapter']['id'],1)
        self.assertEqual([q['chapter']['id'] for q in data['nativeQueue']['other']],[999])
        self.assertIn('participants',data['items'][0])
        self.assertEqual(data['items'][0]['id'],self.group)
    def test_unified_workspace_keeps_requests_when_suwayomi_fails(self):
        def fail(*args):raise OSError('offline')
        self.manager.native_queue=fail
        data=self.manager.download_workspace(self.fixture.admin)
        self.assertEqual(data['items'][0]['id'],self.group)
        self.assertIn('nativeQueueError',data)
    def test_shared_queue_is_not_disclosed_to_non_admin(self):
        def fail(*args):raise AssertionError('must not read shared queue')
        self.manager.native_queue=fail
        data=self.manager.download_workspace(self.fixture.user)
        self.assertNotIn('nativeQueue',data)
        self.assertNotIn('nativeQueueError',data)
    def test_same_chapter_number_in_another_manga_is_not_attached(self):
        remote={'state':'STARTED','queue':[dict(state='DOWNLOADING',progress=0,chapter={'id':1,'name':'Other'},manga={'id':99,'title':'Other'})]}
        self.manager.native_queue=lambda action='nativeQueue':{'nativeQueue':remote}
        data=self.manager.download_workspace(self.fixture.admin)
        self.assertEqual(data['items'][0]['liveQueue'],[])
        self.assertEqual(len(data['nativeQueue']['other']),1)
    def test_opening_workspace_never_refreshes_or_submits_requests(self):
        with patch.object(self.manager,'refresh',side_effect=AssertionError('read-only page')),patch.object(self.manager,'submit',side_effect=AssertionError('read-only page')):
            data=self.action('downloads')
        self.assertIn('items',data)
    def test_read_initialization_does_not_wait_for_background_download_lock(self):
        import threading
        import requests_manager as module
        acquired=threading.Event(); release=threading.Event(); done=threading.Event(); errors=[]
        def background():
            with module.LOCK:
                acquired.set(); release.wait(3)
        def reader():
            try:self.fixture.make_manager()
            except Exception as e:errors.append(e)
            finally:done.set()
        worker=threading.Thread(target=background);worker.start();self.assertTrue(acquired.wait(1))
        foreground=threading.Thread(target=reader);foreground.start()
        try:self.assertTrue(done.wait(.8),'opening the page waited on the provider lock')
        finally:release.set();worker.join();foreground.join()
        self.assertEqual(errors,[])
    def test_container_preview_reuses_known_chapters_without_fetching_provider(self):
        self.commands.clear()
        info=self.manager.inspect(7,local=True)
        self.assertEqual(len(info['chapters']),2)
        self.assertFalse(any('fetchChapters' in query for query,_ in self.commands))
