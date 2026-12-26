"""Read-only access to the current SDE release (one SQLite file per release).

Pure module: no Frappe imports. The only code allowed to read SDE tables. Everything is
keyed by ``type_id``; results are plain dataclasses so the costing engine can use them
without knowing about SQLite.

    sde = open_current("/path/to/sde_dir")     # follows the CURRENT pointer
    sde.get_manufacturing(587)                 # how a Rifter is built
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path

from eve_sde import sde_loader

SKILL_CATEGORY_ID = 16
PLANETARY_COMMODITIES_CATEGORY_ID = 43  # P1-P4 PI products


class SDEUnavailable(Exception):
	"""No SDE release has been loaded yet."""


@dataclass(frozen=True)
class TypeInfo:
	type_id: int
	name: str | None
	group_id: int
	group_name: str | None
	category_id: int | None
	category_name: str | None
	published: bool
	portion_size: int
	volume: float | None
	packaged_volume: float | None
	market_group_id: int | None
	meta_group_id: int | None
	tech_level: int | None


@dataclass(frozen=True)
class Product:
	type_id: int
	quantity: int
	probability: float | None = None


@dataclass(frozen=True)
class Activity:
	"""One activity of a blueprint (manufacturing, invention, reaction, ...)."""

	blueprint_type_id: int
	activity: str
	time: int
	materials: dict[int, int] = field(default_factory=dict)  # type_id -> quantity per run
	products: tuple[Product, ...] = ()
	skills: dict[int, int] = field(default_factory=dict)  # skill type_id -> required level


@dataclass(frozen=True)
class PISchematic:
	schematic_id: int
	name: str | None
	cycle_time: int  # seconds
	inputs: dict[int, int]  # type_id -> quantity per cycle
	output_type_id: int
	output_quantity: int


@dataclass(frozen=True)
class SolarSystem:
	system_id: int
	name: str | None
	region_id: int
	region_name: str | None
	security_status: float
	security_class: str | None
	wormhole_class_id: int | None


@dataclass(frozen=True)
class IndustryBonus:
	"""One bonus a structure or rig gives. Fractions: 0.042 means 4.2% less."""

	activity: str  # manufacturing, reaction, copying, invention, ...
	kind: str  # material / time / cost
	filter_id: int | None  # products it applies to (None: all)
	high: float
	low: float
	null: float  # nullsec and wormholes


@dataclass(frozen=True)
class ProductFilter:
	"""A product group that rigs target, e.g. "Small T2 Ships"."""

	filter_id: int
	name: str | None
	category_ids: frozenset[int]
	group_ids: frozenset[int]

	def matches(self, info: TypeInfo | None) -> bool:
		return info is not None and (info.group_id in self.group_ids or info.category_id in self.category_ids)


def security_band(security_status: float) -> str:
	"""high / low / null, from the system's true security (rounded as the game shows it)."""
	if 0 < security_status < 0.05:
		return "low"  # the game shows 0.1, not 0.0
	shown = int(security_status * 10 + 0.5) / 10 if security_status > 0 else 0.0
	return "high" if shown >= 0.5 else "low" if shown > 0 else "null"


