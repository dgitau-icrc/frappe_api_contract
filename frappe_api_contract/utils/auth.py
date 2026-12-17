"""Frappe authentication for the runtime contract tests.

Four modes: guest (no credentials), password (a real Frappe session), token (an API key and
secret) and custom (arbitrary headers). Password mode performs the same exchange a browser
does: ``POST /api/method/login``, keep the ``sid`` cookie, read the CSRF token the desk page
publishes, verify the session with ``frappe.auth.get_logged_user``, and log out afterwards.
The session cookies stay in memory: they are never written to disk or to a report.

Credentials come from the environment by default, so they stay out of the shell history:

* ``FRAPPE_USERNAME`` and ``FRAPPE_PASSWORD`` for password mode;
* ``FRAPPE_API_KEY`` and ``FRAPPE_API_SECRET`` for token mode;
* ``${NAME}`` placeholders in a ``--auth-header`` value for custom mode.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from urllib.parse import urlencode

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.utils import http
from frappe_api_contract.utils.console import Console
from frappe_api_contract.utils.site_url import SITE_ROUTING_HEADER, Target

GUEST = "guest"
PASSWORD = "password"
TOKEN = "token"
CUSTOM = "custom"
AUTH_MODES = (GUEST, PASSWORD, TOKEN, CUSTOM)
DEFAULT_AUTH_MODE = GUEST

USERNAME_ENV = "FRAPPE_USERNAME"
PASSWORD_ENV = "FRAPPE_PASSWORD"
API_KEY_ENV = "FRAPPE_API_KEY"
API_SECRET_ENV = "FRAPPE_API_SECRET"

LOGIN_PATH = "/api/method/login"
LOGOUT_PATH = "/api/method/logout"
LOGGED_USER_PATH = "/api/method/frappe.auth.get_logged_user"
DESK_PATH = "/app"
HOME_PATH = "/"
COOKIE_HEADER = "Cookie"
CSRF_HEADER = "X-Frappe-CSRF-Token"
SESSION_COOKIE = "sid"
GUEST_USER = "Guest"
MINIMUM_SECRET_LENGTH = 4

# The desk page publishes the session token as ``frappe.csrf_token = "<token>";``.
CSRF_PATTERN = re.compile(r"""frappe\.csrf_token\s*=\s*["']([^"']+)["']""")
ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


@dataclass(frozen=True)
class Credentials:
	"""What the selected mode needs, resolved from the options or the environment."""

	username: str = ""
	password: str = ""
	api_key: str = ""
	api_secret: str = ""


@dataclass(frozen=True)
class LogoutRequest:
	"""How to end a password-authenticated session, used even when the run fails."""

	url: str
	headers: dict[str, str]

	def send(self) -> None:
		response = http.request("POST", self.url, headers=self.headers, data=b"")
		if response.status >= 400:
			raise ContractError(f"Frappe logout failed with HTTP {response.status}.")


@dataclass(frozen=True)
class AuthContext:
	"""The headers Schemathesis must send, the logged-in user, and what to redact."""

	mode: str
	user: str = ""
	headers: dict[str, str] = field(default_factory=dict)
	secrets: tuple[str, ...] = ()
	logout_request: LogoutRequest | None = None

	def logout(self) -> None:
		"""End the session; a caller that ignores failures keeps its own outcome."""
		if self.logout_request is not None:
			self.logout_request.send()


def authenticate(
	mode: str,
	target: Target,
	*,
	username: str | None = None,
	password: str | None = None,
	api_key: str | None = None,
	api_secret: str | None = None,
	headers: tuple[str, ...] = (),
	console: Console | None = None,
) -> AuthContext:
	"""Build the authentication context of the selected mode."""
	if mode == GUEST:
		_log(console, "Guest authentication: no credentials and no login request.")
		return AuthContext(mode=GUEST, user=GUEST_USER)

	if mode == TOKEN:
		return token_context(resolve_credentials(TOKEN, api_key=api_key, api_secret=api_secret), console)

	if mode == CUSTOM:
		return custom_context(headers, console)

	if mode == PASSWORD:
		credentials = resolve_credentials(PASSWORD, username=username, password=password)
		return password_context(target, credentials, console)

	raise ContractError(f"Unknown authentication mode: {mode}. Choose one of {', '.join(AUTH_MODES)}.")


MODE_OPTIONS = {
	PASSWORD: "--username/--password",
	TOKEN: "--api-key/--api-secret",
	CUSTOM: "--auth-header",
}


def resolve_mode(
	mode: str | None,
	*,
	username: str | None = None,
	password: str | None = None,
	api_key: str | None = None,
	api_secret: str | None = None,
	headers: tuple[str, ...] = (),
) -> str:
	"""The mode to use: the explicit one, or the one the given credentials select.

	Passing only credentials is the normal case — ``--username``/``--password`` select
	password authentication, ``--api-key``/``--api-secret`` select token authentication and
	``--auth-header`` selects custom. Mixing credentials from two modes without ``--auth`` is
	rejected rather than guessed, and credentials that contradict an explicit mode are
	rejected rather than silently ignored.
	"""
	implied = {
		PASSWORD: bool(username or password),
		TOKEN: bool(api_key or api_secret),
		CUSTOM: bool(headers),
	}
	selected = [name for name, given in implied.items() if given]

	if mode is None:
		if len(selected) > 1:
			raise ContractError(
				"The credentials select more than one authentication mode "
				f"({', '.join(selected)}); pass --auth explicitly."
			)
		return selected[0] if selected else GUEST

	mismatched = [name for name in selected if name != mode]
	if mismatched:
		used = ", ".join(MODE_OPTIONS[name] for name in mismatched)
		if mode == GUEST:
			raise ContractError(
				f"{used} select --auth {mismatched[0]}; pass --auth {mismatched[0]} "
				"(or omit --auth) instead of --auth guest."
			)
		raise ContractError(f"{used} need --auth {mismatched[0]}, not --auth {mode}.")

	return mode


def validate(
	mode: str,
	*,
	username: str | None = None,
	password: str | None = None,
	api_key: str | None = None,
	api_secret: str | None = None,
	headers: tuple[str, ...] = (),
) -> None:
	"""Check the credentials of the selected mode before any request is made."""
	if mode == PASSWORD:
		resolve_credentials(PASSWORD, username=username, password=password)
	elif mode == TOKEN:
		resolve_credentials(TOKEN, api_key=api_key, api_secret=api_secret)
	elif mode == CUSTOM:
		custom_headers(headers)


def resolve_credentials(
	mode: str,
	*,
	username: str | None = None,
	password: str | None = None,
	api_key: str | None = None,
	api_secret: str | None = None,
) -> Credentials:
	"""Resolve credentials from the options, then the environment, and prove they are there."""
	if mode == PASSWORD:
		return Credentials(
			username=_required(username, USERNAME_ENV, "--username"),
			password=_required(password, PASSWORD_ENV, "--password"),
		)
	if mode == TOKEN:
		return Credentials(
			api_key=_required(api_key, API_KEY_ENV, "--api-key"),
			api_secret=_required(api_secret, API_SECRET_ENV, "--api-secret"),
		)

	return Credentials()


def token_context(credentials: Credentials, console: Console | None) -> AuthContext:
	"""``Authorization: token <api_key>:<api_secret>``, as Frappe documents API keys."""
	authorization = f"token {credentials.api_key}:{credentials.api_secret}"
	_log(console, "Frappe API key authentication: one Authorization header is sent.")
	return AuthContext(
		mode=TOKEN,
		headers={"Authorization": authorization},
		secrets=_secrets((authorization, credentials.api_key, credentials.api_secret)),
	)


def custom_context(values: tuple[str, ...], console: Console | None) -> AuthContext:
	"""The custom headers, with ``${NAME}`` placeholders resolved from the environment."""
	headers = custom_headers(values)
	_log(console, f"Custom authentication: {len(headers)} header(s) are sent.")
	return AuthContext(mode=CUSTOM, headers=headers, secrets=_secrets(headers.values()))


def custom_headers(values: tuple[str, ...]) -> dict[str, str]:
	"""Parse repeated ``Name: value`` headers and expand their environment placeholders."""
	if not values:
		raise ContractError(
			"--auth custom needs at least one --auth-header 'Name: value', for example "
			"--auth-header 'Authorization: token ${FRAPPE_API_KEY}:${FRAPPE_API_SECRET}'."
		)

	headers: dict[str, str] = {}
	for value in values:
		name, separator, raw = value.partition(":")
		if not separator or not name.strip() or not raw.strip():
			raise ContractError(
				"--auth-header must be one header written as 'Name: value', for example "
				"'Authorization: token <token>'."
			)
		headers[name.strip()] = expand_environment(raw.strip())

	return headers


def expand_environment(value: str) -> str:
	"""Replace ``${NAME}`` with the environment variable, refusing to continue without it."""
	missing: set[str] = set()

	def replace(match: re.Match[str]) -> str:
		name = match.group(1)
		resolved = os.environ.get(name)
		if resolved is None:
			missing.add(name)
			return ""
		return resolved

	expanded = ENV_PATTERN.sub(replace, value)
	if missing:
		names = ", ".join(sorted(missing))
		raise ContractError(f"--auth-header references environment variable(s) that are not set: {names}.")

	return expanded


def password_context(target: Target, credentials: Credentials, console: Console | None) -> AuthContext:
	"""Log in, keep the session in memory, read the CSRF token, and verify the session."""
	login = http.request(
		"POST",
		target.url + LOGIN_PATH,
		headers={
			**target.headers,
			"Content-Type": "application/x-www-form-urlencoded",
			"Accept": "application/json",
		},
		data=urlencode({"usr": credentials.username, "pwd": credentials.password}).encode(),
	)
	session = session_id(login)
	if login.status >= 400 or not session:
		raise ContractError(
			f"Frappe login failed for '{credentials.username}' (HTTP {login.status}): "
			f"{login_message(login)}. Check {USERNAME_ENV}/{PASSWORD_ENV} "
			"(or --username/--password); the site must allow password logins."
		)

	headers = {**target.headers, COOKIE_HEADER: f"{SESSION_COOKIE}={session}"}
	try:
		user = logged_user(target, headers)
		csrf = csrf_token(target, headers)
	except ContractError:
		end_session(target, headers)
		raise

	headers[CSRF_HEADER] = csrf
	_log(console, f"Frappe password authentication: logged in as {user}.")

	return AuthContext(
		mode=PASSWORD,
		user=user,
		headers=headers,
		secrets=_secrets((credentials.password, session, headers[CSRF_HEADER])),
		logout_request=LogoutRequest(url=target.url + LOGOUT_PATH, headers=dict(headers)),
	)


def end_session(target: Target, headers: dict[str, str]) -> None:
	"""Best-effort logout of a session that could not be completed."""
	try:
		LogoutRequest(url=target.url + LOGOUT_PATH, headers=dict(headers)).send()
	except ContractError:
		pass


def logged_user(target: Target, headers: dict[str, str]) -> str:
	"""Frappe's own answer to who the session belongs to, which proves the login worked."""
	response = http.request(
		"GET",
		target.url + LOGGED_USER_PATH,
		headers={**headers, "Accept": "application/json"},
	)
	if response.status >= 400:
		raise ContractError(
			f"Cannot verify the Frappe session: {LOGGED_USER_PATH} answered HTTP {response.status}. "
			"Check that the site is reachable and that it runs Frappe."
		)

	user = str(response.json().get("message") or "").strip()
	if not user or user == GUEST_USER:
		raise ContractError(
			"Frappe accepted the login but the session is not authenticated "
			f"({LOGGED_USER_PATH} returned {user or 'nothing'}). Check the user's permissions "
			"and whether the site disables password logins."
		)

	return user


