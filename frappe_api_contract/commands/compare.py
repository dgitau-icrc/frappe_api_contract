from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

import click
import frappe
from frappe.commands import pass_context
from frappe.utils.bench_helper import CliCtxObj

from frappe_api_contract.commands.generate import (
	CommandError,
	connect_site,
	default_api_folder,
	require_option,
)
from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.pipeline import (
	Specification,
	build_specification,
	check_declarations,
)
from frappe_api_contract.generator.revisions import build_revision_specification
from frappe_api_contract.utils import oasdiff, reports
from frappe_api_contract.utils.console import Console
from frappe_api_contract.utils.git import default_revision, repository_root, resolve_revision
from frappe_api_contract.utils.oasdiff import Executable
from frappe_api_contract.utils.paths import (
	AppPaths,
	bench_path,
	resolve_api_folder,
	resolve_app,
	resolve_frontend_folder,
	resolve_frontend_output,
)

BASELINE_FILENAME = "baseline.json"
CURRENT_FILENAME = "current.json"
CURRENT_REVISION = "working tree"
SUMMARY_ENV_VAR = "GITHUB_STEP_SUMMARY"
DEFAULT_REPORT_DIR = Path("api-contract") / "reports"


@click.command("compare-api-contract")
@click.option("--app", help="Backend Frappe application to compare.")
@click.option(
	"--api-folder",
	help="Directory of the API modules, from the app root (for example ucm/api).",
)
@click.option(
	"--revision",
	default=None,
	help=(
		"Git revision (commit, branch or tag) whose code generates the baseline contract. "
		"Defaults to the branch the checkout tracks, on whichever remote it tracks "
		"(for example upstream/develop), then to the current branch of the first remote, "
		"then to HEAD. A missing remote/branch is fetched first."
	),
)
@click.option(
	"--repository",
	default=None,
	help=(
		"Git repository whose history provides the baseline. Defaults to the repository of "
		"the application; CI passes the pull request checkout."
	),
)
@click.option(
	"--report",
	is_flag=True,
	help=(
		"Save the warnings as one Markdown file named after this run, under "
		f"{DEFAULT_REPORT_DIR.as_posix()} inside the repository. Nothing is written when "
		"there are no warnings, or when neither --report nor --report-dir is passed."
	),
)
@click.option(
	"--report-dir",
	default=None,
	help=(
		"Save the warnings as <run>.md in this folder, or at this exact .md path, relative "
		"to the repository root or absolute. "
		f"Use --report for {DEFAULT_REPORT_DIR.as_posix()}."
	),
)
@click.option(
	"--summary-file",
	default=None,
	help=(
		"Append the Markdown summary to this file. Defaults to $GITHUB_STEP_SUMMARY when it "
		"is set, which is how GitHub Actions publishes it."
	),
)
@click.option(
	"--frontend-folder",
	help="Frontend folder whose committed TypeScript declarations must match the current code.",
)
@click.option(
	"--frontend-output",
	help="Folder, relative to the frontend folder, that holds the declarations. Defaults to src/types/api.",
)
@click.option(
	"--oasdiff",
	"oasdiff_binary",
	help=(
		"Path to the oasdiff binary. Defaults to $OASDIFF_BIN or PATH; the binary is "
		"verified with --version before comparing."
	),
)
@click.option("--verbose", is_flag=True, help="Print discovery and generation diagnostics.")
@pass_context
def compare_api_contract(
	context: CliCtxObj,
	app: str | None = None,
	api_folder: str | None = None,
	revision: str | None = None,
	repository: str | None = None,
	report: bool = False,
	report_dir: str | None = None,
	summary_file: str | None = None,
	frontend_folder: str | None = None,
	frontend_output: str | None = None,
	oasdiff_binary: str | None = None,
	verbose: bool = False,
) -> None:
	"""Report API changes between a git revision and the working tree.

	The comparison is advisory: breaking and non-breaking changes are reported, in the
	terminal and in optional HTML, Markdown and JSON reports, but they never fail the
	command. The baseline contract is generated from the code at the revision, never read
	from a committed JSON, and nothing is committed.

	Reports are written only when --report or --report-dir is passed. They are ordinary
	files inside the selected application's repository, so they can be committed or
	ignored by the project as it prefers.

	With --frontend-folder the committed TypeScript declarations are validated too, and
	outdated declarations do fail the command: that is the synchronization gate.
	"""
	if frontend_output and not frontend_folder:
		raise click.UsageError("--frontend-output needs --frontend-folder.")

	console = Console(verbose or context.verbose)
	site = context.sites[0] if context.sites else None
	initialized = False

	if site:
		frappe.init(site=site)
		initialized = True

	try:
		tool = oasdiff.verify(oasdiff_binary, console)
		console.detail(f"Comparing with {tool.path} ({tool.version})")
		if site:
			connect_site(console)

		app_paths = resolve_app(require_option(app, "Backend Frappe application (--app)", "--app"))
		folder = resolve_api_folder(
			require_option(
				api_folder, "API folder (--api-folder)", "--api-folder", default=default_api_folder(app_paths)
			),
			app_paths,
		)
		repo = resolve_repository(repository, app_paths)
		baseline_revision = revision or default_revision(repo)
		console.detail(f"Baseline revision: {baseline_revision}")

		commit = resolve_revision(repo, baseline_revision, console)
		baseline = build_revision_specification(repo, app_paths, folder, commit, console)
		current = build_specification(app_paths.name, folder, console, typescript_folder=folder)
		comparison = compare_specifications(
			app=app_paths.name,
			folder=folder,
			baseline_revision=baseline_revision,
			base_commit=commit,
			baseline=baseline.text if baseline else empty_baseline(app_paths.name),
			current=current,
			tool=tool,
		)

		written = []
		report_path = report_file(report, report_dir, repo, comparison)
		if report_path:
			written.append(reports.write_changelog(report_path, comparison))
		target = summary_target(summary_file, repo)
		if target:
			reports.write_summary(target, comparison)

		announce(comparison, console, written, target)
		if not report_path:
			if report or report_dir:
				console.info("  No warnings: no report saved.")
			else:
				console.info(
					f"  No report saved: pass --report for a .md file under "
					f"{DEFAULT_REPORT_DIR.as_posix()}, or --report-dir DIR."
				)

		outdated = False
		if frontend_folder:
			committed = resolve_frontend_output(
				resolve_frontend_folder(frontend_folder, app_paths), frontend_output
			)
			outdated = check_declarations(current, committed, console)

		if outdated:
			raise click.exceptions.Exit(1)
	except ContractError as exc:
		raise CommandError(str(exc)) from exc
	finally:
		if initialized:
			frappe.destroy()


