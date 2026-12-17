from __future__ import annotations

import json
import os
import re
import tempfile
import time
from dataclasses import dataclass, replace
from pathlib import Path

import click
import frappe
from frappe.commands import pass_context
from frappe.utils.bench_helper import CliCtxObj

from frappe_api_contract.commands.generate import CommandError, connect_site, require_option
from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.pipeline import build_specification
from frappe_api_contract.utils import auth as authentication
from frappe_api_contract.utils import reports, runtime_reports, schemathesis, site_url, specs
from frappe_api_contract.utils.console import Console
from frappe_api_contract.utils.paths import (
	AppPaths,
	bench_path,
	resolve_api_folder,
	resolve_app,
	resolve_input_path,
)

SUMMARY_ENV_VAR = "GITHUB_STEP_SUMMARY"
DEFAULT_MAX_EXAMPLES = 10
DEFAULT_WORKERS = 1
MAX_WORKERS = 64
SPEC_FILENAME = "openapi.json"


@click.command("test-api-contract")
@click.option(
	"--site",
	help="Frappe site name, for example development.localhost. The bench, its web port and "
	"the local URL are discovered from it. Required unless --url is passed.",
)
@click.option(
	"--url",
	help="Explicit target URL. It skips the port discovery and takes precedence over it; "
	"--site still routes a multi-site request to the right site.",
)
@click.option(
	"--auth",
	"auth_mode",
	type=click.Choice(authentication.AUTH_MODES),
	default=None,
	help="guest (no credentials), password (a Frappe session), token (API key and secret) "
	"or custom (the --auth-header values). When omitted, the credentials select the mode: "
	"--username/--password password, --api-key/--api-secret token, --auth-header custom.",
)
@click.option("--username", help="Password mode user. Defaults to $FRAPPE_USERNAME.")
@click.option(
	"--password",
	help="Password mode password. Defaults to $FRAPPE_PASSWORD, which is preferred: an "
	"option is visible in the process list and the shell history.",
)
@click.option("--api-key", help="Token mode API key. Defaults to $FRAPPE_API_KEY.")
@click.option("--api-secret", help="Token mode API secret. Defaults to $FRAPPE_API_SECRET.")
@click.option(
	"--auth-header",
	"auth_headers",
	multiple=True,
	help="Custom mode header written as 'Name: value'. ${ENV_VAR} placeholders are expanded, "
	"so a secret can stay in the environment. Repeat it for several headers.",
)
@click.option(
	"--app",
	help="Backend Frappe application whose contract is tested. Required unless --spec-file is passed.",
)
@click.option(
	"--api-folder",
	help="Directory of the API modules, from the app root (for example ucm/api). "
	"Omit it to test every whitelisted method of the application.",
)
@click.option(
	"--spec-file",
	help="Existing OpenAPI JSON file. It is used as it is: the specification is not regenerated.",
)
@click.option(
	"--max-examples",
	type=int,
	default=DEFAULT_MAX_EXAMPLES,
	show_default=True,
	help="Maximum fuzzing examples per operation. Keep it small on a first run.",
)
@click.option(
	"--workers",
	type=int,
	default=DEFAULT_WORKERS,
	show_default=True,
	help=f"Concurrent workers, from 1 to {MAX_WORKERS}. Keep it low against a shared site.",
)
@click.option(
	"--seed",
	type=int,
	default=None,
	help="Random seed, so a failing run can be reproduced. Omit it for a new seed per run.",
)
@click.option(
	"--exclude-path",
	"exclude_paths",
	multiple=True,
	help="Operation path to leave untested, for example /api/method/run_doc_method. Repeat for several.",
)
@click.option(
	"--report-dir",
	help="Write <run>.md and <run>.json into this folder. Nothing is saved when it is omitted.",
)
@click.option(
	"--test-invalid-input",
	is_flag=True,
	help="Also require schema-invalid requests to be rejected. Off by default: Frappe hands "
	"query and form values to the method as strings and its handlers coerce them (cint, "
	"sbool), so a typed parameter legitimately accepts `keep_order=0.5`.",
)
@click.option(
	"--dry-run",
	is_flag=True,
	help="Resolve the target, validate the credentials and print the run without sending any test request.",
)
@click.option(
	"--schemathesis",
	"schemathesis_binary",
	help="Path to the Schemathesis executable. Defaults to $SCHEMATHESIS_BIN, then PATH, "
	"then the bench, then uvx. Nothing is installed automatically.",
)
@click.option("--verbose", is_flag=True, help="Print discovery, generation and execution diagnostics.")
@pass_context
def test_api_contract(
	context: CliCtxObj,
	site: str | None = None,
	url: str | None = None,
	auth_mode: str = authentication.DEFAULT_AUTH_MODE,
	username: str | None = None,
	password: str | None = None,
	api_key: str | None = None,
	api_secret: str | None = None,
	auth_headers: tuple[str, ...] = (),
	app: str | None = None,
	api_folder: str | None = None,
	spec_file: str | None = None,
	max_examples: int = DEFAULT_MAX_EXAMPLES,
	workers: int = DEFAULT_WORKERS,
	seed: int | None = None,
	exclude_paths: tuple[str, ...] = (),
	report_dir: str | None = None,
	test_invalid_input: bool = False,
	dry_run: bool = False,
	schemathesis_binary: str | None = None,
	verbose: bool = False,
) -> None:
	"""Run the contract of a generated or provided specification against a running site.

	The specification comes from the same generator as generate-api-contract, or from
	--spec-file, which is never regenerated. The target is the bench web server of --site,
	found through the Procfile and the bench configuration, or --url when it is passed.
	--auth selects how the requests authenticate; credentials come from the environment
	unless an option overrides them.

	Schemathesis sends real requests: it can create, modify and delete records, so it is
	meant for a disposable test site, never for production. --exclude-path, --max-examples
	and --workers bound the run.

	Exit codes: 0 when every check passed, 1 for contract violations, 2 for a configuration,
	dependency, discovery, authentication or execution error.
	"""
	if spec_file and api_folder:
		raise click.UsageError("--api-folder is only used with --app: --spec-file is not regenerated.")
	if not spec_file and not app:
		raise click.UsageError("Nothing to test. Pass --spec-file <path> or --app <app>.")
	if max_examples < 1:
		raise click.UsageError("--max-examples must be at least 1.")
	if not 1 <= workers <= MAX_WORKERS:
		raise click.UsageError(f"--workers must be between 1 and {MAX_WORKERS}.")
	if seed is not None and seed < 0:
		raise click.UsageError("--seed must be zero or a positive integer.")
	for path in exclude_paths:
		if not path.startswith("/"):
			raise click.UsageError(f"--exclude-path must be a path starting with '/': {path}")

	console = Console(verbose or context.verbose)
	site = site or (context.sites[0] if context.sites else None)
	if not site and not url:
		raise click.UsageError(
			"Nothing to target. Pass --site <site> for automatic discovery, or --url <url>."
		)

	initialized = False
	if context.sites:
		frappe.init(site=context.sites[0])
		initialized = True

	auth_context: authentication.AuthContext | None = None
	try:
		if context.sites:
			connect_site(console)

		auth_mode = authentication.resolve_mode(
			auth_mode,
			username=username,
			password=password,
			api_key=api_key,
			api_secret=api_secret,
			headers=auth_headers,
		)
		authentication.validate(
			auth_mode,
			username=username,
			password=password,
			api_key=api_key,
			api_secret=api_secret,
			headers=auth_headers,
		)
		if password and auth_mode == authentication.PASSWORD:
			console.warn(
				"--password is visible in the process list and the shell history; "
				f"prefer {authentication.PASSWORD_ENV}."
			)

		target = site_url.resolve(site=site, url=url, console=console)
		auth_context = authentication.authenticate(
			auth_mode,
			target,
			username=username,
			password=password,
			api_key=api_key,
			api_secret=api_secret,
			headers=auth_headers,
			console=console,
		)

		with tempfile.TemporaryDirectory(prefix="frappe-api-contract-runtime-") as directory:
			plan = build_plan(
				app=app,
				api_folder=api_folder,
				spec_file=spec_file,
				target=target,
				exclude_paths=exclude_paths,
				directory=Path(directory),
				console=console,
			)
			executable = schemathesis.verify(schemathesis_binary)
			schemathesis.announce(executable, console)
			config_file, environment = schemathesis.write_config(
				Path(directory),
				{**target.headers, **auth_context.headers},
				negative_checks=test_invalid_input,
			)
			arguments = schemathesis.test_arguments(
				executable,
				specification=plan.specification_file,
				url=target.url,
				report_file=plan.report_file,
				config_file=config_file,
				max_examples=max_examples,
				workers=workers,
				exclude_paths=exclude_paths,
				seed=seed,
			)

			if dry_run:
				announce_dry_run(plan, target, auth_context, arguments, console)
				return

			result = run_tests(
				arguments=arguments,
				plan=plan,
				target=target,
				auth_context=auth_context,
				environment=environment,
				executable_version=executable.version,
				console=console,
			)

		written = write_reports(result, report_dir)
		summary = summary_target()
		if summary:
			runtime_reports.write_summary(summary, result)
	except ContractError as exc:
		raise CommandError(str(exc)) from exc
	finally:
		logout(auth_context, console)
		if initialized:
			frappe.destroy()

	announce(result, console, written, summary)
	raise click.exceptions.Exit(exit_code(result))


