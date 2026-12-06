"""
A small async document-mapper for MongoDB.

It keeps the shape the rest of the app was written against - declarative
models, ``select(Model).where(Model.col == x)``, ``await db.execute(...)``,
``db.add / commit / refresh``, eager-loaded relationships - but every call is
translated to MongoDB (PyMongo's native async API). Nothing here is SQL.

Collections / documents
    * one collection per model (``__tablename__``), one document per row
    * a single-column primary key is stored as ``_id``; a composite key is
      stored as a joined string in ``_id`` (the key columns are kept as fields)
    * timestamps are real BSON dates (UTC), enums are stored as their value,
      ``EncryptedString`` columns hold AES-GCM ciphertext (see core/encryption)

What is NOT here (MongoDB has no equivalent / the app doesn't need it)
    * server-side joins and sub-selects: ``.join()`` is resolved as two queries,
      ``col.in_(select(...))`` runs the inner select first and passes the values.
    * multi-statement transactions: each flush writes its operations in order;
      ``rollback()`` discards unflushed changes only.
"""
from __future__ import annotations

import asyncio
import enum
import logging
import re
import types
import typing
from datetime import datetime, timezone

from pymongo import ASCENDING, DESCENDING
from pymongo.errors import DuplicateKeyError

from src.database.mongo import collection

log = logging.getLogger("mingly.db")

_UNSET = object()


class IntegrityError(Exception):
    """A unique index rejected the write (same meaning as SQLAlchemy's)."""


class MultipleResultsFound(Exception):
    pass


class NoResultFound(Exception):
    pass


class QueryError(Exception):
    pass


# ==========================================================================
# Column types
# ==========================================================================
class _Type:
    def to_db(self, v):
        return v

    def from_db(self, v):
        return v


class String(_Type):
    def __init__(self, length: int | None = None):
        self.length = length


class Text(_Type):
    pass


class Integer(_Type):
    pass


class Float(_Type):
    pass


class Boolean(_Type):
    pass


class LargeBinary(_Type):
    def to_db(self, v):
        return None if v is None else bytes(v)

    def from_db(self, v):
        return None if v is None else bytes(v)


class DateTime(_Type):
    def __init__(self, timezone: bool = True):  # noqa: A002 - mirrors the old signature
        self.timezone = timezone

    def to_db(self, v):
        if isinstance(v, datetime) and v.tzinfo is None:
            return v.replace(tzinfo=timezone.utc)
        return v

    def from_db(self, v):
        if isinstance(v, datetime) and v.tzinfo is None:
            return v.replace(tzinfo=timezone.utc)
        return v


class EncryptedString(_Type):
    """AES-256-GCM encrypted text, transparent on write and read."""

    encrypted = True

    def to_db(self, v):
        from src.core.encryption import encrypt_text

        return None if v is None else encrypt_text(str(v))

    def from_db(self, v):
        from src.core.encryption import decrypt_text

        return None if v is None else decrypt_text(v)


class EnumType(_Type):
    """Stored as the enum's value (a plain string) so adding a member never
    needs a migration."""

    def __init__(self, enum_cls):
        self.enum_cls = enum_cls

    def to_db(self, v):
        if v is None:
            return None
        if isinstance(v, self.enum_cls):
            return v.value
        try:
            return self.enum_cls(v).value
        except ValueError:
            return self.enum_cls[v].value

    def from_db(self, v):
        if v is None:
            return None
        try:
            return self.enum_cls(v)
        except ValueError:
            return v  # unknown legacy value: surface it rather than crash a page


def Enum(enum_cls):  # noqa: N802
    return EnumType(enum_cls)


class ForeignKey:
    def __init__(self, target: str):
        self.table, _, self.column = target.partition(".")


class UniqueConstraint:
    def __init__(self, *columns: str, name: str | None = None):
        self.columns = columns
        self.name = name


# ==========================================================================
# Mapped / columns / relationships
# ==========================================================================
class _MappedAlias:
    def __init__(self, inner):
        self.inner = inner


class Mapped:
    def __class_getitem__(cls, item):
        return _MappedAlias(item)


def _flatten_annotation(inner):
    """-> (python type or class name string, is_list)"""
    if isinstance(inner, str):
        parts = [p.strip().strip("'\"") for p in inner.split("|")]
        parts = [p for p in parts if p and p != "None"]
        return (parts[0] if parts else None), False
    origin = typing.get_origin(inner)
    if origin is list:
        args = typing.get_args(inner)
        a = args[0] if args else None
        return (a if isinstance(a, str) else getattr(a, "__name__", None)), True
    if isinstance(inner, types.UnionType) or origin is typing.Union:
        args = [a for a in typing.get_args(inner) if a is not type(None)]
        if args:
            return _flatten_annotation(args[0])[0], False
        return None, False
    if isinstance(inner, type):
        return inner, False
    return None, False


_PY_TYPES = {bool: Boolean, int: Integer, float: Float, str: String, datetime: DateTime, bytes: LargeBinary}


