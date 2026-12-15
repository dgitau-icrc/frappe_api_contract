from __future__ import annotations

import dataclasses
import enum
import inspect
import typing
import unittest
from typing import Annotated, Any, Literal, NewType, Optional, TypedDict, TypeVar, Union

from frappe_api_contract.generator.annotations import SchemaBuilder
from frappe_api_contract.tests.support import install_frappe_stub

install_frappe_stub()


class Colour(enum.Enum):
	RED = "red"
	BLUE = "blue"


class Item(TypedDict):
	"""An item."""

	name: str
	quantity: int


class OptionalItem(TypedDict, total=False):
	name: str
	quantity: int


class Basket(TypedDict):
	owner: str
	items: list[Item]
	primary: Optional[Item]  # noqa: UP045 - legacy typing constructs stay supported


@dataclasses.dataclass
class Address:
	"""A postal address."""

	street: str
	postcode: str = "0000"


class Unsupported:
	def __init__(self) -> None:
		self.value = 1


class Empty(enum.Enum):
	pass


class Mixed(enum.Enum):
	NUMBER = 1
	TEXT = "text"


@dataclasses.dataclass
class Bag:
	items: list[int] = dataclasses.field(default_factory=list)
	label: str = "bag"


class MyDict(dict):
	pass


class MyList(list):
	pass


class Broken(TypedDict):
	child: "Missing"  # noqa: F821 - intentionally unresolvable


class _Field:
	def __init__(self, annotation, required=True, default=None, description=None):
		self.annotation = annotation
		self.default = default
		self.description = description
		self._required = required

	def is_required(self) -> bool:
		return self._required


class Model:
	"""A model."""

	model_fields: typing.ClassVar[dict] = {
		"name": _Field(str),
		"age": _Field(int, required=False, default=7, description="Age in years"),
		"legacy": _Field(str, required=False, default=object()),
	}


T = TypeVar("T")
TBound = TypeVar("TBound", bound=int)
TConstrained = TypeVar("TConstrained", int, str)
UserId = NewType("UserId", int)


class Node(TypedDict):
	name: str
	children: list["Node"]


def build(annotation) -> dict:
	builder = SchemaBuilder()
	return builder.build(annotation)


def example(annotation):
	return SchemaBuilder().example(annotation)


class PrimitiveTest(unittest.TestCase):
	def test_primitives(self) -> None:
		self.assertEqual(build(str), {"type": "string"})
		self.assertEqual(build(int), {"type": "integer"})
		self.assertEqual(build(float), {"type": "number"})
		self.assertEqual(build(bool), {"type": "boolean"})

	def test_none_and_any(self) -> None:
		self.assertEqual(build(None), {"nullable": True})
		self.assertEqual(build(Any), {})
		self.assertEqual(build(type(None)), {"nullable": True})

	def test_optional_becomes_nullable(self) -> None:
		self.assertEqual(build(Optional[int]), {"type": "integer", "nullable": True})  # noqa: UP045
		self.assertEqual(build(int | None), {"type": "integer", "nullable": True})

	def test_union_becomes_any_of(self) -> None:
		self.assertEqual(build(Union[int, str]), {"anyOf": [{"type": "integer"}, {"type": "string"}]})  # noqa: UP007

	def test_optional_component_uses_all_of(self) -> None:
		builder = SchemaBuilder()
		schema = builder.build(Optional[Item])  # noqa: UP045
		self.assertEqual(schema, {"allOf": [{"$ref": "#/components/schemas/Item"}], "nullable": True})

	def test_containers(self) -> None:
		self.assertEqual(build(list[str]), {"type": "array", "items": {"type": "string"}})
		self.assertEqual(
			build(set[int]), {"type": "array", "items": {"type": "integer"}, "uniqueItems": True}
		)
		self.assertEqual(
			build(dict[str, int]), {"type": "object", "additionalProperties": {"type": "integer"}}
		)
		self.assertEqual(build(list), {"type": "array", "items": {}})
		self.assertEqual(
			build(tuple[str, int]),
			{
				"type": "array",
				"items": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
				"minItems": 2,
				"maxItems": 2,
			},
		)

	def test_literal_and_annotated(self) -> None:
		self.assertEqual(build(Literal["a", "b"]), {"enum": ["a", "b"], "type": "string"})
		self.assertEqual(
			build(Annotated[int, "Count of items"]), {"type": "integer", "description": "Count of items"}
		)


