import io
import os
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch,Mock
import app,i18n


class ComplementIndexingTests(unittest.TestCase):
    def test_published_provider_filenames_require_intact_registered_hardlinks(self):
        with tempfile.TemporaryDirectory() as temporary,patch.dict(os.environ,{'MANGA_DB':str(Path(temporary)/'db'),'MANGA_ASSEMBLY_SOURCES':str(Path(temporary)/'sources'),'MANGA_ASSEMBLY_OUTPUT':str(Path(temporary)/'reading')}):
            root=Path(temporary);original=root/'sources'/'Provider'/'Series'/'MANGA Plus_#001.cbz'
            original.parent.mkdir(parents=True);original.write_bytes(b'original chapter')
            link=root/'reading'/'Series'/original.name;link.parent.mkdir(parents=True);os.link(original,link)
            app.save({'komga':{'url':'kg'},'assembly':{'komga_root':'/books'}})
            with app.database() as db:
                db.execute('CREATE TABLE mm_chapter_files(server,series,number,folder,file,link_name,manga_id,chapter_id,source,retired)')
                db.execute('INSERT INTO mm_chapter_files VALUES(?,?,?,?,?,?,?,?,?,?)',('sw','Series','1','Provider/Series',original.name,original.name,1,1,'Provider',0))
            books=[{'id':'book','url':'/books/Series/'+original.name,'metadata':{'number':'99'}}]
            self.assertEqual(app.published_chapter_numbers({'url':'kg'},{'url':'sw'},books),{'book':1})
            self.assertEqual(app.published_chapter_numbers({'url':'another-server'},{'url':'sw'},books),{})
            link.unlink();link.write_bytes(original.read_bytes())
            self.assertEqual(app.published_chapter_numbers({'url':'kg'},{'url':'sw'},books),{})
            link.unlink();os.link(original,link)
            with app.database() as db:
                db.execute('CREATE TABLE mm_verified_volume_units(server,manga_id,chapter_id)')
                db.execute('INSERT INTO mm_verified_volume_units VALUES(?,?,?)',('sw',1,1))
            self.assertEqual(app.published_chapter_numbers({'url':'kg'},{'url':'sw'},books),{})

    def test_first_install_can_search_sources_without_komga(self):
        with i18n.using('en'),patch.object(app,'request') as remote,patch.object(app,'search_sources',return_value=[]),patch.object(app,'grouped_results',return_value=([({'id':99,'title':'Dr. STONE'},'Weeb Central')],None,0)):
            html=app.admin_chapter_panel({'suwayomi':{'url':'sw'}},form={'title':'Dr. STONE','action':'chapter_sources'},inline=True)
        remote.assert_not_called()
        self.assertIn('Source search is available without Komga',html)
        self.assertIn('Weeb Central',html)
        self.assertNotIn('value="chapter_download"',html)

    def test_source_discovery_is_available_before_komga_indexing(self):
        settings={'ui_language':'en','komga':{'url':'kg'},'suwayomi':{'url':'sw'}}
        with i18n.using('en'),patch.object(app,'request',return_value={'content':[]}),patch.object(app,'search_sources',return_value=[]),patch.object(app,'grouped_results',return_value=([({'id':99,'title':'Dr. STONE'},'Weeb Central')],1,0)) as search:
            html=app.admin_chapter_panel(settings,form={'title':'Dr. STONE','wanted':'4,4.5','action':'chapter_sources'},inline=True)
        search.assert_called_once()
        self.assertIn('Weeb Central',html)
        self.assertIn('You can search sources while Komga indexes',html)
        self.assertIn('Other sources',html)
        self.assertNotIn('value="chapter_compare"',html)
        self.assertNotIn('value="chapter_download"',html)

    def test_indexed_source_keeps_comparison_and_edition_checks(self):
        settings={'ui_language':'en','komga':{'url':'kg'},'suwayomi':{'url':'sw'}}
        with i18n.using('en'),patch.object(app,'request',return_value={'content':[{'id':'komga-id','name':'Dr. STONE'}]}),patch.object(app,'search_sources',return_value=[]),patch.object(app,'grouped_results',return_value=([({'id':99,'title':'Dr. STONE'},'Weeb Central')],None,0)):
            html=app.admin_chapter_panel(settings,form={'title':'Dr. STONE','action':'chapter_sources'},inline=True)
        self.assertIn('value="chapter_compare"',html)
        self.assertIn('name="series" value="komga-id"',html)
        self.assertNotIn('value="chapter_download"',html)

    def test_series_progress_csp_allows_only_same_origin_connections(self):
        handler=object.__new__(app.App)
        handler.path='/admin/series?request_id=1'
        handler.send_response=Mock();handler.send_header=Mock();handler.end_headers=Mock();handler.wfile=io.BytesIO()
        handler.send(200,'<html></html>')
        policy=next(call.args[1] for call in handler.send_header.call_args_list if call.args[0]=='Content-Security-Policy')
        self.assertIn("connect-src 'self';",policy)
        self.assertIn("default-src 'none';",policy)
        self.assertNotIn('*',policy)
        self.assertNotIn('unsafe-inline',policy)


if __name__=='__main__':unittest.main()