class ColumnExpr:
    """What ``Model.col`` evaluates to at class level: an expression builder."""

    def __init__(self, column: "Column", label: str | None = None):
        self.column = column
        self._label = label

    __hash__ = object.__hash__

    def label(self, name: str) -> "ColumnExpr":
        return ColumnExpr(self.column, name)

    @property
    def model(self):
        return self.column.owner

    # comparisons -> Cond
    def __eq__(self, other):  # type: ignore[override]
        return Cmp("eq", self, other)

    def __ne__(self, other):  # type: ignore[override]
        return Cmp("ne", self, other)

    def __lt__(self, other):
        return Cmp("lt", self, other)

    def __le__(self, other):
        return Cmp("le", self, other)

    def __gt__(self, other):
        return Cmp("gt", self, other)

    def __ge__(self, other):
        return Cmp("ge", self, other)

    def in_(self, values):
        return Cmp("in", self, values)

    def not_in(self, values):
        return Cmp("nin", self, values)

    notin_ = not_in

    def is_(self, value):
        return Cmp("eq", self, value)

    def is_not(self, value):
        return Cmp("ne", self, value)

    isnot = is_not

    def like(self, pattern):
        return Cmp("like", self, pattern)

    def ilike(self, pattern):
        return Cmp("ilike", self, pattern)

    def asc(self):
        return OrderBy(self, 1)

    def desc(self):
        return OrderBy(self, -1)

    def nulls_last(self):
        return OrderBy(self, 1).nulls_last()


class OrderBy:
    def __init__(self, expr: ColumnExpr, direction: int):
        self.expr, self.direction = expr, direction

    # MongoDB sorts missing/null values lowest: first when ascending, last when
    # descending. "desc ... nulls last" and "asc ... nulls first" are therefore native.
    def nulls_last(self):
        if self.direction > 0:
            raise QueryError("asc().nulls_last() isn't supported on MongoDB")
        return self

    def nulls_first(self):
        if self.direction < 0:
            raise QueryError("desc().nulls_first() isn't supported on MongoDB")
        return self


class Column:
    """A mapped column. Class-level access gives an expression; instance-level
    access reads the attribute straight from the instance dict."""

    def __init__(self, type_=None, *args, primary_key=False, default=_UNSET, nullable=True,
                 unique=False, index=False, onupdate=None, **_ignored):
        if isinstance(type_, ForeignKey):  # mapped_column(ForeignKey(...)) with no type
            args, type_ = (type_, *args), None
        if isinstance(type_, type) and issubclass(type_, _Type):
            type_ = type_()
        self.type: _Type | None = type_
        self.fk = next((a for a in args if isinstance(a, ForeignKey)), None)
        self.primary_key = primary_key
        self.default = default
        self.nullable = nullable
        self.unique = unique
        self.index = index
        self.onupdate = onupdate
        self.name = ""
        self.owner = None

    def __set_name__(self, owner, name):
        self.name, self.owner = name, owner

    def __get__(self, obj, owner=None):
        if obj is None:
            return ColumnExpr(self)
        return None  # never set on this instance

    @property
    def key(self) -> str:
        """The field name inside the MongoDB document."""
        return "_id" if (self.primary_key and len(self.owner.__pk__) == 1) else self.name

    def make_default(self):
        if self.default is _UNSET:
            return None
        return self.default() if callable(self.default) else self.default


def mapped_column(*args, **kwargs) -> Column:
    return Column(*args, **kwargs)


class Relationship:
    def __init__(self, argument=None, *, back_populates=None, uselist=None, cascade="save-update, merge",
                 lazy="select", foreign_keys=None, order_by=None, **_ignored):
        self.argument = argument
        self.back_populates = back_populates
        self.uselist_arg = uselist
        self.cascade = cascade or ""
        self.lazy = lazy
        self.foreign_keys = foreign_keys
        self.order_by = order_by
        self.key = ""
        self.owner = None
        # filled by configure()
        self.target = None
        self.direction = None   # "o2m" (children hold the FK) | "m2o" (this row holds the FK)
        self.local: Column | None = None
        self.remote: Column | None = None
        self.uselist = False

    def __set_name__(self, owner, name):
        self.key, self.owner = name, owner

    def __get__(self, obj, owner=None):
        if obj is None:
            return RelExpr(self)
        d = obj.__dict__
        if "_snap" in d:  # a loaded row: the relationship wasn't eager-loaded
            raise AttributeError(
                f"{type(obj).__name__}.{self.key} was not loaded - load it with selectinload() or query it directly"
            )
        value = [] if self.uselist else None
        if self.uselist:
            d[self.key] = value
        return value

    @property
    def cascade_save(self) -> bool:
        return True

    @property
    def cascade_delete(self) -> bool:
        return "delete" in self.cascade or "all" in self.cascade

    @property
    def orphan(self) -> bool:
        return "delete-orphan" in self.cascade


def relationship(argument=None, **kwargs) -> Relationship:
    return Relationship(argument, **kwargs)


class RelExpr:
    """``Model.relationship`` at class level - only used by selectinload()."""

    def __init__(self, rel: Relationship):
        self.rel = rel

    def selectinload(self, nxt: "RelExpr") -> "LoaderOption":
        return LoaderOption([self.rel, nxt.rel])


class LoaderOption:
    def __init__(self, chain: list[Relationship]):
        self.chain = chain

    def selectinload(self, nxt: RelExpr) -> "LoaderOption":
        return LoaderOption([*self.chain, nxt.rel])


def selectinload(rel: RelExpr) -> LoaderOption:
    return LoaderOption([rel.rel])


joinedload = selectinload


# ==========================================================================
# Declarative base
# ==========================================================================
_registry: dict[str, type] = {}
_configured = False


def _pk_value(obj):
    cls = type(obj)
    vals = [obj.__dict__.get(c.name) for c in cls.__pk__]
    if any(v is None for v in vals):
        return None
    if len(vals) == 1:
        return cls.__pk__[0].type.to_db(vals[0]) if cls.__pk__[0].type else vals[0]
    return "|".join(_pk_str(c, v) for c, v in zip(cls.__pk__, vals))


def _pk_str(col: Column, v) -> str:
    v = col.type.to_db(v) if col.type else v
    return v.isoformat() if isinstance(v, datetime) else str(v)


