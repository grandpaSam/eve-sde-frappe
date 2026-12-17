"""Frappe side: hooks other apps use, and EVE Type. The SDE is a tiny fake release.

Run: bench --site <site> run-tests --module eve_sde.tests.test_service
"""

import tempfile
from unittest.mock import Mock, patch

import frappe
from frappe.tests import IntegrationTestCase

from eve_sde import sde, sde_loader, sde_service
from eve_sde.eve_data.doctype.eve_type import eve_type
from eve_sde.tests.test_sde import TINY_LIMITS, FakeFetcher

RIFTER = 587


class TestService(IntegrationTestCase):
	def setUp(self):
		self.tmp = tempfile.TemporaryDirectory()
		self.addCleanup(self.tmp.cleanup)
		self.addCleanup(sde._cache.clear)
		self.after_swap = Mock()
		hooks = {"eve_sde_after_swap": ["some.app.function"], "eve_type_id_references": [("User", "idx", "users")]}
		get_hooks, get_attr = frappe.get_hooks, frappe.get_attr
		for p in (
			patch.object(sde_service, "sde_dir", return_value=self.tmp.name),
			patch.object(sde_loader, "HTTPFetcher", lambda **kwargs: FakeFetcher()),
			patch.multiple(sde_loader, **TINY_LIMITS),
			patch.object(
				frappe, "get_hooks", lambda name=None, *a, **kw: hooks[name] if name in hooks else get_hooks(name, *a, **kw)
			),
			patch.object(
				frappe, "get_attr", lambda path: self.after_swap if path == "some.app.function" else get_attr(path)
			),
			patch.object(frappe, "log_error"),
		):
			p.start()
			self.addCleanup(p.stop)

	def test_update_runs_other_apps_hooks_once(self):
		self.assertRaises(sde.SDEUnavailable, sde_service.get_sde)
		with patch.object(frappe, "get_all", return_value=[RIFTER, 987654321]):
			sde_service.update_sde(log=lambda m: None)
			self.assertEqual(sde_service.validate_stored_type_ids(), {"users": {987654321}})
			sde_service.update_sde(log=lambda m: None)  # same release: nothing to do
		self.after_swap.assert_called_once_with()
		self.assertEqual(sde_service.get_sde().resolve(RIFTER).name, "Rifter")

	def test_eve_type(self):
		with patch.object(frappe, "get_all", return_value=[]):
			sde_service.update_sde(log=lambda m: None)
		self.assertEqual(eve_type.search("EVE Type", "rift", "name", 0, 20, {})[0][0], str(RIFTER))
		self.assertEqual(frappe.get_doc("EVE Type", str(RIFTER)).type_name, "Rifter")
		self.assertRaises(frappe.DoesNotExistError, frappe.get_doc, "EVE Type", "123456789")
