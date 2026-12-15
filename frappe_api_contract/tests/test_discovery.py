from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

import frappe

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.discovery import discover, discover_endpoints
from frappe_api_contract.tests.support import ApiPackage, install_frappe_stub, reset_frappe_stub
from frappe_api_contract.utils.console import Console

install_frappe_stub()

SAMPLE = '''
import frappe
from frappe import whitelist as wl
from typing import TypedDict


class Item(TypedDict):
	"""An item."""

	name: str
	quantity: int


def helper() -> str:
	return "not an api"


@frappe.whitelist()
def list_items(limit: int = 10) -> list[Item]:
	"""List items."""
	return []


@frappe.whitelist(methods=["POST"], allow_guest=True)
def create_item(name: str, quantity: int = 1) -> Item:
	"""Create an item."""
	return {"name": name, "quantity": quantity}


@wl(methods="GET")
def item_count() -> int:
	"""Count items."""
	return 0
'''

CONTROLLER = '''
import frappe


class Task:
	@frappe.whitelist()
	def complete(self, status: str = "done") -> str:
		"""Complete the task."""
		return status

	@frappe.whitelist(allow_guest=True, methods=["POST"])
	def snooze(self, minutes: int) -> str:
		"""Snooze the task."""
		return str(minutes)

	def hidden(self) -> None:
		"""Not a whitelisted method."""
'''

APPLICATION_FILES = {
	"module/__init__.py": "",
	"module/tools.py": '''
import frappe


@frappe.whitelist()
def ping() -> str:
	"""Ping from a module."""
	return "pong"
''',
	"module/doctype/__init__.py": "",
	"module/doctype/task/__init__.py": "",
	"module/doctype/task/task.json": '{"name": "Task"}',
	"module/doctype/task/task.py": CONTROLLER,
	"module/helpers.py": """
import frappe


class Helpers:
	@frappe.whitelist()
	def unreachable(self) -> None:
		...
""",
	"patches/__init__.py": "",
	"patches/v1.py": """
import frappe


@frappe.whitelist()
def patched() -> None:
	...
""",
	"tests/__init__.py": "",
	"tests/test_api.py": """
import frappe


@frappe.whitelist()
def tested() -> None:
	...
""",
}


class DiscoveryTest(unittest.TestCase):
	def setUp(self) -> None:
		reset_frappe_stub()
		self.console = Console()

	def discover(self, package: ApiPackage, folder=None):
		return discover_endpoints(folder or package.api_folder, package.app, self.console)

	def test_discovers_only_whitelisted_functions(self) -> None:
		with ApiPackage({"sample.py": SAMPLE}) as package:
			endpoints = self.discover(package)

		self.assertEqual(
			[endpoint.dotted_path for endpoint in endpoints],
			[
				"demo_app.api.sample.create_item",
				"demo_app.api.sample.item_count",
				"demo_app.api.sample.list_items",
			],
		)

	def test_reads_decorator_metadata(self) -> None:
		with ApiPackage({"sample.py": SAMPLE}) as package:
			endpoints = {endpoint.function: endpoint for endpoint in self.discover(package)}

		self.assertEqual(endpoints["create_item"].http_methods, ("POST",))
		self.assertTrue(endpoints["create_item"].allow_guest)
		self.assertEqual(endpoints["item_count"].http_methods, ("GET",))
		self.assertEqual(endpoints["list_items"].http_methods, ("GET", "POST", "PUT", "DELETE"))

	def test_reads_signature_and_docstrings(self) -> None:
		with ApiPackage({"sample.py": SAMPLE}) as package:
			endpoint = {item.function: item for item in self.discover(package)}["list_items"]

		self.assertEqual(endpoint.summary, "List items.")
		parameters = {parameter.name: parameter for parameter in endpoint.parameters}
		self.assertEqual(parameters["limit"].default, 10)
		self.assertFalse(parameters["limit"].required)
		self.assertIs(parameters["limit"].annotation, int)

	def test_recursive_discovery_of_nested_packages(self) -> None:
		files = {
			"sub/__init__.py": "",
			"sub/deep.py": '''
import frappe


@frappe.whitelist()
def ping() -> str:
	"""Ping."""
	return "pong"
''',
		}
		with ApiPackage(files) as package:
			endpoints = self.discover(package)

		self.assertEqual([endpoint.dotted_path for endpoint in endpoints], ["demo_app.api.sub.deep.ping"])

	def test_api_folder_is_the_discovery_boundary(self) -> None:
		files = {
			"sub/__init__.py": "",
			"sub/inside.py": """
import frappe


@frappe.whitelist()
def inside() -> str:
	return "inside"
""",
			"outside.py": """
import frappe


@frappe.whitelist()
def outside() -> str:
	return "outside"
""",
		}
		with ApiPackage(files) as package:
			endpoints = self.discover(package, package.api_folder / "sub")

		self.assertEqual([endpoint.function for endpoint in endpoints], ["inside"])

	def test_import_error_is_reported(self) -> None:
		files = {
			"broken.py": """
import frappe

raise RuntimeError("boom")


@frappe.whitelist()
def api() -> None:
	...
"""
		}
		with ApiPackage(files) as package:
			with self.assertRaises(ContractError) as raised:
				self.discover(package)

		self.assertIn("demo_app.api.broken", str(raised.exception))

	def test_duplicate_module_paths_are_rejected(self) -> None:
		files = {
			"dup.py": "import frappe\n\n\n@frappe.whitelist()\ndef one() -> None:\n\t...\n",
			"dup/__init__.py": "import frappe\n\n\n@frappe.whitelist()\ndef one() -> None:\n\t...\n",
		}
		with ApiPackage(files) as package:
			with self.assertRaises(ContractError):
				self.discover(package)

	def test_missing_whitelisted_functions_is_an_error(self) -> None:
		with ApiPackage({"plain.py": "def helper() -> None:\n\t...\n"}) as package:
			with self.assertRaises(ContractError) as raised:
				self.discover(package)

		self.assertIn("No whitelisted APIs", str(raised.exception))

	def test_runaway_variadic_arguments_are_skipped(self) -> None:
		files = {
			"variadic.py": """
import frappe


@frappe.whitelist()
def handler(**kwargs: str) -> None:
	...
"""
		}
		with ApiPackage(files) as package:
			endpoints = self.discover(package)

		self.assertEqual(endpoints[0].parameters, ())


