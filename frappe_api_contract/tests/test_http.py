from __future__ import annotations

import io
import unittest
import urllib.error
from unittest import mock

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.utils import http
from frappe_api_contract.utils.http import ConnectionFailure, Response, request


class ResponseTest(unittest.TestCase):
	def test_the_first_header_value_is_returned(self) -> None:
		response = Response(200, {"set-cookie": ("sid=a", "sid=b")}, "")

		self.assertEqual(response.header("Set-Cookie"), "sid=a")
		self.assertEqual(response.headers_named("set-cookie"), ("sid=a", "sid=b"))
		self.assertIsNone(response.header("Missing"))

	def test_a_json_body_is_read(self) -> None:
		self.assertEqual(Response(200, {}, '{"message": "Logged In"}').json(), {"message": "Logged In"})
		self.assertEqual(Response(200, {}, "").json(), {})

	def test_a_body_that_is_not_json_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			Response(200, {}, "<html>").json()

		self.assertIn("not JSON", str(raised.exception))

	def test_a_json_body_that_is_not_an_object_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			Response(200, {}, "[]").json()

		self.assertIn("expected an object", str(raised.exception))


class RequestTest(unittest.TestCase):
	def test_a_response_is_returned_with_its_headers(self) -> None:
		response = mock.MagicMock()
		response.status = 200
		response.headers.items.return_value = [("Content-Type", "application/json")]
		response.read.return_value = b'{"ok": true}'
		response.__enter__.return_value = response

		with mock.patch.object(http.urllib.request, "urlopen", return_value=response) as urlopen:
			received = request("POST", "http://x.test/api/method/login", headers={"A": "b"}, data=b"x")

		self.assertEqual(received.status, 200)
		self.assertEqual(received.header("content-type"), "application/json")
		self.assertEqual(received.json(), {"ok": True})
		request_object = urlopen.call_args.args[0]
		self.assertEqual(request_object.full_url, "http://x.test/api/method/login")
		self.assertEqual(request_object.data, b"x")
		self.assertEqual(request_object.get_method(), "POST")
		self.assertEqual(request_object.get_header("A"), "b")

	def test_an_error_response_is_a_response_not_an_exception(self) -> None:
		error = urllib.error.HTTPError(
			"http://x.test/login",
			401,
			"Unauthorized",
			{"Content-Type": "application/json"},
			io.BytesIO(b'{"message": "Invalid login credentials"}'),
		)

		with mock.patch.object(http.urllib.request, "urlopen", side_effect=error):
			received = request("POST", "http://x.test/login")

		self.assertEqual(received.status, 401)
		self.assertEqual(received.json()["message"], "Invalid login credentials")

	def test_an_unreachable_server_is_a_connection_failure(self) -> None:
		with (
			mock.patch.object(
				http.urllib.request, "urlopen", side_effect=urllib.error.URLError("Connection refused")
			),
			self.assertRaises(ConnectionFailure) as raised,
		):
			request("GET", "http://127.0.0.1:8001/api/method/ping")

		message = str(raised.exception)
		self.assertIn("Cannot reach", message)
		self.assertIn("Connection refused", message)

	def test_a_timeout_is_a_connection_failure(self) -> None:
		with (
			mock.patch.object(http.urllib.request, "urlopen", side_effect=TimeoutError("timed out")),
			self.assertRaises(ConnectionFailure),
		):
			request("GET", "http://127.0.0.1:8001/")

	def test_a_connection_failure_is_a_contract_error(self) -> None:
		self.assertTrue(issubclass(ConnectionFailure, ContractError))


if __name__ == "__main__":
	unittest.main()