@dataclass(frozen=True)
class Plan:
	"""What is tested, with the executable specification Schemathesis receives."""

	target: site_url.Target
	app: str
	api_folder: str
	specification: str
	spec_origin: str
	operations: tuple[specs.Operation, ...]
	specification_file: Path
	report_file: Path

	@property
	def documented(self) -> int:
		return len(self.operations)


def build_plan(
	*,
	app: str | None,
	api_folder: str | None,
	spec_file: str | None,
	target: site_url.Target,
	exclude_paths: tuple[str, ...],
	directory: Path,
	console: Console,
) -> Plan:
	"""Resolve the specification and write the copy Schemathesis runs, servers overridden."""
	if spec_file:
		document, plan = provided_plan(app, spec_file, exclude_paths, target, directory)
	else:
		document, plan = generated_plan(app, api_folder, exclude_paths, target, directory, console)

	prepared = prepare_specification(document, target.url, directory)
	return replace(plan, specification_file=prepared)


def provided_plan(
	app: str | None,
	spec_file: str,
	exclude_paths: tuple[str, ...],
	target: site_url.Target,
	directory: Path,
) -> tuple[dict, Plan]:
	"""The plan of an existing specification, which is read and never regenerated."""
	app_paths = resolve_app(app) if app else None
	path = specification_path(spec_file, app_paths)
	document = read_specification(path)
	operations = selected_operations(document, exclude_paths)

	return document, Plan(
		target=target,
		app=app or "",
		api_folder="",
		specification=_display(path),
		spec_origin="provided",
		operations=operations,
		specification_file=directory / SPEC_FILENAME,
		report_file=schemathesis.report_file(directory),
	)