class ModelTest(unittest.TestCase):
	def test_enum_component(self) -> None:
		builder = SchemaBuilder()
		schema = builder.build(Colour)
		self.assertEqual(schema, {"$ref": "#/components/schemas/Colour"})
		self.assertEqual(
			builder.schemas["Colour"], {"title": "Colour", "enum": ["red", "blue"], "type": "string"}
		)

	def test_typed_dict_required_and_optional(self) -> None:
		builder = SchemaBuilder()
		builder.build(OptionalItem)
		self.assertNotIn("required", builder.schemas["OptionalItem"])
		self.assertEqual(sorted(builder.schemas["OptionalItem"]["properties"]), ["name", "quantity"])

	def test_nested_typed_dict_is_a_reference(self) -> None:
		builder = SchemaBuilder()
		schema = builder.build(Basket)
		self.assertEqual(schema, {"$ref": "#/components/schemas/Basket"})
		basket = builder.schemas["Basket"]
		self.assertEqual(basket["required"], ["items", "owner", "primary"])
		self.assertEqual(
			basket["properties"]["items"], {"type": "array", "items": {"$ref": "#/components/schemas/Item"}}
		)
		self.assertEqual(basket["properties"]["primary"]["nullable"], True)
		self.assertIn("Item", builder.schemas)

	def test_dataclass_component(self) -> None:
		builder = SchemaBuilder()
		builder.build(Address)
		address = builder.schemas["Address"]
		self.assertEqual(address["required"], ["street"])
		self.assertEqual(address["properties"]["postcode"]["default"], "0000")
		self.assertEqual(address["description"], "A postal address.")

	def test_unsupported_annotation_is_diagnosed(self) -> None:
		builder = SchemaBuilder()
		schema = builder.build(Unsupported)
		self.assertEqual(schema, {})
		self.assertEqual(len(builder.diagnostics), 1)
		self.assertIn("Unsupported", builder.diagnostics[0])

	def test_unresolved_string_annotation_is_diagnosed(self) -> None:
		builder = SchemaBuilder()
		self.assertEqual(builder.build("SomeForwardRef"), {})
		self.assertIn("SomeForwardRef", builder.diagnostics[0])

	def test_component_name_collisions_are_resolved(self) -> None:
		builder = SchemaBuilder()
		first = dataclasses.make_dataclass("Item", [("name", str)], module="demo.first")
		second = dataclasses.make_dataclass("Item", [("name", str)], module="demo.second")
		builder.build(first)
		builder.build(second)
		self.assertEqual(sorted(builder.schemas), ["Item", "second_Item"])


class ExampleTest(unittest.TestCase):
	def test_primitives(self) -> None:
		self.assertEqual(example(str), "string")
		self.assertEqual(example(int), 0)
		self.assertEqual(example(float), 0.0)
		self.assertIs(example(bool), True)

	def test_containers(self) -> None:
		self.assertEqual(example(list[int]), [0])
		self.assertEqual(example(set[str]), ["string"])
		self.assertEqual(example(dict[str, int]), {"key": 0})
		self.assertEqual(example(tuple[int, str]), [0, "string"])
		self.assertEqual(example(tuple[int, ...]), [0])

	def test_optional_union_and_literal(self) -> None:
		self.assertEqual(example(Optional[int]), 0)  # noqa: UP045 - legacy typing constructs stay supported
		self.assertEqual(example(Union[int, str]), 0)  # noqa: UP007 - legacy typing constructs stay supported
		self.assertEqual(example(Literal["open", "closed"]), "open")
		self.assertEqual(example(Annotated[int, "count"]), 0)

	def test_enum_and_objects(self) -> None:
		self.assertEqual(example(Colour), "red")
		self.assertEqual(example(Item), {"name": "string", "quantity": 0})
		self.assertEqual(example(Address), {"street": "string", "postcode": "0000"})

	def test_recursive_types_do_not_loop(self) -> None:
		self.assertEqual(example(Node), {"name": "string", "children": []})

	def test_unknown_annotations_have_no_example(self) -> None:
		self.assertIsNone(example(Any))
		self.assertIsNone(example(Unsupported))
		self.assertIsNone(example(None))


class PydanticModelTest(unittest.TestCase):
	def test_pydantic_like_models_become_components(self) -> None:
		builder = SchemaBuilder()
		self.assertEqual(builder.build(Model), {"$ref": "#/components/schemas/Model"})

		component = builder.schemas["Model"]
		self.assertEqual(component["required"], ["name"])
		self.assertEqual(
			component["properties"]["age"],
			{"type": "integer", "description": "Age in years", "default": 7},
		)
		self.assertNotIn("default", component["properties"]["legacy"])

	def test_pydantic_like_models_have_an_example(self) -> None:
		self.assertEqual(example(Model), {"name": "string", "age": 7, "legacy": "string"})


