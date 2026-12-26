app_name = "eve_sde"
app_title = "EVE SDE"
app_publisher = "grandpaSam"
app_description = "EVE Online static data (CCP's SDE) for Frappe apps"
app_email = "noreply@example.com"
app_license = "mit"

# Link searches on the SDE-backed virtual DocTypes (no table to search).
standard_queries = {
	"EVE Type": "eve_sde.eve_data.doctype.eve_type.eve_type.search",
	"EVE Solar System": "eve_sde.eve_data.doctype.eve_solar_system.eve_solar_system.search",
}

# Hooks this app reads from other apps:
#   eve_type_id_references = [(doctype, field, label), ...]  stored type_ids, checked after each update
#   eve_sde_after_swap = ["path.to.function", ...]           run after the current release changes
