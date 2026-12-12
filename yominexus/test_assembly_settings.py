import unittest
from unittest.mock import Mock
import assembly_settings as policy
import series_ui
import test_volume_automation


class AssemblySettingsTests(unittest.TestCase):
    def test_patch_changes_only_switches_and_reads_back(self):
        config = {'metadataProviders': {'defaultProviders': {k: {'enabled': True, 'priority': 10} for k in policy.PROVIDERS}}}
        request = Mock(return_value=config)
        settings = {'komf': {'url': 'http://komf.test'}}
        policy.update(settings, {'action':'assembly_providers', **{k:'yes' for k in policy.PROVIDERS}}, request)
        args = request.call_args_list[1]
        self.assertEqual(args.kwargs, {'method':'PATCH'})
        self.assertEqual(args.args[2], {'metadataProviders': {'defaultProviders': {k:{'enabled':True} for k in policy.PROVIDERS}}})
        self.assertEqual(request.call_count, 3)

    def test_unavailable_state_is_unknown_not_disabled(self):
        html = policy.panel({}, 'csrf', Mock(side_effect=OSError()))
        self.assertIn('état des fournisseurs inconnu', html)
        self.assertNotIn('name="aniList"', html)

    def test_destination_required_and_preserved(self):
        with self.assertRaises(ValueError):
            policy.update({}, {'automatic_volumes':'yes'}, Mock())
        settings = {'assembly': {'enabled':True, 'komga_library':'library'}}
        updated = policy.update(settings, {'automatic_volumes':'yes'}, Mock())
        self.assertTrue(updated['assembly']['automatic'])
        self.assertEqual(updated['assembly']['komga_library'], 'library')

    def test_global_stop_never_queries_or_enqueues(self):
        manager = Mock()
        series_ui.tick_assembly({'assembly': {'automatic':False}}, manager, Mock())
        manager.db.assert_not_called()

    def test_global_mode_registers_existing_series_and_preserves_opt_out(self):
        fixture = test_volume_automation.AutomationPrototypeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        manager, item = fixture.manager, fixture.item
        manager.settings['assembly'] = {'enabled':True, 'automatic':True}
        series_ui.automation(manager, item, False)
        series_ui.tick_assembly(manager.settings, manager, manager.graph)
        self.assertFalse(series_ui.automation(manager, item)['enabled'])
