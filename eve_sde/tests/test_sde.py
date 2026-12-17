"""Offline tests for sde_loader + sde (no Frappe, no network): a tiny fake release.

Run: cd bench && env/bin/python -m unittest eve_sde.tests.test_sde -v
"""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from eve_sde import sde, sde_loader


def en(name):
	return {"en": name, "de": name + " (de)"}


BASE_TABLES = {
	"categories": [
		{"categoryID": 16, "name": en("Skill"), "published": True},
		{"categoryID": 6, "name": en("Ship"), "published": True},
		{"categoryID": 9, "name": en("Blueprint"), "published": True},
		{"categoryID": 4, "name": en("Material"), "published": True},
	],
	"groups": [
		{"groupID": 268, "categoryID": 16, "name": en("Production"), "published": True},
		{"groupID": 270, "categoryID": 16, "name": en("Science"), "published": True},
		{"groupID": 505, "categoryID": 16, "name": en("Fake Skills"), "published": False},
		{"groupID": 25, "categoryID": 6, "name": en("Frigate"), "published": True},
		{"groupID": 105, "categoryID": 9, "name": en("Frigate Blueprint"), "published": True},
		{"groupID": 18, "categoryID": 4, "name": en("Mineral"), "published": True},
	],
	"types": [
		{"typeID": 3380, "groupID": 268, "name": en("Industry"), "published": True, "portionSize": 1},
		{"typeID": 3388, "groupID": 268, "name": en("Advanced Industry"), "published": True, "portionSize": 1},
		{"typeID": 3402, "groupID": 270, "name": en("Science"), "published": True, "portionSize": 1},
		{"typeID": 9955, "groupID": 270, "name": en("Retired Skill"), "published": False, "portionSize": 1},
		{"typeID": 587, "groupID": 25, "name": en("Rifter"), "published": True, "portionSize": 1, "volume": 27289.0,
		 "packagedVolume": 2500.0, "marketGroupID": 64, "metaGroupID": 1, "techLevel": 1},
		{"typeID": 11371, "groupID": 25, "name": en("Wolf"), "published": True, "portionSize": 1, "metaGroupID": 2, "techLevel": 2},
		{"typeID": 691, "groupID": 105, "name": en("Rifter Blueprint"), "published": True, "portionSize": 1},
		{"typeID": 11372, "groupID": 105, "name": en("Wolf Blueprint"), "published": True, "portionSize": 1},
		{"typeID": 45732, "groupID": 105, "name": en("Test Reaction Formula"), "published": True, "portionSize": 1},
		{"typeID": 34, "groupID": 18, "name": en("Tritanium"), "published": True, "portionSize": 1, "marketGroupID": 1857},
		{"typeID": 20416, "groupID": 18, "name": en("Datacore - A"), "published": True, "portionSize": 1},
		{"typeID": 16657, "groupID": 18, "name": en("Moon Goo A"), "published": True, "portionSize": 1},
		{"typeID": 16661, "groupID": 18, "name": en("Moon Goo B"), "published": True, "portionSize": 1},
		{"typeID": 16672, "groupID": 18, "name": en("Reaction Product"), "published": True, "portionSize": 1},
		{"typeID": 2389, "groupID": 18, "name": en("PI In A"), "published": True, "portionSize": 1},
		{"typeID": 3645, "groupID": 18, "name": en("PI In B"), "published": True, "portionSize": 1},
		{"typeID": 9838, "groupID": 18, "name": en("PI Out"), "published": True, "portionSize": 1},
	],
	"marketGroups": [{"marketGroupID": 64, "name": en("Frigates"), "hasTypes": True},
					 {"marketGroupID": 1857, "name": en("Minerals"), "hasTypes": True}],
	"metaGroups": [{"metaGroupID": 1, "name": en("Tech I")}, {"metaGroupID": 2, "name": en("Tech II")}],
	"blueprints": [
		{
			"blueprintTypeID": 691,
			"maxProductionLimit": 300,
			"activities": {
				"manufacturing": {
					"materials": [{"typeID": 34, "quantity": 32000}],
					"products": [{"typeID": 587, "quantity": 1}],
					"skills": [{"typeID": 3380, "level": 1}],
					"time": 6000,
				},
				"invention": {
					"materials": [{"typeID": 20416, "quantity": 2}],
					"products": [{"typeID": 11372, "quantity": 1, "probability": 0.3}],
					"skills": [{"typeID": 3402, "level": 1}],
					"time": 63900,
				},
				"copying": {"time": 4800},
				"some_future_activity": {"time": 1},
			},
		},
		{
			"blueprintTypeID": 45732,
			"maxProductionLimit": 1000000,
			"activities": {
				"reaction": {
					"materials": [{"typeID": 16657, "quantity": 100}, {"typeID": 16661, "quantity": 100}],
					"products": [{"typeID": 16672, "quantity": 200}],
					"time": 10800,
				}
			},
		},
	],
	"planetSchematics": [
		{
			"schematicID": 65,
			"cycleTime": 3600,
			"name": en("PI Out"),
			"pins": [2470],
			"types": [
				{"typeID": 2389, "isInput": True, "quantity": 40},
				{"typeID": 3645, "isInput": True, "quantity": 40},
				{"typeID": 9838, "isInput": False, "quantity": 5},
			],
		}
	],
	"mapRegions": [{"regionID": 10000002, "name": en("The Forge")}],
	"mapSolarSystems": [
		{"solarSystemID": 30000142, "name": en("Jita"), "regionID": 10000002, "constellationID": 20000020,
		 "securityStatus": 0.9459, "securityClass": "B"}
	],
}


