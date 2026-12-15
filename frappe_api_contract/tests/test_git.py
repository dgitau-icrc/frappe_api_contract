from __future__ import annotations

import json
import shutil
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.pipeline import build_specification
from frappe_api_contract.generator.revisions import build_revision_specification
from frappe_api_contract.tests.support import (
	ApiPackage,
	git,
	install_frappe_stub,
	reset_frappe_stub,
)
from frappe_api_contract.utils import git as git_module
from frappe_api_contract.utils.console import Console
from frappe_api_contract.utils.git import (
	current_branch,
	default_revision,
	export_revision,
	find_binary,
	remotes,
	repository_root,
	resolve_revision,
	tracked_branch,
)
from frappe_api_contract.utils.paths import AppPaths

install_frappe_stub()

GIT = shutil.which("git")

BASELINE = '''
import frappe


@frappe.whitelist()
def list_items(limit: int = 10) -> list[str]:
	"""List items."""
	return []
'''

CHANGED = '''
import frappe


@frappe.whitelist()
def list_items(limit: int = 10, status: str = "open") -> list[str]:
	"""List items."""
	return []
'''

PATH = "/api/method/demo_app.api.sample.list_items"


@unittest.skipUnless(GIT, "git is not installed")
class RepositoryTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-git-")
		self.root = Path(self._temporary.name) / "repository"
		self.root.mkdir()
		git(self.root, "init", "--quiet")
		(self.root / "module.py").write_text("first\n", encoding="utf-8")
		git(self.root, "add", ".")
		git(self.root, "commit", "--quiet", "-m", "first")

	def tearDown(self) -> None:
		self._temporary.cleanup()

	def test_repository_root_is_found_from_a_subfolder(self) -> None:
		nested = self.root / "package" / "api"
		nested.mkdir(parents=True)

		self.assertEqual(repository_root(nested), self.root.resolve())

	def test_folder_outside_a_repository_is_reported(self) -> None:
		outside = Path(self._temporary.name) / "outside"
		outside.mkdir()

		with self.assertRaises(ContractError) as raised:
			repository_root(outside)

		self.assertIn("not inside a git repository", str(raised.exception))

	def test_revision_resolves_to_a_commit(self) -> None:
		self.assertEqual(len(resolve_revision(self.root, "HEAD")), 40)

	def test_branch_names_are_resolved(self) -> None:
		git(self.root, "branch", "baseline")

		self.assertEqual(resolve_revision(self.root, "baseline"), resolve_revision(self.root, "HEAD"))

	def test_unknown_revision_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			resolve_revision(self.root, "does-not-exist")

		self.assertIn("was not found", str(raised.exception))

	def test_export_revision_writes_the_files_of_that_revision(self) -> None:
		first = resolve_revision(self.root, "HEAD")
		(self.root / "module.py").write_text("second\n", encoding="utf-8")
		(self.root / "later.py").write_text("later\n", encoding="utf-8")
		git(self.root, "add", ".")
		git(self.root, "commit", "--quiet", "-m", "second")

		destination = Path(self._temporary.name) / "export"
		export_revision(self.root, first, Path("."), destination)

		self.assertEqual((destination / "module.py").read_text(encoding="utf-8"), "first\n")
		self.assertFalse((destination / "later.py").exists())


