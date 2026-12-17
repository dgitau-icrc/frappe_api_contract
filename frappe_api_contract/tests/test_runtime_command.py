from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

from frappe_api_contract.tests.support import (
	ApiPackage,
	install_fake_schemathesis,
	reset_frappe_stub,
)

try:
	from click.testing import CliRunner
	from frappe.utils.bench_helper import CliCtxObj

	from frappe_api_contract.commands.test_contract import (
		exit_code,
		prepare_specification,
		reproduction,
		selected_operations,
		test_api_contract,
		write_reports,
	)
	from frappe_api_contract.utils import auth, runtime_reports, schemathesis, site_url
	from frappe_api_contract.utils.http import ConnectionFailure, Response
except ImportError:  # pragma: no cover - click is a Frappe dependency
	CliRunner = None

SAMPLE = '''
import frappe


@frappe.whitelist()
def ping() -> str:
	"""Ping."""
	return "pong"
'''

SITE = "dev.localhost"
USER = "user@example.com"
PASSWORD = "s3cret-password"
SESSION = "abc123sessioncookie"
CSRF = "csrf-token-value"
TOKEN_KEY = "abcdef123456"
TOKEN_SECRET = "secret987654"
SPECIFICATION = {
	"openapi": "3.1.0",
	"info": {"title": "provided", "version": "1.0.0"},
	"servers": [{"url": "https://production.example.com"}],
	"paths": {
		"/api/method/one": {"post": {"responses": {"200": {"description": "ok"}}}},
		"/api/method/two": {"get": {"responses": {"200": {"description": "ok"}}}},
	},
}


@dataclass
class Call:
	method: str
	url: str
	headers: dict[str, str]
	data: bytes | None


class Transport:
	"""Answers the site's own requests: the connectivity check, the session and the logout."""

	def __init__(self, *responses: Response | Exception, reachable: bool = True) -> None:
		self.calls: list[Call] = []
		self.responses = list(responses)
		self.reachable = reachable

	def __call__(self, method, url, *, headers=None, data=None, timeout=None):
		self.calls.append(Call(method, url, dict(headers or {}), data))
		if url.endswith("/api/method/ping"):
			if not self.reachable:
				raise ConnectionFailure(f"Cannot reach {url}: Connection refused")
			return Response(200, text='{"message": "pong"}')
		if not self.responses:
			return Response(200)
		response = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
		if isinstance(response, Exception):
			raise response
		return response

	def urls(self) -> list[str]:
		return [call.url for call in self.calls]

	def paths(self) -> list[str]:
		return [call.url.replace("http://127.0.0.1:8010", "") for call in self.calls]


def login_response(status: int = 200, sid: str = SESSION, message: str = "Logged In") -> Response:
	headers = {"set-cookie": (f"sid={sid}; Path=/; HttpOnly",)} if sid else {}
	return Response(status, headers, '{"message": "%s"}' % message)


def user_response(name: str = USER) -> Response:
	return Response(200, {"content-type": ("application/json",)}, '{"message": "%s"}' % name)


def desk_response(token: str = CSRF) -> Response:
	return Response(200, {"content-type": ("text/html",)}, f'<script>frappe.csrf_token = "{token}";</script>')


