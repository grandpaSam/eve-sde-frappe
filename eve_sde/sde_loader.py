"""Build one read-only SQLite file per CCP SDE release, validate it, and flip a pointer.

Pure module: no Frappe imports. Network access goes through an injectable ``fetcher``
so the whole pipeline runs offline in tests.

Layout of ``sde_dir``::

    CURRENT                      # text file: the release id in use (flipped atomically)
    20261211T110725Z.sqlite      # one file per loaded release (current + previous kept)

Source: https://sde.evetech.net/tranquility/ -- per-table JSON Lines files. The parser is
pinned to the record shapes it was written for (see REQUIRED_KEYS); any drift aborts the
load before the pointer moves, so the app keeps running on the previous release.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import requests

SDE_INDEX_URL = "https://sde.evetech.net/tranquility/latest/"
LOADER_VERSION = 1
POINTER_FILE = "CURRENT"
KEEP_RELEASES = 2  # current + previous (CCP itself only keeps two downloadable)
LANGUAGE = "en"
REQUEST_TIMEOUT = 120

# SDE tables we load, and the keys every record of each must have.
REQUIRED_KEYS = {
	"categories": {"categoryID", "name", "published"},
	"groups": {"groupID", "categoryID", "name", "published"},
	"types": {"typeID", "groupID", "name", "published", "portionSize"},
	"marketGroups": {"marketGroupID", "name"},
	"metaGroups": {"metaGroupID", "name"},
	"blueprints": {"blueprintTypeID", "activities"},
	"planetSchematics": {"schematicID", "cycleTime", "name", "types"},
	"mapRegions": {"regionID", "name"},
	"mapSolarSystems": {"solarSystemID", "name", "regionID", "constellationID", "securityStatus"},
}
ACTIVITIES = ("manufacturing", "invention", "reaction", "copying", "research_material", "research_time")

# Validation floors, set below today's counts so ordinary churn passes but a broken or
# truncated release does not.
MIN_ROWS = {
	"categories": 40,
	"groups": 1300,
	"types": 40000,
	"blueprints": 4000,
	"planet_schematics": 60,
	"solar_systems": 8000,
}
MIN_ACTIVITIES = {"manufacturing": 4000, "invention": 900, "reaction": 100}
# Known recipes that must resolve: (blueprint, activity, product).
KNOWN_RECIPES = [
	(691, "manufacturing", 587),  # Rifter Blueprint -> Rifter
]
MIN_REFERENCE_RESOLUTION = 0.995  # share of recipe type_ids that must exist in `types`

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE categories (category_id INTEGER PRIMARY KEY, name TEXT, published INTEGER NOT NULL);
CREATE TABLE groups (group_id INTEGER PRIMARY KEY, category_id INTEGER NOT NULL, name TEXT, published INTEGER NOT NULL);
CREATE TABLE types (
	type_id INTEGER PRIMARY KEY, group_id INTEGER NOT NULL, name TEXT, published INTEGER NOT NULL,
	portion_size INTEGER NOT NULL, volume REAL, packaged_volume REAL, market_group_id INTEGER,
	meta_group_id INTEGER, tech_level INTEGER, base_price REAL
);
CREATE TABLE market_groups (market_group_id INTEGER PRIMARY KEY, parent_id INTEGER, name TEXT, has_types INTEGER);
CREATE TABLE meta_groups (meta_group_id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE blueprints (blueprint_type_id INTEGER PRIMARY KEY, max_production_limit INTEGER);
CREATE TABLE blueprint_activities (
	blueprint_type_id INTEGER NOT NULL, activity TEXT NOT NULL, time INTEGER NOT NULL,
	PRIMARY KEY (blueprint_type_id, activity)
);
CREATE TABLE blueprint_materials (
	blueprint_type_id INTEGER NOT NULL, activity TEXT NOT NULL, type_id INTEGER NOT NULL, quantity INTEGER NOT NULL
);
CREATE TABLE blueprint_products (
	blueprint_type_id INTEGER NOT NULL, activity TEXT NOT NULL, type_id INTEGER NOT NULL, quantity INTEGER NOT NULL,
	probability REAL
);
CREATE TABLE blueprint_skills (
	blueprint_type_id INTEGER NOT NULL, activity TEXT NOT NULL, type_id INTEGER NOT NULL, level INTEGER NOT NULL
);
CREATE TABLE planet_schematics (schematic_id INTEGER PRIMARY KEY, name TEXT, cycle_time INTEGER NOT NULL);
CREATE TABLE planet_schematic_types (
	schematic_id INTEGER NOT NULL, type_id INTEGER NOT NULL, quantity INTEGER NOT NULL, is_input INTEGER NOT NULL
);
CREATE TABLE regions (region_id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE solar_systems (
	system_id INTEGER PRIMARY KEY, name TEXT, region_id INTEGER NOT NULL, constellation_id INTEGER NOT NULL,
	security_status REAL NOT NULL, security_class TEXT, wormhole_class_id INTEGER
);
"""