class FakeFetcher:
	def __init__(self, release="20261211T110725Z", tables=None):
		self.release = release
		self.tables = tables or copy.deepcopy(BASE_TABLES)
		self.line_calls = 0

	def index(self, url=None):
		return {
			"release": self.release,
			"buildNumber": 3820848,
			"releaseDate": "2026-12-11T11:07:25Z",
			"tables": {
				name: {"version": f"v-{name}", "jsonl": {"url": f"mem://{self.release}/{name}.jsonl"}}
				for name in self.tables
			},
		}

	def lines(self, url):
		self.line_calls += 1
		name = url.rsplit("/", 1)[1].removesuffix(".jsonl")
		for record in self.tables[name]:
			yield json.dumps(record)


TINY_LIMITS = {
	"MIN_ROWS": {t: 1 for t in sde_loader.MIN_ROWS},
	"MIN_ACTIVITIES": {"manufacturing": 1, "invention": 1, "reaction": 1},
}


class SDETestCase(unittest.TestCase):
	def setUp(self):
		self.tmp = tempfile.TemporaryDirectory()
		self.dir = Path(self.tmp.name)
		self.patches = [patch.object(sde_loader, k, v) for k, v in TINY_LIMITS.items()]
		for p in self.patches:
			p.start()

	def tearDown(self):
		for p in self.patches:
			p.stop()
		sde._cache.clear()
		self.tmp.cleanup()

	def load(self, fetcher=None, **kw):
		return sde_loader.update(self.dir, fetcher=fetcher or FakeFetcher(), **kw)