def generated_plan(
	app: str | None,
	api_folder: str | None,
	exclude_paths: tuple[str, ...],
	target: site_url.Target,
	directory: Path,
	console: Console,
) -> tuple[dict, Plan]:
	"""The plan of a specification generated by the existing contract generator."""
	app_paths = resolve_app(require_option(app, "Backend Frappe application (--app)", "--app"))
	if api_folder:
		folder = resolve_api_folder(api_folder, app_paths)
		console.detail(f"Documenting the API folder {_display(folder)}")
	else:
		folder = app_paths.package
		console.detail(
			f"No --api-folder: documenting every whitelisted method of {app_paths.name} in {_display(folder)}"
		)

	specification = build_specification(
		app_paths.name, folder, console, include_doctype_methods=api_folder is None
	)
	for diagnostic in specification.diagnostics:
		console.detail(diagnostic)

	document = json.loads(specification.text)
	operations = selected_operations(document, exclude_paths)

	return document, Plan(
		target=target,
		app=app_paths.name,
		api_folder=_display(folder),
		specification="",
		spec_origin="generated",
		operations=operations,
		specification_file=directory / SPEC_FILENAME,
		report_file=schemathesis.report_file(directory),
	)


def specification_path(value: str, app_paths: AppPaths | None) -> Path:
	"""Resolve --spec-file: from the application root when --app is passed, else the cwd."""
	base = app_paths.root if app_paths else Path.cwd()
	path = resolve_input_path(value, base)
	if not path.is_file():
		raise ContractError(f"--spec-file is not a file: {path}")

	return path


def read_specification(path: Path) -> dict:
	"""Read an OpenAPI JSON document, proving it is one before any request is planned."""
	try:
		document = json.loads(Path(path).read_text(encoding="utf-8"))
	except (OSError, ValueError) as exc:
		raise ContractError(f"Cannot read the specification {path}: {exc}") from exc

	if not isinstance(document, dict) or not str(document.get("openapi") or "").startswith("3."):
		raise ContractError(
			f"{path} is not an OpenAPI 3 document: expected a JSON object with an 'openapi' field."
		)
	if not isinstance(document.get("paths"), dict):
		raise ContractError(f"{path} documents no paths: expected a 'paths' object.")

	return document