INDEXES = """
CREATE INDEX ix_types_group ON types (group_id);
CREATE INDEX ix_groups_category ON groups (category_id);
CREATE INDEX ix_bp_materials ON blueprint_materials (blueprint_type_id, activity);
CREATE INDEX ix_bp_products ON blueprint_products (blueprint_type_id, activity);
CREATE INDEX ix_bp_products_type ON blueprint_products (type_id, activity);
CREATE INDEX ix_bp_skills ON blueprint_skills (blueprint_type_id, activity);
CREATE INDEX ix_pi_types ON planet_schematic_types (schematic_id);
CREATE INDEX ix_pi_types_type ON planet_schematic_types (type_id, is_input);
"""


class LoaderError(Exception):
	"""The release could not be loaded or failed validation. The pointer was not moved."""


@dataclass
class LoadResult:
	release: str
	build_number: int | None
	changed: bool  # False when the release was already current
	path: Path | None = None
	counts: dict = field(default_factory=dict)
	seconds: float = 0.0


# ---------------------------------------------------------------- fetching


class HTTPFetcher:
	"""Fetches the release index and streams JSON Lines tables (gzip handled by requests)."""

	def __init__(self, session=None, user_agent: str = "eve_sde/0.1"):
		self.session = session or requests.Session()
		self.headers = {"User-Agent": user_agent, "Accept-Encoding": "gzip"}

	def index(self, url: str = SDE_INDEX_URL) -> dict:
		resp = self.session.get(url, headers=self.headers, timeout=REQUEST_TIMEOUT)
		if resp.status_code != 200:
			raise LoaderError(f"SDE index {url}: HTTP {resp.status_code}")
		return resp.json()

	def lines(self, url: str) -> Iterator[str]:
		with self.session.get(url, headers=self.headers, timeout=REQUEST_TIMEOUT, stream=True) as resp:
			if resp.status_code != 200:
				raise LoaderError(f"SDE table {url}: HTTP {resp.status_code}")
			for line in resp.iter_lines(decode_unicode=True):
				if line:
					yield line


# ---------------------------------------------------------------- pointer + files


def current_release(sde_dir: str | os.PathLike) -> str | None:
	try:
		return (Path(sde_dir) / POINTER_FILE).read_text().strip() or None
	except FileNotFoundError:
		return None


def release_path(sde_dir: str | os.PathLike, release: str) -> Path:
	return Path(sde_dir) / f"{release}.sqlite"


def set_current(sde_dir: str | os.PathLike, release: str) -> None:
	"""Atomically point CURRENT at an existing release file (also used for rollback)."""
	sde_dir = Path(sde_dir)
	if not release_path(sde_dir, release).exists():
		raise LoaderError(f"No SDE file for release {release}")
	tmp = sde_dir / f"{POINTER_FILE}.tmp"
	tmp.write_text(release + "\n")
	os.replace(tmp, sde_dir / POINTER_FILE)


def list_releases(sde_dir: str | os.PathLike) -> list[str]:
	return sorted(p.stem for p in Path(sde_dir).glob("*.sqlite"))


def prune(sde_dir: str | os.PathLike, keep: int = KEEP_RELEASES) -> list[str]:
	"""Delete all but the newest ``keep`` release files (never the current one) and stray temp files."""
	sde_dir = Path(sde_dir)
	for stray in sde_dir.glob("*.sqlite.tmp"):
		stray.unlink(missing_ok=True)
	current = current_release(sde_dir)
	removed = []
	for release in list_releases(sde_dir)[:-keep] if keep else list_releases(sde_dir):
		if release != current:
			release_path(sde_dir, release).unlink(missing_ok=True)
			removed.append(release)
	return removed


# ---------------------------------------------------------------- load