class TestLoader(SDETestCase):
	def test_first_load_builds_file_and_sets_pointer(self):
		result = self.load()
		self.assertTrue(result.changed)
		self.assertEqual(result.release, "20261211T110725Z")
		self.assertEqual(sde_loader.current_release(self.dir), "20261211T110725Z")
		self.assertTrue((self.dir / "20261211T110725Z.sqlite").exists())
		self.assertEqual(result.counts["types"], len(BASE_TABLES["types"]))
		self.assertEqual(result.counts["activity:reaction"], 1)
		self.assertEqual(list(self.dir.glob("*.tmp")), [])

	def test_meta_records_release_and_table_versions(self):
		self.load()
		meta = sde.open_current(self.dir).meta
		self.assertEqual(meta["release"], "20261211T110725Z")
		self.assertEqual(meta["build_number"], "3820848")
		self.assertEqual(json.loads(meta["table_versions"])["types"], "v-types")

	def test_same_release_is_a_no_op(self):
		self.load()
		fetcher = FakeFetcher()
		result = self.load(fetcher)
		self.assertFalse(result.changed)
		self.assertEqual(fetcher.line_calls, 0)  # no table downloads

	def test_force_reloads_same_release(self):
		self.load()
		self.assertTrue(self.load(force=True).changed)

	def test_new_release_keeps_previous_and_prunes_older(self):
		for release in ("20261201T000000Z", "20261205T000000Z", "20261211T000000Z"):
			self.load(FakeFetcher(release=release))
		self.assertEqual(sde_loader.list_releases(self.dir), ["20261205T000000Z", "20261211T000000Z"])
		self.assertEqual(sde_loader.current_release(self.dir), "20261211T000000Z")

	def test_rollback_to_previous(self):
		self.load(FakeFetcher(release="20261201T000000Z"))
		self.load(FakeFetcher(release="20261205T000000Z"))
		sde_loader.set_current(self.dir, "20261201T000000Z")
		self.assertEqual(sde.open_current(self.dir).release, "20261201T000000Z")

	def assert_rejected_keeps_current(self, fetcher, message):
		self.load()  # a good release is current
		with self.assertRaises(sde_loader.LoaderError) as ctx:
			self.load(fetcher)
		self.assertIn(message, str(ctx.exception))
		self.assertEqual(sde_loader.current_release(self.dir), "20261211T110725Z")
		self.assertFalse(sde_loader.release_path(self.dir, fetcher.release).exists())
		self.assertEqual(list(self.dir.glob("*.tmp")), [])

	def test_format_drift_is_rejected(self):
		tables = copy.deepcopy(BASE_TABLES)
		del tables["types"][3]["portionSize"]
		self.assert_rejected_keeps_current(FakeFetcher("20261212T000000Z", tables), "format drift")

	def test_missing_table_is_rejected(self):
		tables = copy.deepcopy(BASE_TABLES)
		del tables["planetSchematics"]
		self.assert_rejected_keeps_current(FakeFetcher("20261212T000000Z", tables), "lacks tables")

	def test_failed_validation_is_rejected(self):
		tables = copy.deepcopy(BASE_TABLES)
		tables["blueprints"][0]["activities"]["manufacturing"]["products"] = [{"typeID": 34, "quantity": 1}]
		self.assert_rejected_keeps_current(FakeFetcher("20261212T000000Z", tables), "known recipe missing")

	def test_unresolved_recipe_references_are_rejected(self):
		tables = copy.deepcopy(BASE_TABLES)
		tables["blueprints"][1]["activities"]["reaction"]["materials"].append({"typeID": 999999, "quantity": 1})
		self.assert_rejected_keeps_current(FakeFetcher("20261212T000000Z", tables), "do not resolve")

	def test_real_floors_reject_a_tiny_release(self):
		for p in self.patches:
			p.stop()
		self.patches = []
		with self.assertRaises(sde_loader.LoaderError) as ctx:
			self.load()
		self.assertIn("types:", str(ctx.exception))
		self.assertIsNone(sde_loader.current_release(self.dir))