class Base:
    __tablename__: str = ""
    __columns__: list[Column] = []
    __relationships__: list[Relationship] = []
    __pk__: list[Column] = []
    __indexes__: list[tuple[list[str], bool]] = []
    __abstract_base__ = True

    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)
        if not cls.__dict__.get("__tablename__"):
            return
        annotations = cls.__dict__.get("__annotations__", {})
        cols: list[Column] = []
        rels: list[Relationship] = []
        for name, attr in cls.__dict__.items():
            if isinstance(attr, Column):
                ann = annotations.get(name)
                if attr.type is None:
                    inner = ann.inner if isinstance(ann, _MappedAlias) else None
                    py, _ = _flatten_annotation(inner)
                    attr.type = _PY_TYPES.get(py, _Type)()
                cols.append(attr)
            elif isinstance(attr, Relationship):
                ann = annotations.get(name)
                inner = ann.inner if isinstance(ann, _MappedAlias) else None
                target, is_list = _flatten_annotation(inner)
                if attr.argument is not None:
                    target = attr.argument if isinstance(attr.argument, str) else attr.argument.__name__
                attr._target_name = target
                attr.uselist = is_list if attr.uselist_arg is None else attr.uselist_arg
                rels.append(attr)
        cls.__columns__ = cols
        cls.__relationships__ = rels
        cls.__pk__ = [c for c in cols if c.primary_key]
        idx: list[tuple[list[str], bool]] = []
        for c in cols:
            if c.unique:
                idx.append(([c.name], True))
            elif c.index and not c.primary_key:
                idx.append(([c.name], False))
        for arg in cls.__dict__.get("__table_args__", ()):
            if isinstance(arg, UniqueConstraint):
                idx.append((list(arg.columns), True))
        cls.__indexes__ = idx
        _registry[cls.__name__] = cls

    def __init__(self, **kwargs):
        cls = type(self)
        for c in cls.__columns__:
            if c.name in kwargs:
                self.__dict__[c.name] = kwargs.pop(c.name)
            else:
                self.__dict__[c.name] = c.make_default()
        for r in cls.__relationships__:
            if r.key in kwargs:
                self.__dict__[r.key] = kwargs.pop(r.key)
        if kwargs:
            raise TypeError(f"{cls.__name__} got unexpected field(s): {', '.join(kwargs)}")

    def __repr__(self):
        return f"<{type(self).__name__} {_pk_value(self)}>"


def configure() -> None:
    """Resolve relationship targets and foreign-key directions (once)."""
    global _configured
    if _configured:
        return
    for cls in list(_registry.values()):
        for rel in cls.__relationships__:
            target = _registry.get(rel._target_name) if isinstance(rel._target_name, str) else rel._target_name
            if target is None:
                raise RuntimeError(f"{cls.__name__}.{rel.key}: unknown relationship target {rel._target_name!r}")
            rel.target = target
            fks = list(rel.foreign_keys or [])
            if fks:
                if fks[0].owner is cls:
                    rel.direction, rel.local, rel.remote = "m2o", fks[0], target.__pk__[0]
                else:
                    rel.direction, rel.local, rel.remote = "o2m", cls.__pk__[0], fks[0]
            else:
                mine = [c for c in cls.__columns__ if c.fk and c.fk.table == target.__tablename__]
                theirs = [c for c in target.__columns__ if c.fk and c.fk.table == cls.__tablename__]
                if mine and not theirs:
                    rel.direction, rel.local, rel.remote = "m2o", mine[0], target.__pk__[0]
                elif theirs:
                    rel.direction, rel.local, rel.remote = "o2m", cls.__pk__[0], theirs[0]
                else:
                    raise RuntimeError(f"{cls.__name__}.{rel.key}: no foreign key links these tables")
            if rel.direction == "m2o":
                rel.uselist = False
    _configured = True


# ==========================================================================
# Conditions (WHERE) -> MongoDB filters
# ==========================================================================
class Cond:
    def __and__(self, other):
        return BoolOp("and", [self, other])

    def __or__(self, other):
        return BoolOp("or", [self, other])

    def __invert__(self):
        return Not(self)

    def models(self) -> set:
        return set()


class Cmp(Cond):
    def __init__(self, op: str, left: ColumnExpr, right):
        self.op, self.left, self.right = op, left, right

    def models(self):
        out = {self.left.model}
        if isinstance(self.right, ColumnExpr):
            out.add(self.right.model)
        return out


class BoolOp(Cond):
    def __init__(self, kind: str, parts: list):
        flat: list = []
        for p in parts:
            if isinstance(p, BoolOp) and p.kind == kind:
                flat.extend(p.parts)
            else:
                flat.append(p)
        self.kind, self.parts = kind, flat

    def models(self):
        return set().union(*(p.models() for p in self.parts)) if self.parts else set()


class Not(Cond):
    def __init__(self, part):
        self.part = part

    def models(self):
        return self.part.models()


def and_(*conds):
    conds = [c for c in conds if c is not None]
    return conds[0] if len(conds) == 1 else BoolOp("and", conds)


def or_(*conds):
    conds = [c for c in conds if c is not None]
    return conds[0] if len(conds) == 1 else BoolOp("or", conds)


def not_(cond):
    return Not(cond)


def _like_regex(pattern: str) -> str:
    out = ["^"]
    for ch in pattern:
        out.append(".*" if ch == "%" else "." if ch == "_" else re.escape(ch))
    out.append("$")
    return "".join(out)


def _qv(col: Column, value):
    t = col.type
    if t is not None and getattr(t, "encrypted", False):
        raise QueryError(f"{col.owner.__name__}.{col.name} is encrypted and can't be used in a filter - use its blind index")
    return t.to_db(value) if t is not None else value