def selected_operations(document: dict, exclude_paths: tuple[str, ...]) -> tuple[specs.Operation, ...]:
	"""The documented operations the run tests, after the exclusions."""
	documented = specs.operations(document)
	if not documented:
		raise ContractError("The specification documents no operation: nothing to test.")

	selected = tuple(operation for operation in documented if operation.path not in exclude_paths)
	if not selected:
		raise ContractError(
			"Every documented operation is excluded: remove one of the --exclude-path values."
		)

	return selected


def prepare_specification(document: dict, target_url: str, directory: Path) -> Path:
	"""Write the specification Schemathesis receives, with the target as its only server."""
	prepared = dict(document)
	prepared["servers"] = [{"url": target_url}]
	path = Path(directory) / SPEC_FILENAME
	try:
		path.write_text(json.dumps(prepared, indent=2, sort_keys=True) + "\n", encoding="utf-8")
	except OSError as exc:
		raise ContractError(f"Cannot write the specification copy to {path}: {exc}") from exc

	return path


def run_tests(
	*,
	arguments: list[str],
	plan: Plan,
	target: site_url.Target,
	auth_context: authentication.AuthContext,
	environment: dict[str, str],
	executable_version: str,
	console: Console,
) -> runtime_reports.RuntimeResult:
	"""Run Schemathesis, capture its output and read its machine-readable report."""
	console.info("Runtime contract test")
	console.info(f"  Target: {target.description}")
	if target.site:
		console.info(f"  Site: {target.site} (routed with {site_url.SITE_ROUTING_HEADER})")
	console.info(f"  Authentication: {_authentication(auth_context)}")
	console.info(f"  Operations: {plan.documented} selected")
	console.info(f"  {runtime_reports.SAFETY_NOTICE}")

	started = time.monotonic()
	completed = schemathesis.run(arguments, plan.specification_file.parent, environment)
	duration = time.monotonic() - started
	output = schemathesis.redact(f"{completed.stdout or ''}{completed.stderr or ''}", auth_context.secrets)
	if output.strip():
		console.info(output.rstrip())

	document = machine_report(plan.report_file, console)
	operations, passed, failed = runtime_reports.counts(document, plan.documented)

	result = runtime_reports.RuntimeResult(
		target_url=target.url,
		app=plan.app,
		api_folder=plan.api_folder,
		specification=plan.specification,
		spec_origin=plan.spec_origin,
		operations=operations,
		passed=passed,
		failed=failed,
		site=target.site or "",
		auth_mode=auth_context.mode,
		user=auth_context.user,
		violations=runtime_reports.violations(document),
		errors=runtime_reports.errors(document),
		duration=duration,
		exit_code=completed.returncode,
		timestamp=reports.timestamp(),
		schemathesis_version=version(document, executable_version),
		seed=str(document.get("seed") or ""),
		command=reproduction(plan, arguments, auth_context.secrets, document),
	)
	return result.sanitized(auth_context.secrets)


def version(document: dict, fallback: str = "") -> str:
	"""The version Schemathesis reports, else the one its executable announced."""
	value = str(document.get("schemathesis_version") or "").strip()
	if value:
		return value if value.lower().startswith("schemathesis") else f"schemathesis {value}"
	return fallback or "unknown version"


def machine_report(path: Path, console: Console) -> dict:
	"""Schemathesis' JSON report; an unreadable one degrades the counts, not the run."""
	try:
		return runtime_reports.read(path)
	except ContractError as exc:
		console.warn(f"{exc} The counts come from the specification.")
		return {}


def reproduction(plan: Plan, arguments: list[str], secrets: tuple[str, ...], document: dict) -> str:
	"""A command that reruns the failures, without the configuration file or any credential."""
	specification = plan.specification or "<generated openapi.json>"
	command: list[str] = []
	skip = False
	for argument in arguments:
		if skip:
			skip = False
			continue
		if argument in {"--config-file", "--report", "--report-json-path"}:
			skip = True
			continue
		command.append(specification if argument == str(plan.specification_file) else argument)

	seed = str(document.get("seed") or "")
	if seed and "--seed" not in command:
		command += ["--seed", seed]

	return schemathesis.display(schemathesis.redact_arguments(command, secrets))