def update(
	sde_dir: str | os.PathLike,
	fetcher: HTTPFetcher | None = None,
	force: bool = False,
	index_url: str = SDE_INDEX_URL,
	log: Callable[[str], None] = lambda msg: None,
) -> LoadResult:
	"""Load the latest release if it is not already current. Returns what happened."""
	fetcher = fetcher or HTTPFetcher()
	sde_dir = Path(sde_dir)
	sde_dir.mkdir(parents=True, exist_ok=True)

	index = fetcher.index(index_url)
	release = index.get("release")
	if not release or "tables" not in index:
		raise LoaderError("SDE index has no release id or table list")

	if not force and current_release(sde_dir) == release and release_path(sde_dir, release).exists():
		return LoadResult(release=release, build_number=index.get("buildNumber"), changed=False)

	started = time.monotonic()
	final = release_path(sde_dir, release)
	tmp = final.with_name(final.name + ".tmp")
	tmp.unlink(missing_ok=True)
	try:
		counts = build(tmp, index, fetcher, log=log)
		os.replace(tmp, final)
	except Exception:
		tmp.unlink(missing_ok=True)
		raise

	set_current(sde_dir, release)
	prune(sde_dir)
	return LoadResult(
		release=release,
		build_number=index.get("buildNumber"),
		changed=True,
		path=final,
		counts=counts,
		seconds=round(time.monotonic() - started, 1),
	)


def build(path: Path, index: dict, fetcher, log: Callable[[str], None] = lambda msg: None) -> dict:
	"""Download the needed tables of the release described by ``index`` into a new SQLite file."""
	tables = index["tables"]
	missing = [t for t in REQUIRED_KEYS if t not in tables]
	if missing:
		raise LoaderError(f"Release {index.get('release')} lacks tables: {', '.join(missing)}")

	conn = sqlite3.connect(path)
	try:
		conn.executescript(SCHEMA)
		for table in REQUIRED_KEYS:
			log(f"loading {table}")
			_load_table(conn, table, _records(fetcher.lines(tables[table]["jsonl"]["url"]), table))
		conn.executescript(INDEXES)
		_write_meta(conn, index)
		conn.commit()
		counts = validate(conn)
		conn.execute("PRAGMA optimize")
		conn.commit()
	finally:
		conn.close()
	return counts


def _records(lines: Iterable[str], table: str) -> Iterator[dict]:
	required = REQUIRED_KEYS[table]
	for n, line in enumerate(lines, 1):
		try:
			record = json.loads(line)
		except ValueError as e:
			raise LoaderError(f"{table} line {n}: not JSON ({e})") from e
		if not isinstance(record, dict) or not required <= record.keys():
			missing = required - (record.keys() if isinstance(record, dict) else set())
			raise LoaderError(f"{table} line {n}: format drift, missing {sorted(missing)}")
		yield record


def _name(value) -> str | None:
	if isinstance(value, dict):
		return value.get(LANGUAGE) or next(iter(value.values()), None)
	return value


def _load_table(conn: sqlite3.Connection, table: str, records: Iterator[dict]) -> None:
	ins = conn.executemany
	if table == "categories":
		ins("INSERT INTO categories VALUES (?,?,?)", ((r["categoryID"], _name(r["name"]), int(r["published"])) for r in records))
	elif table == "groups":
		ins(
			"INSERT INTO groups VALUES (?,?,?,?)",
			((r["groupID"], r["categoryID"], _name(r["name"]), int(r["published"])) for r in records),
		)
	elif table == "types":
		ins(
			"INSERT INTO types VALUES (?,?,?,?,?,?,?,?,?,?,?)",
			(
				(
					r["typeID"], r["groupID"], _name(r["name"]), int(r["published"]), r["portionSize"],
					r.get("volume"), r.get("packagedVolume"), r.get("marketGroupID"), r.get("metaGroupID"),
					r.get("techLevel"), r.get("basePrice"),
				)
				for r in records
			),
		)
	elif table == "marketGroups":
		ins(
			"INSERT INTO market_groups VALUES (?,?,?,?)",
			((r["marketGroupID"], r.get("parentGroupID"), _name(r["name"]), int(r.get("hasTypes", False))) for r in records),
		)
	elif table == "metaGroups":
		ins("INSERT INTO meta_groups VALUES (?,?)", ((r["metaGroupID"], _name(r["name"])) for r in records))
	elif table == "blueprints":
		_load_blueprints(conn, records)
	elif table == "planetSchematics":
		for r in records:
			conn.execute(
				"INSERT INTO planet_schematics VALUES (?,?,?)", (r["schematicID"], _name(r["name"]), r["cycleTime"])
			)
			ins(
				"INSERT INTO planet_schematic_types VALUES (?,?,?,?)",
				((r["schematicID"], t["typeID"], t["quantity"], int(t["isInput"])) for t in r["types"]),
			)
	elif table == "mapRegions":
		ins("INSERT INTO regions VALUES (?,?)", ((r["regionID"], _name(r["name"])) for r in records))
	elif table == "mapSolarSystems":
		ins(
			"INSERT INTO solar_systems VALUES (?,?,?,?,?,?,?)",
			(
				(
					r["solarSystemID"], _name(r["name"]), r["regionID"], r["constellationID"], r["securityStatus"],
					r.get("securityClass"), r.get("wormholeClassID"),
				)
				for r in records
			),
		)
	else:  # pragma: no cover - REQUIRED_KEYS and this function must agree
		raise LoaderError(f"No loader for {table}")


