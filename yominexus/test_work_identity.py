import unittest
from unittest.mock import patch
import work_identity as identity
import test_volume_automation as fixtures
import volume_automation as auto
import tome_jobs
import os
import time
import tempfile
import zipfile
from pathlib import Path

MAIN = '3a3cfc32-357e-4b50-a660-5ce4b58dfcbc'
OTHER = '263deeff-c010-4ac7-bc01-6341f3e698ac'


class WorkIdentityTests(unittest.TestCase):
    def graph(self, service, query, variables):
        return {'manga': {'url': '/manga/' + MAIN, 'source': {'name': 'MangaDex'}}}

    def test_only_explicit_mangadex_identifiers_are_used(self):
        self.assertEqual(identity.source_ids({}, self.graph, [1, 1]), {MAIN})
        self.assertIsNone(identity.mangadex_id('https://other.test/manga/' + MAIN))
        self.assertIsNone(identity.mangadex_id('https://mangadex.org.evil.test/title/' + MAIN))
        def other(*args):
            return {'manga': {'url': '/manga/' + MAIN, 'source': {'name': 'Other'}}}
        self.assertEqual(identity.source_ids({}, other, [1]), set())
        identity.validate({MAIN}, MAIN)
        with self.assertRaises(ValueError):
            identity.validate({MAIN, OTHER})

    def test_catalogue_sequel_or_prequel_cannot_override_downloaded_work(self):
        fixture = fixtures.AutomationPrototypeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        manager = fixture.manager
        manager.settings.update(assembly={'komga_library': 'lib'}, komga={'url': 'kg'})
        catalogue = {'content': [{'libraryId': 'lib', 'metadata': {
            'title': fixture.item['title'], 'links': [{'url': 'https://mangadex.org/title/' + OTHER}]}}]}
        with patch.object(manager, 'graph', side_effect=self.graph), patch.object(manager, 'request', return_value=catalogue):
            with self.assertRaisesRegex(ValueError, 'autre œuvre'):
                auto.prepare(manager, fixture.item, force=True)

    def test_saved_recipe_is_checked_before_any_archive_access(self):
        recipe = {'manga_id': 1, 'provider_id': OTHER, 'source_units': []}
        with self.assertRaisesRegex(ValueError, 'autre œuvre'):
            tome_jobs.inputs(recipe, {'suwayomi': {}}, self.graph)

    def test_deleted_catalogue_series_does_not_conflict_with_active_work(self):
        fixture = fixtures.AutomationPrototypeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        manager = fixture.manager
        manager.settings.update(assembly={'komga_library': 'lib'}, komga={'url': 'kg'})
        def series(identifier, deleted):
            return {'libraryId': 'lib', 'deleted': deleted, 'metadata': {
                'title': fixture.item['title'], 'links': [{'url': 'https://mangadex.org/title/' + identifier}]}}
        with patch.object(manager, 'graph', side_effect=self.graph), patch.object(manager, 'request',
                return_value={'content': [series(OTHER, True), series(MAIN, False)]}):
            self.assertEqual(auto.catalog_identity(manager, fixture.item)['mangadex'], MAIN)

    def test_saved_recipe_cannot_bypass_long_unit_review(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'chapter.cbz'
            with zipfile.ZipFile(path, 'w') as archive:
                for n in range(120):
                    archive.writestr(f'{n}.png', b'\x89PNG\r\n\x1a\nimage')
            os.utime(path, (time.time() - 1000, time.time() - 1000))
            recipe = {'manga_id': 1, 'folder': '.', 'chapters': ['1'],
                      'source_units': [{'number': '1', 'file': path.name}]}
            def graph(service, query, variables):
                if 'WorkIdentity' in query:
                    return {'manga': {}}
                return {'manga': {'chapters': {'nodes': [{'id': 1, 'chapterNumber': 1, 'isDownloaded': True}]}}}
            with patch.dict(os.environ, {'MANGA_ASSEMBLY_SOURCES': temporary}):
                with self.assertRaisesRegex(ValueError, 'Nature de l’unité'):
                    tome_jobs.inputs(recipe, {'suwayomi': {}}, graph)


if __name__ == '__main__':
    unittest.main()


class EditionLookupTests(unittest.TestCase):
    def test_only_edition_suffixes_are_removed(self):
        for suffix in (' – Edition Originale', ' (Perfect Edition)', ' Deluxe', ' - Collector', ' Kanzenban'):
            self.assertEqual(identity.split_edition('Akira' + suffix)[0], 'Akira')
        for title in ('Akira Club', 'Perfect Blue', 'Akira: Rebirth', 'Akira 2'):
            self.assertEqual(identity.split_edition(title), (title, ''))

    def test_edition_search_does_not_authorize_another_mapping(self):
        from unittest.mock import Mock
        manager = Mock(settings={})
        manager.graph.return_value = {'manga': {}}
        manager.request.side_effect = [
            {'data': [{'id': MAIN, 'attributes': {'title': {'en': 'Akira'}}}]},
            {'volumes': {}},
        ]
        item = {'title':'AKIRA – Edition Originale','manga_id':12}
        with patch.object(auto, 'catalog_identity', return_value={}), patch.object(auto, 'series_target', return_value=item['title']):
            _, ref, _ = auto.external_contents(manager, item)
        self.assertIn('title=AKIRA&', manager.request.call_args_list[0].args[1])
        self.assertEqual(ref['id'], MAIN)
        self.assertEqual(ref['origin'], 'edition_hint')
