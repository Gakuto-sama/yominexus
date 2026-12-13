"""Language migration, data isolation and language-aware metadata selection."""
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
import i18n
import app
import admin_ui
import volume_synopsis
import tome_description
import volume_builder
import requests_manager
import xml.etree.ElementTree as ET
import zipfile
import http.client
import re
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer
from urllib.parse import urlencode


class LanguageTests(unittest.TestCase):
    def test_existing_installations_keep_french_and_new_installations_start_english(self):
        self.assertEqual(i18n.language({}), 'en')
        for existing in [{'admin_access': {'username': 'admin'}}, {'setup_completed': True}, {'jellyfin': {'url': 'jf'}}]:
            self.assertEqual(i18n.language(existing), 'fr')
            self.assertEqual(i18n.language({**existing, 'ui_language': 'en'}), 'en')
        self.assertEqual(i18n.language({'ui_language': '../../other'}), 'en')

    def test_static_literals_translate_before_provider_data_is_interpolated(self):
        with i18n.using('en'):
            label = i18n.literal('<h2>Accueil</h2>')
            html = f'{label}<p>{admin_ui.esc("Accueil")}</p>'
            self.assertIn('<h2>Home</h2>', html)
            self.assertIn('<p>Accueil</p>', html)
            self.assertEqual(i18n.literal('<input value="Accueil" name="Accueil">'), '<input value="Accueil" name="Accueil">')

    def test_request_language_is_thread_local_and_restored_after_exception(self):
        observed=[]
        with i18n.using('en'):
            worker=threading.Thread(target=lambda: observed.append(i18n.CURRENT.get()))
            worker.start();worker.join()
            self.assertEqual(observed, ['fr'])
            with self.assertRaises(RuntimeError):
                with i18n.using('fr'):
                    raise RuntimeError()
            self.assertEqual(i18n.CURRENT.get(), 'en')
        self.assertEqual(i18n.CURRENT.get(), 'fr')

    def test_english_synopses_never_fall_back_to_french(self):
        rows=[{'summary':'French', 'language':'fr'}, {'summary':'Japanese', 'language':'ja'},
              {'summary':'Romanized', 'language':'ja-Latn'}, {'summary':'English', 'language':'en'}]
        order=i18n.content_languages({'ui_language':'en'})
        self.assertEqual(order, ('en','ja-Latn','ja'))
        self.assertEqual(volume_synopsis.choose(rows, languages=order)['summary'], 'English')
        self.assertEqual(volume_synopsis.choose(rows[:3], languages=order)['summary'], 'Romanized')
        self.assertEqual(volume_synopsis.choose(rows[:2], languages=order)['summary'], 'Japanese')
        self.assertEqual(volume_synopsis.choose(rows[:1], languages=order), {})
        self.assertEqual(volume_synopsis.language('Shonen wa tabi ni deru.', 'ja-ro'), 'ja-Latn')

    def test_english_lookup_does_not_query_french_publishers(self):
        settings={'ui_language':'en','tome_summaries':{'open_library':False,'google_books':False}}
        with patch('publisher_summary.lookup') as publisher:
            result=volume_synopsis.lookup(settings,None,{'title':'Example','volume':'1'}, {}, {},
                                         'Le héros est dans une équipe avec ses amis pour la compétition.', {}, {})
        publisher.assert_not_called()
        self.assertEqual(result,{})

    def test_titles_prefer_english_then_explicit_romaji_then_japanese(self):
        with i18n.using('en'):
            self.assertEqual(i18n.title({'fr':'Français','ja':'日本語','ja-ro':'Romaji'}), 'Romaji')
            self.assertEqual(i18n.title({'fr':'Français'}, 'Unknown'), 'Unknown')
        with i18n.using('fr'):
            self.assertEqual(i18n.title({'fr':'Français','en':'English'}), 'Français')

    def test_multilingual_sources_are_last_and_exclusions_still_apply(self):
        from unittest.mock import patch
        sources = [dict(id='multi', lang='all', name='Demo'), dict(id='fr', lang='fr', name='FR'),
                   dict(id='en', lang='en', name='EN')]
        self.assertEqual(app.source_groups(sources,'en'), [[sources[2]], [sources[0]]])
        with patch.object(app,'suwayomi_sources',return_value=sources):
            self.assertEqual(app.search_sources(dict(ui_language='en',search_excluded_sources=['multi'])), [sources[2]])

    def test_english_source_groups_exclude_french_without_altering_requests(self):
        sources=[{'id':'fr','lang':'fr','name':'MangaDex'}, {'id':'en','lang':'en','name':'MangaDex'},
                 {'id':'en2','lang':'en-US','name':'Other'}]
        with i18n.using('en'):
            self.assertEqual([s['id'] for g in app.source_groups(sources) for s in g], ['en','en2'])
        self.assertEqual(app.french_source_groups(sources), [[sources[0]]])
        self.assertEqual(requests_manager.chapter_file_number('Chapter 12.5 - Extra.cbz'), 12.5)
        self.assertEqual(requests_manager.chapter_file_number('Chapitre 12.cbz'), 12)

    def test_english_volume_descriptions_preserve_chapter_titles_and_language(self):
        recipe={'chapters':['1'],'volume':'1','title':'Example'}
        text=tome_description.compose(recipe,{'description_language':'en'},titles={'1':'Titre original'})
        self.assertEqual(text,'Table of contents\nChapter 1 — Titre original')
        self.assertIn('<strong>Table of contents</strong>',tome_description.presentation(text))
        with i18n.using('en'):
            original=ET.fromstring('<ComicInfo><LanguageISO>fr</LanguageISO></ComicInfo>')
            info=ET.fromstring(volume_builder.volume_comicinfo(original,'Example','1',1,[{'label':'1','startPage':1}],''))
            self.assertEqual(info.findtext('Title'),'Volume 1')
            self.assertEqual(info.findtext('LanguageISO'),'fr')

    def test_bridge_cache_and_static_javascript_follow_language(self):
        fr,fr_tag=app.render_bridge(True,True,(),False,'','fr')
        en,en_tag=app.render_bridge(True,True,(),False,'','en')
        self.assertNotEqual(fr_tag,en_tag)
        self.assertIn('Reconnecte-toi'.encode(),fr)
        self.assertNotIn('Reconnecte-toi'.encode(),en)
        self.assertEqual(i18n.CURRENT.get(),'fr')
        self.assertIn(b'Close',en)
        self.assertNotIn('Titre à rechercher'.encode(),en)

    def test_javascript_quotes_in_comments_and_regexes_do_not_hide_ui_literals(self):
        source='''// user's comment\nconst regex = /["']/g; const label = "Fermer ×"; const title = user.title;'''
        english=i18n.javascript(source,'en')
        self.assertIn('/["\']/g',english)
        self.assertIn('Close',english)
        self.assertIn('user.title',english)

    def test_native_volume_path_survives_switching_back_to_french(self):
        import test_requests_manager as fixtures
        fixture=fixtures.WorkflowTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        manager=fixture.manager
        group=fixture.create(chapters=[1])['requestId']
        with manager.db() as db:
            db.execute("UPDATE mm_requests SET approval='manual',state='downloaded' WHERE id=?",(group,))
        item=manager.accessible(group,fixture.admin)
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);sources=root/'mangas';reading=root/'lecture';reading.mkdir()
            folder=sources/item['source_name']/item['title'];folder.mkdir(parents=True)
            original=folder/'Chapter 1.cbz'
            with zipfile.ZipFile(original,'w') as archive:archive.writestr('page.png',b'\x89PNG\r\n\x1a\nimage')
            manager.settings.update(ui_language='en',assembly={'enabled':True})
            with patch.dict(os.environ,{'MANGA_PUBLICATION_ROOT':str(root),'MANGA_ASSEMBLY_SOURCES':str(sources),'MANGA_ASSEMBLY_OUTPUT':str(reading)}),patch.object(manager,'local_chapters',return_value=[{'id':1,'name':'Chapter 1','chapterNumber':1,'isDownloaded':True}]):
                manager.confirm_native_volume_batch(item,'yes')
                manager.publish_manga(item,sources,reading)
                volume=reading/item['title']/'Volume 1.cbz'
                self.assertTrue(volume.samefile(original))
                manager.settings['ui_language']='fr'
                manager.publish_manga(item,sources,reading)
                self.assertTrue(volume.samefile(original))
                self.assertFalse((volume.parent/'Tome 1.cbz').exists())
                self.assertEqual(requests_manager.native_volumes(manager.database,item),[1])

    def test_language_change_requires_authenticated_csrf_and_survives_reload(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {'MANGA_DB':str(Path(root)/'settings.sqlite')}):
            app.save({'setup_completed':True, 'admin_access':app.create_admin_access('admin','test-password-12345','test-password-12345')})
            server=ThreadingHTTPServer(('127.0.0.1',0),app.App)
            server.admin_password=''
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            cookies=SimpleCookie()
            def call(method,path,form=None):
                client=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=10)
                headers={'Cookie':'; '.join(k+'='+v.value for k,v in cookies.items())}
                if form is not None:headers['Content-Type']='application/x-www-form-urlencoded'
                client.request(method,path,urlencode(form) if form is not None else None,headers)
                response=client.getresponse();data=response.read().decode()
                for value in response.headers.get_all('Set-Cookie',[]):cookies.load(value)
                status=response.status;client.close()
                return status,data
            try:
                _,login=call('GET','/auth/login')
                csrf=re.search(r'name="csrf" value="([^"]+)"',login)[1]
                self.assertEqual(call('POST','/auth/login',{'csrf':csrf,'username':'admin','password':'test-password-12345'})[0],303)
                _,page=call('GET','/admin/settings?tab=language')
                self.assertIn('lang="fr"',page)
                csrf=re.search(r'name="csrf" value="([^"]+)"',page)[1]
                self.assertEqual(call('POST','/admin/settings',{'action':'language','csrf':'invalid','ui_language':'en'})[0],400)
                self.assertNotIn('ui_language',app.load())
                self.assertEqual(call('POST','/admin/settings',{'action':'language','csrf':csrf,'ui_language':'en'})[0],303)
                self.assertEqual(app.load()['ui_language'],'en')
                _,page=call('GET','/admin/settings?tab=language')
                self.assertIn('lang="en"',page)
                self.assertIn('English',page)
                self.assertIn('Français',page)
                self.assertEqual(call('POST','/admin/settings',{'action':'language','csrf':csrf,'ui_language':'de'})[0],400)
                self.assertEqual(app.load()['ui_language'],'en')
            finally:
                server.shutdown();server.server_close();thread.join()


if __name__=='__main__':
    unittest.main()