def csrf_token(target: Target, headers: dict[str, str]) -> str:
	"""The CSRF token the desk page publishes for this session, as a browser reads it."""
	for path in (DESK_PATH, HOME_PATH):
		response = http.request("GET", target.url + path, headers={**headers, "Accept": "text/html"})
		if response.status >= 400:
			continue
		if match := CSRF_PATTERN.search(response.text):
			return match.group(1)

	raise ContractError(
		"Frappe logged the user in but no CSRF token could be read from the desk page "
		f"({DESK_PATH}). Password authentication needs the desk to boot; use --auth token "
		"with FRAPPE_API_KEY/FRAPPE_API_SECRET when the desk is not available."
	)


def session_id(response: http.Response) -> str:
	"""The ``sid`` cookie of a login response, or an empty string."""
	for header in response.headers_named("set-cookie"):
		cookie = SimpleCookie()
		try:
			cookie.load(header)
		except Exception:
			continue
		if SESSION_COOKIE in cookie:
			return cookie[SESSION_COOKIE].value

	return ""


def login_message(response: http.Response) -> str:
	"""Frappe's login error message, without ever quoting a credential."""
	message: object = None
	try:
		message = response.json().get("message")
	except ContractError:
		message = None
	if message:
		return str(message)

	lines = [line for line in (response.text or "").splitlines() if line.strip()]
	return lines[0][:200] if lines else "no detail"


def _required(value: str | None, environment: str, option: str) -> str:
	resolved = (value or os.environ.get(environment) or "").strip()
	if not resolved:
		raise ContractError(
			f"{option} is required: pass {option} or set {environment}. "
			"Prefer the environment variable, which stays out of the shell history."
		)

	return resolved


def _secrets(values) -> tuple[str, ...]:
	"""Values to redact: long enough to be a credential rather than a common word."""
	found = {str(value) for value in values if value and len(str(value)) >= MINIMUM_SECRET_LENGTH}
	return tuple(sorted(found, key=len, reverse=True))


def _log(console: Console | None, message: str) -> None:
	if console is not None:
		console.detail(message)
