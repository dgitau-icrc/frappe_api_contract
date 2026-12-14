from __future__ import annotations

import os
import sys
from pathlib import Path

import click
import frappe
from frappe.commands import pass_context
from frappe.exceptions import SiteNotSpecifiedError
from frappe.utils.bench_helper import CliCtxObj

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.pipeline import ContractRequest, run
from frappe_api_contract.utils.console import Console
from frappe_api_contract.utils.paths import (
	DEFAULT_FRONTEND_FOLDER,
	AppPaths,
	resolve_api_folder,
	resolve_app,
	resolve_frontend_folder,
	resolve_frontend_output,
	resolve_openapi_file,
	resolve_output_folder,
	resolve_site_spec_file,
)


class CommandError(click.ClickException):
	"""A failure raised by the generator, reported with exit code 2."""

	exit_code = 2


@click.command("generate-api-contract")
@click.option("--app", help="Backend Frappe application to document.")
@click.option("--api-folder", help="Directory scanned for whitelisted API functions, from the app root.")
@click.option(
	"--frontend-folder",
	help="Folder that receives the TypeScript declarations, from the app root. Defaults to <app>/frontend.",
)
@click.option("--output-folder", help="Directory for openapi.json, from the app root. Defaults to openapi.")
@click.option(
	"--frontend-output",
	help="Folder, relative to the frontend folder, that receives one .ts file per API module. "
	"Defaults to src/generated/api.",
)
@click.option(
	"--check", is_flag=True, help="Report whether generated artifacts are up to date without writing files."
)
@click.option("--verbose", is_flag=True, help="Print discovery and generation diagnostics.")
@pass_context
def generate_api_contract(
	context: CliCtxObj,
	app: str | None = None,
	api_folder: str | None = None,
	frontend_folder: str | None = None,
	output_folder: str | None = None,
	frontend_output: str | None = None,
	check: bool = False,
	verbose: bool = False,
) -> None:
	"""Generate an OpenAPI specification and TypeScript declarations for selected APIs."""
	if not context.sites:
		raise SiteNotSpecifiedError

	console = Console(verbose or context.verbose)
	frappe.init(site=context.sites[0])
	try:
		connect_site(console)
		request = _build_request(
			app, api_folder, frontend_folder, output_folder, frontend_output, check, console
		)
		code = run(request)
	except ContractError as exc:
		raise CommandError(str(exc)) from exc
	finally:
		frappe.destroy()

	raise click.exceptions.Exit(code)


def connect_site(console: Console) -> None:
	"""Connect when a database is reachable; importing pure API modules does not need one."""
	try:
		frappe.connect()
	except Exception as exc:
		console.detail(f"Continuing without a database connection ({type(exc).__name__})")


def _build_request(
	app: str | None,
	api_folder: str | None,
	frontend_folder: str | None,
	output_folder: str | None,
	frontend_output: str | None,
	check: bool,
	console: Console,
) -> ContractRequest:
	app_paths = resolve_app(require_option(app, "Backend Frappe application (--app)", "--app"))
	api = resolve_api_folder(
		require_option(
			api_folder, "API folder (--api-folder)", "--api-folder", default=default_api_folder(app_paths)
		),
		app_paths,
	)
	frontend = resolve_frontend_folder(frontend_folder, app_paths)
	if frontend is None:
		console.detail(
			f"No frontend folder at {app_paths.root / DEFAULT_FRONTEND_FOLDER}; "
			"generating the OpenAPI specification only."
		)

	return ContractRequest(
		app=app_paths.name,
		api_folder=api,
		openapi_file=resolve_openapi_file(resolve_output_folder(output_folder, app_paths)),
		site_spec_file=_site_spec_file(app_paths, console),
		frontend=frontend,
		typescript_folder=resolve_frontend_output(frontend, frontend_output) if frontend else None,
		check=check,
		console=console,
	)


def _site_spec_file(app: AppPaths, console: Console) -> Path | None:
	"""Where /swagger will read the contract; publishing is skipped when this cannot be resolved."""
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


def require_option(value: str | None, label: str, option: str, default: str | None = None) -> str:
	"""Use the option value, else ask for it when a developer is at a terminal."""
	if value:
		return value

	if sys.stdin.isatty() and not os.environ.get("CI"):
		return click.prompt(label, default=default) if default else click.prompt(label)

	raise click.UsageError(f"Missing required option {option}. Pass it on the command line.")
