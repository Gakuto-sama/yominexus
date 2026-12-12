import io,json,unittest
from email.message import Message
from unittest.mock import Mock,patch
from urllib.error import HTTPError
import app

class RequestTokenTests(unittest.TestCase):
    def handler(self,token):
        h=object.__new__(app.App);h.headers=Message();h.headers['X-Emby-Token']=token
        h.headers['Content-Length']='2';h.headers['Content-Type']='application/json'
        h.rfile=io.BytesIO(b'{}');h.send=Mock();return h

    def test_missing_or_malformed_tokens_never_contact_services(self):
        for token in ['', 'short', 'bad token with spaces', 'x'*513]:
            with self.subTest(token=token[:10]),patch.object(app,'load',return_value={'bridge':True}),patch.object(app,'request') as request,patch.object(app,'requests_manager') as manager:
                h=self.handler(token);h.requests_api('list')
                self.assertEqual(h.send.call_args.args[0],401);request.assert_not_called();manager.assert_not_called()

    def test_revoked_or_invalid_tokens_do_not_reach_downloads(self):
        for status in [401,403]:
            with self.subTest(status=status),patch.object(app,'load',return_value={'bridge':True,'jellyfin':{'url':'jf'}}),patch.object(app,'request',side_effect=HTTPError('jf',status,'invalid',{},None)) as request,patch.object(app,'requests_manager') as manager:
                h=self.handler('invalid-session-token-123');h.requests_api('create')
                self.assertEqual(h.send.call_args.args[0],401);manager.assert_not_called()
                self.assertEqual(request.call_args.args[1],'Users/Me')
                self.assertEqual(request.call_args.kwargs['jellyfin_token'],'invalid-session-token-123')
