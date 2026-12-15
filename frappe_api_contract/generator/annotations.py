from __future__ import annotations

import collections.abc as abc
import dataclasses
import datetime
import decimal
import enum
import inspect
import types
import typing
import uuid
from pathlib import Path
from typing import Any

REF_PREFIX = "#/components/schemas/"

PRIMITIVE_SCHEMAS: dict[Any, dict] = {
	str: {"type": "string"},
	int: {"type": "integer"},
	float: {"type": "number"},
	bool: {"type": "boolean"},
	bytes: {"type": "string", "format": "binary"},
	bytearray: {"type": "string", "format": "binary"},
	decimal.Decimal: {"type": "number"},
	uuid.UUID: {"type": "string", "format": "uuid"},
	datetime.date: {"type": "string", "format": "date"},
	datetime.datetime: {"type": "string", "description": "Datetime, YYYY-MM-DD HH:MM:SS"},
	datetime.time: {"type": "string", "description": "Time, HH:MM:SS"},
	datetime.timedelta: {"type": "number", "description": "Duration in seconds"},
	Path: {"type": "string"},
}

PRIMITIVE_EXAMPLES: dict[Any, Any] = {
	str: "string",
	int: 0,
	float: 0.0,
	bool: True,
	bytes: "",
	bytearray: "",
	decimal.Decimal: 0.0,
	uuid.UUID: "00000000-0000-0000-0000-000000000000",
	datetime.date: "2024-01-31",
	datetime.datetime: "2024-01-31 12:00:00",
	datetime.time: "12:00:00",
	datetime.timedelta: 0,
	Path: "/path/to/file",
}

SERIALIZABLE_DEFAULTS = (str, int, float, bool)

ARRAY_ORIGINS = {
	list,
	set,
	frozenset,
	abc.Sequence,
	abc.MutableSequence,
	abc.Iterable,
	abc.Collection,
	abc.Set,
	abc.MutableSet,
}

MAPPING_ORIGINS = {dict, abc.Mapping, abc.MutableMapping}


