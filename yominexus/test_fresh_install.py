import unittest
from unittest.mock import Mock
import admin_ui
import assembly_settings as policy
import i18n


class FreshInstallTests(unittest.TestCase):
    def test_title_policy_verified_for_both_languages_without_changing_providers(self):
        for language in ('en', 'fr'):
            def config(lang, fallback):
                return {'komga': {'metadataUpdate': {'default': {'postProcessing': {
                    'seriesTitle': True, 'seriesTitleLanguage': lang,
                    'fallbackToAltTitle': fallback}}}}}
            service = {'url': 'http://komf.test'}
            request = Mock(side_effect=[config('ko', True), None, config(language, False)])
            policy.apply_title_language({'ui_language': language, 'komf': service}, request)
            self.assertEqual(request.call_args_list[1].args, (service, 'api/config', config(language, False)))
            self.assertEqual(request.call_args_list[1].kwargs, {'method': 'PATCH'})

    def test_incompatible_komf_is_not_patched(self):
        request = Mock(return_value={})
        with self.assertRaises(ValueError):
            policy.apply_title_language({'komf': {'url': 'http://komf.test'}}, request)
        self.assertEqual(request.call_count, 1)

    def test_first_activation_and_existing_preferences(self):
        selected = {'initial_automation': 'yes'}
        self.assertTrue(policy.destination_policy({}, True, selected)['accept_unconfirmed_edition'])
        self.assertFalse(policy.destination_policy({}, True, {}).get('automatic'))
        previous = {'automatic': False, 'wikipedia': False}
        self.assertEqual(policy.destination_policy(previous, True, selected), dict(previous, enabled=True))

    def test_komf_choice_is_visible_only_when_relevant(self):
        with i18n.using('en'):
            self.assertNotIn('apply_title_language', i18n.locale_form({}, 'csrf'))
            self.assertIn('name="apply_title_language" value="yes" checked', admin_ui.connections({}, 'csrf'))
            self.assertNotIn('value="yes" checked', admin_ui.connections({'setup_completed': True}, 'csrf'))