@unittest.skipUnless(GIT, "git is not installed")
class DefaultRevisionTest(unittest.TestCase):
	"""The baseline follows the checkout: its branch, on the remote it tracks."""

	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-git-default-")
		self.root = Path(self._temporary.name) / "repository"
		self.root.mkdir()
		git(self.root, "init", "--quiet")
		(self.root / "module.py").write_text("first\n", encoding="utf-8")
		git(self.root, "add", ".")
		git(self.root, "commit", "--quiet", "-m", "first")
		git(self.root, "branch", "--move", "develop")

	def tearDown(self) -> None:
		self._temporary.cleanup()

	def add_remote(self, remote: str, branch: str = "develop") -> None:
		"""Add a remote with a remote-tracking branch, without fetching anything."""
		git(self.root, "remote", "add", remote, str(self.root))
		git(self.root, "update-ref", f"refs/remotes/{remote}/{branch}", "HEAD")

	def test_the_current_branch_is_read_from_the_checkout(self) -> None:
		self.assertEqual(current_branch(self.root), "develop")

	def test_the_tracked_remote_branch_is_the_default(self) -> None:
		self.add_remote("upstream")
		git(self.root, "branch", "--set-upstream-to=upstream/develop", "develop")

		self.assertEqual(tracked_branch(self.root), "upstream/develop")
		self.assertEqual(default_revision(self.root), "upstream/develop")

	def test_the_current_branch_of_a_remote_is_the_default(self) -> None:
		self.add_remote("upstream")

		self.assertIsNone(tracked_branch(self.root))
		self.assertEqual(default_revision(self.root), "upstream/develop")

	def test_the_default_remote_comes_first(self) -> None:
		self.add_remote("alpha", "other")
		self.add_remote("origin")

		self.assertEqual(remotes(self.root), ["origin", "alpha"])
		self.assertEqual(default_revision(self.root), "origin/develop")

	def test_a_remote_without_the_branch_is_skipped(self) -> None:
		self.add_remote("upstream", "other")

		self.assertEqual(default_revision(self.root), "HEAD")

	def test_a_checkout_without_remotes_falls_back_to_head(self) -> None:
		self.assertEqual(remotes(self.root), [])
		self.assertEqual(default_revision(self.root), "HEAD")

	def test_a_detached_head_falls_back_to_head(self) -> None:
		git(self.root, "checkout", "--quiet", "--detach")

		self.assertIsNone(current_branch(self.root))
		self.assertIsNone(tracked_branch(self.root))
		self.assertEqual(default_revision(self.root), "HEAD")

	def test_a_folder_outside_a_repository_has_no_remotes(self) -> None:
		outside = Path(self._temporary.name) / "outside"
		outside.mkdir()

		self.assertEqual(remotes(outside), [])


@unittest.skipUnless(GIT, "git is not installed")
class RevisionSpecificationTest(unittest.TestCase):
	def setUp(self) -> None:
		reset_frappe_stub()
		self._package = ApiPackage({"sample.py": BASELINE})
		self.package = self._package.__enter__()
		git(self.package.root, "init", "--quiet")
		git(self.package.root, "add", ".")
		git(self.package.root, "commit", "--quiet", "-m", "baseline")
		self.app = AppPaths(
			name=self.package.app,
			package=self.package.package.resolve(),
			root=self.package.root.resolve(),
		)

	def tearDown(self) -> None:
		self._package.__exit__(None, None, None)

	def replace_api(self, source: str) -> None:
		(self.package.api_folder / "sample.py").write_text(source, encoding="utf-8")
		sys.modules.pop("demo_app.api.sample", None)

	def parameters(self, text: str) -> list[str]:
		document = json.loads(text)
		return [parameter["name"] for parameter in document["paths"][PATH]["get"]["parameters"]]

	def test_baseline_is_generated_from_the_revision(self) -> None:
		self.replace_api(CHANGED)

		baseline = build_revision_specification(self.app, self.package.api_folder, "HEAD", Console())
		current = build_specification(self.app.name, self.package.api_folder, Console())

		self.assertEqual(self.parameters(baseline.text), ["limit"])
		self.assertEqual(self.parameters(current.text), ["limit", "status"])

	def test_an_unchanged_api_produces_an_identical_document(self) -> None:
		baseline = build_revision_specification(self.app, self.package.api_folder, "HEAD", Console())
		current = build_specification(self.app.name, self.package.api_folder, Console())

		self.assertEqual(baseline.text, current.text)

	def test_a_folder_missing_at_the_revision_is_reported(self) -> None:
		extra = self.package.api_folder / "extra"
		extra.mkdir()

		with self.assertRaises(ContractError) as raised:
			build_revision_specification(self.app, extra, "HEAD", Console())

		self.assertIn("does not exist at 'HEAD'", str(raised.exception))

	def test_baseline_generation_leaves_the_working_tree_untouched(self) -> None:
		self.replace_api(CHANGED)
		before = {path: path.stat().st_mtime_ns for path in self.package.root.rglob("*.py")}

		build_revision_specification(self.app, self.package.api_folder, "HEAD", Console())

		after = {path: path.stat().st_mtime_ns for path in self.package.root.rglob("*.py")}
		self.assertEqual(before, after)
		self.assertEqual((self.package.api_folder / "sample.py").read_text(encoding="utf-8"), CHANGED)


