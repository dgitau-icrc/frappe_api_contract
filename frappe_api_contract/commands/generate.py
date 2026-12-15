from __future__ import annotations

import os
import sys
from pathlib import Path

import click
import frappe
from frappe.commands import pass_context
from frappe.utils.bench_helper import CliCtxObj

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.pipeline import ContractRequest, run
from frappe_api_contract.utils.console import Console
from frappe_api_contract.utils.paths import (
	AppPaths,
	bench_path,
	resolve_api_folder,
	resolve_app,
	resolve_frontend_folder,
	resolve_frontend_output,
	resolve_site_spec_file,
	resolve_spec_file,
)


class CommandError(click.ClickException):
	"""A failure raised by the generator, reported with exit code 2."""

	exit_code = 2


@click.command("generate-api-contract")
@click.option("--app", help="Backend Frappe application to document.")
@click.option(
	"--api-folder",
	help="Directory of the API modules, from the app root (for example ucm/api). "
	"Omit it to document every whitelisted method of the application.",
)
@click.option(
	"--frontend-folder",
	help="Frontend folder that receives the TypeScript declarations, from the app root, "
	"or an absolute path. Omit it to skip the declarations.",
)
@click.option(
	"--frontend-output",
	help="Folder, relative to the frontend folder, that receives one .ts file per API module. "
	"Defaults to src/types/api.",
)
@click.option(
	"--spec-file",
	help="Write the OpenAPI JSON to this file, from the app root. One of the outputs.",
)
@click.option(
	"--check",
	is_flag=True,
	help="Report whether the committed TypeScript declarations are up to date without writing files.",
)
@click.option("--verbose", is_flag=True, help="Print discovery and generation diagnostics.")
@pass_context
def generate_api_contract(
	context: CliCtxObj,
	app: str | None = None,
	api_folder: str | None = None,
	frontend_folder: str | None = None,
	frontend_output: str | None = None,
	spec_file: str | None = None,
	check: bool = False,
	verbose: bool = False,
) -> None:
	"""Generate an OpenAPI specification for a Frappe application and TypeScript declarations.

	At least one output is required: --site (publish for /swagger), --spec-file (write the
	JSON) or --frontend-folder (write the declarations). --api-folder selects the scope.
	"""
	console = Console(verbose or context.verbose)
	site = context.sites[0] if context.sites else None

	if not check and not site and not spec_file and not frontend_folder:
		raise click.UsageError(
			"Nothing to generate. Pass --site <site>, --spec-file <path>, or --frontend-folder <path>."
		)
	if frontend_output and not frontend_folder:
		raise click.UsageError("--frontend-output needs --frontend-folder.")

	initialized = False

	if site:
		frappe.init(site=site)
		initialized = True

	try:
		if site:
			connect_site(console)
		else:
			console.detail("No site selected: the contract is not published for /swagger.")

		request = _build_request(
			app=app,
			api_folder=api_folder,
			frontend_folder=frontend_folder,
			frontend_output=frontend_output,
			spec_file=spec_file,
			check=check,
			console=console,
			site=site,
		)
		code = run(request)
	except ContractError as exc:
		raise CommandError(str(exc)) from exc
	finally:
		if initialized:
			frappe.destroy()

	raise click.exceptions.Exit(code)


def connect_site(console: Console) -> None:
	"""Connect when a database is reachable; importing pure API modules does not need one."""
	try:
		frappe.connect()
	except Exception as exc:
		console.detail(f"Continuing without a database connection ({type(exc).__name__})")


def _build_request(
	*,
	app: str | None,
	api_folder: str | None,
	frontend_folder: str | None,
	frontend_output: str | None,
	spec_file: str | None,
	check: bool,
	console: Console,
	site: str | None,
) -> ContractRequest:
	app_paths = resolve_app(require_option(app, "Backend Frappe application (--app)", "--app"))

	if api_folder:
		folder = resolve_api_folder(api_folder, app_paths)
		console.detail(f"Documenting the API folder {_display(folder)}")
	else:
		folder = app_paths.package
		console.detail(
			f"No --api-folder: documenting every whitelisted method of {app_paths.name} in {_display(folder)}"
		)

	frontend = resolve_frontend_folder(frontend_folder, app_paths) if frontend_folder else None
	if frontend is None:
		console.detail("No --frontend-folder: the TypeScript declarations are skipped.")

	return ContractRequest(
		app=app_paths.name,
		api_folder=folder,
		scan_folder=folder,
		site_spec_file=_site_spec_file(app_paths, console) if site else None,
		spec_file=resolve_spec_file(spec_file, app_paths) if spec_file else None,
		frontend=frontend,
		typescript_folder=resolve_frontend_output(frontend, frontend_output) if frontend else None,
		include_doctype_methods=api_folder is None,
		check=check,
		console=console,
	)


def _site_spec_file(app: AppPaths, console: Console) -> Path | None:
	"""Where the contract is published for /swagger; publishing is skipped when this cannot be resolved."""
	try:
		return resolve_site_spec_file(app.name)
	except Exception as exc:
		console.warn(
			f"Cannot locate the site folder ({type(exc).__name__}: {exc}); "
			"the contract will not be published for /swagger."
		)
		return None


def default_api_folder(app: AppPaths) -> str | None:
	candidate = app.package / "api"
	return f"{app.package.name}/api" if candidate.is_dir() else None


def _display(path: Path) -> str:
	try:
		return path.relative_to(bench_path()).as_posix()
	except ValueError:
		return str(path)


def require_option(value: str | None, label: str, option: str, default: str | None = None) -> str:
	"""Use the option value, else ask for it when a developer is at a terminal."""
	if value:
		return value

	if sys.stdin.isatty() and not os.environ.get("CI"):
		return click.prompt(label, default=default) if default else click.prompt(label)

	raise click.UsageError(f"Missing required option {option}. Pass it on the command line.")
