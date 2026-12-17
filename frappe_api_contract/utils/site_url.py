"""Where a runtime contract test points: a bench web server, or an explicit URL.

Only the development web server is ever considered. The Procfile the bench generates is
read first, then ``webserver_port`` from ``common_site_config.json`` (the value bench writes
into that Procfile), then the port ``bench serve`` uses by default. ``nginx_port`` is the
production proxy and is deliberately never read.

The local address is always ``http://127.0.0.1:<port>``; the Frappe site travels in the
``X-Frappe-Site-Name`` header, which ``frappe.app`` consults before the Host header, so a
multi-site bench and a site name that local DNS cannot resolve both work.
"""

from __future__ import annotations

import json
import re
import socket
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import frappe.utils

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.utils import http
from frappe_api_contract.utils.console import Console

SITE_ROUTING_HEADER = "X-Frappe-Site-Name"
DEFAULT_WEB_PORT = 8000
PROCFILE_NAMES = ("Procfile", "Procfile.dev")
COMMON_CONFIG = "common_site_config.json"
WEB_PROCESS = "web"
WEBSERVER_PORT_KEY = "webserver_port"
CONNECT_PATH = "/api/method/ping"
CONNECT_TIMEOUT = 5.0
SITE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

# ``--port 8010``, ``--port=8010``, ``-p 8010`` and gunicorn's ``--bind 127.0.0.1:8010``.
PORT_PATTERNS = (
	re.compile(r"(?:--port|-p)\s*[= ]\s*(\d{1,5})\b"),
	re.compile(r"--bind\s*[= ]\s*(?:[^:\s]+:)?(\d{1,5})\b"),
)


@dataclass(frozen=True)
class Target:
	"""The URL Schemathesis targets, and the site identity it must carry."""

	url: str
	site: str | None = None
	port: int | None = None
	origin: str = "explicit"
	port_source: str = ""

	@property
	def headers(self) -> dict[str, str]:
		"""The routing header, so the request lands on the selected site."""
		return {SITE_ROUTING_HEADER: self.site} if self.site else {}

	@property
	def description(self) -> str:
		if self.origin == "discovered":
			return f"{self.url} (bench web server: {self.port_source})"
		return self.url


def resolve(site: str | None, url: str | None, console: Console) -> Target:
	"""Resolve the target: an explicit URL wins, otherwise the bench's web server."""
	if url:
		target = Target(url=validate_url(url), site=site, origin="explicit")
		console.detail(f"Target: {target.description}" + (f", site {site}" if site else ""))
		check(target)
		return target

	if not site:  # pragma: no cover - the command refuses this before resolving
		raise ContractError("Pass --site <site> or --url <url>.")

	bench = bench_root()
	validate_site(bench, site)
	port, source = web_port(bench, console)
	target = Target(
		url=f"http://127.0.0.1:{port}",
		site=site,
		port=port,
		origin="discovered",
		port_source=source,
	)
	console.detail(f"Target: {target.description}, site {site}")
	check(target)
	return target


def bench_root() -> Path:
	"""The bench this command runs in, validated before any site is read."""
	bench = Path(frappe.utils.get_bench_path()).resolve()
	if not (bench / "sites").is_dir() or not (bench / "apps").is_dir():
		raise ContractError(
			f"Cannot find the bench: {bench} has no sites/ and apps/ directories. "
			"Run the command from a bench, so the bench context is available."
		)

	return bench


def validate_site(bench: Path, site: str) -> Path:
	"""Prove the site is a Frappe site of this bench before reading anything from it."""
	if not SITE_NAME_PATTERN.match(site):
		raise ContractError(f"--site is not a valid Frappe site name: {site!r}")

	folder = bench / "sites" / site
	if not folder.is_dir():
		raise ContractError(
			f"Site '{site}' does not exist in this bench: {folder} is not a directory. "
			"Create it with `bench new-site`, or pass the site name as it appears under sites/."
		)
	if not (folder / "site_config.json").is_file():
		raise ContractError(
			f"Site '{site}' is not a valid Frappe site: {folder / 'site_config.json'} is missing. "
			"Create the site with `bench new-site`."
		)

	return folder


