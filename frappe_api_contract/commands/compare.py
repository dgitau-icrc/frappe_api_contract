from __future__ import annotations

import tempfile
from pathlib import Path

import click
import frappe
from frappe.commands import pass_context
from frappe.exceptions import SiteNotSpecifiedError
from frappe.utils.bench_helper import CliCtxObj

from frappe_api_contract.commands.generate import (
	CommandError,
	connect_site,
	default_api_folder,
	require_option,
)
from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.pipeline import build_specification
from frappe_api_contract.utils.console import Console
from frappe_api_contract.utils.oasdiff import find_binary, run_breaking_change_check
from frappe_api_contract.utils.paths import (
	OPENAPI_FILENAME,
	resolve_api_folder,
	resolve_app,
	resolve_input_path,
	resolve_openapi_file,
	resolve_output_folder,
)


@click.command("compare-api-contract")
@click.option("--app", help="Backend Frappe application to document.")
@click.option("--api-folder", help="Directory scanned for whitelisted API functions, from the app root.")
@click.option(
	"--baseline", help="Committed OpenAPI specification, from the app root. Defaults to openapi/openapi.json."
)
@click.option(
	"--fail-on",
	type=click.Choice(["ERR", "WARN"]),
	default="ERR",
	show_default=True,
	help="Lowest oasdiff severity that fails the comparison.",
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
	baseline: str | None = None,
	fail_on: str = "ERR",
	oasdiff_binary: str | None = None,
	verbose: bool = False,
) -> None:
	"""Detect breaking API changes between the committed specification and the current code."""
	if not context.sites:
		raise SiteNotSpecifiedError

	console = Console(verbose or context.verbose)
	frappe.init(site=context.sites[0])
	try:
		executable = find_binary(oasdiff_binary)
		console.detail(f"Comparing with {executable}")
		connect_site(console)
		app_paths = resolve_app(require_option(app, "Backend Frappe application (--app)", "--app"))
		folder = resolve_api_folder(
			require_option(
				api_folder, "API folder (--api-folder)", "--api-folder", default=default_api_folder(app_paths)
			),
			app_paths,
		)
		baseline_file = (
			resolve_input_path(baseline, app_paths.root)
			if baseline
			else resolve_openapi_file(resolve_output_folder(None, app_paths))
		)
		if not baseline_file.is_file():
			raise ContractError(
				f"Committed baseline not found: {baseline_file}. "
				"Generate and commit the OpenAPI specification before comparing against it."
			)

		specification = build_specification(app_paths.name, folder, console)
		with tempfile.TemporaryDirectory(prefix="frappe-api-contract-") as directory:
			current = Path(directory) / OPENAPI_FILENAME
			current.write_text(specification.text, encoding="utf-8")
			breaking, report = run_breaking_change_check(baseline_file, current, fail_on, oasdiff_binary)

		if report:
			console.info(report)
		if breaking:
			console.info(f"Breaking API changes detected (oasdiff --fail-on {fail_on}).")
			raise click.exceptions.Exit(1)

		console.info("No breaking API changes detected.")
	except ContractError as exc:
		raise CommandError(str(exc)) from exc
	finally:
		frappe.destroy()