@unittest.skipIf(CliRunner is None, "click is not installed")
class RuntimeCommandTest(unittest.TestCase):
	def setUp(self) -> None:
		reset_frappe_stub()
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-runtime-cli-")
		self.root = Path(self._temporary.name)
		self._package = ApiPackage({"sample.py": SAMPLE})
		self.package = self._package.__enter__()
		self.bench = self.root / "frappe-bench"
		(self.bench / "apps").mkdir(parents=True)
		self.add_site(SITE)
		self.add_procfile("web: bench serve --port 8010\n")
		app = self.package.app
		patches = [
			mock.patch("frappe.get_installed_apps", return_value=["frappe", app]),
			mock.patch("frappe.get_all_apps", return_value=["frappe", app]),
			mock.patch("frappe.get_app_path", return_value=str(self.package.package)),
			mock.patch("frappe.get_site_path", side_effect=self.site_path),
			mock.patch("frappe.init", return_value=None),
			mock.patch("frappe.connect", return_value=None),
			mock.patch("frappe.destroy", return_value=None),
			mock.patch("frappe.utils.get_bench_path", return_value=str(self.bench)),
			mock.patch.object(site_url, "listening", return_value=True),
		]
		for patch in patches:
			patch.start()
			self.addCleanup(patch.stop)
		self.binary = install_fake_schemathesis(self.root / "bin")
		self.runner = CliRunner()
		self.transport(Response(200, text='{"message": "pong"}'))

	def site_path(self, *joins: str) -> str:
		return str(Path(self._temporary.name) / "sites" / "test_site" / Path(*joins))

	def add_site(self, site: str = SITE) -> None:
		folder = self.bench / "sites" / site
		folder.mkdir(parents=True, exist_ok=True)
		(folder / "site_config.json").write_text("{}", encoding="utf-8")

	def add_procfile(self, text: str) -> None:
		(self.bench / "Procfile").write_text(text, encoding="utf-8")

	def transport(self, *responses, reachable: bool = True) -> Transport:
		recorder = Transport(*responses, reachable=reachable)
		patcher = mock.patch("frappe_api_contract.utils.http.request", recorder)
		patcher.start()
		self.addCleanup(patcher.stop)
		self.recorder = recorder
		return recorder

	def tearDown(self) -> None:
		self._package.__exit__(None, None, None)
		self._temporary.cleanup()

	@staticmethod
	def arguments(options: dict) -> list[str]:
		arguments: list[str] = []
		for name, value in options.items():
			flag = f"--{name.replace('_', '-')}"
			if value is True:
				arguments.append(flag)
			elif isinstance(value, (tuple, list)):
				for item in value:
					arguments.extend([flag, str(item)])
			elif value is not None:
				arguments.extend([flag, str(value)])
		return arguments

	def invoke(self, sites: list[str] | None = None, **options):
		options.setdefault("schemathesis", str(self.binary))
		return self.runner.invoke(
			test_api_contract,
			self.arguments(options),
			obj=CliCtxObj(["test_site"] if sites is None else sites, False, False, False),
		)

	def generated(self, **options):
		options.setdefault("site", SITE)
		return self.invoke(app=self.package.app, api_folder=self.package.api_folder, **options)

	def write_specification(self) -> Path:
		path = self.package.root / "openapi.json"
		path.write_text(json.dumps(SPECIFICATION), encoding="utf-8")
		return path

	def report(self, directory: Path) -> dict:
		return json.loads(next(directory.glob("*.json")).read_text(encoding="utf-8"))

	def test_the_site_url_is_discovered_from_the_bench(self) -> None:
		directory = self.root / "reports"

		result = self.generated(report_dir=str(directory), verbose=True)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("Web port 8010 from Procfile", result.output)
		self.assertIn("Target: http://127.0.0.1:8010", result.output)
		report = self.report(directory)
		self.assertEqual(report["target_url"], "http://127.0.0.1:8010")
		self.assertEqual(report["site"], SITE)
		self.assertEqual(report["authentication"], {"mode": "guest", "user": "Guest"})

	def test_the_site_is_routed_with_the_frappe_header(self) -> None:
		result = self.generated()

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn(f"Configured header: X-Frappe-Site-Name: {SITE}", result.output)
		self.assertEqual(self.recorder.calls[0].headers["X-Frappe-Site-Name"], SITE)

	def test_the_default_port_is_used_when_none_is_configured(self) -> None:
		(self.bench / "Procfile").unlink()

		result = self.generated(verbose=True)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("http://127.0.0.1:8000", result.output)
		self.assertIn("the default port 8000", result.output)

	def test_the_bench_webserver_port_is_the_fallback(self) -> None:
		(self.bench / "Procfile").unlink()
		(self.bench / "sites" / "common_site_config.json").write_text(
			json.dumps({"webserver_port": 8014, "nginx_port": 443}), encoding="utf-8"
		)

		result = self.generated(verbose=True)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("Web port 8014 from common_site_config.json", result.output)

	def test_a_missing_site_is_reported(self) -> None:
		result = self.invoke(
			app=self.package.app, api_folder=self.package.api_folder, site="missing.localhost"
		)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("does not exist in this bench", result.output)

	def test_a_missing_bench_context_is_reported(self) -> None:
		with mock.patch("frappe.utils.get_bench_path", return_value=str(self.root / "nowhere")):
			result = self.generated()

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("Cannot find the bench", result.output)

	def test_a_configured_port_that_is_not_running_is_reported(self) -> None:
		self.transport(reachable=False)

		result = self.generated()

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("bench web server is not answering at http://127.0.0.1:8010", result.output)
		self.assertIn("bench --site dev.localhost serve --port 8010", result.output)
		self.assertIn("Nothing was sent to another port", result.output)
		self.assertNotIn("Runtime contract test\n", result.output)

	def test_a_port_that_is_not_listening_is_reported(self) -> None:
		with (
			mock.patch.object(site_url, "listening", return_value=False),
			mock.patch.object(schemathesis, "run") as run,
		):
			result = self.generated()

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("nothing is listening on 127.0.0.1:8010", result.output)
		self.assertIn("bench --site dev.localhost serve --port 8010", result.output)
		run.assert_not_called()

	def test_an_explicit_url_skips_the_discovery(self) -> None:
		directory = self.root / "reports"

		result = self.invoke(
			app=self.package.app,
			api_folder=self.package.api_folder,
			site=SITE,
			url="http://explicit.localhost:9999",
			report_dir=str(directory),
		)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertEqual(self.report(directory)["target_url"], "http://explicit.localhost:9999")
		self.assertEqual(self.recorder.urls(), ["http://explicit.localhost:9999/api/method/ping"])
		self.assertIn(f"Configured header: X-Frappe-Site-Name: {SITE}", result.output)

	def test_an_explicit_url_must_answer(self) -> None:
		self.transport(reachable=False)

		result = self.invoke(
			app=self.package.app, api_folder=self.package.api_folder, url="http://explicit:9999"
		)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("No server is answering at http://explicit:9999", result.output)

	def test_a_url_that_is_not_http_is_rejected(self) -> None:
		result = self.generated(url="ftp://explicit.localhost")

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("--url must be an absolute http(s) URL", result.output)

	def test_a_target_is_required(self) -> None:
		result = self.invoke(sites=[], app=self.package.app, api_folder=self.package.api_folder)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("Nothing to target", result.output)
		self.assertIn("--site", result.output)
		self.assertIn("--url", result.output)

	def test_the_site_falls_back_to_the_bench_option(self) -> None:
		result = self.invoke(app=self.package.app, api_folder=self.package.api_folder, sites=[SITE])

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("http://127.0.0.1:8010", result.output)

	def password_arguments(self) -> dict:
		return {
			"app": self.package.app,
			"api_folder": self.package.api_folder,
			"site": SITE,
			"auth": "password",
			"username": USER,
			"password": PASSWORD,
		}

	def test_a_successful_password_login_runs_the_session(self) -> None:
		self.transport(login_response(), user_response(), desk_response())
		directory = self.root / "reports"

		result = self.invoke(**self.password_arguments(), report_dir=str(directory))

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn(f"Authentication: password as {USER}", result.output)
		self.assertIn("Configured header: Cookie: sid=<redacted>", result.output)
		self.assertIn("Configured header: X-Frappe-CSRF-Token: <redacted>", result.output)
		report = self.report(directory)
		self.assertEqual(report["authentication"], {"mode": "password", "user": USER})

	def test_the_session_is_taken_from_the_login_cookie(self) -> None:
		self.transport(login_response(), user_response(), desk_response())

		result = self.invoke(**self.password_arguments())

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertEqual(
			self.recorder.urls(),
			[
				"http://127.0.0.1:8010/api/method/ping",
				"http://127.0.0.1:8010/api/method/login",
				"http://127.0.0.1:8010/api/method/frappe.auth.get_logged_user",
				"http://127.0.0.1:8010/app",
				"http://127.0.0.1:8010/api/method/logout",
			],
		)
		self.assertEqual(self.recorder.calls[3].headers["Cookie"], f"sid={SESSION}")

	def test_the_credentials_never_appear_in_the_output(self) -> None:
		self.transport(login_response(), user_response(), desk_response())

		result = self.invoke(**self.password_arguments())

		self.assertEqual(result.exit_code, 0, result.output)
		for secret in (PASSWORD, SESSION, CSRF):
			self.assertNotIn(secret, result.output)

	def test_invalid_credentials_fail_before_any_test_request(self) -> None:
		self.transport(login_response(status=401, sid="", message="Invalid login credentials"))

		with mock.patch.object(schemathesis, "run") as run:
			result = self.invoke(**self.password_arguments())

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("Frappe login failed", result.output)
		self.assertIn("Invalid login credentials", result.output)
		self.assertNotIn(PASSWORD, result.output)
		run.assert_not_called()

	def test_a_local_password_option_is_warned_about(self) -> None:
		self.transport(login_response(), user_response(), desk_response())

		result = self.invoke(**self.password_arguments())

		self.assertIn("prefer FRAPPE_PASSWORD", result.output)

	def test_the_password_can_come_from_the_environment(self) -> None:
		self.transport(login_response(), user_response(), desk_response())
		arguments = self.password_arguments()
		del arguments["password"]
		del arguments["username"]

		with mock.patch.dict(os.environ, {"FRAPPE_USERNAME": USER, "FRAPPE_PASSWORD": PASSWORD}):
			result = self.invoke(**arguments)

		self.assertEqual(result.exit_code, 0, result.output)
		login = next(call for call in self.recorder.calls if call.url.endswith("/login"))
		self.assertIn(b"pwd=s3cret-password", login.data)

	def test_logout_runs_after_a_failed_run(self) -> None:
		self.transport(login_response(), user_response(), desk_response(), Response(200))

		with mock.patch.dict(os.environ, {"FAKE_SCHEMATHESIS_EXIT": "1"}):
			result = self.invoke(**self.password_arguments())

		self.assertEqual(result.exit_code, 1, result.output)
		self.assertIn("http://127.0.0.1:8010/api/method/logout", self.recorder.urls())

	def test_logout_runs_when_the_specification_is_invalid(self) -> None:
		self.transport(login_response(), user_response(), desk_response(), Response(200))
		path = self.package.root / "broken.json"
		path.write_text("{}", encoding="utf-8")
		arguments = self.password_arguments()
		del arguments["api_folder"]
		arguments["spec_file"] = "broken.json"

		result = self.invoke(**arguments)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("http://127.0.0.1:8010/api/method/logout", self.recorder.urls())

	def test_a_failed_logout_only_warns(self) -> None:
		self.transport(login_response(), user_response(), desk_response(), Response(500))

		result = self.invoke(**self.password_arguments())

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("[WARN] Frappe logout failed with HTTP 500", result.output)

	def test_token_authentication_reads_the_environment(self) -> None:
		with mock.patch.dict(os.environ, {"FRAPPE_API_KEY": TOKEN_KEY, "FRAPPE_API_SECRET": TOKEN_SECRET}):
			result = self.generated(auth="token")

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("Authentication: token", result.output)
		self.assertIn("Configured header: Authorization: <redacted>", result.output)
		self.assertNotIn(TOKEN_SECRET, result.output)

	def test_token_authentication_needs_both_credentials(self) -> None:
		with mock.patch.dict(os.environ, {"FRAPPE_API_KEY": TOKEN_KEY}, clear=True):
			result = self.generated(auth="token")

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("FRAPPE_API_SECRET", result.output)

	def test_custom_headers_are_supported(self) -> None:
		with mock.patch.dict(os.environ, {"SECOND_HEADER": "second-value"}):
			result = self.generated(
				auth="custom",
				auth_header=("X-First: first-value", "X-Second: ${SECOND_HEADER}"),
			)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("Authentication: custom", result.output)
		self.assertIn("Configured header: X-First: <redacted>", result.output)
		self.assertIn("Configured header: X-Second: <redacted>", result.output)
		self.assertNotIn("first-value", result.output)
		self.assertNotIn("second-value", result.output)

	def test_auth_headers_select_custom_authentication(self) -> None:
		result = self.generated(auth=None, auth_header=("X-First: first-value",))

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("Authentication: custom", result.output)
		self.assertIn("Configured header: X-First: <redacted>", result.output)

	def test_a_custom_header_without_its_variable_is_reported(self) -> None:
		with mock.patch.dict(os.environ, {}, clear=True):
			result = self.generated(auth="custom", auth_header=("Authorization: ${MISSING}",))

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("MISSING", result.output)

	def test_custom_headers_need_custom_authentication(self) -> None:
		result = self.generated(auth="guest", auth_header=("X-First: value",))

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("--auth-header select --auth custom", result.output)

	def test_the_credentials_select_the_authentication_mode(self) -> None:
		self.transport(login_response(), user_response(), desk_response())
		arguments = self.password_arguments()
		arguments["auth"] = None

		result = self.invoke(**arguments)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn(f"Authentication: password as {USER}", result.output)

	def test_a_username_without_a_password_is_rejected_before_any_request(self) -> None:
		with mock.patch.object(site_url, "check") as check:
			result = self.generated(username=USER)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("--password is required", result.output)
		self.assertIn("FRAPPE_PASSWORD", result.output)
		check.assert_not_called()

	def test_a_password_without_a_username_is_rejected(self) -> None:
		result = self.generated(password=PASSWORD)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("--username is required", result.output)
		self.assertIn("FRAPPE_USERNAME", result.output)

	def test_an_api_key_without_a_secret_is_rejected(self) -> None:
		result = self.generated(api_key=TOKEN_KEY)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("--api-secret is required", result.output)
		self.assertIn("FRAPPE_API_SECRET", result.output)

	def test_conflicting_credentials_need_an_explicit_mode(self) -> None:
		result = self.generated(username=USER, password=PASSWORD, api_key=TOKEN_KEY, api_secret=TOKEN_SECRET)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("more than one authentication mode", result.output)
		self.assertIn("--auth", result.output)

	def test_credentials_that_contradict_the_mode_are_rejected(self) -> None:
		for options, message in (
			({"auth": "guest", "username": USER}, "instead of --auth guest"),
			({"auth": "token", "username": USER}, "need --auth password"),
			({"auth": "password", "api_key": TOKEN_KEY}, "need --auth token"),
			({"auth": "custom", "username": USER, "auth_header": ("X-A: b",)}, "need --auth password"),
		):
			with self.subTest(options=options):
				result = self.generated(**options, password=None)

				self.assertEqual(result.exit_code, 2, result.output)
				self.assertIn(message, result.output)

	def test_api_credentials_select_token_authentication(self) -> None:
		result = self.generated(api_key=TOKEN_KEY, api_secret=TOKEN_SECRET)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("Authentication: token", result.output)
		self.assertIn("Configured header: Authorization: <redacted>", result.output)

	def test_the_session_and_the_token_stay_out_of_the_process_arguments(self) -> None:
		self.transport(login_response(), user_response(), desk_response(), Response(200))
		completed = subprocess.CompletedProcess([], 0, "", "")

		with mock.patch.object(schemathesis, "run", return_value=completed) as run:
			result = self.invoke(**self.password_arguments())

		self.assertEqual(result.exit_code, 0, result.output)
		arguments = run.call_args.args[0]
		environment = run.call_args.args[2]
		for secret in (PASSWORD, SESSION, CSRF):
			self.assertNotIn(secret, " ".join(arguments))
		self.assertNotIn(PASSWORD, environment.values())
		for session_value in (f"sid={SESSION}", CSRF):
			self.assertIn(session_value, environment.values())

	def test_the_temporary_configuration_is_removed(self) -> None:
		self.transport(login_response(), user_response(), desk_response())
		written: list[Path] = []
		original = schemathesis.write_config

		def recording(*arguments, **keywords):
			path, environment = original(*arguments, **keywords)
			written.append(path)
			return path, environment

		with mock.patch.object(schemathesis, "write_config", side_effect=recording):
			result = self.invoke(**self.password_arguments())

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertEqual(len(written), 1)
		self.assertFalse(written[0].exists())

	def test_a_dry_run_sends_no_test_request(self) -> None:
		self.transport(login_response(), user_response(), desk_response(), Response(200))
		directory = self.root / "reports"

		with mock.patch.object(schemathesis, "run") as run:
			result = self.invoke(**self.password_arguments(), dry_run=True, report_dir=str(directory))

		self.assertEqual(result.exit_code, 0, result.output)
		run.assert_not_called()
		self.assertIn("Runtime contract test (dry run)", result.output)
		self.assertIn("No test request was sent.", result.output)
		self.assertIn("--config-file", result.output)
		self.assertIn("http://127.0.0.1:8010/api/method/logout", self.recorder.urls())
		self.assertFalse(directory.exists())
		for secret in (PASSWORD, SESSION, CSRF):
			self.assertNotIn(secret, result.output)

	def test_a_generated_specification_is_tested(self) -> None:
		result = self.generated()

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("Runtime contract test: Passed", result.output)
		self.assertIn("Operations tested: 4", result.output)
		self.assertIn("(4 passed, 0 failed checks)", result.output)

	def test_the_whole_application_is_tested_without_an_api_folder(self) -> None:
		directory = self.root / "reports"

		result = self.invoke(app=self.package.app, site=SITE, report_dir=str(directory), verbose=True)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("No --api-folder", result.output)
		self.assertEqual(self.report(directory)["operations"]["tested"], 4)

	def test_an_existing_specification_is_used_as_it_is(self) -> None:
		path = self.write_specification()

		result = self.invoke(spec_file="openapi.json", app=self.package.app, site=SITE)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("Operations tested: 2", result.output)
		self.assertEqual(json.loads(path.read_text(encoding="utf-8")), SPECIFICATION)

	def test_an_absolute_specification_needs_no_application(self) -> None:
		path = self.write_specification()

		result = self.invoke(sites=[], spec_file=str(path), site=SITE)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("Operations tested: 2", result.output)

	def test_a_contract_violation_fails_the_command(self) -> None:
		with mock.patch.dict(os.environ, {"FAKE_SCHEMATHESIS_EXIT": "1"}):
			result = self.generated()

		self.assertEqual(result.exit_code, 1, result.output)
		self.assertIn("Failed — 2 failed checks across 1 operation", result.output)
		self.assertIn("Runtime contract violations fail this command", result.output)

	def test_a_report_that_schemathesis_does_not_write_degrades_the_counts(self) -> None:
		with mock.patch.dict(os.environ, {"FAKE_SCHEMATHESIS_NO_REPORT": "1"}):
			result = self.generated()

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("The counts come from the specification.", result.output)
		self.assertIn("Operations tested: 4", result.output)

	def test_an_execution_error_exits_two(self) -> None:
		with mock.patch.dict(os.environ, {"FAKE_SCHEMATHESIS_ERRORS": "1"}):
			result = self.generated()

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("Execution error — 1 error", result.output)

	def test_a_schemathesis_failure_exits_two(self) -> None:
		with mock.patch.dict(os.environ, {"FAKE_SCHEMATHESIS_EXIT": "2"}):
			result = self.generated()

		self.assertEqual(result.exit_code, 2, result.output)

	def test_the_markdown_and_json_reports_are_written(self) -> None:
		directory = self.root / "reports"

		result = self.generated(report_dir=str(directory))

		self.assertEqual(result.exit_code, 0, result.output)
		markdown = next(directory.glob("*.md"))
		machine = next(directory.glob("*.json"))
		self.assertRegex(markdown.name, r"^\d{4}-\d{2}-\d{2}T\d{6}Z-demo_app\.md$")
		self.assertEqual(machine.stem, markdown.stem)
		self.assertIn("# API Runtime Contract Test", markdown.read_text(encoding="utf-8"))
		document = self.report(directory)
		self.assertEqual(document["target_url"], "http://127.0.0.1:8010")
		self.assertEqual(document["operations"], {"tested": 4, "passed": 4, "failed": 0})
		self.assertEqual(document["specification"]["origin"], "generated")
		self.assertIn("Report:", result.output)

	def test_no_report_is_written_without_a_report_directory(self) -> None:
		result = self.generated()

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertNotIn("Report:", result.output)
		self.assertEqual(list(self.package.root.glob("*.md")), [])

	def test_the_github_step_summary_receives_the_report(self) -> None:
		summary = self.root / "step-summary.md"

		with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}):
			result = self.generated()

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("# API Runtime Contract Test", summary.read_text(encoding="utf-8"))
		self.assertIn("Summary appended to:", result.output)

	def test_a_report_that_cannot_be_written_exits_two(self) -> None:
		blocked = self.root / "blocked"
		blocked.write_text("not a directory", encoding="utf-8")

		result = self.generated(report_dir=str(blocked))

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("Cannot write the runtime contract report", result.output)

	def test_the_invalid_input_check_is_configured_from_the_flag(self) -> None:
		original = schemathesis.write_config
		captured: list[dict] = []

		def recording(*arguments, **keywords):
			captured.append(keywords)
			return original(*arguments, **keywords)

		with mock.patch.object(schemathesis, "write_config", side_effect=recording):
			self.assertEqual(self.generated().exit_code, 0)
			self.assertEqual(self.generated(test_invalid_input=True).exit_code, 0)

		self.assertEqual(captured[0], {"negative_checks": False})
		self.assertEqual(captured[1], {"negative_checks": True})

	def test_a_dry_run_still_validates_the_specification(self) -> None:
		path = self.package.root / "broken.json"
		path.write_text("{}", encoding="utf-8")

		result = self.invoke(spec_file="broken.json", app=self.package.app, site=SITE, dry_run=True)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("is not an OpenAPI 3 document", result.output)

	def test_an_excluded_path_is_left_untested(self) -> None:
		self.write_specification()

		result = self.invoke(
			spec_file="openapi.json",
			app=self.package.app,
			site=SITE,
			exclude_path="/api/method/one",
			dry_run=True,
		)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("Operations: 1 selected", result.output)

	def test_excluding_every_operation_is_rejected(self) -> None:
		self.write_specification()
		arguments = self.arguments(
			{
				"spec_file": "openapi.json",
				"app": self.package.app,
				"site": SITE,
				"schemathesis": str(self.binary),
				"exclude_path": ("/api/method/one", "/api/method/two"),
			}
		)

		result = self.runner.invoke(
			test_api_contract, arguments, obj=CliCtxObj(["test_site"], False, False, False)
		)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("Every documented operation is excluded", result.output)

	def test_a_specification_file_must_exist(self) -> None:
		result = self.invoke(spec_file="missing.json", app=self.package.app, site=SITE)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("--spec-file is not a file", result.output)

	def test_a_specification_that_is_not_json_is_reported(self) -> None:
		path = self.package.root / "broken.json"
		path.write_text("not json", encoding="utf-8")

		result = self.invoke(spec_file="broken.json", app=self.package.app, site=SITE)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("Cannot read the specification", result.output)

	def test_a_specification_without_paths_is_reported(self) -> None:
		path = self.package.root / "empty.json"
		path.write_text(json.dumps({"openapi": "3.1.0"}), encoding="utf-8")

		result = self.invoke(spec_file="empty.json", app=self.package.app, site=SITE)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("documents no paths", result.output)

	def test_an_unknown_application_is_a_command_error(self) -> None:
		result = self.invoke(app="missing_app", api_folder=self.package.api_folder, site=SITE)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("Unknown application", result.output)

	def test_neither_a_specification_nor_an_application_is_a_usage_error(self) -> None:
		result = self.invoke(sites=[], site=SITE)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("Nothing to test", result.output)

	def test_an_api_folder_with_a_specification_is_a_usage_error(self) -> None:
		self.write_specification()

		result = self.invoke(
			app=self.package.app,
			api_folder=self.package.api_folder,
			spec_file="openapi.json",
			site=SITE,
		)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("--api-folder is only used with --app", result.output)

	def test_the_generation_limits_are_validated(self) -> None:
		for options, message in (
			({"max_examples": 0}, "--max-examples must be at least 1"),
			({"workers": 0}, "--workers must be between 1 and 64"),
			({"workers": 65}, "--workers must be between 1 and 64"),
			({"seed": -1}, "--seed must be zero or a positive integer"),
			({"exclude_path": "api/method/one"}, "must be a path starting with '/'"),
		):
			with self.subTest(options=options):
				result = self.generated(**options)

				self.assertEqual(result.exit_code, 2, result.output)
				self.assertIn(message, result.output)

	def test_an_unknown_authentication_mode_is_a_usage_error(self) -> None:
		result = self.generated(auth="magic")

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("Invalid value for '--auth'", result.output)

	def test_a_missing_schemathesis_explains_how_to_install_it(self) -> None:
		with (
			mock.patch.dict(os.environ, {"PATH": str(self.root / "empty")}),
			mock.patch.object(schemathesis, "common_locations", return_value=[]),
			mock.patch.object(schemathesis.shutil, "which", return_value=None),
		):
			result = self.generated(schemathesis=None)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("Schemathesis was not found", result.output)
		self.assertIn("uvx schemathesis", result.output)


