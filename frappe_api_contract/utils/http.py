"""A small HTTP transport for URL discovery and Frappe authentication.

The runtime contract tests talk to the site twice themselves: once to prove the web server
answers, and once to log in. Both go through :func:`request`, which never retries, never
guesses another address, and turns a connection failure into a typed error the callers can
explain. Keeping it here gives the tests one place to mock, and keeps credentials out of the
Schemathesis process entirely.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from frappe_api_contract.exceptions import ContractError

REQUEST_TIMEOUT = 10.0


class ConnectionFailure(ContractError):
	"""The target could not be reached at all: refused, timed out or unresolvable."""


@dataclass(frozen=True)
class Response:
	"""An HTTP response, including the error responses Frappe uses for failed logins."""

	status: int
	headers: dict[str, tuple[str, ...]] = field(default_factory=dict)
	text: str = ""

	def header(self, name: str) -> str | None:
		values = self.headers.get(name.lower())
		return values[0] if values else None

	def headers_named(self, name: str) -> tuple[str, ...]:
		return self.headers.get(name.lower(), ())

	def json(self) -> dict:
		try:
			document = json.loads(self.text or "{}")
		except ValueError as exc:
			raise ContractError(f"The API returned a response that is not JSON: {exc}") from exc
		if not isinstance(document, dict):
			raise ContractError("The API returned an unexpected JSON response: expected an object.")
		return document


def request(
	method: str,
	url: str,
	*,
	headers: dict[str, str] | None = None,
	data: bytes | None = None,
	timeout: float = REQUEST_TIMEOUT,
) -> Response:
	"""Send one request and return its response, whatever its status code."""
	prepared = urllib.request.Request(url, data=data, method=method, headers=headers or {})
	try:
		with urllib.request.urlopen(prepared, timeout=timeout) as response:
			return _response(response.status, response.headers, response.read())
	except urllib.error.HTTPError as exc:
		return _response(exc.code, exc.headers, exc.read())
	except (urllib.error.URLError, TimeoutError, OSError) as exc:
		reason = getattr(exc, "reason", exc)
		raise ConnectionFailure(f"Cannot reach {url}: {reason}") from exc


def _response(status: int, headers, payload: bytes) -> Response:
	collected: dict[str, tuple[str, ...]] = {}
	for name, value in headers.items():
		key = name.lower()
		collected[key] = (*collected.get(key, ()), value)

	return Response(status=status, headers=collected, text=payload.decode("utf-8", errors="replace"))
