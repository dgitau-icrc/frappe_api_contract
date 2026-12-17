from __future__ import annotations

import os
import unittest
from dataclasses import dataclass
from unittest import mock

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.tests.support import install_frappe_stub
from frappe_api_contract.utils import auth
from frappe_api_contract.utils.console import Console
from frappe_api_contract.utils.http import Response
from frappe_api_contract.utils.site_url import Target

install_frappe_stub()

SITE = "dev.localhost"
USER = "user@example.com"
PASSWORD = "s3cret-password"
SESSION = "abc123sessioncookie"
CSRF = "csrf-token-value"
TOKEN_KEY = "abcdef123456"
TOKEN_SECRET = "secret987654"
TOKEN = f"token {TOKEN_KEY}:{TOKEN_SECRET}"
TARGET = Target(url="http://127.0.0.1:8010", site=SITE, port=8010, origin="discovered")


@dataclass
class Call:
	method: str
	url: str
	headers: dict[str, str]
	data: bytes | None


class Transport:
	"""A recorder that answers each request in order, like the site would."""

	def __init__(self, *responses) -> None:
		self.calls: list[Call] = []
		self.responses = list(responses)

	def __call__(self, method, url, *, headers=None, data=None, timeout=None):
		self.calls.append(Call(method, url, dict(headers or {}), data))
		if not self.responses:
			raise AssertionError(f"unexpected request: {method} {url}")
		response = self.responses.pop(0)
		if isinstance(response, Exception):
			raise response
		return response

	def urls(self) -> list[str]:
		return [call.url for call in self.calls]


def login(sid: str = SESSION, status: int = 200, message: str = "Logged In") -> Response:
	headers = {"set-cookie": (f"sid={sid}; Path=/; HttpOnly",)} if sid else {}
	return Response(status, headers, '{"message": "%s"}' % message)


def user(name: str = USER) -> Response:
	return Response(200, {"content-type": ("application/json",)}, '{"message": "%s"}' % name)


def desk(token: str = CSRF) -> Response:
	return Response(200, {"content-type": ("text/html",)}, f'<script>frappe.csrf_token = "{token}";</script>')


def transport(*responses) -> tuple[Transport, mock.MagicMock]:
	recorder = Transport(*responses)
	patcher = mock.patch.object(auth.http, "request", recorder)
	patcher.start()
	return recorder, patcher


class GuestTest(unittest.TestCase):
	def test_guest_sends_nothing(self) -> None:
		recorder, patcher = transport()
		self.addCleanup(patcher.stop)

		context = auth.authenticate(auth.GUEST, TARGET)

		self.assertEqual(context, auth.AuthContext(mode=auth.GUEST, user=auth.GUEST_USER))
		self.assertEqual(recorder.calls, [])
		self.assertEqual(context.secrets, ())

	def test_an_unknown_mode_is_rejected(self) -> None:
		with self.assertRaises(ContractError) as raised:
			auth.authenticate("magic", TARGET)

		self.assertIn("Unknown authentication mode", str(raised.exception))