@unittest.skipUnless(GIT, "git is not installed")
class NestedApplicationTest(unittest.TestCase):
	"""The repository root can be above the application root, as in a monorepo."""

	def setUp(self) -> None:
		reset_frappe_stub()
		self._package = ApiPackage({"sample.py": BASELINE})
		self.package = self._package.__enter__()
		git(self.package.root.parent, "init", "--quiet")
		git(self.package.root.parent, "add", ".")
		git(self.package.root.parent, "commit", "--quiet", "-m", "baseline")
		self.app = AppPaths(
			name=self.package.app,
			package=self.package.package.resolve(),
			root=self.package.root.resolve(),
		)

	def tearDown(self) -> None:
		self._package.__exit__(None, None, None)

	def test_baseline_is_exported_relative_to_the_repository_root(self) -> None:
		(self.package.api_folder / "sample.py").write_text(CHANGED, encoding="utf-8")
		sys.modules.pop("demo_app.api.sample", None)

		baseline = build_revision_specification(self.app, self.package.api_folder, "HEAD", Console())

		document = json.loads(baseline.text)
		parameters = [item["name"] for item in document["paths"][PATH]["get"]["parameters"]]
		self.assertEqual(parameters, ["limit"])


class GitFailureTest(unittest.TestCase):
	def test_missing_git_is_reported(self) -> None:
		with mock.patch.object(git_module.shutil, "which", return_value=None):
			with self.assertRaises(ContractError) as raised:
				find_binary()

		self.assertIn("git was not found", str(raised.exception))

	def test_a_failing_git_invocation_is_reported(self) -> None:
		with mock.patch.object(git_module.subprocess, "run", side_effect=OSError("boom")):
			with self.assertRaises(ContractError) as raised:
				repository_root(Path.cwd())

		self.assertIn("Failed to run", str(raised.exception))

	@unittest.skipUnless(GIT, "git is not installed")
	def test_exporting_an_unknown_commit_is_reported(self) -> None:
		with tempfile.TemporaryDirectory(prefix="fac-git-export-") as temporary:
			root = Path(temporary) / "repository"
			root.mkdir()
			git(root, "init", "--quiet")
			(root / "module.py").write_text("first\n", encoding="utf-8")
			git(root, "add", ".")
			git(root, "commit", "--quiet", "-m", "first")

			with self.assertRaises(ContractError) as raised:
				export_revision(root, "does-not-exist", Path("module.py"), Path(temporary) / "out")

		self.assertIn("Cannot export", str(raised.exception))

	@unittest.skipUnless(GIT, "git is not installed")
	def test_a_tar_failure_is_reported(self) -> None:
		with tempfile.TemporaryDirectory(prefix="fac-git-tar-") as temporary:
			root = Path(temporary) / "repository"
			root.mkdir()
			git(root, "init", "--quiet")
			(root / "module.py").write_text("first\n", encoding="utf-8")
			git(root, "add", ".")
			git(root, "commit", "--quiet", "-m", "first")
			commit = resolve_revision(root, "HEAD")

			with mock.patch.object(git_module.tarfile, "open") as opened:
				opened.return_value.__enter__.return_value.extractall.side_effect = tarfile.TarError("bad")
				with self.assertRaises(ContractError) as raised:
					export_revision(root, commit, Path("module.py"), Path(temporary) / "out")

		self.assertIn("Cannot unpack", str(raised.exception))

	@unittest.skipUnless(GIT, "git is not installed")
	def test_a_python_without_extraction_filters_still_extracts(self) -> None:
		with tempfile.TemporaryDirectory(prefix="fac-git-filter-") as temporary:
			root = Path(temporary) / "repository"
			root.mkdir()
			git(root, "init", "--quiet")
			(root / "module.py").write_text("first\n", encoding="utf-8")
			git(root, "add", ".")
			git(root, "commit", "--quiet", "-m", "first")
			commit = resolve_revision(root, "HEAD")

			with mock.patch.object(git_module.tarfile, "open") as opened:
				archive = opened.return_value.__enter__.return_value
				archive.extractall.side_effect = [TypeError("no filter"), None]
				export_revision(root, commit, Path("module.py"), Path(temporary) / "out")

			self.assertEqual(archive.extractall.call_count, 2)


if __name__ == "__main__":
	unittest.main()