def compare_specifications(
	*,
	app: str,
	folder: Path,
	baseline_revision: str,
	base_commit: str,
	baseline: str,
	current: Specification,
	tool: Executable,
) -> reports.Comparison:
	"""Compare the generated baseline with the working-tree contract, without writing a report.

	Both documents are generated from code: ``baseline`` comes from the revision, ``current``
	from the working tree. No ``--fail-on`` is passed: oasdiff reports breaking changes
	without failing, and only the warnings are kept.
	"""
	context = {
		"app": app,
		"api_folder": _display(folder),
		"base_revision": baseline_revision,
		"base_commit": base_commit,
		"current_revision": CURRENT_REVISION,
		"timestamp": reports.timestamp(),
		"oasdiff_version": tool.version,
	}

	with tempfile.TemporaryDirectory(prefix="frappe-api-contract-") as directory:
		baseline_file = Path(directory) / BASELINE_FILENAME
		current_file = Path(directory) / CURRENT_FILENAME
		baseline_file.write_text(baseline, encoding="utf-8")
		current_file.write_text(current.text, encoding="utf-8")

		changelog = oasdiff.report("changelog", baseline_file, current_file, "json", str(tool.path))

	return reports.Comparison(findings=reports.findings(changelog), **context)


def empty_baseline(app: str) -> str:
	"""The contract of an API folder that does not exist yet: no documented path."""
	return (
		json.dumps(
			{
				"openapi": "3.1.0",
				"info": {"title": app, "version": "0.0.0"},
				"paths": {},
			},
			indent=2,
			sort_keys=True,
		)
		+ "\n"
	)


def resolve_repository(value: str | None, app_paths: AppPaths) -> Path:
	"""The repository whose history provides the baseline."""
	if not value:
		return repository_root(app_paths.root)

	path = resolve_relative(value, Path.cwd())
	if not path.is_dir():
		raise ContractError(f"--repository is not a directory: {path}")

	return repository_root(path)


def resolve_relative(value: str, base: Path) -> Path:
	"""Absolute paths are used as they are, relative paths are taken from ``base``."""
	path = Path(value).expanduser()
	return (path if path.is_absolute() else base / path).resolve()


def summary_target(value: str | None, repository: Path) -> Path | None:
	"""Where the Markdown summary goes: --summary-file, else $GITHUB_STEP_SUMMARY."""
	if value:
		return resolve_relative(value, repository)

	environment = os.environ.get(SUMMARY_ENV_VAR)
	return Path(environment) if environment else None


def report_file(
	flag: bool, value: str | None, repository: Path, comparison: reports.Comparison
) -> Path | None:
	"""The Markdown file that holds this run's warnings, or None when there are none."""
	if not comparison.findings:
		return None

	if value:
		path = resolve_relative(value, repository)
		if path.suffix.lower() == ".md":
			return _unique(path)
		return _unique(path / f"{_run_name(comparison)}.md")

	if not flag:
		return None

	parent = (repository / DEFAULT_REPORT_DIR).resolve()
	return _unique(parent / f"{_run_name(comparison)}.md")


def _run_name(comparison: reports.Comparison) -> str:
	"""A file name that tells runs apart: time, base revision and short commit."""
	stamp = comparison.timestamp.replace(":", "").replace("+0000", "Z")
	revision = re.sub(r"[^A-Za-z0-9._-]+", "-", comparison.base_revision).strip("-")
	return f"{stamp}-{revision or 'head'}-{comparison.base_commit[:12]}"


def _unique(path: Path) -> Path:
	candidate = path
	index = 2
	while candidate.exists():
		candidate = path.with_name(f"{path.stem}-{index}{path.suffix}")
		index += 1
	return candidate


def announce(
	comparison: reports.Comparison,
	console: Console,
	written: list[Path],
	summarized: Path | None,
) -> None:
	"""Print the comparison outcome and where its reports went."""
	console.info(f"API warnings against '{comparison.base_revision}' ({comparison.base_commit[:12]})")
	counts = comparison.counts
	noun = "warning" if counts["warnings"] == 1 else "warnings"
	console.info(
		f"  {counts['warnings']} {noun} ({counts['breaking']} breaking, "
		f"{counts['potential']} potential) — advisory only, they never fail this command."
	)
	if counts["warnings"]:
		console.info("  Advisory: review the warnings; the comparison does not block CI.")

	if written:
		console.info(f"  Report: {_display(written[0])}")
	if summarized:
		console.info(f"  Summary appended to: {_display(summarized)}")


def _display(path: Path) -> str:
	try:
		return path.relative_to(bench_path()).as_posix()
	except ValueError:
		return str(path)