class TokenTest(unittest.TestCase):
	def test_the_api_key_and_secret_become_one_header(self) -> None:
		with mock.patch.dict(
			os.environ, {"FRAPPE_API_KEY": "abcdef123456", "FRAPPE_API_SECRET": "secret987654"}
		):
			context = auth.authenticate(auth.TOKEN, TARGET)

		self.assertEqual(context.mode, auth.TOKEN)
		self.assertEqual(context.headers, {"Authorization": TOKEN})
		self.assertIn("secret987654", context.secrets)
		self.assertIn(TOKEN, context.secrets)
		self.assertIsNone(context.logout_request)

	def test_explicit_credentials_win_over_the_environment(self) -> None:
		with mock.patch.dict(os.environ, {"FRAPPE_API_KEY": "env-key", "FRAPPE_API_SECRET": "env-secret"}):
			context = auth.authenticate(auth.TOKEN, TARGET, api_key="cli-key", api_secret="cli-secret")

		self.assertEqual(context.headers["Authorization"], "token cli-key:cli-secret")

	def test_a_missing_api_key_is_reported(self) -> None:
		with mock.patch.dict(os.environ, {"FRAPPE_API_SECRET": "secret"}, clear=True):
			with self.assertRaises(ContractError) as raised:
				auth.authenticate(auth.TOKEN, TARGET)

		message = str(raised.exception)
		self.assertIn("--api-key", message)
		self.assertIn("FRAPPE_API_KEY", message)

	def test_a_missing_api_secret_is_reported(self) -> None:
		with mock.patch.dict(os.environ, {"FRAPPE_API_KEY": "key"}, clear=True):
			with self.assertRaises(ContractError) as raised:
				auth.authenticate(auth.TOKEN, TARGET)

		message = str(raised.exception)
		self.assertIn("--api-secret", message)
		self.assertIn("FRAPPE_API_SECRET", message)

	def test_the_token_is_never_logged(self) -> None:
		console = mock.MagicMock()
		with mock.patch.dict(
			os.environ, {"FRAPPE_API_KEY": "abcdef123456", "FRAPPE_API_SECRET": "secret987654"}
		):
			auth.authenticate(auth.TOKEN, TARGET, console=console)

		rendered = str(console.detail.call_args_list)
		self.assertNotIn("secret987654", rendered)
		self.assertNotIn("abcdef123456", rendered)


class CustomTest(unittest.TestCase):
	def test_several_custom_headers_are_supported(self) -> None:
		context = auth.authenticate(
			auth.CUSTOM,
			TARGET,
			headers=("X-Api-Key: key-value", "X-Client: contract-tests"),
		)

		self.assertEqual(context.headers, {"X-Api-Key": "key-value", "X-Client": "contract-tests"})
		self.assertEqual(set(context.secrets), {"key-value", "contract-tests"})

	def test_a_custom_header_reads_its_value_from_the_environment(self) -> None:
		with mock.patch.dict(os.environ, {"MY_TOKEN": "env-token-value"}):
			context = auth.authenticate(auth.CUSTOM, TARGET, headers=("Authorization: token ${MY_TOKEN}",))

		self.assertEqual(context.headers["Authorization"], "token env-token-value")
		self.assertIn("token env-token-value", context.secrets)

	def test_an_unset_variable_is_reported_by_name(self) -> None:
		with mock.patch.dict(os.environ, {}, clear=True):
			with self.assertRaises(ContractError) as raised:
				auth.authenticate(auth.CUSTOM, TARGET, headers=("Authorization: ${MISSING}",))

		self.assertIn("MISSING", str(raised.exception))

	def test_a_custom_header_needs_a_value(self) -> None:
		for value in ("Authorization", "Authorization:", ": value"):
			with self.subTest(value=value), self.assertRaises(ContractError) as raised:
				auth.custom_headers((value,))

			self.assertIn("Name: value", str(raised.exception))

	def test_custom_mode_needs_at_least_one_header(self) -> None:
		with self.assertRaises(ContractError) as raised:
			auth.authenticate(auth.CUSTOM, TARGET)

		self.assertIn("--auth-header", str(raised.exception))

	def test_a_placeholder_without_braces_is_left_alone(self) -> None:
		self.assertEqual(auth.expand_environment("token $VALUE"), "token $VALUE")