def exit_code(result: runtime_reports.RuntimeResult) -> int:
	"""0 when every check passed, 1 for contract violations, 2 for an execution error."""
	if result.exit_code not in (0, 1):
		return 2
	if result.errors:
		return 2
	if result.exit_code == 1 or result.violations:
		return 1
	return 0


def write_reports(result: runtime_reports.RuntimeResult, report_dir: str | None) -> list[Path]:
	"""Write the Markdown and machine-readable reports, only when a folder is configured."""
	if not report_dir:
		return []

	directory = Path(report_dir).expanduser()
	if not directory.is_absolute():
		directory = (Path.cwd() / directory).resolve()

	name = _run_name(result)
	return [
		runtime_reports.write_markdown(directory / f"{name}.md", result),
		runtime_reports.write_json(directory / f"{name}.json", result),
	]


def summary_target() -> Path | None:
	"""Where GitHub Actions expects the Markdown summary, when it runs the command."""
	environment = os.environ.get(SUMMARY_ENV_VAR)
	return Path(environment) if environment else None


def logout(auth_context: authentication.AuthContext | None, console: Console) -> None:
	"""End a password session, whatever happened to the run, without masking its outcome."""
	if auth_context is None:
		return
	try:
		auth_context.logout()
	except ContractError as exc:
		console.warn(
			f"{exc} The Frappe session may stay open until it expires; remove it with "
			"`bench --site <site> clear-sessions` if needed."
		)
	else:
		if auth_context.logout_request is not None:
			console.detail("Logged out of the Frappe session.")


def announce_dry_run(
	plan: Plan,
	target: site_url.Target,
	auth_context: authentication.AuthContext,
	arguments: list[str],
	console: Console,
) -> None:
	"""Print what the run would do, with every credential redacted."""
	console.info("Runtime contract test (dry run)")
	console.info(f"  Target: {target.description}")
	if target.site:
		console.info(f"  Site: {target.site} (routed with {site_url.SITE_ROUTING_HEADER})")
	console.info(f"  Authentication: {_authentication(auth_context)}")
	console.info(f"  Specification: {_specification(plan)}")
	console.info(f"  Operations: {plan.documented} selected")
	console.info(
		f"  Command: {schemathesis.display(schemathesis.redact_arguments(arguments, auth_context.secrets))}"
	)
	console.info(f"  {runtime_reports.SAFETY_NOTICE}")
	console.info("  No test request was sent.")


def announce(
	result: runtime_reports.RuntimeResult, console: Console, written: list[Path], summary: Path | None
) -> None:
	"""Print the outcome and where its reports went."""
	console.info(f"Runtime contract test: {result.outcome}")
	console.info(f"  Target: {result.target_url}" + (f" (site {result.site})" if result.site else ""))
	console.info(f"  Authentication: {result.auth_mode}" + (f" as {result.user}" if result.user else ""))
	console.info(
		f"  Operations tested: {result.operations} "
		f"({result.passed} passed, {runtime_reports.plural(result.failed, 'failed check')})"
	)
	console.info(f"  Duration: {result.duration:.1f} s")
	if written:
		console.info(f"  Report: {_display(written[0])} (+ {written[1].name})")
	if summary:
		console.info(f"  Summary appended to: {_display(summary)}")
	if not result.ok:
		console.info("  Runtime contract violations fail this command; fix them or exclude the endpoint.")


def _authentication(auth_context: authentication.AuthContext) -> str:
	return f"{auth_context.mode}" + (f" as {auth_context.user}" if auth_context.user else "")


def _run_name(result: runtime_reports.RuntimeResult) -> str:
	stamp = result.timestamp.replace("+00:00", "Z").replace(":", "")
	stamp = re.sub(r"[^A-Za-z0-9._-]+", "-", stamp).strip("-") or "run"
	app = re.sub(r"[^A-Za-z0-9._-]+", "-", result.app).strip("-") or "contract"
	return f"{stamp}-{app}"


def _specification(plan: Plan) -> str:
	if plan.spec_origin == "generated":
		return f"generated from the application code ({plan.app})"
	return f"{plan.specification} (provided)"


def _display(path: Path) -> str:
	try:
		return Path(path).relative_to(bench_path()).as_posix()
	except ValueError:
		return str(path)