class SDE:
	"""One release, opened read-only. Safe to share across threads (one connection each)."""

	def __init__(self, path: str | Path):
		self.path = Path(path)
		if not self.path.exists():
			raise SDEUnavailable(f"No SDE file at {self.path}")
		self._local = threading.local()
		self.meta = {k: v for k, v in self._q("SELECT key, value FROM meta")}
		self.release = self.meta.get("release")

	@property
	def _conn(self) -> sqlite3.Connection:
		conn = getattr(self._local, "conn", None)
		if conn is None:
			conn = sqlite3.connect(f"file:{self.path}?mode=ro&immutable=1", uri=True, check_same_thread=False)
			self._local.conn = conn
		return conn

	def _q(self, sql: str, params=()) -> list[tuple]:
		return self._conn.execute(sql, params).fetchall()

	# ------------------------------------------------------------ types

	def resolve(self, type_id: int) -> TypeInfo | None:
		return self.resolve_many([type_id]).get(type_id)

	def resolve_many(self, type_ids) -> dict[int, TypeInfo]:
		ids = list(dict.fromkeys(int(t) for t in type_ids))
		out = {}
		for start in range(0, len(ids), 500):
			chunk = ids[start : start + 500]
			rows = self._q(
				f"""
				SELECT t.type_id, t.name, t.group_id, g.name, g.category_id, c.name, t.published, t.portion_size,
					t.volume, t.packaged_volume, t.market_group_id, t.meta_group_id, t.tech_level
				FROM types t LEFT JOIN groups g USING (group_id) LEFT JOIN categories c USING (category_id)
				WHERE t.type_id IN ({",".join("?" * len(chunk))})
				""",
				chunk,
			)
			for r in rows:
				out[r[0]] = TypeInfo(r[0], r[1], r[2], r[3], r[4], r[5], bool(r[6]), r[7], r[8], r[9], r[10], r[11], r[12])
		return out

	def search_types(self, text: str, limit: int = 20, buildable: bool = False) -> list[TypeInfo]:
		"""Published types whose name contains ``text`` (or whose id is ``text``), best matches first.

		``buildable`` keeps only manufacturing and reaction products.
		"""
		text = (text or "").strip()
		where, params = ["t.published = 1"], []
		if text.isdigit():
			where.append("t.type_id = ?")
			params.append(int(text))
		elif text:
			where.append("t.name LIKE ? ESCAPE '\\'")
			escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
			params.append(f"%{escaped}%")
		if buildable:
			where.append(
				"t.type_id IN (SELECT type_id FROM blueprint_products WHERE activity IN ('manufacturing', 'reaction'))"
			)
		rows = self._q(
			f"""SELECT t.type_id FROM types t WHERE {" AND ".join(where)}
			ORDER BY lower(t.name) = lower(?) DESC, lower(t.name) LIKE lower(?) DESC, length(t.name), t.name
			LIMIT ?""",
			(*params, text, f"{text}%", int(limit)),
		)
		ids = [r[0] for r in rows]
		found = self.resolve_many(ids)
		return [found[i] for i in ids if i in found]

	def types_in_categories(self, category_ids) -> set[int]:
		ids = [int(c) for c in category_ids]
		if not ids:
			return set()
		rows = self._q(
			f"""SELECT t.type_id FROM types t JOIN groups g USING (group_id)
			WHERE g.category_id IN ({",".join("?" * len(ids))})""",
			ids,
		)
		return {r[0] for r in rows}

	def missing_type_ids(self, type_ids) -> set[int]:
		"""type_ids that no longer exist in this release (post-swap validation)."""
		ids = {int(t) for t in type_ids}
		return ids - set(self.resolve_many(ids))

	def meta_group_names(self) -> dict[int, str]:
		return dict(self._q("SELECT meta_group_id, name FROM meta_groups"))

	# ------------------------------------------------------------ blueprints

	def get_activity(self, blueprint_type_id: int, activity: str = "manufacturing") -> Activity | None:
		row = self._q(
			"SELECT time FROM blueprint_activities WHERE blueprint_type_id=? AND activity=?", (blueprint_type_id, activity)
		)
		if not row:
			return None
		materials = dict(
			self._q(
				"SELECT type_id, quantity FROM blueprint_materials WHERE blueprint_type_id=? AND activity=? ORDER BY type_id",
				(blueprint_type_id, activity),
			)
		)
		products = tuple(
			Product(t, q, p)
			for t, q, p in self._q(
				"SELECT type_id, quantity, probability FROM blueprint_products WHERE blueprint_type_id=? AND activity=? ORDER BY type_id",
				(blueprint_type_id, activity),
			)
		)
		skills = dict(
			self._q(
				"SELECT type_id, level FROM blueprint_skills WHERE blueprint_type_id=? AND activity=? ORDER BY type_id",
				(blueprint_type_id, activity),
			)
		)
		return Activity(blueprint_type_id, activity, row[0][0], materials, products, skills)

	def get_blueprint_materials(self, blueprint_type_id: int, activity: str = "manufacturing") -> dict[int, int]:
		act = self.get_activity(blueprint_type_id, activity)
		return dict(act.materials) if act else {}

	def blueprints_producing(self, product_type_id: int, activity: str = "manufacturing") -> list[int]:
		return [
			r[0]
			for r in self._q(
				"SELECT blueprint_type_id FROM blueprint_products WHERE type_id=? AND activity=? ORDER BY blueprint_type_id",
				(product_type_id, activity),
			)
		]

	def _producing_activity(self, product_type_id: int, activity: str) -> Activity | None:
		bps = self.blueprints_producing(product_type_id, activity)
		return self.get_activity(bps[0], activity) if bps else None

	def get_manufacturing(self, product_type_id: int) -> Activity | None:
		"""The manufacturing recipe that produces ``product_type_id`` (None if it is not manufactured)."""
		return self._producing_activity(product_type_id, "manufacturing")

	def get_reaction(self, product_type_id: int) -> Activity | None:
		"""The reaction formula that produces ``product_type_id`` (None if it is not a reaction product)."""
		return self._producing_activity(product_type_id, "reaction")

	def get_invention(self, t2_blueprint_type_id: int) -> Activity | None:
		"""The invention job (run on a T1 blueprint copy) whose product is this T2 blueprint.

		The returned activity's ``products`` carry the base ``probability`` before skills/decryptors.
		"""
		return self._producing_activity(t2_blueprint_type_id, "invention")

	# ------------------------------------------------------------ planetary interaction

	def get_pi_schematic(self, output_type_id: int) -> PISchematic | None:
		row = self._q(
			"""
			SELECT s.schematic_id, s.name, s.cycle_time, t.quantity FROM planet_schematic_types t
			JOIN planet_schematics s USING (schematic_id) WHERE t.type_id=? AND t.is_input=0
			ORDER BY s.schematic_id LIMIT 1
			""",
			(output_type_id,),
		)
		if not row:
			return None
		schematic_id, name, cycle_time, out_qty = row[0]
		inputs = dict(
			self._q(
				"SELECT type_id, quantity FROM planet_schematic_types WHERE schematic_id=? AND is_input=1 ORDER BY type_id",
				(schematic_id,),
			)
		)
		return PISchematic(schematic_id, name, cycle_time, inputs, output_type_id, out_qty)

	# ------------------------------------------------------------ universe

	def solar_system(self, system_id: int) -> SolarSystem | None:
		row = self._q(
			"""
			SELECT s.system_id, s.name, s.region_id, r.name, s.security_status, s.security_class, s.wormhole_class_id
			FROM solar_systems s LEFT JOIN regions r USING (region_id) WHERE s.system_id=?
			""",
			(system_id,),
		)
		return SolarSystem(*row[0]) if row else None

	def search_systems(self, text: str, limit: int = 20) -> list[SolarSystem]:
		"""Solar systems whose name contains ``text`` (or whose id is ``text``), best matches first."""
		text = (text or "").strip()
		escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
		rows = self._q(
			"""SELECT system_id FROM solar_systems WHERE name LIKE ? ESCAPE '\\' OR system_id = ?
			ORDER BY lower(name) = lower(?) DESC, name LIKE ? ESCAPE '\\' DESC, name LIMIT ?""",
			(f"%{escaped}%", int(text) if text.isdigit() else -1, text, f"{escaped}%", int(limit)),
		)
		return [self.solar_system(r[0]) for r in rows]

	# ------------------------------------------------------------ structures and rigs

	@property
	def has_industry_bonuses(self) -> bool:
		"""False for files built before the loader read them: update the SDE to get them."""
		return int(self.meta.get("loader_version") or 0) >= 2

	def industry_bonuses(self, type_id: int) -> list[IndustryBonus]:
		"""What a structure type or one of its rigs gives to industry jobs."""
		if not self.has_industry_bonuses:
			return []
		return [
			IndustryBonus(*r)
			for r in self._q(
				"""SELECT activity, kind, filter_id, high, low, nullsec FROM industry_bonuses
				WHERE type_id=? ORDER BY activity, kind, filter_id""",
				(type_id,),
			)
		]

	def product_filters(self) -> dict[int, ProductFilter]:
		if not self.has_industry_bonuses:
			return {}
		members: dict[int, dict[str, set[int]]] = {}
		for filter_id, kind, member in self._q("SELECT filter_id, kind, id FROM industry_filter_members"):
			members.setdefault(filter_id, {"category": set(), "group": set()})[kind].add(member)
		return {
			i: ProductFilter(
				i, name, frozenset(members.get(i, {}).get("category", ())), frozenset(members.get(i, {}).get("group", ()))
			)
			for i, name in self._q("SELECT filter_id, name FROM industry_filters ORDER BY filter_id")
		}

	def structures(self) -> list[TypeInfo]:
		"""Published structures that take rigs (Raitaru, Tatara, Fortizar...), by name."""
		if not self.has_industry_bonuses:
			return []
		found = self.resolve_many(
			r[0] for r in self._q(
				"""SELECT s.type_id FROM structure_rig_sizes s JOIN types t USING (type_id) JOIN groups g USING (group_id)
				WHERE g.category_id = ? AND t.published = 1""",
				(sde_loader.STRUCTURE_CATEGORY_ID,),
			)
		)
		return sorted(found.values(), key=lambda t: t.name or "")

	def industry_rigs(self, structure_type_id: int) -> list[TypeInfo]:
		"""Published industry rigs that fit this structure type (size and kind), by name."""
		if not self.has_industry_bonuses:
			return []
		found = self.resolve_many(
			r[0] for r in self._q(
				"""SELECT rig.type_id FROM structure_rig_sizes rig
				JOIN structure_rig_fits f ON f.type_id = rig.type_id
				JOIN structure_rig_sizes s ON s.rig_size = rig.rig_size
				JOIN types st ON st.type_id = s.type_id AND st.group_id = f.group_id
				JOIN types t ON t.type_id = rig.type_id
				WHERE s.type_id = ? AND t.published = 1""",
				(structure_type_id,),
			)
		)
		return sorted(found.values(), key=lambda t: t.name or "")

	# ------------------------------------------------------------ skills

	def skill_groups(self) -> list[dict]:
		"""Published skill groups with their published skills: [{"group_id", "name", "skills": {type_id: name}}]."""
		groups = self._q(
			"SELECT group_id, name FROM groups WHERE category_id=? AND published=1 ORDER BY name", (SKILL_CATEGORY_ID,)
		)
		out = []
		for group_id, name in groups:
			skills = dict(
				self._q("SELECT type_id, name FROM types WHERE group_id=? AND published=1 ORDER BY name", (group_id,))
			)
			out.append({"group_id": group_id, "name": name, "skills": skills})
		return out


# ---------------------------------------------------------------- current release

_lock = threading.Lock()
_cache: dict[str, SDE] = {}


def open_current(sde_dir: str | Path) -> SDE:
	"""The SDE for the release CURRENT points at. Re-reads the pointer on every call (cheap),
	so a swap takes effect on the next call in every process without a restart."""
	release = sde_loader.current_release(sde_dir)
	if not release:
		raise SDEUnavailable(f"No SDE release loaded in {sde_dir}")
	path = str(sde_loader.release_path(sde_dir, release))
	with _lock:
		sde = _cache.get(path)
		if sde is None:
			sde = SDE(path)
			_cache.clear()  # drop handles to older releases
			_cache[path] = sde
	return sde