class PasswordTest(unittest.TestCase):
	def password(self, *responses, **options) -> tuple[auth.AuthContext, Transport]:
		recorder, patcher = transport(*responses)
		self.addCleanup(patcher.stop)
		context = auth.authenticate(
			auth.PASSWORD,
			TARGET,
			username=options.get("username", USER),
			password=options.get("password", PASSWORD),
			console=options.get("console"),
		)
		return context, recorder

	def test_a_successful_login_keeps_the_session_in_memory(self) -> None:
		context, recorder = self.password(login(), user(), desk())

		self.assertEqual(context.mode, auth.PASSWORD)
		self.assertEqual(context.user, USER)
		self.assertEqual(context.headers["Cookie"], f"sid={SESSION}")
		self.assertEqual(context.headers["X-Frappe-CSRF-Token"], CSRF)
		self.assertEqual(context.headers["X-Frappe-Site-Name"], SITE)
		self.assertEqual(
			recorder.urls(),
			[
				"http://127.0.0.1:8010/api/method/login",
				"http://127.0.0.1:8010/api/method/frappe.auth.get_logged_user",
				"http://127.0.0.1:8010/app",
			],
		)

	def test_the_login_posts_the_username_and_password(self) -> None:
		_, recorder = self.password(login(), user(), desk())

		call = recorder.calls[0]
		self.assertEqual(call.method, "POST")
		self.assertEqual(call.headers["Content-Type"], "application/x-www-form-urlencoded")
		self.assertEqual(call.headers["X-Frappe-Site-Name"], SITE)
		self.assertIn(b"usr=user%40example.com", call.data)
		self.assertIn(b"pwd=s3cret-password", call.data)

	def test_the_session_cookie_and_csrf_token_are_secret(self) -> None:
		context, _ = self.password(login(), user(), desk())

		self.assertIn(PASSWORD, context.secrets)
		self.assertIn(SESSION, context.secrets)
		self.assertIn(CSRF, context.secrets)
		self.assertNotIn(SITE, context.secrets)

	def test_the_credentials_come_from_the_environment(self) -> None:
		recorder, patcher = transport(login(), user(), desk())
		self.addCleanup(patcher.stop)

		with mock.patch.dict(os.environ, {"FRAPPE_USERNAME": USER, "FRAPPE_PASSWORD": PASSWORD}):
			context = auth.authenticate(auth.PASSWORD, TARGET)

		self.assertEqual(context.user, USER)
		self.assertIn(b"pwd=s3cret-password", recorder.calls[0].data)

	def test_invalid_credentials_are_reported_without_the_password(self) -> None:
		recorder, patcher = transport(login(sid="", status=401, message="Invalid login credentials"))
		self.addCleanup(patcher.stop)

		with self.assertRaises(ContractError) as raised:
			auth.authenticate(auth.PASSWORD, TARGET, username=USER, password=PASSWORD)

		message = str(raised.exception)
		self.assertIn("Frappe login failed", message)
		self.assertIn("Invalid login credentials", message)
		self.assertIn(USER, message)
		self.assertNotIn(PASSWORD, message)
		self.assertEqual(len(recorder.calls), 1)

	def test_a_login_without_a_session_cookie_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			self.password(login(sid=""), user(), desk())

		self.assertIn("Frappe login failed", str(raised.exception))

	def test_a_login_message_that_is_not_json_is_used_as_is(self) -> None:
		response = Response(401, {}, "Session expired\nsecond line")

		self.assertEqual(auth.login_message(response), "Session expired")

	def test_a_login_without_a_body_says_no_detail(self) -> None:
		self.assertEqual(auth.login_message(Response(401, {}, "")), "no detail")

	def test_the_session_is_verified_as_the_logged_user(self) -> None:
		_, recorder = self.password(login(), user("Administrator"), desk())

		self.assertEqual(recorder.calls[1].method, "GET")
		self.assertEqual(
			recorder.calls[1].url, "http://127.0.0.1:8010/api/method/frappe.auth.get_logged_user"
		)
		self.assertEqual(recorder.calls[1].headers["Cookie"], f"sid={SESSION}")

	def test_a_guest_session_after_login_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			self.password(login(), user("Guest"), desk())

		self.assertIn("not authenticated", str(raised.exception))

	def test_an_empty_logged_user_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			self.password(login(), user(""), desk())

		self.assertIn("not authenticated", str(raised.exception))

	def test_a_failed_verification_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			self.password(login(), Response(500), desk())

		self.assertIn("Cannot verify the Frappe session", str(raised.exception))

	def test_the_session_is_ended_when_verification_fails(self) -> None:
		recorder, patcher = transport(login(), Response(500), Response(200))
		self.addCleanup(patcher.stop)

		with self.assertRaises(ContractError):
			auth.authenticate(auth.PASSWORD, TARGET, username=USER, password=PASSWORD)

		self.assertEqual(recorder.urls()[-1], "http://127.0.0.1:8010/api/method/logout")

	def test_a_failed_cleanup_logout_keeps_the_original_error(self) -> None:
		recorder, patcher = transport(login(), Response(500), Response(500))
		self.addCleanup(patcher.stop)

		with self.assertRaises(ContractError) as raised:
			auth.authenticate(auth.PASSWORD, TARGET, username=USER, password=PASSWORD)

		self.assertIn("Cannot verify the Frappe session", str(raised.exception))
		self.assertEqual(recorder.urls()[-1], "http://127.0.0.1:8010/api/method/logout")

	def test_the_session_is_ended_when_the_csrf_token_is_missing(self) -> None:
		recorder, patcher = transport(login(), user(), Response(404), Response(404), Response(200))
		self.addCleanup(patcher.stop)

		with self.assertRaises(ContractError) as raised:
			auth.authenticate(auth.PASSWORD, TARGET, username=USER, password=PASSWORD)

		self.assertIn("no CSRF token", str(raised.exception))
		self.assertEqual(recorder.urls()[-1], "http://127.0.0.1:8010/api/method/logout")

	def test_the_csrf_token_falls_back_to_the_home_page(self) -> None:
		context, recorder = self.password(login(), user(), Response(404), desk())

		self.assertEqual(context.headers["X-Frappe-CSRF-Token"], CSRF)
		self.assertEqual(recorder.urls()[-1], "http://127.0.0.1:8010/")

	def test_a_session_without_a_csrf_token_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			self.password(login(), user(), desk(token=""), desk(token=""), Response(200))

		self.assertIn("no CSRF token", str(raised.exception))
		self.assertIn("--auth token", str(raised.exception))

	def test_a_malformed_session_cookie_is_ignored(self) -> None:
		response = Response(200, {"set-cookie": ("not a cookie", "sid=good; Path=/")})

		self.assertEqual(auth.session_id(response), "good")

	def test_a_missing_username_is_reported(self) -> None:
		with mock.patch.dict(os.environ, {"FRAPPE_PASSWORD": PASSWORD}, clear=True):
			with self.assertRaises(ContractError) as raised:
				auth.authenticate(auth.PASSWORD, TARGET)

		self.assertIn("FRAPPE_USERNAME", str(raised.exception))

	def test_a_missing_password_is_reported(self) -> None:
		with mock.patch.dict(os.environ, {"FRAPPE_USERNAME": USER}, clear=True):
			with self.assertRaises(ContractError) as raised:
				auth.authenticate(auth.PASSWORD, TARGET)

		self.assertIn("FRAPPE_PASSWORD", str(raised.exception))

	def test_the_credentials_are_never_logged(self) -> None:
		console = mock.MagicMock()
		self.password(login(), user(), desk(), console=console)

		rendered = str(console.detail.call_args_list)
		self.assertIn(USER, rendered)
		self.assertNotIn(PASSWORD, rendered)
		self.assertNotIn(SESSION, rendered)
		self.assertNotIn(CSRF, rendered)