class ExitCodeTest(unittest.TestCase):
	@staticmethod
	def result(**overrides) -> runtime_reports.RuntimeResult:
		values = {
			"target_url": "http://127.0.0.1:8010",
			"app": "demo",
			"api_folder": "demo/api",
			"specification": "openapi.json",
			"spec_origin": "provided",
			"operations": 1,
			"passed": 1,
			"failed": 0,
		}
		values.update(overrides)
		return runtime_reports.RuntimeResult(**values)

	def test_a_clean_run_exits_zero(self) -> None:
		self.assertEqual(exit_code(self.result()), 0)

	def test_a_violation_exits_one(self) -> None:
		self.assertEqual(exit_code(self.result(exit_code=1)), 1)

	def test_an_operation_level_failure_exits_one(self) -> None:
		violation = runtime_reports.Violation("ServerError", "Server error", "critical", 1, ("GET /a",))

		self.assertEqual(exit_code(self.result(violations=(violation,))), 1)

	def test_an_execution_error_exits_two(self) -> None:
		self.assertEqual(exit_code(self.result(errors=("boom",))), 2)

	def test_an_unexpected_exit_exits_two(self) -> None:
		self.assertEqual(exit_code(self.result(exit_code=130)), 2)


class HelperTest(unittest.TestCase):
	def test_the_servers_of_the_specification_are_replaced(self) -> None:
		with tempfile.TemporaryDirectory(prefix="fac-runtime-prepare-") as directory:
			document = {
				"openapi": "3.1.0",
				"servers": [{"url": "https://production"}],
				"paths": {},
			}

			path = prepare_specification(document, "http://127.0.0.1:8010", Path(directory))

			prepared = json.loads(path.read_text(encoding="utf-8"))
			self.assertEqual(prepared["servers"], [{"url": "http://127.0.0.1:8010"}])
			self.assertEqual(document["servers"], [{"url": "https://production"}])

	def test_a_specification_copy_that_cannot_be_written_is_reported(self) -> None:
		with (
			tempfile.TemporaryDirectory(prefix="fac-runtime-prepare-") as directory,
			mock.patch.object(Path, "write_text", side_effect=OSError("disk full")),
		):
			with self.assertRaises(Exception) as raised:
				prepare_specification({"openapi": "3.1.0", "paths": {}}, "http://x.test", Path(directory))

		self.assertIn("Cannot write the specification copy", str(raised.exception))

	def test_the_reproduction_command_drops_the_configuration_and_the_secrets(self) -> None:
		plan = mock.MagicMock()
		plan.specification = "apps/demo/openapi.json"
		plan.specification_file = Path("/tmp/spec.json")
		arguments = [
			"schemathesis",
			"--config-file",
			"/tmp/schemathesis.toml",
			"run",
			"/tmp/spec.json",
			"--report",
			"json",
			"--report-json-path",
			"/tmp/report.json",
			"--url",
			"http://127.0.0.1:8010",
			"--header",
			f"session={SESSION}",
		]

		command = reproduction(plan, arguments, (SESSION,), {"seed": 7})

		self.assertIn("schemathesis run apps/demo/openapi.json", command)
		self.assertIn("--seed 7", command)
		self.assertNotIn("--config-file", command)
		self.assertNotIn("schemathesis.toml", command)
		self.assertNotIn("--report", command)
		self.assertNotIn(SESSION, command)

	def test_the_reproduction_command_names_a_generated_specification(self) -> None:
		plan = mock.MagicMock()
		plan.specification = ""
		plan.specification_file = Path("/tmp/spec.json")

		command = reproduction(plan, ["schemathesis", "run", "/tmp/spec.json"], (), {"seed": 7})

		self.assertIn("<generated openapi.json>", command)
		self.assertIn("--seed 7", command)

	def test_a_relative_report_directory_is_taken_from_the_working_directory(self) -> None:
		with tempfile.TemporaryDirectory(prefix="fac-runtime-reports-") as directory:
			with mock.patch.object(Path, "cwd", return_value=Path(directory)):
				written = write_reports(ExitCodeTest.result(app="demo"), "reports")

			self.assertEqual(written[0].parent, (Path(directory) / "reports").resolve())
			self.assertTrue(written[0].is_file())
			self.assertTrue(written[1].is_file())

	def test_no_report_is_written_without_a_directory(self) -> None:
		self.assertEqual(write_reports(ExitCodeTest.result(), None), [])

	def test_a_specification_without_operations_is_rejected(self) -> None:
		with self.assertRaises(Exception) as raised:
			selected_operations({"openapi": "3.1.0", "paths": {}}, ())

		self.assertIn("documents no operation", str(raised.exception))


if __name__ == "__main__":
	unittest.main()
