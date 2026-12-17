"""Frappe side of the SDE: where the release files live, updating, and post-swap checks.

The SDE itself (sde_loader.py, sde.py) is framework-free; this module only feeds it
site configuration and reports back into Frappe.
"""

from __future__ import annotations

import os

import frappe

from eve_sde import sde, sde_loader

USER_AGENT = "eve_sde/0.1"


def user_agent() -> str:
	"""Tells CCP who is asking; site config `esi_contact` (kept out of git) adds an operator contact."""
	contact = (frappe.conf.get("esi_contact") or "").strip()
	return f"{USER_AGENT} ({contact})" if contact else USER_AGENT


def type_id_references() -> list:
	"""Stored fields that hold a type_id, as (doctype, field, label).

	Every app that stores type_ids lists them in its hooks: ``eve_type_id_references``.
	"""
	return frappe.get_hooks("eve_type_id_references")


def _run_after_swap():
	"""Let apps drop what they cached from the old release: hook ``eve_sde_after_swap``."""
	for method in frappe.get_hooks("eve_sde_after_swap"):
		frappe.get_attr(method)()


def sde_dir() -> str:
	"""Site config `sde_dir`, else <site>/private/sde (not web-served, not in git)."""
	path = frappe.conf.get("sde_dir") or frappe.get_site_path("private", "sde")
	return os.path.abspath(path)


def get_sde() -> sde.SDE:
	"""The current release. Raises sde.SDEUnavailable if none is loaded."""
	return sde.open_current(sde_dir())


def update_sde(force: bool = False, log=print) -> sde_loader.LoadResult:
	"""Load CCP's latest release if it is new, then run the post-swap checks."""
	from frappe.utils.synchronization import filelock

	with filelock("eve_sde_update", timeout=1, is_global=True):
		fetcher = sde_loader.HTTPFetcher(user_agent=user_agent())
		result = sde_loader.update(sde_dir(), fetcher=fetcher, force=force, log=log)

	if result.changed:
		_run_after_swap()
		missing = validate_stored_type_ids()
		if missing:
			summary = "; ".join(f"{label}: {sorted(ids)[:20]}" for label, ids in missing.items())
			frappe.log_error("SDE swap: stored type_ids no longer resolve", summary)
			log(f"WARNING stored type_ids no longer resolve: {summary}")
	return result


def validate_stored_type_ids() -> dict[str, set[int]]:
	"""After a swap: stored rows whose type_id the current release no longer knows."""
	current = get_sde()
	missing = {}
	for doctype, fieldname, label in type_id_references():
		ids = frappe.get_all(doctype, pluck=fieldname, distinct=True)
		gone = current.missing_type_ids(i for i in ids if i)
		if gone:
			missing[label] = gone
	return missing


def status() -> dict:
	directory = sde_dir()
	info = {"sde_dir": directory, "current": sde_loader.current_release(directory), "releases": []}
	if os.path.isdir(directory):
		info["releases"] = sde_loader.list_releases(directory)
	try:
		info["meta"] = get_sde().meta
	except sde.SDEUnavailable:
		info["meta"] = None
	return info


def rollback() -> str:
	"""Point CURRENT at the previous release still on disk."""
	directory = sde_dir()
	current = sde_loader.current_release(directory)
	older = [r for r in sde_loader.list_releases(directory) if current is None or r < current]
	if not older:
		frappe.throw("No previous SDE release on disk to roll back to.")
	sde_loader.set_current(directory, older[-1])
	_run_after_swap()
	return older[-1]