class ApplicationDiscoveryTest(unittest.TestCase):
	def setUp(self) -> None:
		reset_frappe_stub()
		self.console = Console()

	def test_app_scope_documents_module_functions_and_doctype_methods(self) -> None:
		with ApiPackage({"sample.py": SAMPLE}, extra=APPLICATION_FILES) as package:
			result = discover(package.package, package.app, self.console, include_controller_methods=True)

		self.assertEqual(
			[endpoint.function for endpoint in result.endpoints],
			["create_item", "item_count", "list_items", "ping"],
		)
		self.assertEqual(
			[(method.doctype, method.method) for method in result.controller_methods],
			[("Task", "complete"), ("Task", "snooze")],
		)

		methods = {method.method: method for method in result.controller_methods}
		self.assertEqual(methods["complete"].http_methods, ("GET", "POST", "PUT", "DELETE"))
		self.assertFalse(methods["complete"].allow_guest)
		self.assertEqual([parameter.name for parameter in methods["complete"].parameters], ["status"])
		self.assertEqual(methods["snooze"].http_methods, ("POST",))
		self.assertTrue(methods["snooze"].allow_guest)
		self.assertEqual(methods["snooze"].summary, "Snooze the task.")

	def test_controller_methods_are_only_collected_on_request(self) -> None:
		with ApiPackage({}, extra=APPLICATION_FILES) as package:
			result = discover(package.package, package.app, self.console)

		self.assertEqual(result.controller_methods, ())
		self.assertEqual([endpoint.function for endpoint in result.endpoints], ["ping"])

	def test_app_scope_skips_tests_and_patches(self) -> None:
		with ApiPackage({}, extra=APPLICATION_FILES) as package:
			result = discover(package.package, package.app, self.console, include_controller_methods=True)

		functions = {endpoint.function for endpoint in result.endpoints}
		self.assertEqual(functions, {"ping"})
		self.assertNotIn("patched", functions)
		self.assertNotIn("tested", functions)
		self.assertNotIn("unreachable", {method.method for method in result.controller_methods})


