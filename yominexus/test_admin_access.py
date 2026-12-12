import unittest
import app
import admin_auth
from types import SimpleNamespace


class AdminAccessTests(unittest.TestCase):
    def test_browser_cross_origin_posts_are_rejected(self):
        handler = SimpleNamespace(headers={'Host': 'manager.local:8080'})
        self.assertTrue(admin_auth.same_origin(handler))
        handler.headers['Origin'] = 'http://manager.local:8080'
        self.assertTrue(admin_auth.same_origin(handler))
        for origin in ('null', 'http://evil.local', 'http://manager.local:8080@evil.local', 'http://manager.local:8080.evil.local'):
            handler.headers['Origin'] = origin
            self.assertFalse(admin_auth.same_origin(handler))
    def test_bootstrap_is_restricted_and_disabled_after_setup(self):
        import base64
        sent = []
        handler = SimpleNamespace(headers={'Authorization': 'Basic ' + base64.b64encode(b'admin:initial-password').decode()},
                                  server=SimpleNamespace(admin_password='initial-password'), path='/admin/backup',
                                  send=lambda *a, **kw: sent.append((a, kw)))
        self.assertFalse(admin_auth.authorize(handler, {}))
        self.assertEqual(sent[-1][1]['headers']['Location'], '/admin/setup')
        handler.path = '/admin/setup'
        self.assertTrue(admin_auth.authorize(handler, {}))
        self.assertFalse(admin_auth.authorize(handler, {'admin_access': {'digest': 'new'}}))

    def test_session_cookie_and_credential_rotation(self):
        handler = SimpleNamespace(headers={})
        settings = {'admin_access': {'digest': 'first'}}
        issued = admin_auth.issue(handler, settings)
        self.assertIn('HttpOnly', issued)
        self.assertIn('SameSite=Strict', issued)
        handler.headers = {'Cookie': issued.split(';')[0]}
        self.assertTrue(admin_auth.session(handler, settings))
        self.assertFalse(admin_auth.session(handler, {'admin_access': {'digest': 'changed'}}))

    def test_authenticated_installation_cannot_open_management(self):
        sent = []
        settings = {'admin_access': {'digest': 'onboarding'}}
        handler = SimpleNamespace(headers={}, path='/admin/backup', send=lambda *a, **kw: sent.append((a, kw)))
        handler.headers['Cookie'] = admin_auth.issue(handler, settings).split(';')[0]
        self.assertFalse(admin_auth.authorize(handler, settings))
        self.assertEqual(sent[-1][1]['headers']['Location'], '/admin/setup')
        handler.path = '/admin/connections'
        self.assertTrue(admin_auth.authorize(handler, settings))
        handler.path = '/admin/backup'
        self.assertTrue(admin_auth.authorize(handler, {**settings, 'setup_completed': True}))

    def test_hash_and_verification(self):
        password = "a-long-test-password-123"
        access = app.create_admin_access("owner", password, password)
        self.assertNotIn(password, str(access))
        self.assertTrue(app.verify_admin_access(access, "owner", password))
        self.assertFalse(app.verify_admin_access(access, "other", password))
        self.assertFalse(app.verify_admin_access(access, "owner", "incorrect"))

    def test_invalid_setup_is_rejected(self):
        for username, password, confirmation in [("a:b", "x" * 20, "x" * 20),
                                                  ("owner", "short", "short"),
                                                  ("owner", "x" * 20, "y" * 20)]:
            with self.assertRaises(ValueError):
                app.create_admin_access(username, password, confirmation)
