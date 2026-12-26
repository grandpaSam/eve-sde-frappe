"""EVE Solar System: a read-only window onto the current SDE release, so forms can link systems.

Virtual DocType like EVE Type: nothing stored, the document name is the system id (as text).
Forms that link it must call ``seed_titles`` in their ``onload`` (see eve_type.seed_titles).
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document

from eve_sde import sde, sde_service
from eve_sde.eve_data.doctype.eve_type.eve_type import SEARCH_LIMIT, _current


def _as_dict(system: sde.SolarSystem) -> dict:
	return {
		"name": str(system.system_id),
		"system_name": system.name,
		"region_name": system.region_name,
		"security": round(system.security_status, 1),
	}


class EVESolarSystem(Document):
	def load_from_db(self):
		system = _current().solar_system(int(self.name)) if str(self.name).isdigit() else None
		if system is None:
			raise frappe.DoesNotExistError(_("{0} {1} not found").format(self.doctype, self.name))
		self.init_from_dict(_as_dict(system))

	@staticmethod
	def get_list(args=None, **kwargs):
		args = frappe._dict(args or {})
		text = ""
		for f in args.get("filters") or []:
			if isinstance(f, list | tuple) and len(f) >= 4 and f[1] in ("system_name", "name"):
				text = str(f[3]).strip("%")
		start, length = int(args.get("start") or 0), int(args.get("page_length") or SEARCH_LIMIT)
		return [_as_dict(s) for s in _current().search_systems(text, limit=start + length)[start:]]

	@staticmethod
	def get_count(args=None, **kwargs):
		return 0

	@staticmethod
	def get_stats(args=None, **kwargs):
		return {}

	def db_insert(self, *args, **kwargs):
		frappe.throw(_("Solar systems come from the SDE and cannot be created."))

	def db_update(self, *args, **kwargs):
		frappe.throw(_("Solar systems come from the SDE and cannot be changed."))

	def delete(self):
		frappe.throw(_("Solar systems come from the SDE and cannot be deleted."))


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def search(doctype, txt, searchfield, start, page_len, filters, **kwargs):
	"""Link search: (system id, name, region and security), best matches first."""
	start, page_len = int(start or 0), int(page_len or SEARCH_LIMIT)
	found = _current().search_systems(txt, limit=start + page_len)[start:]
	return [(str(s.system_id), s.name, f"{s.region_name or ''} {s.security_status:.1f}".strip()) for s in found]


def seed_titles(system_ids) -> None:
	"""Let a form show system names: call from the linking document's ``onload``."""
	for system_id in {int(s) for s in system_ids if str(s).isdigit()}:
		try:
			system = sde_service.get_sde().solar_system(system_id)
		except sde.SDEUnavailable:
			system = None
		name = system.name if system and system.name else str(system_id)
		frappe.db.value_cache["EVE Solar System"][str(system_id)]["system_name"] = [(name,)]
