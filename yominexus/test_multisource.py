"""Isolated files and simulated service responses; no live library is changed."""
import errno
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
import zipfile
from unittest.mock import Mock, patch

import requests_manager as rm
import tome_jobs
import volume_builder
import volume_workflow


class MultiSourceTests(unittest.TestCase):
    def test_native_reclassification_requires_inactive_quarantined_output(self):
        import test_requests_manager as fixtures
        fixture = fixtures.WorkflowTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        manager = fixture.manager
        item = manager.accessible(fixture.create(chapters=[1])['requestId'], fixture.admin)
        root = Path(fixture.temp.name)
        reading = root / 'lecture'
        reading.mkdir()
        original = reading / 'wrong.cbz'
        copy = root / 'quarantine.cbz'
        copy.write_bytes(b'preserved')
        result = {'relative': 'wrong.cbz', 'content_review': {'status': 'quarantined',
                  'moved': [{'from': str(original), 'to': str(copy)}]}}
        with patch.dict(os.environ, {'MANGA_PUBLICATION_ROOT': str(root), 'MANGA_ASSEMBLY_OUTPUT': str(reading)}), \
                patch.object(tome_jobs, 'series_jobs', return_value=[('job', {}, 'error', result)]) as jobs:
            self.assertTrue(manager.native_reclassification_ready(item))
            original.write_bytes(b'still published')
            self.assertFalse(manager.native_reclassification_ready(item))
            original.unlink()
            jobs.return_value = [('job', {}, 'done', result)]
            self.assertFalse(manager.native_reclassification_ready(item))
            jobs.return_value = [('job', {}, 'error', result)]
            copy.unlink()
            self.assertFalse(manager.native_reclassification_ready(item))

    def test_native_title_handles_flattened_paginated_library(self):
        import test_requests_manager as fixtures
        fixture = fixtures.WorkflowTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        manager = fixture.manager
        item = manager.accessible(fixture.create(chapters=[1])['requestId'], fixture.admin)
        manager.settings.update(assembly={'jellyfin_library': 'jf', 'jellyfin_root': '/media'}, jellyfin={'secret': 'test'})
        book = {'Id': 'target', 'Path': '/media/' + item['title'] + '/Volume 1.cbz', 'Name': 'Volume 1'}
        responses = [{'Items': []}, {'Items': [{'Id': 'other', 'Path': '/elsewhere/Volume 1.cbz'}], 'TotalRecordCount': 2},
                     {'Items': [book], 'TotalRecordCount': 2}, None]
        with patch.object(manager, 'request', side_effect=responses) as request, \
                patch.object(tome_jobs, 'jellyfin_item', return_value=book.copy()), \
                patch.object(tome_jobs, 'jellyfin_volume_term', return_value='Tome'):
            self.assertTrue(manager.title_imported_volumes(item, {'Volume 1.cbz': 1}))
            self.assertIn('Recursive=true', request.call_args_list[1].args[1])
            self.assertIn('StartIndex=1', request.call_args_list[2].args[1])
            self.assertEqual(request.call_args.args[2]['Name'], item['title'] + ' · Tome 1')

    def test_native_volume_is_published_without_registering_it_as_a_chapter(self):
        import test_requests_manager as fixtures
        fixture = fixtures.WorkflowTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        manager = fixture.manager
        group = fixture.create(chapters=[1])['requestId']
        with manager.db() as db:
            db.execute("UPDATE mm_requests SET approval='manual',state='downloaded' WHERE id=?", (group,))
        item = manager.accessible(group, fixture.admin)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources, reading = root/'mangas', root/'lecture'
            folder = sources/item['source_name']/item['title']
            folder.mkdir(parents=True)
            reading.mkdir()
            source = folder/'Chapitre 1.cbz'
            with zipfile.ZipFile(source, 'w') as archive:
                archive.writestr('page.png', b'\x89PNG\r\n\x1a\nimage')
            manager.settings['assembly'] = {'enabled':True}
            with patch.dict(os.environ, {'MANGA_PUBLICATION_ROOT':str(root), 'MANGA_ASSEMBLY_SOURCES':str(sources),'MANGA_ASSEMBLY_OUTPUT':str(reading)}), \
                    patch.object(manager, 'local_chapters', return_value=[
                        {'id':1, 'name':'Chapitre 1', 'chapterNumber':1, 'isDownloaded':True}]):
                manager.publish_manga(item, sources, reading)
                self.assertTrue((reading/item['title']/source.name).samefile(source))
                self.assertEqual(len(rm.registered_chapters(manager.database, item)), 1)
                self.assertEqual(rm.native_volumes(manager.database, item), [])
                with self.assertRaises(ValueError):
                    manager.confirm_native_volume_batch(item, 'no')
                self.assertEqual(rm.verified_volume_units(manager.database,item), {})
                manager.confirm_native_volume_batch(item, 'yes', {'publisher':'Glénat', 'edition_name':'Couleur'})
                self.assertEqual(manager.edition_info(item)['publisher'], 'Glénat')
                # Recovery must not mistake the quarantined build's historical
                # withdrawal manifest for a still-published replacement.
                tome_jobs.initialize(manager.database)
                with manager.db() as db:
                    db.execute('INSERT INTO mm_tome_jobs(id,request_id,recipe,state,result) VALUES(?,?,?,?,?)',
                               ('quarantined', group, json.dumps({'server': item['server'], 'manga_id': item['manga_id']}),
                                'error', json.dumps({'withdrawal_manifest': [source.name], 'content_review': {'status': 'quarantined'}})))
                manager.publish_manga(item, sources, reading)
                self.assertFalse((reading/item['title']/source.name).exists())
                self.assertTrue((reading/item['title']/'Tome 1.cbz').samefile(source))
                self.assertEqual(rm.native_volumes(manager.database, item), [1])
                self.assertEqual(rm.registered_chapters(manager.database, item), [])
                self.assertEqual(manager.publish_manga(item, sources, reading), {'Tome 1.cbz': 1})
                self.assertTrue(source.exists())

    def test_native_title_uses_exact_path_and_preserves_a_locked_title(self):
        import test_requests_manager as fixtures
        fixture = fixtures.WorkflowTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        manager = fixture.manager
        item = manager.accessible(fixture.create(chapters=[1])['requestId'], fixture.admin)
        manager.settings.update(assembly={'jellyfin_library': 'jf', 'jellyfin_root': '/media'},
                                jellyfin={'secret': 'test'})
        folder = '/media/' + item['title']
        path = folder + '/Volume 1.cbz'
        book = {'Id': 'target', 'Path': path, 'Name': 'Volume 1'}
        responses = [{'Items': [{'Id': 'series', 'Path': folder}]},
                     {'Items': [{'Id': 'wrong', 'Path': '/other/Volume 1.cbz'}, book]}]
        with patch.object(manager, 'request', side_effect=[*responses, None]) as request, \
                patch.object(tome_jobs, 'jellyfin_item', return_value=book.copy()), \
                patch.object(tome_jobs, 'jellyfin_volume_term', return_value='Tome'):
            self.assertTrue(manager.title_imported_volumes(item, {'Volume 1.cbz': 1}))
            self.assertEqual(request.call_args.args[1], 'Items/target')
            self.assertEqual(request.call_args.args[2]['Name'], item['title'] + ' · Tome 1')
            self.assertEqual(request.call_args.args[2]['ForcedSortName'], tome_jobs.reading_sort(1, 'Tome 1', True))
        existing = dict(book, Name=item['title'] + ' · Tome 1', LockedFields=['Name'])
        for overrides in ({}, {'ForcedSortName': 'Custom'}, {'LockedFields': ['Name', 'SortName']}, {'LockData': True}):
            with patch.object(manager, 'request', side_effect=[*responses, None]) as request, \
                    patch.object(tome_jobs, 'jellyfin_item', return_value=dict(existing, **overrides)), \
                    patch.object(tome_jobs, 'jellyfin_volume_term', return_value='Tome'):
                self.assertTrue(manager.title_imported_volumes(item, {'Volume 1.cbz': 1}))
                self.assertEqual(request.call_count, 2 if overrides else 3)
                if not overrides:
                    self.assertLess(request.call_args.args[2]['ForcedSortName'], tome_jobs.reading_sort(374, 'Chapitre 374'))
        with patch.object(manager, 'request', side_effect=responses) as request, \
                patch.object(tome_jobs, 'jellyfin_item', return_value=dict(book, LockedFields=['Name'])), \
                patch.object(tome_jobs, 'jellyfin_volume_term', return_value='Tome'):
            self.assertTrue(manager.title_imported_volumes(item, {'Volume 1.cbz': 1}))
            self.assertEqual(request.call_count, 2)

    def test_two_providers_publish_build_and_retire_without_touching_originals(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources, reading = root/'mangas', root/'lecture'
            sources.mkdir(); reading.mkdir()
            def database():
                db = sqlite3.connect(root/'settings.sqlite')
                db.execute('CREATE TABLE IF NOT EXISTS settings(id TEXT PRIMARY KEY,payload TEXT)')
                db.execute('CREATE TABLE IF NOT EXISTS requests(user_id,manga_id,kind,title,created,PRIMARY KEY(user_id,manga_id,kind))')
                db.execute('CREATE TABLE IF NOT EXISTS request_downloads(manga_id PRIMARY KEY,chapters,state)')
                db.execute('CREATE TABLE IF NOT EXISTS volume_plans(id,series,edition,volume)')
                return db
            settings = {'suwayomi':{'url':'source'},'komga':{'url':'komga'},'komf':{},'jellyfin':{'url':'jellyfin','secret':'test'},
                        'assembly':{'enabled':True,'komga_library':'library','jellyfin_library':'jflib','komga_root':'/books','jellyfin_root':'/media'}}
            chapters = {7:[dict(id=1,chapterNumber=1,isDownloaded=True),dict(id=2,chapterNumber=2,isDownloaded=False)],
                        8:[dict(id=101,chapterNumber=1,isDownloaded=True),dict(id=102,chapterNumber=2,isDownloaded=True)]}
            def graph(service, query, variables=None, **kwargs):
                if 'LocalChapters' in query:
                    return {'manga':{'chapters':{'nodes':chapters[variables['id']]}}}
                if 'fetchChapters' in query:
                    return {'fetchChapters':{'chapters':chapters[variables['id']]}}
                if 'sources' in query:
                    return {'sources':{'nodes':[dict(id='a',name='Provider A',lang='fr'),dict(id='b',name='Provider B',lang='fr')]}}
                key = variables['id']
                return {'manga':dict(id=key,title='Une série' if key==7 else 'Alternate title',sourceId='a' if key==7 else 'b')}
            def request(service,path,*args,**kwargs):
                if path=='api/v1/series/series':
                    return dict(libraryId='library',url='/books/Une série',name='Une série')
                if kwargs.get('image'):
                    return 'image/png', b'\x89PNG\r\n\x1a\nimage'
                if path.startswith('Items?'):
                    return {'Items':[{'Id':'book','Path':'/media/Une série/Tome.cbz'}]}
                if path == 'api/v1/books/kgbook':
                    return {'libraryId':'library','url':'/books/Une série/Tome.cbz',
                            'media':{'status':'READY','pagesCount':2}}
                if path=='Items/book' and not args:
                    return {'Id':'book','Path':'/media/Une série/Tome.cbz','ImageTags':{'Primary':'present'}}
                return {}
            manager = rm.Manager(database,settings,graph,request,compare=lambda *args:[{'id':102}])
            admin = {'Id':'admin','Name':'Admin','Policy':{'IsAdministrator':True}}
            originals = []
            for provider,title,n in [('Provider A','Une série',1),('Provider B','Alternate title',2)]:
                folder = sources/provider/title
                folder.mkdir(parents=True)
                path = folder/f'Chapitre {n}.cbz'
                with zipfile.ZipFile(path,'w') as archive:
                    archive.writestr('page.png',b'\x89PNG\r\n\x1a\n'+bytes([n])*40)
                os.utime(path,(time.time()-1000,time.time()-1000))
                originals.append(path)
            hashes = [hashlib.sha256(path.read_bytes()).hexdigest() for path in originals]
            first = manager.handle('create',dict(id=7,kind='manga',chapters=[1,2]),admin)['requestId']
            second = manager.handle('create',dict(id=8,kind='complement',chapters=[102],series='series',edition='Français',confirmed=True),admin)['requestId']
            with manager.db() as db:
                db.execute("UPDATE mm_requests SET state='downloaded',approval='manual'")
                db.execute("INSERT INTO settings VALUES('main',?)",(json.dumps(settings),))
            with patch.dict(os.environ,{'MANGA_PUBLICATION_ROOT':str(root),'MANGA_ASSEMBLY_SOURCES':str(sources),'MANGA_ASSEMBLY_OUTPUT':str(reading)}):
                with manager.db() as db:
                    db.execute("UPDATE mm_requests SET state='partial' WHERE id=?",(first,))
                manager.publish_downloads()
                self.assertTrue((reading/'Une série'/'Chapitre 1.cbz').samefile(originals[0]))
                self.assertFalse((reading/'Une série'/'Chapitre 2.cbz').samefile(originals[0]))
                # Adopt pre-registry links by checking their original file identity.
                with manager.db() as db:
                    db.execute('DELETE FROM mm_chapter_files')
                    db.execute('DELETE FROM mm_publication WHERE request_id=?',(second,))
                manager.publish_downloads()
                with manager.db() as db:
                    item = dict(db.execute('SELECT * FROM mm_requests WHERE id=?',(first,)).fetchone())
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM mm_chapter_files').fetchone()[0],2)
                    self.assertEqual(db.execute('SELECT series FROM mm_series_targets WHERE request_id=?',(second,)).fetchone()[0],'Une série')
                for original in originals:
                    self.assertTrue((reading/'Une série'/original.name).samefile(original))
                self.assertFalse((reading/'Alternate title').exists())
                # Same-number replacement from another provider is not accepted.
                alternate = originals[1].parent/'Chapitre 1.cbz'
                alternate.write_bytes(originals[1].read_bytes())
                with manager.db() as db:
                    complement = dict(db.execute('SELECT * FROM mm_requests WHERE id=?',(second,)).fetchone())
                manager.publish_manga(dict(complement,scope='[101]'),sources,reading)
                self.assertTrue((reading/'Une série'/'Chapitre 1.cbz').samefile(originals[0]))
                _, combined, _, _ = volume_workflow.context({'request_id':first},settings,database,graph)
                self.assertEqual({str(c['chapterNumber']) for c in combined if c['isDownloaded']},{'1','2'})
                html = volume_workflow.overview(settings,database,'csrf')
                self.assertEqual(html.count('Rechercher les tomes'),1)
                form = dict(volume='1',chapters='1\n2',edition='fr',references='Reference checked',provider_id='')
                recipe = tome_jobs.recipe_from_form(item,form,volume_workflow.number,database)
                recipe_from_other = tome_jobs.recipe_from_form(complement,form,volume_workflow.number,database)
                self.assertEqual(recipe_from_other['title'],'Une série')
                self.assertEqual(tome_jobs.inputs(recipe_from_other,settings,graph)[0],originals)
                files, ids = tome_jobs.inputs(recipe,settings,graph)
                self.assertEqual(files,originals)
                self.assertEqual(ids,[1,102])
                chapters[8][1]['isDownloaded'] = False
                with self.assertRaises(ValueError):
                    tome_jobs.inputs(recipe,settings,graph)
                chapters[8][1]['isDownloaded'] = True
                output = reading/'Une série'/'Tome.cbz'
                result = volume_builder.build_volume(files,output,'Une série','1',['1','2'])
                result.update(relative='Une série/Tome.cbz',jellyfin_scan=True,komga_book='kgbook',chapter_ids=ids)
                recipe.update(id='job',targets={'assembly':settings['assembly'],'komga':'komga','komf':'','jellyfin':'jellyfin'})
                tome_jobs.initialize(database)
                with database() as db:
                    db.execute('INSERT INTO mm_tome_jobs(id,request_id,recipe,state,result) VALUES(?,?,?,?,?)',('job',first,json.dumps(recipe),'jellyfin',json.dumps(result)))
                tome_jobs._tick(settings,database,graph,request,Mock())
                settings['chapter_retirement'] = {'mode':'keep'}
                tome_jobs.withdraw_due_chapters(settings,database,request)
                self.assertTrue(all((output.parent / original.name).is_file() for original in originals))
                settings['chapter_retirement'] = {'mode':'delete','delete_originals':True,'delay_hours':48}
                tome_jobs.withdraw_due_chapters(settings,database,request)
                with database() as db:
                    state, detail = db.execute('SELECT state,detail FROM mm_tome_jobs').fetchone()
                    self.assertEqual(state,'done',detail)
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM mm_chapter_files WHERE retired=1').fetchone()[0],2)
                self.assertTrue(output.is_file())
                for original in originals:
                    self.assertTrue(original.is_file())
                    self.assertFalse((output.parent/original.name).exists())
                self.assertEqual([hashlib.sha256(path.read_bytes()).hexdigest() for path in originals],hashes)
                settings['chapter_retirement'] = {'enabled':True,'delay_hours':48}
                # A later publication does not resurrect covered chapters.
                manager.publish_manga(complement,sources,reading)
                self.assertFalse((output.parent/originals[1].name).exists())
                _, combined, _, _ = volume_workflow.context({'request_id':first},settings,database,graph)
                self.assertEqual({str(c['chapterNumber']) for c in combined if c['isDownloaded']},{'1','2'})
                output.rename(root/'Tome déplacé.cbz')
                tome_jobs.withdraw_due_chapters(settings,database,request)
                self.assertTrue(all((output.parent / original.name).samefile(original) for original in originals))
                with database() as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM mm_chapter_files WHERE retired=1').fetchone()[0],0)
                invalid = dict(recipe,source_units=[dict(recipe['source_units'][0],folder='../outside'),recipe['source_units'][1]])
                with self.assertRaises(ValueError):
                    tome_jobs.inputs(invalid,settings,graph)
                (root/'Tome déplacé.cbz').rename(output)
                settings['chapter_retirement'] = {'delete_originals':True,'delay_hours':0}
                original_tome = output.read_bytes()
                stamp = output.stat()
                output.write_bytes(bytes(len(original_tome)))
                os.utime(output, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                tome_jobs.withdraw_due_chapters(settings,database,request)
                self.assertTrue(all(path.exists() for path in originals))
                with database() as db:
                    saved = json.loads(db.execute('SELECT result FROM mm_tome_jobs').fetchone()[0])
                self.assertIn('archive CBZ',saved['retirement_error'])
                output.write_bytes(original_tome)
                os.utime(output, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                extra = root/'lien-inconnu.cbz'
                os.link(originals[0],extra)
                tome_jobs.withdraw_due_chapters(settings,database,request)
                with database() as db:
                    saved = json.loads(db.execute('SELECT result FROM mm_tome_jobs').fetchone()[0])
                self.assertIn('lien physique non identifié',saved['retirement_error'])
                self.assertTrue(all(path.exists() for path in originals))
                extra.unlink()
                unlink = Path.unlink
                def interrupt(path, *args, **kwargs):
                    if path == originals[1]:
                        raise PermissionError(errno.EACCES, 'permission denied', str(path))
                    return unlink(path, *args, **kwargs)
                with patch.object(Path, 'unlink', interrupt):
                    tome_jobs.withdraw_due_chapters(settings,database,request)
                self.assertFalse(originals[0].exists())
                self.assertTrue(originals[1].exists())
                with database() as db:
                    saved = json.loads(db.execute('SELECT result FROM mm_tome_jobs').fetchone()[0])
                self.assertIn('Accès en écriture refusé',saved['retirement_error'])
                self.assertNotIn(str(root),saved['retirement_error'])
                tome_jobs.withdraw_due_chapters(settings,database,request)
                with database() as db:
                    saved = json.loads(db.execute('SELECT result FROM mm_tome_jobs').fetchone()[0])
                self.assertNotIn('retirement_error',saved)
                self.assertTrue(output.is_file())
                self.assertFalse(any(path.exists() for path in originals))
                for entries in chapters.values():
                    for entry in entries:
                        entry['isDownloaded'] = False
                _, combined, _, missing = volume_workflow.context({'request_id':first},settings,database,graph)
                self.assertEqual(missing,0)
                self.assertEqual({c['chapterNumber'] for c in combined if c.get('tome_status')=='available'},{'1','2'})
                renamed = output.with_name('Relocated.cbz')
                output.rename(renamed)
                _, combined, _, missing = volume_workflow.context({'request_id':first},settings,database,graph)
                self.assertEqual(missing,0)
                renamed.rename(root/'outside.cbz')
                _, combined, _, missing = volume_workflow.context({'request_id':first},settings,database,graph)
                self.assertGreater(missing,0)
                with patch.dict(os.environ, {'MANGA_ASSEMBLY_OUTPUT':str(root/'offline')}):
                    item, _, _, missing = volume_workflow.context({'request_id':first},settings,database,graph)
                    self.assertEqual(missing,0)
                    self.assertIn('indisponible',item['preparation_block'])


if __name__=='__main__':
    unittest.main()