class ExampleEdgeTest(unittest.TestCase):
	def test_no_example_without_an_annotation(self) -> None:
		for annotation in (Any, object, inspect.Parameter.empty, "Missing", None):
			self.assertIsNone(example(annotation))

	def test_unions_without_a_usable_branch_have_no_example(self) -> None:
		self.assertEqual(build(Unsupported | None), {"nullable": True})
		self.assertIsNone(example(Unsupported | None))

	def test_literal_and_annotated_examples(self) -> None:
		self.assertEqual(example(Literal[Colour.RED]), "red")
		self.assertEqual(build(Literal[Colour.RED]), {"enum": ["red"], "type": "string"})
		self.assertEqual(example(Annotated[int, 5]), 0)
		self.assertEqual(build(Annotated[int, 5]), {"type": "integer"})

	def test_tuple_examples(self) -> None:
		self.assertEqual(example(tuple[int, int]), [0, 0])
		self.assertEqual(
			build(tuple[int, int]),
			{"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
		)

	def test_bare_container_classes_have_empty_examples(self) -> None:
		self.assertEqual(example(dict), {})
		self.assertEqual(example(list), [])
		self.assertEqual(example(MyDict), {})
		self.assertEqual(example(MyList), [])
		self.assertEqual(build(MyDict), {"type": "object"})
		self.assertEqual(build(MyList), {"type": "array", "items": {}})

	def test_type_vars_and_new_types(self) -> None:
		self.assertIsNone(example(T))
		self.assertEqual(example(TBound), 0)
		self.assertEqual(example(UserId), 0)
		self.assertEqual(build(T), {})
		self.assertEqual(build(TBound), {"type": "integer"})
		self.assertEqual(
			build(TConstrained),
			{"anyOf": [{"type": "integer"}, {"type": "string"}]},
		)
		self.assertEqual(build(UserId), {"type": "integer"})

	def test_empty_and_mixed_enums(self) -> None:
		self.assertIsNone(example(Empty))
		builder = SchemaBuilder()
		builder.build(Empty)
		self.assertEqual(builder.schemas["Empty"], {"title": "Empty", "enum": []})

		builder = SchemaBuilder()
		builder.build(Mixed)
		self.assertEqual(builder.schemas["Mixed"], {"title": "Mixed", "enum": [1, "text"]})

	def test_enum_values_of_an_unsupported_type_keep_no_type(self) -> None:
		class Objects(enum.Enum):
			A = (1, 2)

		builder = SchemaBuilder()
		builder.build(Objects)
		self.assertEqual(builder.schemas["Objects"], {"title": "Objects", "enum": [(1, 2)]})
		self.assertEqual(example(Objects), (1, 2))

	def test_class_references_and_unknown_generics_are_diagnosed(self) -> None:
		builder = SchemaBuilder()
		self.assertEqual(builder.build(type[Item]), {})
		self.assertTrue(any("Class references" in item for item in builder.diagnostics))

		builder = SchemaBuilder()
		self.assertEqual(builder.build(typing.Callable[[], None]), {})
		self.assertTrue(any("Unsupported generic" in item for item in builder.diagnostics))

	def test_unresolved_string_annotation_is_diagnosed(self) -> None:
		builder = SchemaBuilder()
		self.assertEqual(builder.build("Missing"), {})
		self.assertTrue(any("Unresolved annotation" in item for item in builder.diagnostics))

	def test_dataclasses_with_a_factory_and_a_default(self) -> None:
		builder = SchemaBuilder()
		builder.build(Bag)
		component = builder.schemas["Bag"]

		self.assertEqual(component["properties"]["items"], {"type": "array", "items": {"type": "integer"}})
		self.assertEqual(component["properties"]["label"], {"type": "string", "default": "bag"})
		self.assertEqual(component.get("required", []), [])
		self.assertEqual(example(Bag), {"items": [0], "label": "bag"})

	def test_unresolved_forward_references_are_diagnosed(self) -> None:
		builder = SchemaBuilder()
		builder.build(Broken)

		self.assertEqual(builder.schemas["Broken"]["properties"]["child"], {})
		self.assertTrue(builder.diagnostics)


class NamingTest(unittest.TestCase):
	def test_add_named_keeps_names_unique(self) -> None:
		builder = SchemaBuilder()
		first = builder.add_named("Thing", {"type": "object"})
		second = builder.add_named("Thing", {"type": "array"})
		again = builder.add_named("Thing", {"type": "object"})

		self.assertEqual(first["$ref"], "#/components/schemas/Thing")
		self.assertEqual(second["$ref"], "#/components/schemas/Thing2")
		self.assertEqual(again["$ref"], "#/components/schemas/Thing")

	def test_json_default(self) -> None:
		self.assertEqual(SchemaBuilder.json_default(Colour.RED), "red")
		self.assertIsNone(SchemaBuilder.json_default(object()))
		self.assertIsNone(SchemaBuilder.json_default(None))
		self.assertEqual(SchemaBuilder.json_default(2.5), 2.5)


if __name__ == "__main__":
	unittest.main()
