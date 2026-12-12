import os,socket,tempfile,threading,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from http.server import ThreadingHTTPServer
import app,admin_auth

class HardeningTests(unittest.TestCase):
    def test_http_rejects_cross_browser_tokens_and_rotates_after_login(self):
        import http.client,re
        from urllib.parse import urlencode
        with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{'MANGA_DB':str(Path(root)/'db')}):
            server=ThreadingHTTPServer(('127.0.0.1',0),app.App)
            server.admin_password='test-bootstrap-password'
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            def call(method,path,cookie='',data=None):
                c=http.client.HTTPConnection(*server.server_address,timeout=3)
                c.request(method,path,urlencode(data) if data else None,{'Cookie':cookie,'Content-Type':'application/x-www-form-urlencoded'})
                r=c.getresponse();body=r.read();headers=dict(r.getheaders());status=r.status;c.close()
                return status,headers,body
            def form(cookie=''):
                _,h,b=call('GET','/auth/login',cookie)
                return re.search(rb'name="csrf" value="([^"]+)"',b)[1].decode(),h.get('Set-Cookie',cookie).split(';')[0]
            try:
                a,ca=form();b,cb=form();self.assertNotEqual(a,b)
                data={'csrf':a,'username':'admin','password':server.admin_password}
                self.assertEqual(call('POST','/auth/login',cb,data)[0],400)
                data['csrf']=b;status,headers,_=call('POST','/auth/login',cb,data);self.assertEqual(status,303)
                auth=headers['Set-Cookie'].split(';')[0]
                self.assertEqual(call('POST','/auth/logout',auth,{'csrf':b})[0],400)
                logged,_=form(auth);self.assertNotEqual(logged,b)
                self.assertEqual(call('POST','/auth/logout',auth,{'csrf':logged})[0],303)
            finally:server.shutdown();server.server_close();thread.join()

    def test_proxy_headers_are_trusted_only_from_configured_peers(self):
        h=SimpleNamespace(client_address=('10.1.1.2',1),headers={'X-Forwarded-For':'203.0.113.5, 10.1.1.3'})
        with patch.dict(os.environ,{'MANGA_TRUSTED_PROXY':''}):self.assertEqual(admin_auth.client_ip(h),'10.1.1.2')
        with patch.dict(os.environ,{'MANGA_TRUSTED_PROXY':'10.1.1.0/24'}):
            self.assertEqual(admin_auth.client_ip(h),'203.0.113.5')
            h.headers['X-Forwarded-For']='forged, invalid';self.assertEqual(admin_auth.client_ip(h),'10.1.1.2')
            h.headers['X-Forwarded-For']='203.0.113.5, 198.51.100.7';self.assertEqual(admin_auth.client_ip(h),'198.51.100.7')

    def test_form_tokens_change_with_authentication_context(self):
        h=SimpleNamespace(command='GET',path='/auth/login',headers={})
        first,cookie=admin_auth.form_token(h);self.assertTrue(first);self.assertIn('HttpOnly',cookie)
        h.headers={'Cookie':cookie.split(';')[0]};self.assertEqual(admin_auth.form_token(h)[0],first)
        h.headers={'Cookie':'mm_admin=first-session'};a=admin_auth.form_token(h)[0]
        h.headers={'Cookie':'mm_admin=second-session'};b=admin_auth.form_token(h)[0]
        self.assertNotEqual(a,b);self.assertNotEqual(first,a)
        h.command='POST';h.headers={};self.assertEqual(admin_auth.form_token(h),('',None))

    def test_idle_connections_are_closed(self):
        class ShortTimeout(app.App):timeout=0.2
        server=ThreadingHTTPServer(('127.0.0.1',0),ShortTimeout)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with socket.create_connection(server.server_address,timeout=2) as conn:
                conn.sendall(b'GET /health HTTP/1.1\r\nHost:')
                self.assertEqual(conn.recv(1),b'')
        finally:server.shutdown();server.server_close();thread.join()
        self.assertEqual(app.App.timeout,15)