def web_port(bench: Path, console: Console) -> tuple[int, str]:
	"""The development web server port and where it came from, never the Nginx port."""
	for name in PROCFILE_NAMES:
		path = bench / name
		if not path.is_file():
			continue
		port = procfile_port(path)
		if port is not None:
			console.detail(f"Web port {port} from {name}")
			return port, f"port {port} from {name}"

	port = configured_port(bench)
	if port is not None:
		console.detail(f"Web port {port} from {COMMON_CONFIG} ({WEBSERVER_PORT_KEY})")
		return port, f"port {port} from {COMMON_CONFIG}"

	console.detail(f"No web port configured; using the default {DEFAULT_WEB_PORT}")
	return DEFAULT_WEB_PORT, f"the default port {DEFAULT_WEB_PORT}"


def procfile_port(path: Path) -> int | None:
	"""The explicit port of the web process of a Procfile, when it names one."""
	try:
		lines = path.read_text(encoding="utf-8").splitlines()
	except OSError as exc:
		raise ContractError(f"Cannot read {path}: {exc}") from exc

	for line in lines:
		process, separator, command = line.partition(":")
		if not separator or process.strip() != WEB_PROCESS:
			continue
		for pattern in PORT_PATTERNS:
			if match := pattern.search(command):
				return _port(match.group(1), path)

	return None


def configured_port(bench: Path) -> int | None:
	"""``webserver_port`` of the bench configuration; ``nginx_port`` is never considered."""
	path = bench / "sites" / COMMON_CONFIG
	if not path.is_file():
		return None

	try:
		configuration = json.loads(path.read_text(encoding="utf-8"))
	except (OSError, ValueError) as exc:
		raise ContractError(f"Cannot read {path}: {exc}") from exc
	if not isinstance(configuration, dict):
		raise ContractError(f"{path} is not a JSON object.")

	# Deliberately only webserver_port: nginx_port belongs to the production proxy.
	value = configuration.get(WEBSERVER_PORT_KEY)
	return None if value in (None, "") else _port(str(value), path)


def validate_url(value: str) -> str:
	"""Accept an absolute http(s) URL without credentials, query or fragment."""
	value = value.strip()
	parsed = urlparse(value)
	if parsed.scheme not in {"http", "https"} or not parsed.netloc:
		raise ContractError(
			f"--url must be an absolute http(s) URL, for example https://test.localhost:8000: {value}"
		)
	if parsed.username or parsed.password:
		raise ContractError(
			"--url must not carry credentials: pass --auth, --username/--password or "
			"--api-key/--api-secret instead."
		)
	if parsed.query or parsed.fragment:
		raise ContractError(f"--url must not carry a query or a fragment: {value}")

	return value.rstrip("/")


def check(target: Target, timeout: float = CONNECT_TIMEOUT) -> None:
	"""Prove the web server answers, without scanning for another port.

	A discovered target is checked at the socket first: an HTTP response from a proxy cannot
	stand in for a bench whose web process is down.
	"""
	if target.origin == "discovered":
		address = urlparse(target.url)
		host = address.hostname or "127.0.0.1"
		port = address.port or DEFAULT_WEB_PORT
		if not listening(host, port, timeout):
			failure = http.ConnectionFailure(f"nothing is listening on {host}:{port}")
			raise ContractError(_not_running(target, failure, timeout))

	url = f"{target.url}{CONNECT_PATH}"
	try:
		http.request("GET", url, headers=target.headers, timeout=timeout)
	except http.ConnectionFailure as exc:
		raise ContractError(_not_running(target, exc, timeout)) from exc


def listening(host: str, port: int, timeout: float = CONNECT_TIMEOUT) -> bool:
	"""Whether a TCP listener accepts connections on this address."""
	try:
		with socket.create_connection((host, port), timeout=timeout):
			return True
	except OSError:
		return False


def _not_running(target: Target, failure: Exception, timeout: float) -> str:
	if target.origin == "discovered":
		return (
			f"The bench web server is not answering at {target.url} "
			f"(site {target.site}, {target.port_source}): {failure}. "
			"Start it with `bench start`, or "
			f"`bench --site {target.site} serve --port {target.port}`, then run the command again. "
			f"Nothing was sent to another port; the check timed out after {timeout:g}s."
		)

	return (
		f"No server is answering at {target.url} ({failure}). "
		"Check that the site is running and that --url is correct; "
		f"the check timed out after {timeout:g}s."
	)


def _port(value: str, source: Path) -> int:
	try:
		port = int(value)
	except (TypeError, ValueError) as exc:
		raise ContractError(f"{source} does not name a numeric web port: {value!r}") from exc
	if not 1 <= port <= 65535:
		raise ContractError(f"{source} names an out-of-range web port: {port}")

	return port
