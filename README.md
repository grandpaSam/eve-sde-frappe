# EVE SDE for Frappe

EVE Online's static data (CCP's [SDE](https://developers.eveonline.com/static-data)) as a small Frappe app, so other
EVE apps can look up items, blueprints, reactions, PI schematics and solar systems without storing any of it.

- Each CCP release is built into its own read-only SQLite file in `<site>/private/sde/` (or site config `sde_dir`),
  checked, then switched to by flipping one pointer file. The previous release is kept for rollback.
- Nothing from the SDE goes into Frappe's database, so a new release never needs a migration.

## Install

Needs Frappe v16.

```bash
bench get-app https://github.com/grandpaSam/eve-sde-frappe.git
bench --site <site> install-app eve_sde
bench --site <site> eve-sde-update
```

The last step downloads the data. After updating this app, run it once more: a file built by an older version is
rebuilt, even for the same release. Run it again whenever you want CCP's latest release; nothing does so by itself.
`eve-sde-status` shows what is loaded and `eve-sde-rollback` returns to the previous release.

Optional: `bench --site <site> set-config esi_contact "<character name or email>"` adds a contact to the requests sent
to CCP.

## Use from another app

Add `required_apps = ["eve_sde"]` to your `hooks.py`, then:

```python
from eve_sde import sde_service

sde = sde_service.get_sde()  # raises eve_sde.sde.SDEUnavailable if no release is loaded
sde.resolve(587).name        # "Rifter"
sde.get_manufacturing(587)   # materials, time, products
```

- Store only `type_id`s, never names or recipes. Forms can link the virtual DocType **EVE Type**; such a form must call
  `eve_type.seed_titles(...)` in its `onload` to show names. Link searches offer buildable items only, unless the
  field's query passes `{"any_type": 1}`, `{"structures": 1}` or `{"rigs_for": <structure type_id>}`. **EVE Solar
  System** works the same way for systems.
- `sde.industry_bonuses(type_id)` gives what a structure or industry rig takes off materials, time and job fees, per
  security band; `sde.product_filters()` says which products a rig covers; `sde.industry_rigs(structure)` lists the
  rigs that fit. The conversion rigs of faction Fortizars (former outposts) are not read.
- Hooks your app can set:
  - `eve_type_id_references = [("My DocType", "type_id", "my items")]`: checked after each update; ids that no
    longer exist are reported in the Error Log.
  - `eve_sde_after_swap = ["my_app.module.function"]`: called after the current release changes.

## Tests

```bash
cd <bench> && env/bin/python -m unittest eve_sde.tests.test_sde          # no Frappe, no network
bench --site <site> run-tests --module eve_sde.tests.test_service
```

EVE Online and its data are property of CCP hf. This app contains none of that data; it downloads it from CCP.
