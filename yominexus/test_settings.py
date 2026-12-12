import json
import unittest
import app


class SettingsTests(unittest.TestCase):
    def test_diagnostic_uses_allowlist_not_raw_configuration(self):
        settings = {'jellyfin': {'url': 'http://private-host', 'secret': 'PRIVATE_TOKEN'},
                    'admin_access': {'username': 'PRIVATE_USER', 'digest': 'PRIVATE_HASH'}, 'bridge': True}
        report = app.safe_diagnostic(settings, {'jellyfin': {'state': 'down', 'label': 'PRIVATE_ERROR'}})
        self.assertEqual(report['services']['jellyfin']['state'], 'down')
        for private in ('PRIVATE_TOKEN', 'PRIVATE_USER', 'PRIVATE_HASH', 'PRIVATE_ERROR', 'private-host'):
            self.assertNotIn(private, json.dumps(report))

    def test_account_requires_current_password_and_rotates_hash(self):
        old = 'old-test-password-1234'
        new = 'new-test-password-5678'
        access = app.create_admin_access('owner', old, old)
        with self.assertRaises(ValueError):
            app.updated_admin_access(access, {'username': 'owner2', 'current_password': 'wrong'})
        updated = app.updated_admin_access(access, {'username': 'owner2', 'current_password': old, 'password': new, 'confirmation': new})
        self.assertTrue(app.verify_admin_access(updated, 'owner2', new))
        self.assertFalse(app.verify_admin_access(updated, 'owner', old))
        self.assertNotEqual(access['digest'], updated['digest'])

    def test_identifier_can_change_without_changing_password(self):
        password = 'test-long-password-1234'
        access = app.create_admin_access('owner', password, password)
        updated = app.updated_admin_access(access, {'username': 'owner2', 'current_password': password})
        self.assertTrue(app.verify_admin_access(updated, 'owner2', password))
