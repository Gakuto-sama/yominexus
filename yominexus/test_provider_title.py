import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import tome_jobs
import work_identity


class ProviderTitleTests(unittest.TestCase):
    identifier = '00000000-0000-4000-8000-000000000001'

    def provider(self, title, aliases):
        return Mock(return_value={'data': {'id': self.identifier, 'type': 'manga',
            'attributes': {'title': {'ja-ro':title}, 'altTitles':aliases}}})

    def test_exact_or_alternate_title_only(self):
        request = self.provider('Aku no Hana', [{'en':'The Flowers of Evil'}, {'ja':'惡の華'}])
        for title in ('Aku no Hana', 'The Flowers of Evil', '惡の華', 'AKU NO HANA – Édition originale'):
            self.assertTrue(work_identity.matches_mangadex_title(request,self.identifier,title))
        for title in ('Flowers', 'The Flowers of Evil 2', '華', ''):
            self.assertFalse(work_identity.matches_mangadex_title(request,self.identifier,title))

    def test_japanese_particle_only_in_romanized_titles(self):
        match = work_identity.matches_mangadex_title
        req = self.provider('Kimama ni Majutsu o Kiwamemasu', [{'en':'This is o something'}])
        self.assertTrue(match(req,self.identifier,'Kimama ni Majutsu wo Kiwamemasu'))
        self.assertFalse(match(req,self.identifier,'Kimama ni Majutsu wo Kiwamemasu 2'))
        self.assertFalse(match(req,self.identifier,'This is wo something'))
        self.assertFalse(match(req,self.identifier,'Blame!'))
    def test_mismatch_and_outage_skip_komf_but_continue_publication(self):
        for request in (self.provider('Unrelated anthology', []), Mock(side_effect=TimeoutError)):
            with tempfile.TemporaryDirectory() as root:
                db = lambda: sqlite3.connect(Path(root)/'test.sqlite')
                tome_jobs.initialize(db)
                settings = {k:{'url':k} for k in ('komga','jellyfin','suwayomi','komf')}
                settings['assembly'] = {'enabled':True}
                targets = dict(assembly=settings['assembly'],komga='komga',jellyfin='jellyfin',komf='komf')
                recipe = dict(title='The Flowers of Evil',provider_id=self.identifier,manga_id=1,
                              server='suwayomi',volume='1',targets=targets,approved_in_ui=True)
                with db() as conn:
                    conn.execute("INSERT INTO mm_tome_jobs(id,request_id,recipe,state) VALUES(?,?,?,?)",
                                 ('test',1,json.dumps(recipe),'metadata'))
                tome_jobs._tick(settings,db,Mock(return_value={'manga':{}}),request,Mock())
                with db() as conn:
                    state,raw = conn.execute('SELECT state,result FROM mm_tome_jobs').fetchone()
                self.assertEqual(state,'jellyfin')
                self.assertTrue(json.loads(raw)['skip_external'])
                request.assert_called_once()
                self.assertEqual(request.call_args.args[1], 'manga/'+self.identifier)
