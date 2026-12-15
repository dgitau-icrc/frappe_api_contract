from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import frappe

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.tests.support import install_frappe_stub
from frappe_api_contract.utils import paths

install_frappe_stub()


class AppResolutionTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-paths-")
		self.root = Path(self._temporary.name) / "apps" / "demo_app"
		self.package = self.root / "demo_app"
		self.package.mkdir(parents=True)
		patches = [
			mock.patch.object(frappe, "get_installed_apps", return_value=["frappe", "demo_app"]),
			mock.patch.object(frappe, "get_all_apps", return_value=["frappe", "demo_app"]),
			mock.patch.object(frappe, "get_app_path", return_value=str(self.package)),
			mock.patch.object(frappe.utils, "get_bench_path", return_value=str(Path(self._temporary.name))),
		]
		for patch in patches:
			patch.start()
			self.addCleanup(patch.stop)

	def tearDown(self) -> None:
		self._temporary.cleanup()

	def test_unknown_app_is_rejected(self) -> None:
		with self.assertRaises(ContractError) as raised:
			paths.resolve_app("missing_app")

		self.assertIn("demo_app", str(raised.exception))

	def test_resolve_app_returns_package_and_root(self) -> None:
		resolved = paths.resolve_app("demo_app")

		self.assertEqual(resolved.name, "demo_app")
		self.assertEqual(resolved.package, self.package.resolve())
		self.assertEqual(resolved.root, self.root.resolve())

	def test_resolve_app_falls_back_to_the_apps_folder_without_a_site(self) -> None:
		with (
			mock.patch.object(frappe, "get_installed_apps", side_effect=RuntimeError("no site")),
			mock.patch.object(frappe, "get_all_apps", return_value=[]),
			mock.patch.object(frappe, "get_app_path", side_effect=RuntimeError("not importable")),
			mock.patch.object(frappe.utils, "get_bench_path", return_value=str(Path(self._temporary.name))),
		):
			resolved = paths.resolve_app("demo_app")

		self.assertEqual(resolved.package, self.package.resolve())
		self.assertEqual(resolved.root, self.root.resolve())

	def test_an_app_that_is_neither_importable_nor_on_disk_is_rejected(self) -> None:
		with (
			mock.patch.object(frappe, "get_installed_apps", return_value=["missing_app"]),
			mock.patch.object(frappe, "get_app_path", side_effect=RuntimeError("not importable")),
			mock.patch.object(frappe.utils, "get_bench_path", return_value=str(Path(self._temporary.name))),
		):
			with self.assertRaises(ContractError) as raised:
				paths.resolve_app("missing_app")

		self.assertIn("does not exist", str(raised.exception))

	def test_apps_folder_is_used_when_frappe_cannot_list_apps(self) -> None:
		with (
			mock.patch.object(frappe, "get_installed_apps", side_effect=RuntimeError("no site")),
			mock.patch.object(frappe, "get_all_apps", side_effect=RuntimeError("no apps.txt")),
		):
			self.assertEqual(paths._available_apps(), ["demo_app"])

	def test_no_apps_folder_means_no_apps(self) -> None:
		bench = Path(self._temporary.name) / "empty"
		bench.mkdir()
		with (
			mock.patch.object(frappe, "get_installed_apps", side_effect=RuntimeError("no site")),
			mock.patch.object(frappe, "get_all_apps", side_effect=RuntimeError("no apps.txt")),
			mock.patch.object(frappe.utils, "get_bench_path", return_value=str(bench)),
		):
			self.assertEqual(paths._available_apps(), [])


class ApiFolderTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-api-")
		self.bench = Path(self._temporary.name)
		package = self.bench / "apps" / "demo_app" / "demo_app"
		self.api_folder = package / "api"
		self.api_folder.mkdir(parents=True)
		(self.api_folder / "__init__.py").write_text("", encoding="utf-8")
		self.app = paths.AppPaths(name="demo_app", package=package.resolve(), root=package.parent.resolve())
		patch = mock.patch.object(frappe.utils, "get_bench_path", return_value=str(self.bench))
		patch.start()
		self.addCleanup(patch.stop)

	def tearDown(self) -> None:
		self._temporary.cleanup()

	def test_resolves_relative_path_against_the_app_root(self) -> None:
		self.assertEqual(paths.resolve_api_folder("demo_app/api", self.app), self.api_folder.resolve())

	def test_accepts_an_absolute_path_inside_the_app(self) -> None:
		self.assertEqual(paths.resolve_api_folder(str(self.api_folder), self.app), self.api_folder.resolve())

	def test_rejects_missing_directory(self) -> None:
		with self.assertRaises(ContractError) as raised:
			paths.resolve_api_folder("elsewhere", self.app)
		self.assertIn("does not exist", str(raised.exception))

	def test_rejects_folder_without_python_modules(self) -> None:
		empty = self.api_folder / "empty"
		empty.mkdir()
		with self.assertRaises(ContractError) as raised:
			paths.resolve_api_folder(str(empty), self.app)
		self.assertIn("No Python modules", str(raised.exception))

	def test_rejects_a_file(self) -> None:
		target = self.api_folder / "module.py"
		target.write_text("", encoding="utf-8")
		with self.assertRaises(ContractError) as raised:
			paths.resolve_api_folder(str(target), self.app)
		self.assertIn("not a directory", str(raised.exception))

	def test_rejects_an_unreadable_folder(self) -> None:
		with mock.patch.object(paths.os, "access", return_value=False):
			with self.assertRaises(ContractError) as raised:
				paths.resolve_api_folder(str(self.api_folder), self.app)
		self.assertIn("not readable", str(raised.exception))

	def test_rejects_folder_outside_the_application_package(self) -> None:
		outside = self.bench / "other_app"
		outside.mkdir()
		(outside / "module.py").write_text("", encoding="utf-8")
		with self.assertRaises(ContractError) as raised:
			paths.resolve_api_folder(str(outside), self.app)
		self.assertIn("outside the Python package", str(raised.exception))

	def test_symlink_escape_is_rejected(self) -> None:
		outside = self.bench / "other_app"
		outside.mkdir()
		(outside / "module.py").write_text("", encoding="utf-8")
		link = self.api_folder / "linked"
		link.symlink_to(outside, target_is_directory=True)
		with self.assertRaises(ContractError):
			paths.resolve_api_folder(str(link), self.app)


class FrontendPathTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-frontend-")
		self.root = Path(self._temporary.name) / "apps" / "demo_app"
		self.package = self.root / "demo_app"
		self.package.mkdir(parents=True)
		self.app = paths.AppPaths(name="demo_app", package=self.package.resolve(), root=self.root.resolve())

	def tearDown(self) -> None:
		self._temporary.cleanup()

	def test_frontend_relative_path_is_taken_from_the_app_root(self) -> None:
		frontend = self.root / "frontend"
		frontend.mkdir()
		self.assertEqual(paths.resolve_frontend_folder("frontend", self.app), frontend.resolve())

	def test_frontend_accepts_an_absolute_path_outside_the_app(self) -> None:
		outside = Path(self._temporary.name) / "elsewhere" / "web"
		outside.mkdir(parents=True)
		self.assertEqual(paths.resolve_frontend_folder(str(outside), self.app), outside.resolve())

	def test_missing_frontend_folder_is_rejected(self) -> None:
		with self.assertRaises(ContractError) as raised:
			paths.resolve_frontend_folder("frontend", self.app)
		self.assertIn("Frontend folder does not exist", str(raised.exception))

	def test_unreadable_frontend_folder_is_rejected(self) -> None:
		frontend = self.root / "frontend"
		frontend.mkdir()
		with mock.patch.object(paths.os, "access", return_value=False):
			with self.assertRaises(ContractError) as raised:
				paths.resolve_frontend_folder("frontend", self.app)

		self.assertIn("not readable", str(raised.exception))

	def test_default_typescript_output(self) -> None:
		frontend = self.root / "frontend"
		frontend.mkdir()
		self.assertEqual(
			paths.resolve_frontend_output(frontend, None),
			frontend.resolve() / "src" / "types" / "api",
		)

	def test_custom_output_folder(self) -> None:
		frontend = self.root / "frontend"
		frontend.mkdir()
		self.assertEqual(
			paths.resolve_frontend_output(frontend, "src/client/api"),
			frontend.resolve() / "src" / "client" / "api",
		)

	def test_a_single_file_target_is_rejected(self) -> None:
		frontend = self.root / "frontend"
		frontend.mkdir()
		with self.assertRaises(ContractError) as raised:
			paths.resolve_frontend_output(frontend, "src/types/api.d.ts")

		self.assertIn("one .ts file per API module", str(raised.exception))

	def test_output_cannot_escape_the_frontend_folder(self) -> None:
		frontend = self.root / "frontend"
		frontend.mkdir()
		with self.assertRaises(ContractError):
			paths.resolve_frontend_output(frontend, "../outside")
		with self.assertRaises(ContractError):
			paths.resolve_frontend_output(frontend, "/tmp/absolute")


class SpecFileTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-spec-file-")
		self.root = Path(self._temporary.name) / "apps" / "demo_app"
		self.package = self.root / "demo_app"
		self.package.mkdir(parents=True)
		self.app = paths.AppPaths(name="demo_app", package=self.package.resolve(), root=self.root.resolve())

	def tearDown(self) -> None:
		self._temporary.cleanup()

	def test_relative_spec_file_is_taken_from_the_app_root(self) -> None:
		self.assertEqual(
			paths.resolve_spec_file("openapi.json", self.app), self.root.resolve() / "openapi.json"
		)

	def test_spec_file_accepts_a_nested_relative_path(self) -> None:
		self.assertEqual(
			paths.resolve_spec_file("docs/api/contract.json", self.app),
			self.root.resolve() / "docs" / "api" / "contract.json",
		)

	def test_spec_file_accepts_an_absolute_path(self) -> None:
		target = Path(self._temporary.name) / "elsewhere" / "contract.json"
		self.assertEqual(paths.resolve_spec_file(str(target), self.app), target.resolve())

	def test_spec_file_must_be_json(self) -> None:
		with self.assertRaises(ContractError) as raised:
			paths.resolve_spec_file("openapi.yaml", self.app)

		self.assertIn("must be a .json file", str(raised.exception))

	def test_spec_file_cannot_be_a_directory(self) -> None:
		(self.root / "openapi.json").mkdir()

		with self.assertRaises(ContractError):
			paths.resolve_spec_file("openapi.json", self.app)


if __name__ == "__main__":
	unittest.main()