async def _values_of(sess: "Session", right) -> list:
    if isinstance(right, (Select, Union)):
        rows = await sess._run(right)
        return [r[0] for r in rows]
    if isinstance(right, (list, tuple, set, frozenset)) or hasattr(right, "__iter__") and not isinstance(right, (str, bytes)):
        return list(right)
    return [right]


async def compile_cond(cond, sess: "Session") -> dict:
    if cond is None:
        return {}
    if isinstance(cond, BoolOp):
        parts = [await compile_cond(p, sess) for p in cond.parts]
        if cond.kind == "and":
            parts = [p for p in parts if p]
            return {} if not parts else parts[0] if len(parts) == 1 else {"$and": parts}
        if any(not p for p in parts):  # x OR true
            return {}
        return {"$or": parts} if parts else {"_id": {"$in": []}}
    if isinstance(cond, Not):
        inner = await compile_cond(cond.part, sess)
        return {"$nor": [inner]} if inner else {"_id": {"$in": []}}
    if not isinstance(cond, Cmp):
        raise QueryError(f"unsupported condition: {cond!r}")

    col, k, op, right = cond.left.column, cond.left.column.key, cond.op, cond.right
    if isinstance(right, ColumnExpr):
        raise QueryError("column-to-column comparison is only supported inside join()")
    if op in ("in", "nin"):
        vals = [_qv(col, v) for v in await _values_of(sess, right)]
        return {k: {"$in": vals}} if op == "in" else {k: {"$nin": [*vals, None]}}
    if op in ("like", "ilike"):
        return {k: {"$regex": _like_regex(str(right)), **({"$options": "i"} if op == "ilike" else {})}}
    v = _qv(col, right)
    if op == "eq":
        return {k: v}
    if op == "ne":
        return {k: {"$ne": None}} if v is None else {k: {"$nin": [v, None]}}  # SQL: NULL != x is not true
    return {k: {{"lt": "$lt", "le": "$lte", "gt": "$gt", "ge": "$gte"}[op]: v}}


# ==========================================================================
# SQL-ish functions: count / sum / min / max / coalesce
# ==========================================================================
class FuncExpr:
    def __init__(self, name: str, arg=None, default=None, label: str | None = None):
        self.name, self.arg, self.default, self._label = name, arg, default, label

    def label(self, name: str) -> "FuncExpr":
        return FuncExpr(self.name, self.arg, self.default, name)


class _Func:
    def count(self, arg=None):
        return FuncExpr("count", arg)

    def sum(self, arg):
        return FuncExpr("sum", arg)

    def min(self, arg):
        return FuncExpr("min", arg)

    def max(self, arg):
        return FuncExpr("max", arg)

    def coalesce(self, inner, default):
        if not isinstance(inner, FuncExpr):
            raise QueryError("coalesce() is only supported around count/sum/min/max")
        return FuncExpr(inner.name, inner.arg, default, inner._label)


func = _Func()


# ==========================================================================
# Statements
# ==========================================================================
class Select:
    def __init__(self, *entities):
        self._entities = list(entities)
        self._where: list = []
        self._order: list[OrderBy] = []
        self._limit: int | None = None
        self._offset: int | None = None
        self._distinct = False
        self._group: list[ColumnExpr] = []
        self._joins: list[tuple[type, ColumnExpr, ColumnExpr, bool]] = []
        self._from = None
        self._options: list[LoaderOption] = []

    def _clone(self):
        c = Select(*self._entities)
        c.__dict__.update({k: (list(v) if isinstance(v, list) else v) for k, v in self.__dict__.items()})
        return c

    def where(self, *conds):
        c = self._clone()
        c._where.extend(x for x in conds if x is not None)
        return c

    filter = where

    def order_by(self, *cols):
        c = self._clone()
        c._order.extend(x if isinstance(x, OrderBy) else OrderBy(x, 1) for x in cols)
        return c

    def limit(self, n):
        c = self._clone()
        c._limit = n
        return c

    def offset(self, n):
        c = self._clone()
        c._offset = n
        return c

    def distinct(self):
        c = self._clone()
        c._distinct = True
        return c

    def group_by(self, *cols):
        c = self._clone()
        c._group.extend(cols)
        return c

    def select_from(self, model):
        c = self._clone()
        c._from = model
        return c

    def options(self, *opts):
        c = self._clone()
        c._options.extend(opts)
        return c

    def with_for_update(self, *a, **k):
        return self

    def _join(self, target, on, outer):
        if not (isinstance(on, Cmp) and on.op == "eq" and isinstance(on.right, ColumnExpr)):
            raise QueryError("join() needs a single column == column condition")
        c = self._clone()
        right, left = (on.left, on.right) if on.left.model is target else (on.right, on.left)
        c._joins.append((target, left, right, outer))
        return c

    def join(self, target, on):
        return self._join(target, on, False)

    def outerjoin(self, target, on):
        return self._join(target, on, True)

    def union(self, *others):
        return Union(self, *others)

    def subquery(self):
        raise QueryError("subquery() isn't supported on MongoDB - run the grouped query directly")


def select(*entities) -> Select:
    return Select(*entities)


class Union:
    def __init__(self, *selects):
        self.selects = list(selects)

    def union(self, *others):
        return Union(*self.selects, *others)


class Update:
    def __init__(self, model):
        self.model, self._where, self._values = model, [], {}

    def where(self, *conds):
        self._where.extend(conds)
        return self

    def values(self, **kw):
        self._values.update(kw)
        return self


class Delete:
    def __init__(self, model):
        self.model, self._where = model, []

    def where(self, *conds):
        self._where.extend(conds)
        return self


def update(model) -> Update:
    return Update(model)


def delete(model) -> Delete:
    return Delete(model)