class LogoutTest(unittest.TestCase):
	def context(self) -> auth.AuthContext:
		return auth.AuthContext(
			mode=auth.PASSWORD,
			user=USER,
			headers={"Cookie": f"sid={SESSION}", "X-Frappe-CSRF-Token": CSRF},
			secrets=(PASSWORD, SESSION, CSRF),
			logout_request=auth.LogoutRequest(
				url="http://127.0.0.1:8010/api/method/logout",
				headers={"Cookie": f"sid={SESSION}", "X-Frappe-CSRF-Token": CSRF},
			),
		)

	def test_logout_posts_with_the_session(self) -> None:
		recorder, patcher = transport(Response(200))
		self.addCleanup(patcher.stop)

		self.context().logout()

		self.assertEqual(recorder.calls[0].method, "POST")
		self.assertEqual(recorder.calls[0].url, "http://127.0.0.1:8010/api/method/logout")
		self.assertEqual(recorder.calls[0].headers["Cookie"], f"sid={SESSION}")

	def test_a_failed_logout_is_reported(self) -> None:
		_recorder, patcher = transport(Response(500))
		self.addCleanup(patcher.stop)

		with self.assertRaises(ContractError) as raised:
			self.context().logout()

		self.assertIn("Frappe logout failed", str(raised.exception))

	def test_a_mode_without_a_session_does_not_log_out(self) -> None:
		recorder, patcher = transport()
		self.addCleanup(patcher.stop)

		auth.AuthContext(mode=auth.GUEST).logout()

		self.assertEqual(recorder.calls, [])