class TestAccess(SDETestCase):
	def setUp(self):
		super().setUp()
		self.load()
		self.sde = sde.open_current(self.dir)

	def test_resolve_with_group_and_category(self):
		rifter = self.sde.resolve(587)
		self.assertEqual(
			(rifter.name, rifter.group_name, rifter.category_name, rifter.tech_level, rifter.packaged_volume),
			("Rifter", "Frigate", "Ship", 1, 2500.0),
		)
		self.assertIsNone(self.sde.resolve(123456789))

	def test_missing_type_ids(self):
		self.assertEqual(self.sde.missing_type_ids([587, 34, 123456789]), {123456789})

	def test_search_types(self):
		names = lambda found: [t.name for t in found]  # noqa: E731
		self.assertEqual(names(self.sde.search_types("goo")), ["Moon Goo A", "Moon Goo B"])
		self.assertEqual(names(self.sde.search_types("RIFTER")), ["Rifter", "Rifter Blueprint"])  # exact first
		self.assertEqual(names(self.sde.search_types("r", buildable=True)), ["Rifter", "Reaction Product"])
		self.assertEqual(names(self.sde.search_types("587")), ["Rifter"])
		self.assertEqual(self.sde.search_types("Retired"), [])  # unpublished
		self.assertEqual(self.sde.search_types("%"), [])  # LIKE wildcards are literal
		self.assertEqual(len(self.sde.search_types("", limit=3)), 3)

	def test_types_in_categories(self):
		self.assertEqual(self.sde.types_in_categories([6]), {587, 11371})
		self.assertEqual(self.sde.types_in_categories([]), set())

	def test_manufacturing(self):
		act = self.sde.get_manufacturing(587)
		self.assertEqual(act.blueprint_type_id, 691)
		self.assertEqual(act.materials, {34: 32000})
		self.assertEqual(act.products, (sde.Product(587, 1, None),))
		self.assertEqual(act.skills, {3380: 1})
		self.assertEqual(act.time, 6000)
		self.assertEqual(self.sde.get_blueprint_materials(691), {34: 32000})
		self.assertIsNone(self.sde.get_manufacturing(34))  # minerals are not manufactured

	def test_unknown_activities_are_ignored(self):
		self.assertIsNone(self.sde.get_activity(691, "some_future_activity"))
		self.assertEqual(self.sde.get_activity(691, "copying").time, 4800)

	def test_invention(self):
		inv = self.sde.get_invention(11372)
		self.assertEqual(inv.blueprint_type_id, 691)
		self.assertEqual(inv.products[0].probability, 0.3)
		self.assertEqual(inv.materials, {20416: 2})

	def test_reaction(self):
		r = self.sde.get_reaction(16672)
		self.assertEqual((r.blueprint_type_id, r.materials, r.products[0].quantity), (45732, {16657: 100, 16661: 100}, 200))
		self.assertIsNone(self.sde.get_reaction(587))

	def test_pi_schematic(self):
		pi = self.sde.get_pi_schematic(9838)
		self.assertEqual((pi.schematic_id, pi.cycle_time, pi.inputs, pi.output_quantity), (65, 3600, {2389: 40, 3645: 40}, 5))
		self.assertIsNone(self.sde.get_pi_schematic(2389))  # an input, not an output

	def test_solar_system(self):
		jita = self.sde.solar_system(30000142)
		self.assertEqual((jita.name, jita.region_name, jita.security_class), ("Jita", "The Forge", "B"))
		self.assertAlmostEqual(jita.security_status, 0.9459)

	def test_skill_groups_only_published(self):
		groups = self.sde.skill_groups()
		self.assertEqual([g["name"] for g in groups], ["Production", "Science"])
		self.assertEqual(groups[1]["skills"], {3402: "Science"})  # unpublished skill dropped

	def test_names_use_english(self):
		self.assertEqual(self.sde.resolve(34).name, "Tritanium")

	def test_open_current_follows_pointer(self):
		self.load(FakeFetcher(release="20261220T000000Z"))
		self.assertEqual(sde.open_current(self.dir).release, "20261220T000000Z")

	def test_file_is_read_only(self):
		with self.assertRaises(Exception):
			self.sde._conn.execute("DELETE FROM types")

	def test_no_release_loaded(self):
		with tempfile.TemporaryDirectory() as empty:
			with self.assertRaises(sde.SDEUnavailable):
				sde.open_current(empty)


if __name__ == "__main__":
	unittest.main()
