from __future__ import annotations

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
from frappe_api_contract.generator.pipeline import build_specification, check_declarations
from frappe_api_contract.generator.revisions import build_revision_specification
from frappe_api_contract.utils.console import Console
from frappe_api_contract.utils.oasdiff import find_binary, run_breaking_change_check
from frappe_api_contract.utils.paths import (
	resolve_api_folder,
	resolve_app,
	resolve_frontend_folder,
	resolve_frontend_output,
)

BASELINE_FILENAME = "baseline.json"
CURRENT_FILENAME = "current.json"


@click.command("compare-api-contract")
@click.option("--app", help="Backend Frappe application to compare.")
@click.option(
	"--api-folder",
	help="Directory of the API modules, from the app root (for example ucm/api).",
)
@click.option(
	"--revision",
	default="HEAD",
	show_default=True,
	help="Git revision (commit, branch or tag) whose API contract is the baseline.",
)
@click.option(
	"--fail-on",
	type=click.Choice(["ERR", "WARN"]),
	default="ERR",
	show_default=True,
	help=(
		"Lowest oasdiff severity that fails the comparison: ERR (definite breaking "
		"changes, the default) or WARN (also changes oasdiff cannot confirm)."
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
	"--oasdiff", "oasdiff_binary", help="Path to the oasdiff binary. Defaults to $OASDIFF_BIN or PATH."
)
@click.option("--verbose", is_flag=True, help="Print discovery and generation diagnostics.")
@pass_context
def compare_api_contract(
	context: CliCtxObj,
	app: str | None = None,
	api_folder: str | None = None,
	revision: str = "HEAD",
	fail_on: str = "ERR",
	frontend_folder: str | None = None,
	frontend_output: str | None = None,
	oasdiff_binary: str | None = None,
	verbose: bool = False,
) -> None:
	"""Detect breaking API changes between a git revision and the working tree.

	With --frontend-folder the committed TypeScript declarations are validated too: they
	must be exactly what the current code produces. The site is optional; nothing is written
	and nothing is committed.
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
		executable = find_binary(oasdiff_binary)
		console.detail(f"Comparing with {executable}")
		if site:
			connect_site(console)
		app_paths = resolve_app(require_option(app, "Backend Frappe application (--app)", "--app"))
		folder = resolve_api_folder(
			require_option(
				api_folder, "API folder (--api-folder)", "--api-folder", default=default_api_folder(app_paths)
			),
			app_paths,
		)

		baseline = build_revision_specification(app_paths, folder, revision, console)
		current = build_specification(app_paths.name, folder, console, typescript_folder=folder)
		with tempfile.TemporaryDirectory(prefix="frappe-api-contract-") as directory:
			baseline_file = Path(directory) / BASELINE_FILENAME
			current_file = Path(directory) / CURRENT_FILENAME
			baseline_file.write_text(baseline.text, encoding="utf-8")
			current_file.write_text(current.text, encoding="utf-8")
			breaking, report = run_breaking_change_check(baseline_file, current_file, fail_on, oasdiff_binary)

		if report:
			console.info(report)
		if breaking:
			console.info(f"Breaking API changes detected against '{revision}' (oasdiff --fail-on {fail_on}).")
		else:
			console.info(f"No breaking API changes against '{revision}'.")

		outdated = False
		if frontend_folder:
			committed = resolve_frontend_output(
				resolve_frontend_folder(frontend_folder, app_paths), frontend_output
			)
			outdated = check_declarations(current, committed, console)

		if breaking or outdated:
			raise click.exceptions.Exit(1)
	except ContractError as exc:
		raise CommandError(str(exc)) from exc
	finally:
		if initialized:
			frappe.destroy()