class SchemaBuilder:
	"""Convert Python annotations into OpenAPI schemas, collecting diagnostics."""

	def __init__(self) -> None:
		self.schemas: dict[str, dict] = {}
		self.diagnostics: list[str] = []
		self._names_by_type: dict[Any, str] = {}
		self._examples_in_progress: set[Any] = set()

	def build(self, annotation: Any) -> dict:
		if annotation is inspect.Parameter.empty or annotation is Any or annotation is object:
			return {}
		if isinstance(annotation, str):
			self._diagnose(f"Unresolved annotation '{annotation}' is documented as an open object")
			return {}
		if annotation is None or annotation is type(None):
			return {"nullable": True}

		origin = typing.get_origin(annotation)
		if origin is not None:
			return self._build_generic(annotation, origin)

		return self._build_type(annotation)

	def example(self, annotation: Any) -> Any:
		"""A deterministic JSON value that illustrates ``annotation``, or ``None``."""
		if annotation is inspect.Parameter.empty or annotation is Any or annotation is object:
			return None
		if isinstance(annotation, str) or annotation is None or annotation is type(None):
			return None

		origin = typing.get_origin(annotation)
		if origin is not None:
			return self._example_generic(annotation, origin)

		return self._example_type(annotation)

	def _example_generic(self, annotation: Any, origin: Any) -> Any:
		args = typing.get_args(annotation)

		if origin in (typing.Union, types.UnionType):
			for arg in args:
				if arg is type(None):
					continue
				value = self.example(arg)
				if value is not None:
					return value
			return None
		if origin is typing.Annotated:
			return self.example(args[0]) if args else None
		if origin is typing.Literal:
			if not args:
				return None
			return args[0].value if isinstance(args[0], enum.Enum) else args[0]
		if origin is tuple:
			if len(args) == 2 and args[1] is Ellipsis:
				value = self.example(args[0])
				return [] if value is None else [value]
			return [value for value in (self.example(arg) for arg in args) if value is not None]
		if origin in MAPPING_ORIGINS:
			value = self.example(args[1]) if len(args) == 2 else None
			return {} if value is None else {"key": value}
		if origin in ARRAY_ORIGINS:
			value = self.example(args[0]) if args else None
			return [] if value is None else [value]

		return None

	def _example_type(self, annotation: Any) -> Any:
		if not isinstance(annotation, type):
			if isinstance(annotation, typing.TypeVar) and annotation.__bound__ is not None:
				return self.example(annotation.__bound__)
			if hasattr(annotation, "__supertype__"):
				return self.example(annotation.__supertype__)
			return None

		if annotation in PRIMITIVE_EXAMPLES:
			return PRIMITIVE_EXAMPLES[annotation]
		if issubclass(annotation, enum.Enum):
			members = list(annotation)
			return members[0].value if members else None

		for base, value in PRIMITIVE_EXAMPLES.items():
			if isinstance(base, type) and issubclass(annotation, base):
				return value

		if annotation in self._examples_in_progress:
			return None
		if (
			typing.is_typeddict(annotation)
			or dataclasses.is_dataclass(annotation)
			or self._is_pydantic_model(annotation)
		):
			self._examples_in_progress.add(annotation)
			try:
				return self._object_example(annotation)
			finally:
				self._examples_in_progress.discard(annotation)

		if issubclass(annotation, dict):
			return {}
		if issubclass(annotation, (list, set, frozenset, tuple)):
			return []
		return None

	def _object_example(self, cls: type) -> dict:
		if typing.is_typeddict(cls):
			hints = self._hints(cls)
			return {
				name: value
				for name, value in ((name, self.example(hint)) for name, hint in hints.items())
				if value is not None
			}

		example: dict = {}
		if dataclasses.is_dataclass(cls):
			hints = self._hints(cls)
			for field in dataclasses.fields(cls):
				value = None
				if field.default is not dataclasses.MISSING:
					value = self.json_default(field.default)
				if value is None:
					value = self.example(hints.get(field.name, field.type))
				if value is not None:
					example[field.name] = value
			return example

		for name, field in cls.model_fields.items():  # type: ignore[attr-defined]
			value = self.json_default(field.default)
			if value is None:
				value = self.example(field.annotation)
			if value is not None:
				example[name] = value
		return example

	def add_named(self, name: str, schema: dict) -> dict:
		"""Register a component schema under a fixed name and return a reference to it."""
		unique, index = name, 2
		while unique in self.schemas and self.schemas[unique] != schema:
			unique, index = f"{name}{index}", index + 1
		self.schemas[unique] = schema
		return {"$ref": f"{REF_PREFIX}{unique}"}

	def _diagnose(self, message: str) -> None:
		if message not in self.diagnostics:
			self.diagnostics.append(message)

	def diagnose(self, message: str) -> None:
		"""Record a diagnostic produced outside the type conversion."""
		self._diagnose(message)

	def _build_generic(self, annotation: Any, origin: Any) -> dict:
		args = typing.get_args(annotation)

		if origin in (typing.Union, types.UnionType):
			return self._build_union(args)
		if origin is typing.Annotated:
			return self._build_annotated(annotation)
		if origin is typing.Literal:
			return self._build_literal(args)
		if origin is tuple:
			return self._build_tuple(args)
		if origin in MAPPING_ORIGINS:
			schema: dict = {"type": "object"}
			value = self.build(args[1]) if len(args) == 2 else {}
			if value:
				schema["additionalProperties"] = value
			return schema
		if origin in ARRAY_ORIGINS:
			schema = {"type": "array", "items": self.build(args[0]) if args else {}}
			if origin in (set, frozenset, abc.Set, abc.MutableSet):
				schema["uniqueItems"] = True
			return schema
		if origin is type:
			self._diagnose(f"Class references ('{annotation}') are documented as open objects")
			return {}

		self._diagnose(f"Unsupported generic annotation '{annotation}' is documented as an open object")
		return {}

	def _build_annotated(self, annotation: Any) -> dict:
		args = typing.get_args(annotation)
		schema = self.build(args[0]) if args else {}
		for meta in getattr(annotation, "__metadata__", ()):
			if isinstance(meta, str) and "description" not in schema:
				schema = {**schema, "description": meta}
		return schema

	def _build_union(self, args: tuple) -> dict:
		non_null = [arg for arg in args if arg is not type(None)]
		nullable = len(non_null) != len(args)
		branches = [branch for branch in (self.build(arg) for arg in non_null) if branch]

		if not branches:
			return {"nullable": True} if nullable else {}

		if len(branches) == 1:
			branch = branches[0]
			schema = {"allOf": [branch]} if "$ref" in branch else dict(branch)
		else:
			schema = {"anyOf": branches}

		if nullable:
			schema["nullable"] = True
		return schema

	def _build_literal(self, values: tuple) -> dict:
		members = [value.value if isinstance(value, enum.Enum) else value for value in values]
		schema: dict = {"enum": members}
		value_type = self._type_for_values(members)
		if value_type:
			schema["type"] = value_type
		return schema

	def _build_tuple(self, args: tuple) -> dict:
		if len(args) == 2 and args[1] is Ellipsis:
			return {"type": "array", "items": self.build(args[0])}
		if not args:
			return {"type": "array"}

		items: list[dict] = []
		for arg in args:
			item = self.build(arg)
			if item not in items:
				items.append(item)

		return {
			"type": "array",
			"items": items[0] if len(items) == 1 else {"anyOf": items},
			"minItems": len(args),
			"maxItems": len(args),
		}

	def _build_type(self, annotation: Any) -> dict:
		if not isinstance(annotation, type):
			if isinstance(annotation, typing.TypeVar):
				return self._build_typevar(annotation)
			if hasattr(annotation, "__supertype__"):
				return self.build(annotation.__supertype__)
			self._diagnose(f"Unsupported annotation '{annotation}' is documented as an open object")
			return {}

		if annotation in PRIMITIVE_SCHEMAS:
			return dict(PRIMITIVE_SCHEMAS[annotation])
		if issubclass(annotation, enum.Enum):
			return self._component(annotation)
		if typing.is_typeddict(annotation):
			return self._component(annotation)
		if dataclasses.is_dataclass(annotation):
			return self._component(annotation)
		if self._is_pydantic_model(annotation):
			return self._component(annotation)

		for base, schema in PRIMITIVE_SCHEMAS.items():
			if isinstance(base, type) and issubclass(annotation, base):
				return dict(schema)

		if issubclass(annotation, dict):
			return {"type": "object"}
		if issubclass(annotation, (list, set, frozenset, tuple)):
			return {"type": "array", "items": {}}

		self._diagnose(
			f"Unsupported annotation '{self._type_name(annotation)}' is documented as an open object"
		)
		return {}

	def _build_typevar(self, annotation: typing.TypeVar) -> dict:
		if annotation.__bound__ is not None:
			return self.build(annotation.__bound__)
		if annotation.__constraints__:
			return self._build_union(tuple(annotation.__constraints__))
		return {}

	def _component(self, cls: type) -> dict:
		existing = self._names_by_type.get(cls)
		if existing:
			return {"$ref": f"{REF_PREFIX}{existing}"}

		name = self._register(cls)
		self.schemas[name] = {}
		if typing.is_typeddict(cls):
			self.schemas[name] = self._typed_dict_schema(cls)
		elif issubclass(cls, enum.Enum):
			self.schemas[name] = self._enum_schema(cls)
		elif dataclasses.is_dataclass(cls):
			self.schemas[name] = self._dataclass_schema(cls)
		else:
			self.schemas[name] = self._pydantic_schema(cls)

		return {"$ref": f"{REF_PREFIX}{name}"}

	def _register(self, cls: type) -> str:
		module_tail = cls.__module__.rsplit(".", 1)[-1]
		candidates = [
			cls.__name__,
			f"{module_tail}_{cls.__name__}",
			f"{cls.__module__.replace('.', '_')}_{cls.__name__}",
		]
		index = 2
		while True:
			for candidate in candidates:
				if candidate not in self.schemas:
					self._names_by_type[cls] = candidate
					return candidate
			candidates = [f"{candidates[-1]}{index}"]
			index += 1

	def _object_component(self, cls: type, properties: dict[str, dict], required: list[str]) -> dict:
		schema: dict = {
			"type": "object",
			"title": cls.__name__,
			"properties": dict(sorted(properties.items())),
		}
		if required:
			schema["required"] = sorted(required)
		schema["additionalProperties"] = False
		description = self._docstring(cls)
		if description:
			schema["description"] = description
		return schema

	def _typed_dict_schema(self, cls: type) -> dict:
		hints = self._hints(cls)
		required = sorted(set(getattr(cls, "__required_keys__", ())))
		properties = {name: self.build(hint) for name, hint in hints.items()}
		return self._object_component(cls, properties, required)

	def _dataclass_schema(self, cls: type) -> dict:
		hints = self._hints(cls)
		properties: dict[str, dict] = {}
		required: list[str] = []
		for field in dataclasses.fields(cls):
			schema = self.build(hints.get(field.name, field.type))
			has_default = field.default is not dataclasses.MISSING
			has_factory = field.default_factory is not dataclasses.MISSING
			if not (has_default or has_factory):
				required.append(field.name)
			elif has_default:
				default = self.json_default(field.default)
				if default is not None:
					schema = {**schema, "default": default}
			properties[field.name] = schema

		return self._object_component(cls, properties, required)

	def _pydantic_schema(self, cls: type) -> dict:
		properties: dict[str, dict] = {}
		required: list[str] = []
		for name, field in cls.model_fields.items():  # type: ignore[attr-defined]
			schema = self.build(field.annotation)
			if field.description:
				schema = {**schema, "description": field.description}
			if field.is_required():
				required.append(name)
			else:
				default = self.json_default(field.default)
				if default is not None:
					schema = {**schema, "default": default}
			properties[name] = schema

		return self._object_component(cls, properties, required)

	def _enum_schema(self, cls: type) -> dict:
		values = [member.value for member in cls]
		schema: dict = {"title": cls.__name__, "enum": values}
		value_type = self._type_for_values(values)
		if value_type:
			schema["type"] = value_type
		return schema

	def _hints(self, cls: type) -> dict[str, Any]:
		try:
			return typing.get_type_hints(cls, include_extras=True)
		except Exception as exc:
			self._diagnose(
				f"Annotations of '{cls.__name__}' could not be resolved ({exc}); documented as open"
			)
			return dict(getattr(cls, "__annotations__", {}))

	def _is_pydantic_model(self, annotation: type) -> bool:
		return isinstance(getattr(annotation, "model_fields", None), dict)

	def _type_for_values(self, values: list) -> str | None:
		value_types = {type(value) for value in values if value is not None}
		if len(value_types) != 1:
			return None

		value_type = value_types.pop()
		if issubclass(value_type, bool):
			return "boolean"
		if issubclass(value_type, int):
			return "integer"
		if issubclass(value_type, float):
			return "number"
		if issubclass(value_type, str):
			return "string"
		return None

	def _type_name(self, annotation: Any) -> str:
		if isinstance(annotation, type):
			return f"{annotation.__module__}.{annotation.__qualname__}"
		return str(annotation)

	def _docstring(self, cls: type) -> str | None:
		doc = inspect.cleandoc(cls.__doc__ or "")
		if not doc or doc.startswith("An enumeration"):
			return None
		return doc

	@staticmethod
	def json_default(value: Any) -> Any | None:
		"""Return a JSON-serializable default, or None when it cannot be represented."""
		if value is None or isinstance(value, SERIALIZABLE_DEFAULTS):
			return value
		if isinstance(value, enum.Enum):
			return value.value
		return None