class CredentialTest(unittest.TestCase):
	def test_password_credentials_prefer_the_options(self) -> None:
		credentials = auth.resolve_credentials(auth.PASSWORD, username="cli-user", password="cli-password")

		self.assertEqual(credentials.username, "cli-user")
		self.assertEqual(credentials.password, "cli-password")

	def test_other_modes_need_no_credentials(self) -> None:
		self.assertEqual(auth.resolve_credentials(auth.GUEST), auth.Credentials())


class ModeTest(unittest.TestCase):
	def test_no_credentials_select_guest(self) -> None:
		self.assertEqual(auth.resolve_mode(None), auth.GUEST)

	def test_a_username_and_password_select_password(self) -> None:
		self.assertEqual(auth.resolve_mode(None, username=USER, password=PASSWORD), auth.PASSWORD)

	def test_a_username_alone_still_selects_password(self) -> None:
		self.assertEqual(auth.resolve_mode(None, username=USER), auth.PASSWORD)

	def test_api_credentials_select_token(self) -> None:
		self.assertEqual(auth.resolve_mode(None, api_key=TOKEN_KEY, api_secret=TOKEN_SECRET), auth.TOKEN)

	def test_custom_headers_select_custom(self) -> None:
		self.assertEqual(auth.resolve_mode(None, headers=("X-A: b",)), auth.CUSTOM)

	def test_an_explicit_mode_is_kept(self) -> None:
		self.assertEqual(auth.resolve_mode(auth.GUEST), auth.GUEST)
		self.assertEqual(auth.resolve_mode(auth.PASSWORD, username=USER, password=PASSWORD), auth.PASSWORD)

	def test_mixed_credentials_need_an_explicit_mode(self) -> None:
		with self.assertRaises(ContractError) as raised:
			auth.resolve_mode(None, username=USER, api_key=TOKEN_KEY)

		message = str(raised.exception)
		self.assertIn("more than one authentication mode", message)
		self.assertIn("--auth", message)

	def test_credentials_that_contradict_the_mode_are_rejected(self) -> None:
		for mode, options, expected in (
			(auth.GUEST, {"username": USER}, "instead of --auth guest"),
			(auth.TOKEN, {"username": USER}, "need --auth password"),
			(auth.PASSWORD, {"api_key": TOKEN_KEY}, "need --auth token"),
			(auth.CUSTOM, {"username": USER}, "need --auth password"),
		):
			with self.subTest(mode=mode), self.assertRaises(ContractError) as raised:
				auth.resolve_mode(mode, **options)

			self.assertIn(expected, str(raised.exception))

	def test_a_password_is_required_with_a_username(self) -> None:
		with self.assertRaises(ContractError) as raised:
			auth.validate(auth.PASSWORD, username=USER)

		message = str(raised.exception)
		self.assertIn("--password", message)
		self.assertIn("FRAPPE_PASSWORD", message)

	def test_a_username_is_required_with_a_password(self) -> None:
		with self.assertRaises(ContractError) as raised:
			auth.validate(auth.PASSWORD, password=PASSWORD)

		self.assertIn("FRAPPE_USERNAME", str(raised.exception))

	def test_an_api_secret_is_required_with_a_key(self) -> None:
		with self.assertRaises(ContractError) as raised:
			auth.validate(auth.TOKEN, api_key=TOKEN_KEY)

		self.assertIn("FRAPPE_API_SECRET", str(raised.exception))

	def test_an_api_key_is_required_with_a_secret(self) -> None:
		with self.assertRaises(ContractError) as raised:
			auth.validate(auth.TOKEN, api_secret=TOKEN_SECRET)

		self.assertIn("FRAPPE_API_KEY", str(raised.exception))

	def test_complete_credentials_pass_validation(self) -> None:
		auth.validate(auth.PASSWORD, username=USER, password=PASSWORD)
		auth.validate(auth.TOKEN, api_key=TOKEN_KEY, api_secret=TOKEN_SECRET)
		auth.validate(auth.CUSTOM, headers=("X-A: b",))
		auth.validate(auth.GUEST)


if __name__ == "__main__":
	unittest.main()
