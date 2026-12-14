import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from requests_manager import DEFAULT_POLICY, Manager, ModuleAccessDenied, module_allowed


class OfficialVariantTests(unittest.TestCase):
    def test_explicit_pair_within_selection_only(self):
        from requests_manager import preferred_chapter_ids
        a = dict(id=1, name='Ch. 6 - Title', chapterNumber=6, scanlator='unofficial')
        b = dict(id=2, name='Ch. 6 - (1r0n)', chapterNumber=6, scanlator='official')
        c = dict(id=3, name='Ch. 6.5', chapterNumber=6.5, scanlator='unofficial')
        for catalogue in ([a,b,c], [c,b,a]):
            self.assertEqual(preferred_chapter_ids(catalogue, [1,2,3]), [2,3])
            self.assertEqual(preferred_chapter_ids(catalogue, [1]), [1])
        for changed in (dict(scanlator=None), dict(name='Volume 6'), dict(name='Special 6')):
            self.assertEqual(preferred_chapter_ids([a,dict(b,**changed)], [1,2]), [1,2])
        self.assertEqual(preferred_chapter_ids([a,b,dict(b,id=4)], [1,2,4]), [1,2,4])
class WorkflowTests(unittest.TestCase):
    def test_partial_webtoon_publishes_only_downloaded_selected_episodes(self):
        group = self.create(chapters=[1, 2], kind='webtoon')['requestId']
        with self.manager.db() as db:
            db.execute("UPDATE mm_requests SET state='partial',approval='manual' WHERE id=?", (group,))
            row = db.execute("SELECT * FROM mm_requests WHERE id=?", (group,)).fetchone()
        root = Path(self.temp.name) / 'publication'
        folder = root / 'mangas' / row['source_name'] / row['title']
        folder.mkdir(parents=True)
        (root / 'webtoons').mkdir()
        for number in (1, 2, 3):
            with ZipFile(folder / f'Chapitre {number}.cbz', 'w') as archive:
                archive.writestr('1.jpg', b'page')
        self.settings['jellyfin'] = {'secret': 'test'}
        catalogue = [dict(id=n, chapterNumber=n, isDownloaded=n != 2) for n in (1, 2, 3)]
        with patch.dict(os.environ, {'MANGA_PUBLICATION_ROOT': str(root)}), \
                patch.object(self.manager, 'local_chapters', return_value=catalogue), \
                patch.object(self.manager, 'request') as request:
            self.manager.publish_downloads()
        target = root / 'webtoons' / folder.name
        if os.name == 'posix':
            self.assertEqual(target.stat().st_mode & 0o777, 0o755)
        self.assertEqual([path.name for path in target.iterdir()], ['Chapitre 1.cbz'])
        self.assertTrue((target / 'Chapitre 1.cbz').samefile(folder / 'Chapitre 1.cbz'))
        request.assert_called_once_with(self.settings['jellyfin'], 'Library/Refresh',
                                        method='POST', jellyfin_token='test')

    def test_webtoon_scan_uses_only_the_selected_library_on_the_current_server(self):
        group = self.create(chapters=[1], kind='webtoon')['requestId']
        root = Path(self.temp.name) / 'publication'
        (root / 'mangas').mkdir(parents=True)
        self.settings.update(komga={'url':'http://komga.test'}, jellyfin={'secret':'test'})
        with self.manager.db() as db:
            db.execute("UPDATE mm_requests SET state='downloaded',approval='manual' WHERE id=?", (group,))
            db.execute("INSERT OR REPLACE INTO settings VALUES ('webtoon',?)",
                       (json.dumps(dict(server='http://komga.test', id='webtoons')),))
        with patch.dict(os.environ, {'MANGA_PUBLICATION_ROOT':str(root)}), patch.object(self.manager,'publish_webtoon'), patch.object(self.manager,'request') as request:
            self.manager.publish_downloads()
            self.manager.publish_downloads()
            self.assertEqual([call.args[1] for call in request.call_args_list],
                             ['Library/Refresh', 'api/v1/libraries/webtoons/scan'])
            with self.manager.db() as db:
                db.execute('DELETE FROM mm_publication WHERE request_id=?', (group,))
            self.settings['komga']['url'] = 'http://other.test'
            request.reset_mock()
            self.manager.publish_downloads()
            self.assertEqual([call.args[1] for call in request.call_args_list], ['Library/Refresh'])

    def test_admin_quota_only_bypasses_daily_limit(self):
        from requests_manager import REQUEST_ADMIN
        group = self.create(chapters=[1])['requestId']
        admin = dict(Id="jf-admin", Policy={"IsAdministrator": True})
        with self.manager.db() as db:
            for account in [self.user, admin, REQUEST_ADMIN]:
                self.manager.event(db, group, account['Id'], 'automatic')
            self.manager.event(db, group, self.user['Id'], 'approve')
            db.execute("INSERT INTO mm_events(request_id,actor,action,detail,created) VALUES(?, 'old', 'automatic', '', date('now','-1 day'))", (group,))
        self.assertEqual(self.manager.daily_usage(), {self.user['Id']: 1, admin['Id']: 1, REQUEST_ADMIN['Id']: 1})
        policy = dict(DEFAULT_POLICY, automatic=True, allUsers=True, allSources=True, dailyQuota=1)
        item = dict(kind='manga', language='fr', source_id='source')
        for account in (admin, REQUEST_ADMIN):
            self.assertIn('Quota', self.manager.eligibility(item, account, policy, 1))
            enabled = dict(policy, adminQuotaExempt=True)
            self.assertEqual(self.manager.eligibility(item, account, enabled, 1), '')
            for change in (dict(paused=True), dict(automatic=False), dict(allUsers=False),
                           dict(allSources=False), dict(languages=[]), dict(kinds=[])):
                self.assertTrue(self.manager.eligibility(item, account, dict(enabled, **change), 1))
        self.assertIn('Quota', self.manager.eligibility(item, self.user, enabled, 1))
        self.assertIn('Quota', self.manager.eligibility(item, dict(self.user, Policy={'IsAdministrator': 'true'}), enabled, 1))

    def test_admin_quota_setting_round_trip(self):
        import admin_ui
        policy = self.manager.policy()
        self.assertFalse(policy['adminQuotaExempt'])
        with self.assertRaises(ValueError):
            self.manager.save_policy({'policy': dict(policy, adminQuotaExempt='true')})
        for flag in (True, False):
            self.manager.save_policy({'policy': dict(policy, adminQuotaExempt=flag)})
            policy = self.manager.policy()
            self.assertIs(policy['adminQuotaExempt'], flag)
            html = admin_ui.policy_form(policy, [], [], 'csrf')
            self.assertEqual('name="adminQuotaExempt" checked' in html, flag)

    def test_webtoon_is_exempt_from_manga_quota(self):
        group = self.create(chapters=[1])['requestId']
        with self.manager.db() as db:
            self.manager.event(db, group, self.user['Id'], 'automatic')
        policy = dict(DEFAULT_POLICY, automatic=True, allUsers=True, allSources=True, dailyQuota=1)
        item = dict(kind='manga', language='fr', source_id='source')
        self.assertIn('Quota', self.manager.eligibility(item, self.user, policy, 1))
        self.assertEqual(self.manager.eligibility(dict(item, kind='webtoon'), self.user, policy, 250), '')

    def test_transfer_failure_explains_the_diagnostic_limit_without_guessing_a_cause(self):
        group = self.create()['requestId']
        with self.manager.db() as db:
            db.execute("UPDATE mm_requests SET state='queued' WHERE id=?", (group,))
            db.execute("INSERT INTO mm_transfer_status(request_id,state) VALUES(?,'error')", (group,))
        item = self.call(account=self.user)['items'][0]
        self.assertIn('cause du fournisseur n’est pas exposée', item['transfer']['detail'])
        self.assertIn('relance manuelle', item['transfer']['detail'])
        self.assertNotIn('502', item['transfer']['detail'])

    def test_completed_transfer_clears_failed_publication_backoff(self):
        group = self.create(chapters=[1])['requestId']
        with self.manager.db() as db:
            db.execute("UPDATE mm_requests SET state='queued',approval='manual' WHERE id=?", (group,))
            db.execute('CREATE TABLE mm_publication(request_id INTEGER PRIMARY KEY,done INTEGER,detail TEXT,checked TEXT)')
            db.execute("INSERT INTO mm_publication VALUES(?,0,'Dossier fournisseur absent',CURRENT_TIMESTAMP)", (group,))
        self.downloaded.add(1)
        self.manager.refresh(group, self.admin)
        with self.manager.db() as db:
            self.assertEqual(db.execute('SELECT state FROM mm_requests WHERE id=?',(group,)).fetchone()[0], 'downloaded')
            self.assertIsNone(db.execute('SELECT 1 FROM mm_publication WHERE request_id=?',(group,)).fetchone())

    def test_downloaded_complement_is_published_and_scanned_once(self):
        from unittest.mock import patch, Mock
        group = self.create(account=self.admin, chapters=[2,3], kind='complement',
                            series='series', edition='fr', confirmed=True)['requestId']
        with self.manager.db() as db:
            db.execute("UPDATE mm_requests SET state='downloaded',approval='manual' WHERE id=?", (group,))
        root = Path(self.temp.name)/'publication'
        (root/'mangas').mkdir(parents=True)
        (root/'lecture').mkdir()
        self.settings.update(assembly={'komga_library':'kg','jellyfin_library':'jf'},
                             komga={'url':'http://komga.test'}, jellyfin={'url':'http://jellyfin.test','secret':'test'})
        calls = Mock()
        with patch.dict(os.environ, {'MANGA_PUBLICATION_ROOT':str(root)}), patch.object(self.manager,'publish_manga',return_value={}) as publish, patch.object(self.manager,'request',calls):
            self.manager.publish_downloads()
            self.manager.publish_downloads()
        publish.assert_called_once()
        self.assertEqual(publish.call_args.args[0]['id'],group)
        self.assertEqual(calls.call_count,2)
        self.assertIn('/scan',calls.call_args_list[0].args[1])
        self.assertEqual(calls.call_args_list[1].args[1],'Library/Refresh')
        with self.manager.db() as db:
            self.assertEqual(db.execute('SELECT done FROM mm_publication WHERE request_id=?',(group,)).fetchone()[0],1)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / 'settings.sqlite')
        self.settings = {'suwayomi': {'url': 'http://suwayomi.test'}, 'jellyfin': {}}
        self.user = {'Id': 'alice', 'Name': 'Alice', 'Policy': {}}
        self.bob = {'Id': 'bob', 'Name': 'Bob', 'Policy': {}}
        self.admin = {'Id': 'admin', 'Name': 'Admin', 'Policy': {'IsAdministrator': True}}
        self.downloaded = set()
        self.enqueues = []
        self.fail_enqueue = False
        self.manager = self.make_manager()

    def database(self):
        db = sqlite3.connect(self.path)
        db.execute('CREATE TABLE IF NOT EXISTS settings(id TEXT PRIMARY KEY,payload TEXT NOT NULL)')
        db.execute('''CREATE TABLE IF NOT EXISTS requests(user_id TEXT,manga_id INTEGER,kind TEXT,title TEXT,
                   created TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(user_id,manga_id,kind))''')
        db.execute('CREATE TABLE IF NOT EXISTS request_downloads(manga_id INTEGER PRIMARY KEY,chapters TEXT,state TEXT)')
        return db

    def graph(self, service, query, variables=None):
        if 'enqueueChapterDownloads' in query:
            self.enqueues.append(variables['ids'])
            if self.fail_enqueue:
                raise OSError('timeout after acceptance')
            return {'enqueueChapterDownloads': {'downloadStatus': {}}}
        if 'LocalChapters' in query:
            return {'manga': {'chapters': {'nodes': [
                {'id': n, 'name': 'Chapitre ' + str(n), 'chapterNumber': n / 2, 'isDownloaded': n in self.downloaded}
                for n in range(1, 121)]}}}
        if 'fetchChapters' in query:
            return {'fetchChapters': {'chapters': [
                {'id': n, 'name': 'Chapitre ' + str(n), 'chapterNumber': n / 2, 'isDownloaded': n in self.downloaded}
                for n in range(1, 121)]}}
        if 'sources' in query:
            return {'sources': {'nodes': [{'id': 'src', 'name': 'Source FR', 'lang': 'fr'}]}}
        return {'manga': {'id': variables['id'], 'title': 'Une série', 'sourceId': 'src'}}

    def make_manager(self):
        return Manager(self.database, self.settings, self.graph, lambda *a, **k: [],
                       compare=lambda series, manga: [{'id': 2}, {'id': 3}])

    def call(self, action='mine', account=None, **body):
        return self.manager.handle('list', {'action': action, **body}, account or self.admin)

    def create(self, account=None, chapters=None, **extra):
        return self.manager.handle('create', {'id': 7, 'kind': 'manga', 'chapters': chapters or [1, 2], **extra}, account or self.user)

    def automatic(self, **overrides):
        policy = {**DEFAULT_POLICY, 'automatic': True, 'users': ['alice'], 'sources': ['src'], **overrides}
        return self.call('savePolicy', policy=policy)['policy']

    def test_shared_request_preserves_names_and_does_not_download_manually(self):
        first = self.create()
        second = self.create(self.bob)
        self.create()
        self.assertEqual(first['requestId'], second['requestId'])
        row = self.call('queue')['items'][0]
        self.assertEqual(row['count'], 2)
        self.assertEqual({p['name'] for p in row['participants']}, {'Alice', 'Bob'})
        self.assertEqual(self.enqueues, [])

    def test_automatic_approval_is_recorded_and_enqueued_once(self):
        self.automatic()
        group = self.create()['requestId']
        self.create(self.bob)
        self.create()
        self.assertEqual(self.enqueues, [[1, 2]])
        detail = self.call('detail', requestId=group)
        self.assertEqual(detail['item']['approval'], 'automatic')
        self.assertTrue(any(e['action'] == 'automatic' for e in detail['events']))

    def test_module_access_defaults_and_selected_accounts(self):
        self.assertTrue(module_allowed(self.settings, self.user))
        self.settings["module_access"] = {"allUsers": False, "users": [self.user["Id"]]}
        self.assertTrue(module_allowed(self.settings, self.user))
        self.assertFalse(module_allowed(self.settings, self.bob))
        self.assertTrue(module_allowed(self.settings, self.admin))
        disabled = {**self.admin, "Policy": {"IsAdministrator": True, "IsDisabled": True}}
        self.assertFalse(module_allowed(self.settings, disabled))

    def test_source_access_is_independent_of_automatic_approval(self):
        self.automatic()
        self.settings["module_access"] = {"allSources": False, "sources": []}
        with self.assertRaises(ModuleAccessDenied):
            self.create()
        self.assertEqual(self.enqueues, [])
        self.settings["module_access"]["sources"] = ["src"]
        result = self.create()
        self.assertEqual(self.call('detail', requestId=result['requestId'])['item']['approval'], 'automatic')

    def test_empty_allowlists_and_quotas_do_not_auto_approve(self):
        self.automatic(users=[])
        self.create()
        self.assertEqual(self.enqueues, [])
        policy = self.call('policy')['policy']
        policy.update(users=['alice'], dailyQuota=1)
        self.call('savePolicy', policy=policy)
        self.create(chapters=[3])
        self.create(chapters=[4])
        self.assertEqual(self.enqueues, [[3]])
        self.assertIn('Quota', self.call('queue')['items'][0]['reason'])

    def test_policy_update_does_not_launch_historical_pending_requests(self):
        self.create()
        self.automatic()
        self.assertEqual(self.enqueues, [])
        self.assertEqual(self.call('queue')['items'][0]['state'], 'pending')

    def test_uncertain_enqueue_survives_restart_and_cannot_be_resent(self):
        self.automatic()
        self.fail_enqueue = True
        group = self.create()['requestId']
        self.manager = self.make_manager()
        self.assertEqual(self.call('queue')['items'][0]['state'], 'unconfirmed')
        with self.assertRaises(ValueError): self.call('submit', requestId=group)
        self.assertEqual(len(self.enqueues), 1)
        self.downloaded.update([1, 2])
        detail = self.call('refresh', requestId=group)
        self.assertEqual(detail['item']['status'], 'Téléchargement terminé')

    def test_overlapping_requests_reserve_chapters_across_groups(self):
        self.automatic()
        self.create(chapters=[1, 2])
        self.create(chapters=[2, 3])
        self.assertEqual(self.enqueues, [[1, 2], [3]])

    def test_long_request_is_batched_without_resending_held_chapters(self):
        group = self.create(chapters=list(range(1, 121)))['requestId']
        self.call('approve', requestId=group)
        self.call('submit', requestId=group)
        self.call('submit', requestId=group)
        self.call('submit', requestId=group)
        self.assertEqual([len(x) for x in self.enqueues], [50, 50, 20])
        self.assertEqual(len({n for batch in self.enqueues for n in batch}), 120)

    def test_admin_operations_and_other_people_history_are_restricted(self):
        group = self.create()['requestId']
        for action in ['approve', 'reject', 'submit', 'policy', 'queue']:
            with self.assertRaises(PermissionError): self.call(action, account=self.bob, requestId=group)
        with self.assertRaises(PermissionError): self.call('detail', account=self.bob, requestId=group)

    def test_pause_blocks_automatic_and_manual_transfers(self):
        self.automatic(paused=True)
        group = self.create()['requestId']
        self.call('approve', requestId=group)
        with self.assertRaises(ValueError): self.call('submit', requestId=group)
        self.assertEqual(self.enqueues, [])

    def test_complements_are_rechecked_and_keep_fractions(self):
        with self.assertRaises(PermissionError):
            self.create(kind='complement', edition='FR', confirmed=True, series='series')
        with self.assertRaises(ValueError):
            self.create(self.admin, chapters=[1], kind='complement', edition='FR', confirmed=True, series='series')
        with self.assertRaises(ValueError):
            self.create(self.admin, chapters=[2, 3], kind='complement', series='series')
        self.create(self.admin, chapters=[2, 3], kind='complement', confirmed=True, series='series')
        self.assertEqual(self.call('queue')['items'][0]['chapterCount'], 2)

    def test_legacy_migration_preserves_people_and_uncertain_batch(self):
        with closing(self.database()) as db, db:
            db.execute("DELETE FROM settings WHERE id='requests_v2_migrated'")
            db.execute("INSERT INTO requests(user_id,manga_id,kind,title) VALUES('old',9,'webtoon','Historique')")
            db.execute("INSERT INTO request_downloads VALUES(9,'[1,2]','unconfirmed')")
        self.manager = self.make_manager()
        self.manager = self.make_manager()
        rows = self.call('queue')['items']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['state'], 'unconfirmed')
        self.assertEqual(rows[0]['participants'][0]['name'], 'Compte indisponible')
        self.assertTrue(Path(self.path + '.pre-requests-v2.sqlite').is_file())
        with closing(self.database()) as db, db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM requests').fetchone()[0], 1)

    def test_withdraw_only_removes_own_participation(self):
        group = self.create()['requestId']
        self.create(self.bob)
        self.call('withdraw', account=self.user, requestId=group)
        row = self.call('queue')['items'][0]
        self.assertEqual(row['count'], 1)
        self.assertEqual(row['participants'][0]['name'], 'Bob')
        self.assertEqual(self.call(account=self.user)['items'], [])

    def test_policy_concurrent_edit_is_rejected(self):
        stale = self.call('policy')['policy']
        self.automatic()
        with self.assertRaises(ValueError): self.call('savePolicy', policy=stale)

    def test_legacy_request_can_receive_an_explicit_selection_without_losing_people(self):
        with closing(self.database()) as db, db:
            db.execute("DELETE FROM settings WHERE id='requests_v2_migrated'")
            db.execute("INSERT INTO requests(user_id,manga_id,kind,title,created) VALUES('alice',7,'manga','Old','2025-01-01 00:00:00')")
            db.execute("INSERT INTO requests(user_id,manga_id,kind,title) VALUES('bob',7,'manga','Old')")
        self.manager = self.make_manager()
        group = self.call('queue')['items'][0]['id']
        result = self.create(requestId=group)
        self.assertEqual(result['requestId'], group)
        row = self.call('queue')['items'][0]
        self.assertEqual(row['count'], 2)
        self.assertEqual(row['chapterCount'], 2)
        self.assertEqual(row['created'], '2025-01-01 00:00:00')
        self.assertEqual(self.enqueues, [])


    def test_all_users_and_sources_auto_download_without_individual_allowlists(self):
        self.automatic(allUsers=True, allSources=True, users=[], sources=[])
        self.create(account=self.bob)
        self.assertEqual(self.enqueues, [[1, 2]])

    def test_selected_users_are_still_restricted(self):
        self.automatic(allUsers=False, allSources=True)
        self.create(account=self.bob)
        self.assertEqual(self.enqueues, [])

    def test_manual_one_click_approval_submits_once(self):
        group = self.create()['requestId']
        self.call('approveAndSubmit', requestId=group)
        self.assertEqual(self.enqueues, [[1, 2]])
        with self.assertRaises(ValueError):
            self.call('approveAndSubmit', requestId=group)
        self.assertEqual(len(self.enqueues), 1)

    def test_non_admin_cannot_approve_and_download(self):
        group = self.create()['requestId']
        with self.assertRaises(PermissionError):
            self.call('approveAndSubmit', account=self.user, requestId=group)
        self.assertEqual(self.enqueues, [])

    def test_automatic_batches_continue_after_verified_completion(self):
        self.automatic(allUsers=True, allSources=True, maxChapters=2)
        group = self.create(chapters=[1, 2, 3, 4, 5])['requestId']
        self.assertEqual(self.enqueues, [[1, 2]])
        self.call('downloads')
        self.assertEqual(self.enqueues, [[1, 2]])
        self.downloaded.update([1, 2])
        self.manager.tick_downloads(self.admin)
        data = self.call('downloads')
        self.assertEqual(self.enqueues, [[1, 2], [3, 4]])
        self.assertEqual(data['items'][0]['progress']['downloaded'], 2)
        self.downloaded.update([3, 4])
        self.manager.tick_downloads(self.admin)
        self.call('downloads')
        self.assertEqual(self.enqueues, [[1, 2], [3, 4], [5]])


    def test_preferences_are_isolated_by_account(self):
        self.call('savePreferences', account=self.user, preferences={'kind':'webtoon','source':'FR'})
        self.assertEqual(self.call(account=self.user)['preferences']['kind'],'webtoon')
        self.assertEqual(self.call(account=self.bob)['preferences'],{})

    def test_download_status_distinguishes_error_and_absent_from_queued(self):
        group = self.create()['requestId']
        self.call('approveAndSubmit', requestId=group)
        self.manager.download_status = lambda: {'state':'STARTED','queue':[{'state':'ERROR','chapter':{'id':1}}]}
        self.call('refresh',requestId=group)
        row=self.call('queue')['items'][0]
        self.assertEqual(row['transfer']['state'],'error')
        self.assertIn('Échec',row['status'])
        self.manager.download_status = lambda: {'state':'STOPPED','queue':[]}
        self.call('refresh',requestId=group)
        self.assertEqual(self.call('queue')['items'][0]['transfer']['state'],'absent')

    def test_retry_rechecks_remote_queue_before_any_resubmission(self):
        group = self.create()['requestId']
        self.call('approveAndSubmit',requestId=group)
        self.manager.download_status=lambda: {'state':'STARTED','queue':[{'state':'DOWNLOADING','chapter':{'id':1}}]}
        with self.assertRaises(ValueError):self.call('retry',requestId=group)
        self.assertEqual(len(self.enqueues),1)
        self.manager.download_status=lambda: {'state':'STOPPED','queue':[]}
        self.call('retry',requestId=group)
        self.assertEqual(len(self.enqueues),2)
        self.call('refresh',requestId=group)
        self.assertTrue(self.call('queue',state='blocked')['items'])

    def test_search_badges_use_exact_source_identity(self):
        self.create()
        items=self.manager.search_badges([{'id':7,'title':'Same'},{'id':8,'title':'Same'}])
        self.assertIn('Alice',items[0]['requestedLabel'])
        self.assertEqual(items[1]['requestedLabel'],'')


if __name__ == '__main__': unittest.main()
