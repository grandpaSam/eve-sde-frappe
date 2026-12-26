"""EVE Type: a read-only window onto the current SDE release, so forms can link item types.

Virtual DocType: no table, nothing stored. The document name is the type_id (as text),
which is what Link fields to it store: a permanent reference, never a name.
Searches go through ``search`` (hooks: standard_queries); it offers manufacturing and
reaction products only, unless the field's query passes ``{"any_type": 1}``,
``{"structures": 1}`` (Upwell structures) or ``{"rigs_for": <structure type_id>}`` (industry
rigs that fit it).

Forms that link EVE Type must call ``seed_titles`` in their ``onload``: see there.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document

from eve_sde import sde, sde_service

SEARCH_LIMIT = 20


def _current() -> sde.SDE:
	try:
		return sde_service.get_sde()
	except sde.SDEUnavailable:
		frappe.throw(_("No SDE release is loaded. Run: bench --site {0} eve-sde-update").format(frappe.local.site))


def _as_dict(info: sde.TypeInfo) -> dict:
	return {
		"name": str(info.type_id),
		"type_name": info.name,
		"group_name": info.group_name,
		"category_name": info.category_name,
	}


class EVEType(Document):
	def load_from_db(self):
		info = _current().resolve(int(self.name)) if str(self.name).isdigit() else None
		if info is None:
			raise frappe.DoesNotExistError(_("{0} {1} not found").format(self.doctype, self.name))
		self.init_from_dict(_as_dict(info))

	@staticmethod
	def get_list(args=None, **kwargs):
		args = frappe._dict(args or {})
		text = ""
		for f in args.get("filters") or []:  # list view search box: [doctype, field, "like", "%x%"]
			if isinstance(f, list | tuple) and len(f) >= 4 and f[1] in ("type_name", "name"):
				text = str(f[3]).strip("%")
		start, length = int(args.get("start") or 0), int(args.get("page_length") or SEARCH_LIMIT)
		found = _current().search_types(text, limit=start + length, buildable=True)
		return [_as_dict(i) for i in found[start:]]

	@staticmethod
	def get_count(args=None, **kwargs):
		return 0

	@staticmethod
	def get_stats(args=None, **kwargs):
		return {}

	def db_insert(self, *args, **kwargs):
		frappe.throw(_("Item types come from the SDE and cannot be created."))

	def db_update(self, *args, **kwargs):
		frappe.throw(_("Item types come from the SDE and cannot be changed."))

	def delete(self):
		frappe.throw(_("Item types come from the SDE and cannot be deleted."))


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def search(doctype, txt, searchfield, start, page_len, filters, **kwargs):
	"""Link search for EVE Type: (type_id, name, group), best matches first.

	Buildable types only, unless ``filters`` says otherwise (see the module docstring).
	"""
	start, page_len = int(start or 0), int(page_len or SEARCH_LIMIT)
	filters = filters if isinstance(filters, dict) else {}
	if "rigs_for" in filters or filters.get("structures"):
		current = _current()
		listed = current.industry_rigs(frappe.utils.cint(filters["rigs_for"])) if "rigs_for" in filters else current.structures()
		words = (txt or "").lower().split()
		found = [i for i in listed if txt == str(i.type_id) or all(w in (i.name or "").lower() for w in words)]
		return [(str(i.type_id), i.name, i.group_name) for i in found[start : start + page_len]]
	any_type = frappe.utils.cint(filters.get("any_type"))
	found = _current().search_types(txt, limit=start + page_len, buildable=not any_type)
	return [(str(i.type_id), i.name, i.group_name) for i in found[start:]]


def seed_titles(type_ids) -> None:
	"""Let a form show EVE Type names: call from the linking document's ``onload``.

	Frappe reads link titles with a plain db query (desk/form/load.py), which a virtual
	DocType has no table for; seeding its per-request value cache from the SDE answers it
	instead. load.py runs ``onload`` before reading titles.
	"""
	ids = {int(t) for t in type_ids if str(t).isdigit()}
	if not ids:
		return
	try:
		found = sde_service.get_sde().resolve_many(ids)
	except sde.SDEUnavailable:
		found = {}
	for type_id in ids:
		info = found.get(type_id)
		name = info.name if info and info.name else str(type_id)
		frappe.db.value_cache["EVE Type"][str(type_id)]["type_name"] = [(name,)]