# ==========================================================================
# Results
# ==========================================================================
class _Scalars:
    def __init__(self, values: list):
        self._v = values

    def all(self):
        return list(self._v)

    def first(self):
        return self._v[0] if self._v else None

    def one(self):
        if len(self._v) != 1:
            raise (NoResultFound if not self._v else MultipleResultsFound)("expected exactly one row")
        return self._v[0]

    def one_or_none(self):
        if len(self._v) > 1:
            raise MultipleResultsFound("expected at most one row")
        return self._v[0] if self._v else None

    def unique(self):
        return self

    def __iter__(self):
        return iter(self._v)


class Result:
    def __init__(self, rows: list[tuple], rowcount: int = 0, keys: list[str] | None = None):
        self._rows, self.rowcount, self._keys = rows, rowcount, keys or []

    def scalars(self):
        return _Scalars([r[0] for r in self._rows])

    def scalar(self):
        return self._rows[0][0] if self._rows else None

    def scalar_one(self):
        return self.scalars().one()

    def scalar_one_or_none(self):
        return self.scalars().one_or_none()

    def first(self):
        return self._rows[0] if self._rows else None

    def one(self):
        return _Scalars(self._rows).one()

    def one_or_none(self):
        return _Scalars(self._rows).one_or_none()

    def all(self):
        return list(self._rows)

    fetchall = all

    def keys(self):
        return list(self._keys)

    def unique(self):
        return self

    def __iter__(self):
        return iter(self._rows)


# ==========================================================================
# Hooks (before_flush / after_commit / after_rollback)
# ==========================================================================
_hooks: dict[str, list] = {"before_flush": [], "after_commit": [], "after_rollback": []}


def listens_for(event_name: str):
    def deco(fn):
        _hooks[event_name].append(fn)
        return fn

    return deco


# ==========================================================================
# Session
# ==========================================================================
def _doc_of(obj, only: set[str] | None = None) -> dict:
    cls = type(obj)
    doc: dict = {}
    for c in cls.__columns__:
        if only is not None and c.name not in only:
            continue
        v = c.type.to_db(obj.__dict__.get(c.name)) if c.type else obj.__dict__.get(c.name)
        doc[c.key] = v
    if len(cls.__pk__) > 1 and only is None:
        doc["_id"] = _pk_value(obj)
    return doc


def _snapshot(obj) -> None:
    obj.__dict__["_snap"] = {c.name: obj.__dict__.get(c.name) for c in type(obj).__columns__}


def _changed(obj) -> set[str]:
    snap = obj.__dict__.get("_snap")
    if snap is None:
        return set()
    return {c.name for c in type(obj).__columns__ if obj.__dict__.get(c.name) != snap.get(c.name, _UNSET)}


