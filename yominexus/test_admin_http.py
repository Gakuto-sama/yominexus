"""Exercise real HTTP login, installation gates and account/session rotation."""
import http.client
import json
import re
from http.cookies import SimpleCookie
import os
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.parse import urlencode
from unittest.mock import patch
from http.server import ThreadingHTTPServer
import app
import admin_auth


class AdminHttpTests(unittest.TestCase):
    def test_bridge_revalidates_and_tracks_saved_settings(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
                os.environ, {'MANGA_DB': str(Path(directory) / 'settings.sqlite')}):
            settings = {'bridge': True, 'requests': False, 'mapping': {}}
            app.save(settings)
            server = ThreadingHTTPServer(('127.0.0.1', 0), app.App)
            thread = threading.Thread(target=server.serve_forever)
            thread.start()

            def bridge(tag=None):
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                try:
                    conn.request('GET', '/bridge.js', headers={'If-None-Match': tag} if tag else {})
                    response = conn.getresponse()
                    return response.status, response.getheader('ETag'), response.read()
                finally:
                    conn.close()

            try:
                status, tag, body = bridge()
                self.assertEqual(status, 200)
                self.assertTrue(body)
                self.assertEqual(bridge('"other", ' + tag[2:]), (304, tag, b''))
                settings['requests'] = True
                app.save(settings)
                status, changed_tag, updated = bridge(tag)
                self.assertEqual(status, 200)
                self.assertNotEqual(changed_tag, tag)
                self.assertNotEqual(updated, body)
                self.assertEqual(bridge(changed_tag), (304, changed_tag, b''))
                settings['bridge'] = False
                app.save(settings)
                status, disabled_tag, disabled = bridge(changed_tag)
                self.assertEqual((status, disabled), (200, b''))
                self.assertNotEqual(disabled_tag, changed_tag)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_first_install_and_session_security(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'MANGA_DB': str(Path(directory)/'settings.sqlite')}):
            with admin_auth.LOCK:
                admin_auth.SESSIONS.clear()
                admin_auth.ATTEMPTS.clear()
            server = ThreadingHTTPServer(('127.0.0.1', 0), app.App)
            server.admin_password = 'initial-password-for-test'
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            cookie = ''
            csrf = 'from-form'

            def call(method, path, values=None, origin=None):
                nonlocal cookie
                if method == 'POST' and values is not None and values.get('csrf') == csrf:
                    _,_,form = call('GET','/auth/login')
                    values = {**values,'csrf':re.search(rb'name="csrf" value="([^"]*)"',form)[1].decode()}
                connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
                headers = {'Cookie': cookie}
                body = urlencode(values) if values is not None else None
                if body is not None:
                    headers['Content-Type'] = 'application/x-www-form-urlencoded'
                if origin is not None:
                    headers['Origin'] = origin
                connection.request(method, path, body, headers)
                response = connection.getresponse()
                jar = SimpleCookie(cookie)
                for header in response.headers.get_all("Set-Cookie", []):jar.load(header)
                cookie = "; ".join(k+"="+v.value for k,v in jar.items())
                result = response.status, dict(response.getheaders()), response.read()
                connection.close()
                return result

            try:
                self.assertEqual(call('GET', '/admin/backup')[0], 303)
                routes = {
                    '/admin/series': 'post_series', '/admin/search': 'post_search',
                    '/admin/following': 'post_following', '/admin/settings': 'post_settings',
                    '/admin/volumes': 'post_volumes', '/volumes': 'post_volume_plan',
                    '/admin/webtoons': 'post_webtoons',
                }
                for path, handler in routes.items():
                    with self.subTest(path=path, session=False), patch.object(app.App, handler) as dispatch:
                        self.assertEqual(call('POST', path, {'action': 'test'})[0], 303)
                        dispatch.assert_not_called()
                status, headers, body = call('POST', '/auth/login', {'csrf': csrf, 'username': 'admin', 'password': server.admin_password})
                self.assertEqual(status, 303)
                self.assertIn('HttpOnly', headers['Set-Cookie'])
                cookie = headers['Set-Cookie'].split(';')[0]
                self.assertEqual(call('GET', '/admin')[1]['Location'], '/admin/setup')
                body = call('GET', '/admin/setup')[2]
                self.assertIn(b'name="username"', body)
                self.assertNotIn(b'mm-sidebar', body)
                password = 'owner-test-password-1234'
                status, headers, _ = call('POST', '/admin/setup', {'csrf': csrf, 'action': 'admin_access', 'username': 'owner', 'password': password, 'confirmation': password})
                self.assertEqual(status, 303)
                cookie = headers['Set-Cookie'].split(';')[0]
                self.assertEqual(call('GET', '/admin/backup')[1]['Location'], '/admin/setup')
                self.assertEqual(call('POST', '/admin/setup', {'csrf': csrf, 'action': 'finish_setup'})[0], 400)
                settings = app.load()
                settings.update(jellyfin={'url': 'http://jellyfin', 'mode': 'key', 'secret': 'test-key'}, manga_library={'server': 'http://jellyfin', 'id': 'books'})
                app.save(settings)
                with patch.object(app, 'test_connection'), patch.object(app, 'jellyfin_libraries', return_value={'books': 'Books'}):
                    self.assertEqual(call('POST', '/admin/setup', {'csrf': csrf, 'action': 'features', 'bridge': 'on'})[0], 303)
                    self.assertEqual(call('POST', '/admin/setup', {'csrf': csrf, 'action': 'finish_setup'})[1]['Location'], '/admin')
                self.assertEqual(call('GET', '/admin/backup')[0], 200)
                status, headers, body = call('GET', '/admin/series?view=posters')
                self.assertEqual(status, 200)
                self.assertIn('mm_series_view=posters', headers['Set-Cookie'])
                self.assertIn(b'mm-series-gallery--posters', body)
                self.assertEqual(call('GET', '/admin/activity')[0], 200)
                self.assertIn(b'mm-series-gallery--posters', call('GET', '/admin/series')[2])
                self.assertIn(b'mm-series-gallery--posters', call('GET', '/admin/series?view=unknown')[2])
                for path, handler in routes.items():
                    with self.subTest(path=path, session=True), patch.object(app.App, handler) as dispatch:
                        self.assertEqual(call('POST', path, {'action': 'test'}, origin='http://elsewhere.test')[0], 403)
                        self.assertEqual(call('POST', path, {'action': 'test', 'csrf': 'wrong'})[0], 400)
                        dispatch.assert_not_called()
                retirement = {'csrf': csrf, 'action': 'chapter_retirement', 'retirement_mode': 'delete', 'delay_hours': '48'}
                self.assertEqual(call('POST', '/admin/settings', retirement)[0], 400)
                self.assertEqual(app.assembly_settings.chapter_retirement.mode(app.load()), 'hide')
                self.assertEqual(call('POST', '/admin/settings', {**retirement, 'confirm_delete_originals': 'yes'})[0], 303)
                self.assertEqual(app.assembly_settings.chapter_retirement.mode(app.load()), 'delete')
                self.assertEqual(call('POST', '/admin/settings', {'csrf': csrf, 'action': 'revoke_sessions'}, origin='http://evil.local')[0], 403)
                self.assertEqual(call('POST', '/admin/settings', {'csrf': csrf, 'action': 'account', 'username': 'other', 'current_password': 'wrong'})[0], 400)
                new = 'new-owner-password-5678'
                self.assertEqual(call('POST', '/admin/settings', {'csrf': csrf, 'action': 'account', 'username': 'other', 'current_password': password, 'password': new, 'confirmation': new})[0], 303)
                self.assertEqual(call('GET', '/admin/backup')[0], 303)
                self.assertEqual(call('POST', '/auth/login', {'csrf': csrf, 'username': 'owner', 'password': password})[0], 401)
                status, headers, _ = call('POST', '/auth/login', {'csrf': csrf, 'username': 'other', 'password': new})
                self.assertEqual(status, 303)
                cookie = headers['Set-Cookie'].split(';')[0]
                self.assertEqual(call('POST', '/admin/settings', {'csrf': csrf, 'action': 'revoke_sessions', 'current_password': new})[0], 303)
                self.assertEqual(call('GET', '/admin/backup')[0], 303)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_jellyfin_user_cannot_use_disallowed_source_or_admin_actions(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'MANGA_DB': str(Path(directory)/'settings.sqlite')}):
            app.save({'bridge': True, 'requests': True, 'jellyfin': {'url': 'http://jellyfin'},
                      'suwayomi': {'url': 'http://suwayomi'},
                      'module_access': {'allUsers': True, 'allSources': False, 'sources': ['allowed']}})
            account = {'Id': 'ordinary-user', 'Policy': {'IsAdministrator': False}}
            def catalogue(service, query, variables):
                self.assertIn('query Title', query)
                self.assertEqual(variables, {'id': 42})
                return {'manga': {'id': 42, 'title': 'Manga', 'sourceId': 'restricted'}}
            server = ThreadingHTTPServer(('127.0.0.1', 0), app.App)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch.object(app, 'request', return_value=account) as jellyfin, patch.object(app, 'graph', side_effect=catalogue) as graph:
                    for operation, payload, expected in [
                        ('list', {'action': 'inspect', 'id': 42}, 403),
                        ('create', {'id': 42, 'kind': 'manga', 'chapters': [7]}, 403),
                        ('list', {'action': 'queuePause'}, 401),
                    ]:
                        with self.subTest(operation=operation, payload=payload):
                            conn = http.client.HTTPConnection(*server.server_address, timeout=5)
                            try:
                                conn.request('POST', '/yominexus/requests/' + operation,
                                             json.dumps({'requestsV2': True, **payload}),
                                             {'Content-Type': 'application/json', 'X-Emby-Token': 'valid-test-token-123'})
                                response = conn.getresponse()
                                self.assertEqual(response.status, expected, response.read())
                            finally:
                                conn.close()
                    self.assertEqual(graph.call_count, 2)
                    self.assertEqual(jellyfin.call_count, 3)
                    self.assertEqual(app.database().execute('SELECT COUNT(*) FROM mm_requests').fetchone()[0], 0)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
