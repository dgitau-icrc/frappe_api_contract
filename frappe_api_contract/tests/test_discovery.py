from __future__ import annotations

import sys
import unittest

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.discovery import discover_endpoints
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


if __name__ == "__main__":
	unittest.main()