class Session:
    def __init__(self):
        self.info: dict = {}
        self._persistent: dict[tuple, object] = {}
        self._new: list = []
        self._deleted: list = []

    # -- state views used by the cache hooks --
    @property
    def new(self):
        return set(self._new)

    @property
    def dirty(self):
        return {o for o in self._persistent.values() if _changed(o)}

    @property
    def deleted(self):
        return set(self._deleted)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.close()

    async def close(self):
        self._persistent.clear()
        self._new.clear()
        self._deleted.clear()

    # -- loading --
    def _register(self, cls, doc, force: bool = False) -> tuple[object, bool]:
        """doc -> instance (reuses the one already in this session)."""
        key = (cls, doc["_id"])
        existing = self._persistent.get(key)
        if existing is not None and not force:
            return existing, False
        obj = existing if existing is not None else cls.__new__(cls)
        for c in cls.__columns__:
            raw = doc.get(c.key)
            obj.__dict__[c.name] = c.type.from_db(raw) if c.type else raw
        _snapshot(obj)
        self._persistent[key] = obj
        return obj, True

    async def _instances(self, cls, docs: list[dict], force: bool = False) -> list:
        configure()
        objs, fresh = [], []
        for d in docs:
            o, is_new = self._register(cls, d, force)
            objs.append(o)
            if is_new:
                fresh.append(o)
        if fresh:
            eager = [r for r in cls.__relationships__ if r.lazy == "selectin"]
            await self._load_rels(fresh, eager, force)
        return objs

    async def _load_rels(self, objs: list, rels: list[Relationship], force: bool = False) -> None:
        if rels and objs:
            await asyncio.gather(*(self._load_rel(objs, r, force) for r in rels))

    async def _load_rel(self, objs: list, rel: Relationship, force: bool = False) -> None:
        target = rel.target
        coll = collection(target.__tablename__)
        if rel.direction == "o2m":
            ids = [_pk_value(o) for o in objs]
            docs = await (coll.find({rel.remote.key: {"$in": ids}})).to_list(None)
            kids = await self._instances(target, docs, force)
            by_parent: dict = {}
            for k in kids:
                by_parent.setdefault(k.__dict__.get(rel.remote.name), []).append(k)
            if rel.order_by and isinstance(rel.order_by, str):
                attr = rel.order_by.rsplit(".", 1)[-1]
                for lst in by_parent.values():
                    lst.sort(key=lambda x: (x.__dict__.get(attr) is None, x.__dict__.get(attr)))
            for o in objs:
                mine = by_parent.get(o.__dict__.get(rel.local.name), [])
                o.__dict__[rel.key] = list(mine) if rel.uselist else (mine[0] if mine else None)
                o.__dict__.setdefault("_relsnap", {})[rel.key] = list(mine)
                if rel.back_populates:
                    for k in mine:
                        k.__dict__[rel.back_populates] = o
        else:  # many-to-one
            fks = {o.__dict__.get(rel.local.name) for o in objs} - {None}
            by_id: dict = {}
            if fks:
                docs = await coll.find({"_id": {"$in": list(fks)}}).to_list(None)
                for t in await self._instances(target, docs, force):
                    by_id[_pk_value(t)] = t
            for o in objs:
                o.__dict__[rel.key] = by_id.get(o.__dict__.get(rel.local.name))
                o.__dict__.setdefault("_relsnap", {})[rel.key] = []

    async def get(self, cls, pk):
        configure()
        if isinstance(pk, (tuple, list)):
            pk = "|".join(_pk_str(c, v) for c, v in zip(cls.__pk__, pk))
        elif len(cls.__pk__) == 1 and cls.__pk__[0].type:
            pk = cls.__pk__[0].type.to_db(pk)
        hit = self._persistent.get((cls, pk))
        if hit is not None:
            return hit
        doc = await collection(cls.__tablename__).find_one({"_id": pk})
        if doc is None:
            return None
        return (await self._instances(cls, [doc]))[0]

    async def refresh(self, obj) -> None:
        configure()
        cls = type(obj)
        if "_snap" not in obj.__dict__:
            await self.flush()
        doc = await collection(cls.__tablename__).find_one({"_id": _pk_value(obj)})
        if doc is None:
            raise QueryError(f"{cls.__name__} {_pk_value(obj)} no longer exists")
        for c in cls.__columns__:
            raw = doc.get(c.key)
            obj.__dict__[c.name] = c.type.from_db(raw) if c.type else raw
        _snapshot(obj)
        self._persistent[(cls, doc["_id"])] = obj
        eager = [r for r in cls.__relationships__ if r.lazy == "selectin"]
        for r in eager:
            obj.__dict__.pop(r.key, None)
        await self._load_rels([obj], eager, True)

    async def merge(self, obj, load: bool = True):
        """Attach an object from elsewhere (e.g. the user cache). ``load=False``
        trusts it as-is, with no queries."""
        cls = type(obj)
        key = (cls, _pk_value(obj))
        existing = self._persistent.get(key)
        if existing is not None:
            return existing
        if load:
            fresh = await self.get(cls, key[1])
            if fresh is not None:
                for c in cls.__columns__:
                    fresh.__dict__[c.name] = obj.__dict__.get(c.name)
            return fresh
        self._attach(obj)
        return obj

    def _attach(self, obj) -> None:
        """Register an already-loaded object and everything it carries, so edits
        to any of them (e.g. user.subscription) are flushed by this session."""
        key = (type(obj), _pk_value(obj))
        if key in self._persistent:
            return
        self._persistent[key] = obj
        for rel in type(obj).__relationships__:
            val = obj.__dict__.get(rel.key)
            for kid in (val if isinstance(val, list) else [val] if val is not None else []):
                if "_snap" in kid.__dict__:
                    self._attach(kid)

    # -- writes --
    def add(self, obj) -> None:
        if "_snap" in obj.__dict__:
            self._persistent.setdefault((type(obj), _pk_value(obj)), obj)
        elif not any(o is obj for o in self._new):
            self._new.append(obj)

    def add_all(self, objs) -> None:
        for o in objs:
            self.add(o)

    async def delete(self, obj) -> None:
        self._new = [o for o in self._new if o is not obj]
        if not any(o is obj for o in self._deleted):
            self._deleted.append(obj)

    def _cascade(self) -> None:
        """Pick up children assigned through relationships (``user.x = Y()``)."""
        configure()
        seen = list(self._new) + list(self._persistent.values())
        i = 0
        while i < len(seen):
            obj = seen[i]
            i += 1
            for rel in type(obj).__relationships__:
                if rel.key not in obj.__dict__:
                    continue
                val = obj.__dict__[rel.key]
                kids = val if isinstance(val, list) else ([val] if val is not None else [])
                for kid in kids:
                    if "_snap" in kid.__dict__ or any(o is kid for o in self._new):
                        continue
                    if rel.direction == "o2m":
                        if kid.__dict__.get(rel.remote.name) is None:
                            kid.__dict__[rel.remote.name] = obj.__dict__.get(rel.local.name)
                    else:
                        if obj.__dict__.get(rel.local.name) is None:
                            obj.__dict__[rel.local.name] = kid.__dict__.get(rel.remote.name)
                    self._new.append(kid)
                    seen.append(kid)
                if rel.orphan and rel.direction == "o2m":
                    old = obj.__dict__.get("_relsnap", {}).get(rel.key, [])
                    for gone in old:
                        if not any(k is gone for k in kids) and not any(d is gone for d in self._deleted):
                            self._deleted.append(gone)
                    obj.__dict__.setdefault("_relsnap", {})[rel.key] = list(kids)

    async def flush(self) -> None:
        if not (self._new or self._deleted or self._persistent):
            return
        self._cascade()
        changed = [(o, _changed(o)) for o in list(self._persistent.values())]
        changed = [(o, c) for o, c in changed if c]
        if not (self._new or self._deleted or changed):
            return
        for fn in _hooks["before_flush"]:
            fn(self, None, None)

        pending, self._new = self._new, []
        for i, obj in enumerate(pending):
            cls = type(obj)
            try:
                await collection(cls.__tablename__).insert_one(_doc_of(obj))
            except DuplicateKeyError as exc:
                self._new = pending[i + 1:] + self._new
                raise IntegrityError(str(exc)) from exc
            _snapshot(obj)
            self._persistent[(cls, _pk_value(obj))] = obj

        for obj, fields in changed:
            cls = type(obj)
            sets = _doc_of(obj, fields)
            for c in cls.__columns__:
                if c.onupdate and c.name not in fields:
                    obj.__dict__[c.name] = c.onupdate() if callable(c.onupdate) else c.onupdate
                    sets[c.key] = c.type.to_db(obj.__dict__[c.name]) if c.type else obj.__dict__[c.name]
            try:
                await collection(cls.__tablename__).update_one({"_id": _pk_value(obj)}, {"$set": sets})
            except DuplicateKeyError as exc:
                raise IntegrityError(str(exc)) from exc
            _snapshot(obj)

        gone, self._deleted = self._deleted, []
        for obj in gone:
            await self._delete_row(obj)

    async def _delete_row(self, obj) -> None:
        cls = type(obj)
        pk = _pk_value(obj)
        for rel in cls.__relationships__:
            if rel.direction == "o2m" and rel.cascade_delete:
                await collection(rel.target.__tablename__).delete_many({rel.remote.key: obj.__dict__.get(rel.local.name)})
        await collection(cls.__tablename__).delete_one({"_id": pk})
        self._persistent.pop((cls, pk), None)

    async def commit(self) -> None:
        await self.flush()
        for fn in _hooks["after_commit"]:
            fn(self)

    async def rollback(self) -> None:
        self._new.clear()
        self._deleted.clear()
        for obj in self._persistent.values():  # undo unflushed edits
            snap = obj.__dict__.get("_snap") or {}
            for name, val in snap.items():
                obj.__dict__[name] = val
        for fn in _hooks["after_rollback"]:
            fn(self)

    # -- queries --
    async def execute(self, stmt) -> Result:
        if self._new or self._deleted or self.dirty:
            await self.flush()  # same as SQLAlchemy's autoflush
        if isinstance(stmt, (Select, Union)):
            rows = await self._run(stmt)
            keys = []
            if isinstance(stmt, Select):
                keys = [getattr(e, "_label", None) or getattr(getattr(e, "column", None), "name", None) or getattr(e, "__name__", "") for e in stmt._entities]
            return Result(rows, keys=keys)
        configure()
        if isinstance(stmt, Update):
            filt = await compile_cond(and_(*stmt._where) if stmt._where else None, self)
            sets = {}
            for k, v in stmt._values.items():
                c = next(c for c in stmt.model.__columns__ if c.name == k)
                sets[c.key] = c.type.to_db(v) if c.type else v
            for c in stmt.model.__columns__:
                if c.onupdate and c.key not in sets:
                    sets[c.key] = c.type.to_db(c.onupdate()) if c.type else c.onupdate()
            res = await collection(stmt.model.__tablename__).update_many(filt, {"$set": sets})
            return Result([], rowcount=res.modified_count)
        if isinstance(stmt, Delete):
            filt = await compile_cond(and_(*stmt._where) if stmt._where else None, self)
            res = await collection(stmt.model.__tablename__).delete_many(filt)
            return Result([], rowcount=res.deleted_count)
        raise QueryError(f"can't execute {type(stmt).__name__}")

    async def scalar(self, stmt):
        return (await self.execute(stmt)).scalar()

    async def scalars(self, stmt):
        return (await self.execute(stmt)).scalars()

    async def _run(self, stmt) -> list[tuple]:
        configure()
        if isinstance(stmt, Union):
            seen, out = set(), []
            for s in stmt.selects:
                for row in await self._run(s):
                    key = repr(row)
                    if key not in seen:
                        seen.add(key)
                        out.append(row)
            return out
        return await _run_select(self, stmt)


