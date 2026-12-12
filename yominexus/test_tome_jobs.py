import unittest,tempfile,zipfile,hashlib,os,json,time
from pathlib import Path
from unittest.mock import patch
import volume_builder,tome_jobs

class AssemblyTests(unittest.TestCase):
    def test_generated_jellyfin_volume_titles_survive_refresh_without_overwriting_custom_names(self):
        item = {'Name': 'Volume 1', 'LockedFields': ['Overview']}
        self.assertTrue(tome_jobs.set_jellyfin_volume_title(item, 'Example', 'Tome 1'))
        self.assertEqual(item['Name'], 'Example · Tome 1')
        self.assertEqual(item['LockedFields'], ['Overview', 'Name'])
        self.assertFalse(tome_jobs.set_jellyfin_volume_title(item, 'Different', 'Tome 2'))
        for protected in [{'Name': 'Mon titre', 'LockedFields': ['Name']}, {'Name': 'Mon titre', 'LockData': True}]:
            self.assertFalse(tome_jobs.set_jellyfin_volume_title(protected, 'Example', 'Tome 1'))
            self.assertEqual(protected['Name'], 'Mon titre')

    def test_indexed_mangadex_id_requires_unique_reference_in_target_library(self):
        id1 = 'e896c48c-3150-437d-ba57-d8567eb399ae'
        id2 = '7d1ef2c2-2536-4e8c-8146-5f94c5b9e237'
        settings = {'assembly': {'komga_library': 'lib'}, 'komga': {}}
        link = {'url': f'https://mangadex.org/title/{id1}/chainsaw-man'}
        series = {'libraryId': 'lib', 'metadata': {'links': [link]}}
        def request(service, path):
            self.assertEqual(path, 'api/v1/series/indexed')
            return series
        self.assertEqual(tome_jobs.indexed_mangadex_id(settings, request, 'indexed'), id1)
        series['metadata']['links'].append({'url': f'https://mangadex.org/title/{id2}'})
        self.assertEqual(tome_jobs.indexed_mangadex_id(settings, request, 'indexed'), '')
        series.update(libraryId='other', metadata={'links': [link]})
        self.assertEqual(tome_jobs.indexed_mangadex_id(settings, request, 'indexed'), '')

    def test_jellyfin_volume_term_uses_destination_library_language(self):
        settings = {'assembly': {'jellyfin_library': 'lib'}, 'jellyfin': {'secret': 'test'}}
        for language, expected in [('fr-FR', 'Tome'), ('en-GB', 'Volume'), (None, 'Tome')]:
            with self.subTest(language=language):
                def request(service, path, **kwargs):
                    return [{'ItemId': 'other', 'LibraryOptions': {'PreferredMetadataLanguage': 'en'}},
                            {'ItemId': 'lib', 'LibraryOptions': {'PreferredMetadataLanguage': language}}]
                self.assertEqual(tome_jobs.jellyfin_volume_term(settings, request), expected)

    def test_cover_recovery_preserves_dedicated_choices_and_checks_image_hash(self):
        import sqlite3
        for selected,matching in [('GENERATED',True),('GENERATED',False),('USER_UPLOADED',True),('SIDECAR',True)]:
            with self.subTest(selected=selected,matching=matching),tempfile.TemporaryDirectory() as root:
                database=lambda:sqlite3.connect(str(Path(root)/'db'))
                tome_jobs.initialize(database)
                cfg={'enabled':True,'komga_library':'lib','komga_root':'/books'}
                settings={'assembly':cfg,'komga':{'url':'kg'},'suwayomi':{'url':'source'}}
                recipe={'server':'source','targets':{'assembly':cfg}}
                result={'provider_cover':True,'cover_sha256':hashlib.sha256(b'known-cover').hexdigest(),'komga_book':'book','relative':'series/tome.cbz'}
                with database() as db:db.execute("INSERT INTO mm_tome_jobs(id,request_id,recipe,result,state) VALUES('job',1,?,?,'done')",(json.dumps(recipe),json.dumps(result)))
                mutations=[]
                def request(service,path,**kwargs):
                    if kwargs.get('method')=='PUT':mutations.append(path);return
                    if path=='api/v1/books/book':return {'libraryId':'lib','url':'/books/series/tome.cbz'}
                    if path.endswith('/thumbnails'):return [{'id':'selected','type':selected,'selected':True},{'id':'provider','type':'USER_UPLOADED','selected':False}]
                    self.assertEqual(path,'api/v1/books/book/thumbnails/provider')
                    return 'image/jpeg',b'known-cover' if matching else b'other-cover'
                tome_jobs.sync_tome_covers(settings,database,request)
                self.assertEqual(bool(mutations),selected=='GENERATED' and matching)

    def test_service_key_item_read_uses_enabled_admin_and_reuses_context(self):
        from urllib.error import HTTPError
        tome_jobs.JELLYFIN_SERVICE_USERS.clear()
        calls=[]
        def request(service,path,**kwargs):
            calls.append(path)
            if path=='Users':return [{'Id':'disabled','Policy':{'IsAdministrator':True,'IsDisabled':True}}, {'Id':'admin','Policy':{'IsAdministrator':True}}]
            if '?' not in path:raise HTTPError(path,400,'Guid cannot be empty',{},None)
            self.assertIn('UserId=admin',path)
            return {'Id':path.split('/')[1].split('?')[0],'Name':'Preserved title','LockedFields':['Name']}
        service={'url':'service-test','secret':'test-key'}
        self.assertEqual(tome_jobs.jellyfin_item(service,request,'one')['LockedFields'],['Name'])
        self.assertEqual(tome_jobs.jellyfin_item(service,request,'two')['Name'],'Preserved title')
        self.assertEqual(calls,['Items/one','Users','Items/one?UserId=admin','Items/two?UserId=admin'])
        tome_jobs.JELLYFIN_SERVICE_USERS.clear()

    def test_service_item_read_does_not_hide_permission_errors(self):
        from urllib.error import HTTPError
        def request(*args,**kwargs):raise HTTPError('item',403,'Forbidden',{},None)
        with self.assertRaises(HTTPError):
            tome_jobs.jellyfin_item({'url':'denied','secret':'key'},request,'one')

    def test_reading_order_interleaves_tomes_and_fractional_chapters(self):
        entries = [('chapter10','10',False),('chapter5.5','5.5',False),
                   ('tome2','6',True),('chapter5','5',False),('chapter9','9',False)]
        ordered = sorted(entries,key=lambda e:tome_jobs.reading_sort(e[1],e[0],e[2]))
        self.assertEqual([e[0] for e in ordered],['chapter5','chapter5.5','tome2','chapter9','chapter10'])
        for invalid in ['NaN','Infinity','-1']:
            with self.assertRaises(ValueError):
                tome_jobs.reading_sort(invalid,'invalid')

    def test_alternate_recipe_id_does_not_duplicate_active_or_finished_volume(self):
        import sqlite3
        for state in ['queued', 'indexing', 'metadata', 'metadata_check', 'jellyfin', 'done']:
            with self.subTest(state=state), tempfile.TemporaryDirectory() as root:
                database = lambda: sqlite3.connect(str(Path(root)/'db.sqlite'))
                tome_jobs.initialize(database)
                recipe = {'id':'first', 'title':'Series', 'volume':'1', 'chapters':['1'], 'server':'source', 'source':'Source', 'manga_id':1, 'folder':'series'}
                with database() as db:
                    db.execute('INSERT INTO mm_tome_jobs(id,request_id,recipe,state) VALUES(?,?,?,?)', ('first',1,json.dumps(recipe),state))
                settings = {'assembly':{'enabled':True},'komga':{'url':'komga'},'jellyfin':{'url':'jf'}}
                with patch.object(tome_jobs,'inputs',return_value=([],[1])):
                    key = tome_jobs.enqueue(settings,database,None,2,'1',approved_recipe=dict(recipe,id='different'))
                    other_key = tome_jobs.enqueue(settings,database,None,3,'1',approved_recipe=dict(recipe,title='Alternative',reading_series='Series',source='Other',manga_id=2,folder='other'))
                self.assertEqual(key,'first')
                self.assertEqual(other_key,'first')
                with database() as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM mm_tome_jobs').fetchone()[0],1)
                    self.assertEqual(db.execute('SELECT state FROM mm_tome_jobs').fetchone()[0],state)

    def test_saved_ui_recipe_reenrichment_does_not_reassemble_or_read_sources(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as root:
            database = lambda: sqlite3.connect(str(Path(root)/'db.sqlite'))
            tome_jobs.initialize(database)
            settings = {'suwayomi':{'url':'source'},'assembly':{'enabled':True},'komga':{'url':'komga'},'komf':{'url':'komf'},'jellyfin':{'url':'jf'}}
            targets = {'assembly':settings['assembly'],'komga':'komga','komf':'komf','jellyfin':'jf'}
            recipe = {'id':'saved','volume':'4','chapters':['31'],'server':'source','provider_id':'','targets':targets,'approved_in_ui':True}
            result = {'relative':'series/tome.cbz','jellyfin_item':'book','metadata_verified':False,'komga_book':'komga-book','komga_series':'indexed'}
            with database() as db:
                db.execute('INSERT INTO mm_tome_jobs(id,request_id,recipe,state,result) VALUES(?,?,?,?,?)',('saved',9,json.dumps(recipe),'done',json.dumps(result)))
            # Switching automatic planning does not move an approved publication.
            settings['assembly']['automatic'] = True
            with patch.object(tome_jobs,'recipes',return_value=[]), patch.object(tome_jobs,'inputs',side_effect=AssertionError('must not reassemble')):
                self.assertEqual(tome_jobs.enqueue(settings,database,None,9,'4',reenrich=True),'saved')
                # Repeated clicks while enrichment runs leave one unchanged task.
                self.assertEqual(tome_jobs.enqueue(settings,database,None,9,'4',reenrich=True),'saved')
            with database() as db:
                state, raw = db.execute('SELECT state,result FROM mm_tome_jobs').fetchone()
                self.assertEqual(state,'metadata')
                self.assertEqual(json.loads(raw)['relative'],result['relative'])
            with patch.object(tome_jobs,'recipes',return_value=[]):
                html = tome_jobs.panel(settings,database,None,'csrf',9)
            self.assertIn('mm-tome-tracking',html)
            self.assertIn('Détails du tome',html)
            self.assertNotIn('Lire dans Jellyfin',html)
            self.assertNotIn('Relancer l’enrichissement',html)

    def test_publish_refuses_an_output_that_appears_during_assembly(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source, target = root/'source.cbz', root/'output.cbz'
            with zipfile.ZipFile(source, 'w') as archive:
                archive.writestr('1.png', b'image-bytes')
            real_link = os.link
            def race(pending, destination):
                target.write_bytes(b'keep-existing-output')
                real_link(pending, destination)
            with patch.object(volume_builder.os, 'link', side_effect=race):
                with self.assertRaises(FileExistsError):
                    volume_builder.build_volume([source], target, 'Series', '1', ['1'])
            self.assertEqual(target.read_bytes(), b'keep-existing-output')

    def test_untrusted_comicinfo_and_stale_pending_are_preserved_or_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source, target = root/'source.cbz', root/'output.cbz'
            with zipfile.ZipFile(source, 'w') as archive:
                archive.writestr('1.png', b'image')
                archive.writestr('ComicInfo.xml', '<!DOCTYPE x [<!ENTITY a "expanded">]><ComicInfo/>')
            with self.assertRaises(ValueError):
                volume_builder.build_volume([source], target, 'Series', '1', ['1'])
            self.assertFalse(target.exists())
            pending = root/'.output.cbz.pending'
            pending.write_bytes(b'recover-me')
            with self.assertRaises(FileExistsError):
                volume_builder.build_volume([source], target, 'Series', '1', ['1'])
            self.assertEqual(pending.read_bytes(), b'recover-me')

    def test_assembled_comicinfo_uses_volume_metadata_in_schema_order(self):
        from xml.etree import ElementTree

        with tempfile.TemporaryDirectory() as root:
            source, target = Path(root)/'source.cbz', Path(root)/'volume.cbz'
            with zipfile.ZipFile(source, 'w') as archive:
                archive.writestr('1.png', b'image')
                archive.writestr('ComicInfo.xml', '<ComicInfo><Title>Chapitre 1</Title><Summary>Résumé du chapitre</Summary>'
                                 '<Writer>Auteur</Writer><GTIN>9789578531734</GTIN><LanguageISO>fr</LanguageISO>'
                                 '<Pages><Page Image="0" Type="FrontCover"/></Pages></ComicInfo>')
            original = source.read_bytes()
            volume_builder.build_volume([source], target, 'Série', 2, [5])
            with zipfile.ZipFile(target) as archive:
                root = ElementTree.fromstring(archive.read('ComicInfo.xml'))
                self.assertEqual(archive.read('000000.png'), b'image')
            self.assertEqual([field.tag for field in root],
                             ['Title', 'Series', 'Number', 'Notes', 'Writer', 'PageCount', 'LanguageISO', 'Pages'])
            self.assertEqual(root.findtext('Title'), 'Tome 2')
            self.assertEqual(root.findtext('Number'), '2')
            self.assertEqual([page.attrib for page in root.findall('Pages/Page')],
                             [{'Image': '0', 'Bookmark': 'Chapitre 5', 'Type': 'FrontCover'}])
            self.assertEqual(source.read_bytes(), original)

    def test_streamed_assembly_preserves_every_image_and_sources(self):
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);files=[];contents=[]
            for chapter in range(2):
                path=root/(str(chapter)+'.cbz')
                with zipfile.ZipFile(path,'w') as z:
                    for page in range(2):
                        data=b'original-image-'+bytes([chapter,page]);z.writestr(str(page)+'.png',data);contents.append(data)
                files.append(path)
            hashes=[hashlib.sha256(p.read_bytes()).digest() for p in files]
            target=root/'out/tome.cbz';result=volume_builder.build_volume(files,target,'Series','1',['1','2'])
            with zipfile.ZipFile(target) as z:
                self.assertEqual([z.read(n) for n in z.namelist() if n.endswith('.png')],contents)
                self.assertIsNone(z.testzip())
            self.assertEqual(result['totalPages'],4)
            self.assertEqual([hashlib.sha256(p.read_bytes()).digest() for p in files],hashes)
            with self.assertRaises(FileExistsError):volume_builder.build_volume(files,target,'Series','1',['1','2'])

    def test_input_validation_rejects_missing_downloads_and_path_escape(self):
        with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{'MANGA_ASSEMBLY_SOURCES':root}):
            recipe={'folder':'../outside','manga_id':1,'chapters':['1'],'source_units':[{'number':'1','file':'one.cbz'}]}
            graph=lambda *a:{'manga':{'chapters':{'nodes':[{'id':1,'chapterNumber':1,'isDownloaded':True}]}}}
            with self.assertRaises(ValueError):tome_jobs.inputs(recipe,{'suwayomi':{}},graph)
            recipe['folder']='series';Path(root,'series').mkdir();Path(root,'series/one.cbz').write_bytes(b'test')
            os.utime(Path(root,'series/one.cbz'),(time.time()-1000,time.time()-1000))
            graph=lambda *a:{'manga':{'chapters':{'nodes':[{'id':1,'chapterNumber':1,'isDownloaded':False}]}}}
            with self.assertRaises(ValueError):tome_jobs.inputs(recipe,{'suwayomi':{}},graph)
    def test_repeated_submission_records_one_job_and_never_starts_another_assembly(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as root:
            filename=str(Path(root)/'db.sqlite')
            database=lambda:sqlite3.connect(filename)
            tome_jobs.initialize(database)
            recipe={'id':'same-job','title':'Series','volume':'1','chapters':['1'],'server':'source'}
            settings={'assembly':{'enabled':True},'komga':{'url':'komga'},'komf':{'url':'komf'},'jellyfin':{'url':'jf'}}
            with patch.object(tome_jobs,'recipes',return_value=[recipe]),patch.object(tome_jobs,'inputs',return_value=([],[1])):
                tome_jobs.enqueue(settings,database,None,1,'1')
                tome_jobs.enqueue(settings,database,None,1,'1')
            db=database()
            try:self.assertEqual(db.execute('SELECT COUNT(*) FROM mm_tome_jobs').fetchone()[0],1)
            finally:db.close()