def _load_blueprints(conn: sqlite3.Connection, records: Iterator[dict]) -> None:
	for r in records:
		bp = r["blueprintTypeID"]
		conn.execute("INSERT INTO blueprints VALUES (?,?)", (bp, r.get("maxProductionLimit")))
		for activity, data in r["activities"].items():
			if activity not in ACTIVITIES:
				continue  # unknown future activity: ignore rather than guess
			conn.execute("INSERT INTO blueprint_activities VALUES (?,?,?)", (bp, activity, data.get("time", 0)))
			conn.executemany(
				"INSERT INTO blueprint_materials VALUES (?,?,?,?)",
				((bp, activity, m["typeID"], m["quantity"]) for m in data.get("materials", [])),
			)
			conn.executemany(
				"INSERT INTO blueprint_products VALUES (?,?,?,?,?)",
				((bp, activity, p["typeID"], p["quantity"], p.get("probability")) for p in data.get("products", [])),
			)
			conn.executemany(
				"INSERT INTO blueprint_skills VALUES (?,?,?,?)",
				((bp, activity, s["typeID"], s["level"]) for s in data.get("skills", [])),
			)


def _write_meta(conn: sqlite3.Connection, index: dict) -> None:
	meta = {
		"release": index["release"],
		"build_number": str(index.get("buildNumber", "")),
		"release_date": index.get("releaseDate", ""),
		"loaded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
		"loader_version": str(LOADER_VERSION),
		"table_versions": json.dumps({t: index["tables"][t].get("version") for t in REQUIRED_KEYS}),
	}
	conn.executemany("INSERT INTO meta VALUES (?,?)", meta.items())


# ---------------------------------------------------------------- validation


def validate(conn: sqlite3.Connection, min_rows=None, min_activities=None, known=None) -> dict:
	"""Raise LoaderError unless the built file looks like a complete, coherent SDE."""
	min_rows = MIN_ROWS if min_rows is None else min_rows
	min_activities = MIN_ACTIVITIES if min_activities is None else min_activities
	known = KNOWN_RECIPES if known is None else known
	counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in min_rows}
	problems = [f"{t}: {counts[t]} rows (< {floor})" for t, floor in min_rows.items() if counts[t] < floor]

	for activity, floor in min_activities.items():
		n = conn.execute("SELECT COUNT(*) FROM blueprint_activities WHERE activity = ?", (activity,)).fetchone()[0]
		counts[f"activity:{activity}"] = n
		if n < floor:
			problems.append(f"{activity} recipes: {n} (< {floor})")

	for bp, activity, product in known:
		hit = conn.execute(
			"SELECT 1 FROM blueprint_products WHERE blueprint_type_id=? AND activity=? AND type_id=?",
			(bp, activity, product),
		).fetchone()
		if not hit:
			problems.append(f"known recipe missing: blueprint {bp} {activity} -> {product}")

	referenced, unresolved = conn.execute(
		"""
		SELECT COUNT(*), SUM(t.type_id IS NULL) FROM (
			SELECT type_id FROM blueprint_materials UNION ALL SELECT type_id FROM blueprint_products
			UNION ALL SELECT type_id FROM planet_schematic_types
		) r LEFT JOIN types t USING (type_id)
		"""
	).fetchone()
	unresolved = unresolved or 0
	counts["recipe_refs_unresolved"] = unresolved
	if referenced and (referenced - unresolved) / referenced < MIN_REFERENCE_RESOLUTION:
		problems.append(f"{unresolved} of {referenced} recipe type references do not resolve")

	if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
		problems.append("SQLite integrity check failed")

	if problems:
		raise LoaderError("SDE validation failed: " + "; ".join(problems))
	return counts