def _sort_spec(order: list[OrderBy]):
    return [(o.expr.column.key, ASCENDING if o.direction > 0 else DESCENDING) for o in order]


async def _run_select(sess: Session, sel: Select) -> list[tuple]:
    ents = sel._entities
    funcs = [e for e in ents if isinstance(e, FuncExpr)]
    if funcs:
        return await _run_aggregate(sess, sel)

    first = ents[0]
    model = first if isinstance(first, type) else first.column.owner

    if sel._joins:
        return await _run_join(sess, sel)

    filt = await compile_cond(and_(*sel._where) if sel._where else None, sess)
    coll = collection(model.__tablename__)

    if all(isinstance(e, type) for e in ents):  # whole objects
        cur = coll.find(filt)
        if sel._order:
            cur = cur.sort(_sort_spec(sel._order))
        if sel._offset:
            cur = cur.skip(sel._offset)
        if sel._limit is not None:
            cur = cur.limit(sel._limit)
        docs = await cur.to_list(None)
        objs = await sess._instances(model, docs)
        if sel._options:
            await _apply_options(sess, objs, sel._options)
        return [(o,) for o in objs]

    # column projection
    cols = [e.column if isinstance(e, ColumnExpr) else None for e in ents]
    if any(c is None for c in cols):
        raise QueryError("can't mix whole objects and columns without a join")
    proj = {c.key: 1 for c in cols}
    cur = coll.find(filt, proj)
    if sel._order:
        cur = cur.sort(_sort_spec(sel._order))
    if sel._offset and not sel._distinct:
        cur = cur.skip(sel._offset)
    if sel._limit is not None and not sel._distinct:
        cur = cur.limit(sel._limit)
    docs = await cur.to_list(None)
    rows = [tuple(c.type.from_db(d.get(c.key)) if c.type else d.get(c.key) for c in cols) for d in docs]
    if sel._distinct:
        seen, uniq = set(), []
        for r in rows:
            if repr(r) not in seen:
                seen.add(repr(r))
                uniq.append(r)
        rows = uniq[sel._offset or 0:][: sel._limit] if sel._limit is not None else uniq[sel._offset or 0:]
    return rows


async def _apply_options(sess: Session, objs: list, opts: list[LoaderOption]) -> None:
    for opt in opts:
        level = objs
        for rel in opt.chain:
            level = [o for o in level if isinstance(o, rel.owner)]
            if not level:
                break
            await sess._load_rel(level, rel)
            nxt = []
            for o in level:
                v = o.__dict__.get(rel.key)
                nxt.extend(v if isinstance(v, list) else ([v] if v is not None else []))
            level = nxt