class DiscoveryEdgeTest(unittest.TestCase):
	def setUp(self) -> None:
		reset_frappe_stub()
		self.console = Console(verbose=True)

	def test_syntax_errors_are_reported(self) -> None:
		with ApiPackage({"broken.py": "def no(:\n"}) as package:
			with self.assertRaises(ContractError) as raised:
				discover_endpoints(package.api_folder, package.app, self.console)

		self.assertIn("Cannot parse", str(raised.exception))

	def test_a_folder_that_is_not_a_package_is_rejected(self) -> None:
		with ApiPackage({"sample.py": SAMPLE}) as package:
			loose = package.package / "loose"
			loose.mkdir()
			(loose / "module.py").write_text("", encoding="utf-8")

			with self.assertRaises(ContractError) as raised:
				discover_endpoints(loose, package.app, self.console)

		self.assertIn("not an importable Python package", str(raised.exception))

	def test_non_literal_and_invalid_methods_fall_back_to_the_defaults(self) -> None:
		source = """
import frappe

METHODS = ["POST"]


@frappe.whitelist(methods=METHODS)
def dynamic() -> None:
	...


@frappe.whitelist(methods=["TRACE", 1])
def invalid() -> None:
	...
"""
		output = io.StringIO()
		with ApiPackage({"sample.py": source}) as package, redirect_stdout(output):
			endpoints = {
				endpoint.function: endpoint
				for endpoint in discover_endpoints(package.api_folder, package.app, self.console)
			}

		self.assertEqual(endpoints["dynamic"].http_methods, ("POST",))
		self.assertEqual(endpoints["invalid"].http_methods, ())
		self.assertEqual(output.getvalue().count("methods= is not a literal"), 2)

	def test_functions_not_registered_by_frappe_are_skipped(self) -> None:
		class NoAdd(set):
			def add(self, item) -> None:
				pass

		output = io.StringIO()
		with ApiPackage({"sample.py": SAMPLE}) as package:
			with (
				mock.patch.object(frappe, "whitelisted", NoAdd()),
				redirect_stdout(output),
				self.assertRaises(ContractError) as raised,
			):
				discover_endpoints(package.api_folder, package.app, self.console)

		self.assertIn("No whitelisted APIs", str(raised.exception))
		self.assertIn("Skipping demo_app.api.sample.list_items", output.getvalue())

	def test_unresolvable_annotations_are_documented_as_open(self) -> None:
		source = """
import frappe


@frappe.whitelist()
def broken(value: "Missing") -> None:
	...
"""
		output = io.StringIO()
		with ApiPackage({"sample.py": source}) as package, redirect_stdout(output):
			endpoints = discover_endpoints(package.api_folder, package.app, self.console)

		self.assertEqual(endpoints[0].parameters[0].annotation, "Missing")
		self.assertIn("Could not resolve annotations", output.getvalue())

	def test_a_whitelisted_function_in_the_api_package_init_is_documented(self) -> None:
		source = """
import frappe


@frappe.whitelist()
def root_api() -> None:
	...
"""
		with ApiPackage({"__init__.py": source}) as package:
			endpoints = discover_endpoints(package.api_folder, package.app, self.console)

		self.assertEqual([endpoint.module for endpoint in endpoints], ["demo_app.api"])


class ApplicationDiscoveryEdgeTest(unittest.TestCase):
	def setUp(self) -> None:
		reset_frappe_stub()
		self.console = Console()

	def controller_files(self, folder: str, meta: str | None = None) -> dict:
		return {
			"module/__init__.py": "",
			"module/doctype/__init__.py": "",
			f"module/doctype/{folder}/__init__.py": "",
			f"module/doctype/{folder}/{folder}.json": meta if meta is not None else '{"name": "Task"}',
			f"module/doctype/{folder}/{folder}.py": CONTROLLER,
		}

	def test_a_controller_that_is_missing_after_import_is_reported(self) -> None:
		files = self.controller_files("task")
		files["module/doctype/task/task.py"] = f"{CONTROLLER}\ndel Task\n"

		with ApiPackage({}, extra=files) as package:
			with self.assertRaises(ContractError) as raised:
				discover(package.package, package.app, self.console, include_controller_methods=True)

		self.assertIn("is not defined after importing", str(raised.exception))

	def test_an_invalid_doctype_json_falls_back_to_the_folder_name(self) -> None:
		with ApiPackage({}, extra=self.controller_files("my_task", "not json")) as package:
			result = discover(package.package, package.app, self.console, include_controller_methods=True)

		self.assertEqual({method.doctype for method in result.controller_methods}, {"My Task"})

	def test_a_missing_doctype_json_falls_back_to_the_folder_name(self) -> None:
		files = self.controller_files("my_task")
		files.pop("module/doctype/my_task/my_task.json")

		with ApiPackage({}, extra=files) as package:
			result = discover(package.package, package.app, self.console, include_controller_methods=True)

		self.assertEqual({method.doctype for method in result.controller_methods}, {"My Task"})


if __name__ == "__main__":
	unittest.main()
