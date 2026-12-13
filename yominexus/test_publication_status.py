import json
import unittest
from unittest.mock import patch

import i18n
import publication_status as ps
import series_ui
import test_requests_manager as fixtures


class PublicationStatusTests(unittest.TestCase):
    def setUp(self):
        f = fixtures.WorkflowTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.m = f.manager
        self.f = f
        group = f.create()['requestId']
        self.m.settings.update(jellyfin=dict(url='http://jf.test', secret='server'),
                               assembly=dict(jellyfin_library='books', jellyfin_root='/manga'))
        with self.m.db() as db:
            db.execute("UPDATE mm_requests SET state='downloaded',approval='manual',title='Pepper&Carrot'")
            self.row = dict(db.execute('SELECT * FROM mm_requests WHERE id=?', (group,)).fetchone())
            db.execute("CREATE TABLE mm_publication(request_id INTEGER PRIMARY KEY,done INTEGER,detail TEXT)")
            db.execute("INSERT INTO mm_publication VALUES (?,1,'legacy')", (group,))
            db.execute("CREATE TABLE mm_tome_jobs(recipe TEXT,result TEXT,state TEXT)")
        self.books = []
        self.m.request = self.lookup
        self.enterContext(patch.object(ps, '_snapshot', {}))
        self.enterContext(patch.object(ps, '_next', 0))
        self.enterContext(patch.dict(ps.os.environ, {'MANGA_PUBLICATION_ROOT': ''}))

    def lookup(self, service, path, **kwargs):
        self.assertTrue(path.startswith('Items?'))
        return {'Items': self.books}

    def add_book(self, n):
        name = f'Chapter {n}.cbz'
        self.books.append(dict(Type='Book', Id=str(n), Path='/manga/Pepper&Carrot/' + name))
        with self.m.db() as db:
            db.execute("INSERT INTO mm_chapter_files VALUES (?,?,?,?,?,?,?,?,?,0)",
                       (self.m.server,'Pepper&Carrot',str(n),'folder',name,name,7,n,'Source'))

    def card(self):
        return series_ui.connector_cards(self.m, self.f.user)['items'][0]

    def test_existing_request_is_reconciled_without_resubmitting(self):
        self.add_book(1)
        self.add_book(2)
        ps.refresh(self.m)
        with i18n.using('en'):
            self.assertEqual(self.card()['status'], 'Available in Jellyfin')
        self.assertEqual(self.f.call('detail', requestId=self.row['id'])['item']['status'], 'Disponible dans Jellyfin')
        self.assertEqual(series_ui.progress_snapshot(self.m, self.row)['status'], 'Disponible dans Jellyfin')
        self.assertEqual(self.f.enqueues, [])

    def test_user_scope_hides_unreadable_book(self):
        self.add_book(1)
        self.add_book(2)
        ps.refresh(self.m)
        self.m.viewer = set()
        item = self.card()
        visible = self.books.pop()
        ps.visible_statuses(self.m, self.f.user, 'token', [item])
        self.assertEqual(item['status'], 'Téléchargement terminé')
        self.books.append(visible)
        ps.visible_statuses(self.m, self.f.user, 'token', [item])
        self.assertEqual(item['status'], 'Disponible dans Jellyfin')

    def test_missing_book_requires_recheck_and_outage_is_not_failure(self):
        self.add_book(1)
        with patch.object(ps.time, 'monotonic', return_value=100):
            ps.refresh(self.m)
            self.assertEqual(self.card()['status'], 'Import en cours')
        with patch.object(ps.time, 'monotonic', return_value=750):
            ps.refresh(self.m)
            self.assertEqual(self.card()['status'], 'Import à vérifier')
        with patch.object(ps.time, 'monotonic', return_value=900):
            self.m.request = lambda *a, **k: (_ for _ in ()).throw(OSError())
            ps.refresh(self.m)
            self.assertIn('en attente', self.card()['status'])

    def test_count_only_distinct_assembled_books_with_matching_path_and_id(self):
        with self.m.db() as db:
            for n in (1, 2, 2):
                path = f'Pepper&Carrot/Volume {n}.cbz'
                db.execute("INSERT INTO mm_tome_jobs VALUES (?,?,'done')", (
                    json.dumps(dict(server=self.m.server,manga_id=7)),
                    json.dumps(dict(relative=path,chapter_ids=[n],jellyfin_item=str(n)))))
                if len(self.books) < n:
                    self.books.append(dict(Id=str(n),Type='Book',Path='/manga/' + path))
        ps.refresh(self.m)
        self.assertEqual(self.card()['status'], '2 tomes assemblés et disponibles')
        self.books[1]['Id'] = 'other'
        ps._next = 0
        ps.refresh(self.m)
        self.assertEqual(self.card()['status'], '1 tome assemblé et disponible · Import en cours')

    def test_only_a_recorded_failure_marks_publication_failed(self):
        with self.m.db() as db:
            db.execute('UPDATE mm_publication SET done=0')
        self.assertEqual(self.card()['status'], 'Import en cours')
        with self.m.db() as db:
            db.execute('CREATE TABLE mm_publication_failures(request_id INTEGER PRIMARY KEY)')
            db.execute('INSERT INTO mm_publication_failures VALUES (?)', (self.row['id'],))
        self.assertEqual(self.card()['status'], 'Échec de la publication')

    def test_duplicate_path_does_not_confirm_a_book(self):
        self.add_book(1)
        self.add_book(2)
        self.books.append({**self.books[0], 'Id': 'other'})
        ps.refresh(self.m)
        self.assertEqual(self.card()['status'], 'Import en cours')

    def test_other_provider_only_counts_in_same_language_and_destination(self):
        self.add_book(1)
        self.add_book(2)
        with self.m.db() as db:
            db.execute("UPDATE mm_chapter_files SET manga_id=8, number='1.0' WHERE chapter_id=2")
            db.execute("INSERT INTO mm_requests(fingerprint,manga_id,kind,title,server,source_id,source_name,language,scope,edition,state,approval) SELECT 'other',8,kind,title,server,source_id,source_name,'ja',scope,edition,state,approval FROM mm_requests")
        ps.refresh(self.m)
        self.assertEqual(self.card()['status'], 'Import en cours')
        with self.m.db() as db:
            db.execute("UPDATE mm_requests SET language=?", (self.row['language'],))
        ps._next = 0
        ps.refresh(self.m)
        self.assertEqual(self.card()['status'], 'Disponible dans Jellyfin')