async def _run_join(sess: Session, sel: Select) -> list[tuple]:
    ents = sel._entities
    if len(sel._joins) != 1 or len(ents) != 2 or not all(isinstance(e, type) for e in ents):
        raise QueryError("only select(A, B).join(B, A.x == B.y) is supported")
    left_m, right_m = ents
    target, lcol, rcol, outer = sel._joins[0]
    conds_l, conds_r = [], []
    for c in sel._where:
        ms = c.models()
        if ms <= {left_m}:
            conds_l.append(c)
        elif ms <= {right_m}:
            conds_r.append(c)
        else:
            raise QueryError("a filter mixing both sides of a join isn't supported")
    lfilt = await compile_cond(and_(*conds_l) if conds_l else None, sess)
    cur = collection(left_m.__tablename__).find(lfilt)
    if sel._order:
        cur = cur.sort(_sort_spec(sel._order))
    push_limit = outer and not conds_r
    if push_limit and sel._limit is not None:
        cur = cur.limit(sel._limit)
    ldocs = await cur.to_list(None)
    lobjs = await sess._instances(left_m, ldocs)
    fks = {o.__dict__.get(lcol.column.name) for o in lobjs} - {None}
    rfilt = {rcol.column.key: {"$in": list(fks)}}
    if conds_r:
        rfilt = {"$and": [rfilt, await compile_cond(and_(*conds_r), sess)]}
    rdocs = await collection(right_m.__tablename__).find(rfilt).to_list(None) if fks else []
    robjs = await sess._instances(right_m, rdocs)
    by_key = {r.__dict__.get(rcol.column.name): r for r in robjs}
    rows = []
    for o in lobjs:
        partner = by_key.get(o.__dict__.get(lcol.column.name))
        if partner is None and (not outer or conds_r):
            continue
        rows.append((o, partner))
    if sel._limit is not None and not push_limit:
        rows = rows[: sel._limit]
    return rows


async def _run_aggregate(sess: Session, sel: Select) -> list[tuple]:
    ents = sel._entities
    model = sel._from
    if model is None:
        for e in ents:
            if isinstance(e, FuncExpr) and isinstance(e.arg, ColumnExpr):
                model = e.arg.column.owner
            elif isinstance(e, ColumnExpr):
                model = e.column.owner
    if model is None:
        raise QueryError("aggregate needs select_from(Model) or a column")
    filt = await compile_cond(and_(*sel._where) if sel._where else None, sess)
    coll = collection(model.__tablename__)

    def fn_acc(f: FuncExpr):
        if f.name == "count":
            if isinstance(f.arg, ColumnExpr):
                return {"$sum": {"$cond": [{"$ne": [f"${f.arg.column.key}", None]}, 1, 0]}}
            return {"$sum": 1}
        return {f"${f.name}": f"${f.arg.column.key}"}

    def fin(f: FuncExpr, v):
        if v is None:
            return f.default if f.name != "count" else 0
        col = f.arg.column if isinstance(f.arg, ColumnExpr) else None
        return col.type.from_db(v) if (col is not None and col.type and f.name in ("min", "max")) else v

    if not sel._group:
        if len(ents) == 1 and isinstance(ents[0], FuncExpr) and ents[0].name == "count" and not isinstance(ents[0].arg, ColumnExpr):
            return [(await coll.count_documents(filt),)]
        group = {"_id": None, **{f"v{i}": fn_acc(e) for i, e in enumerate(ents)}}
        res = await (await coll.aggregate([{"$match": filt}, {"$group": group}])).to_list(None)
        row = res[0] if res else {}
        return [tuple(fin(e, row.get(f"v{i}")) for i, e in enumerate(ents))]

    gcols = [g.column for g in sel._group]
    group = {"_id": {f"g{i}": f"${c.key}" for i, c in enumerate(gcols)}}
    for i, e in enumerate(ents):
        if isinstance(e, FuncExpr):
            group[f"v{i}"] = fn_acc(e)
    res = await (await coll.aggregate([{"$match": filt}, {"$group": group}])).to_list(None)
    rows = []
    for r in res:
        out = []
        for i, e in enumerate(ents):
            if isinstance(e, FuncExpr):
                out.append(fin(e, r.get(f"v{i}")))
            else:
                gi = next(j for j, c in enumerate(gcols) if c is e.column)
                out.append(e.column.type.from_db(r["_id"][f"g{gi}"]) if e.column.type else r["_id"][f"g{gi}"])
        rows.append(tuple(out))
    return rows


# ==========================================================================
# Index creation
# ==========================================================================
async def create_indexes() -> int:
    """Create every index the models declare (idempotent)."""
    n = 0
    for cls in _registry.values():
        coll = collection(cls.__tablename__)
        by_name = {c.name: c for c in cls.__columns__}
        for fields, unique in cls.__indexes__:
            keys = [(by_name[f].key, ASCENDING) for f in fields]
            kw = {}
            if unique and not all(not by_name[f].nullable or by_name[f].primary_key for f in fields):
                kw["partialFilterExpression"] = {by_name[f].key: {"$type": ["string", "int", "long", "double", "date"]} for f in fields}
            try:
                await coll.create_index(keys, unique=unique, **kw)
                n += 1
            except Exception as exc:  # noqa: BLE001 - e.g. legacy duplicates; the app still runs
                log.warning("index %s%s not created: %s", cls.__tablename__, fields, str(exc)[:120])
    return n


# Familiar names for the rest of the code base
AsyncSession = Session
