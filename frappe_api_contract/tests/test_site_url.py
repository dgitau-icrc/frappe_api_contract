from __future__ import annotations

import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import frappe

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.tests.support import install_frappe_stub
from frappe_api_contract.utils import site_url
from frappe_api_contract.utils.console import Console
from frappe_api_contract.utils.http import ConnectionFailure, Response

install_frappe_stub()

SITE = "dev.localhost"


class BenchFixture(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-bench-")
		self.bench = Path(self._temporary.name) / "frappe-bench"
		(self.bench / "apps").mkdir(parents=True)
		(self.bench / "sites").mkdir()
		self.addCleanup(self._temporary.cleanup)
		self._bench_path = mock.patch.object(frappe.utils, "get_bench_path", return_value=str(self.bench))
		self._bench_path.start()
		self.addCleanup(self._bench_path.stop)

	def add_site(self, site: str = SITE, site_config: bool = True) -> Path:
		folder = self.bench / "sites" / site
		folder.mkdir(parents=True, exist_ok=True)
		if site_config:
			(folder / "site_config.json").write_text("{}", encoding="utf-8")
		return folder

	def add_procfile(self, text: str, name: str = "Procfile") -> Path:
		path = self.bench / name
		path.write_text(text, encoding="utf-8")
		return path

	def add_common_config(self, **values) -> None:
		(self.bench / "sites" / "common_site_config.json").write_text(json.dumps(values), encoding="utf-8")


class BenchTest(BenchFixture):
	def test_the_bench_is_the_one_frappe_reports(self) -> None:
		self.assertEqual(site_url.bench_root(), self.bench.resolve())

	def test_a_directory_without_sites_is_not_a_bench(self) -> None:
		(self.bench / "sites").rmdir()

		with self.assertRaises(ContractError) as raised:
			site_url.bench_root()

		self.assertIn("Cannot find the bench", str(raised.exception))
		self.assertIn("sites/", str(raised.exception))

	def test_a_directory_without_apps_is_not_a_bench(self) -> None:
		(self.bench / "apps").rmdir()

		with self.assertRaises(ContractError):
			site_url.bench_root()

	def test_a_site_is_validated_by_its_folder_and_config(self) -> None:
		folder = self.add_site()

		self.assertEqual(site_url.validate_site(self.bench, SITE), folder)

	def test_a_missing_site_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			site_url.validate_site(self.bench, SITE)

		self.assertIn("does not exist in this bench", str(raised.exception))
		self.assertIn("bench new-site", str(raised.exception))

	def test_a_site_without_site_config_is_not_a_frappe_site(self) -> None:
		self.add_site(site_config=False)

		with self.assertRaises(ContractError) as raised:
			site_url.validate_site(self.bench, SITE)

		self.assertIn("is not a valid Frappe site", str(raised.exception))
		self.assertIn("site_config.json", str(raised.exception))

	def test_a_site_name_cannot_escape_the_sites_folder(self) -> None:
		for name in ("../etc", "/etc/passwd", "a/b", "", "."):
			with self.subTest(name=name), self.assertRaises(ContractError) as raised:
				site_url.validate_site(self.bench, name)

			self.assertIn("not a valid Frappe site name", str(raised.exception))


class PortTest(BenchFixture):
	def test_the_procfile_port_of_the_web_process_is_used(self) -> None:
		path = self.add_procfile("worker: bench worker\nweb: bench serve --port 8010\n")

		self.assertEqual(site_url.procfile_port(path), 8010)

	def test_the_port_can_be_written_with_an_equals_sign(self) -> None:
		path = self.add_procfile("web: bench serve --port=8011\n")

		self.assertEqual(site_url.procfile_port(path), 8011)

	def test_the_short_port_option_is_read(self) -> None:
		path = self.add_procfile("web:  bench serve -p 8012\n")

		self.assertEqual(site_url.procfile_port(path), 8012)

	def test_a_gunicorn_bind_address_is_read(self) -> None:
		path = self.add_procfile("web: gunicorn --bind 127.0.0.1:8013 frappe.app:application\n")

		self.assertEqual(site_url.procfile_port(path), 8013)

	def test_a_procfile_without_a_web_port_names_no_port(self) -> None:
		self.assertIsNone(site_url.procfile_port(self.add_procfile("web: bench serve\n")))

	def test_other_processes_are_ignored(self) -> None:
		path = self.add_procfile("socketio: bench socketio --port 9001\n")

		self.assertIsNone(site_url.procfile_port(path))

	def test_an_unreadable_procfile_is_reported(self) -> None:
		path = self.bench / "Procfile"
		path.mkdir()

		with self.assertRaises(ContractError) as raised:
			site_url.procfile_port(path)

		self.assertIn("Cannot read", str(raised.exception))

	def test_the_bench_webserver_port_is_the_fallback(self) -> None:
		self.add_common_config(webserver_port=8014, nginx_port=443)

		self.assertEqual(site_url.configured_port(self.bench), 8014)

	def test_the_production_nginx_port_is_never_used(self) -> None:
		self.add_common_config(nginx_port=443)

		self.assertIsNone(site_url.configured_port(self.bench))

	def test_an_empty_webserver_port_is_ignored(self) -> None:
		self.add_common_config(webserver_port="")

		self.assertIsNone(site_url.configured_port(self.bench))

	def test_a_missing_common_config_names_no_port(self) -> None:
		self.assertIsNone(site_url.configured_port(self.bench))

	def test_an_unreadable_common_config_is_reported(self) -> None:
		(self.bench / "sites" / "common_site_config.json").write_text("not json", encoding="utf-8")

		with self.assertRaises(ContractError) as raised:
			site_url.configured_port(self.bench)

		self.assertIn("Cannot read", str(raised.exception))

	def test_a_common_config_that_is_not_an_object_is_reported(self) -> None:
		(self.bench / "sites" / "common_site_config.json").write_text("[]", encoding="utf-8")

		with self.assertRaises(ContractError):
			site_url.configured_port(self.bench)

	def test_a_non_numeric_port_is_reported(self) -> None:
		self.add_common_config(webserver_port="eight thousand")

		with self.assertRaises(ContractError) as raised:
			site_url.configured_port(self.bench)

		self.assertIn("numeric web port", str(raised.exception))

	def test_an_out_of_range_port_is_reported(self) -> None:
		self.add_common_config(webserver_port=70000)

		with self.assertRaises(ContractError) as raised:
			site_url.configured_port(self.bench)

		self.assertIn("out-of-range", str(raised.exception))

	def test_the_procfile_wins_over_the_common_config(self) -> None:
		self.add_procfile("web: bench serve --port 8010\n")
		self.add_common_config(webserver_port=8014)

		self.assertEqual(site_url.web_port(self.bench, Console())[:1], (8010,))

	def test_the_dev_procfile_is_read_when_there_is_no_procfile(self) -> None:
		self.add_procfile("web: bench serve --port 8015\n", name="Procfile.dev")

		self.assertEqual(site_url.web_port(self.bench, Console()), (8015, "port 8015 from Procfile.dev"))

	def test_the_common_config_is_the_source_when_the_procfile_names_no_port(self) -> None:
		self.add_procfile("web: bench serve\n")
		self.add_common_config(webserver_port=8014)

		self.assertEqual(
			site_url.web_port(self.bench, Console()), (8014, "port 8014 from common_site_config.json")
		)

	def test_the_default_port_is_used_when_nothing_is_configured(self) -> None:
		self.assertEqual(
			site_url.web_port(self.bench, Console()),
			(site_url.DEFAULT_WEB_PORT, f"the default port {site_url.DEFAULT_WEB_PORT}"),
		)
		self.assertEqual(site_url.DEFAULT_WEB_PORT, 8000)


class TargetTest(BenchFixture):
	def test_a_target_carries_the_site_routing_header(self) -> None:
		target = site_url.Target(url="http://127.0.0.1:8001", site=SITE)

		self.assertEqual(target.headers, {"X-Frappe-Site-Name": SITE})
		self.assertEqual(target.description, "http://127.0.0.1:8001")

	def test_a_target_without_a_site_sends_no_routing_header(self) -> None:
		self.assertEqual(site_url.Target(url="https://api.example.com").headers, {})

	def test_a_discovered_target_describes_its_port_source(self) -> None:
		target = site_url.Target(
			url="http://127.0.0.1:8010",
			site=SITE,
			port=8010,
			origin="discovered",
			port_source="port 8010 from Procfile",
		)

		self.assertIn("bench web server", target.description)
		self.assertIn("port 8010 from Procfile", target.description)


class UrlTest(unittest.TestCase):
	def test_an_http_url_is_accepted(self) -> None:
		self.assertEqual(site_url.validate_url("http://test.localhost:8000/"), "http://test.localhost:8000")
		self.assertEqual(site_url.validate_url(" https://api.example.com "), "https://api.example.com")

	def test_a_url_that_is_not_http_is_rejected(self) -> None:
		for value in ("ftp://test.localhost", "test.localhost:8000", "", "//host"):
			with self.subTest(value=value), self.assertRaises(ContractError) as raised:
				site_url.validate_url(value)

			self.assertIn("absolute http(s) URL", str(raised.exception))

	def test_a_url_with_credentials_is_rejected(self) -> None:
		with self.assertRaises(ContractError) as raised:
			site_url.validate_url("http://user:secret@test.localhost:8000")

		self.assertIn("must not carry credentials", str(raised.exception))

	def test_a_url_with_a_query_or_fragment_is_rejected(self) -> None:
		for value in ("http://test.localhost/?a=1", "http://test.localhost/#top"):
			with self.subTest(value=value), self.assertRaises(ContractError) as raised:
				site_url.validate_url(value)

			self.assertIn("query or a fragment", str(raised.exception))


class CheckTest(BenchFixture):
	def setUp(self) -> None:
		super().setUp()
		self.real_listening = site_url.listening
		self._listening = mock.patch.object(site_url, "listening", return_value=True)
		self.listening = self._listening.start()
		self.addCleanup(self._listening.stop)

	def target(self, origin: str = "discovered", site: str = SITE) -> site_url.Target:
		return site_url.Target(
			url="http://127.0.0.1:8010",
			site=site,
			port=8010,
			origin=origin,
			port_source="port 8010 from Procfile",
		)

	def test_an_answer_proves_the_server_runs(self) -> None:
		with mock.patch.object(
			site_url.http, "request", return_value=Response(200, text='{"message": "pong"}')
		) as request:
			site_url.check(self.target())

		self.assertEqual(request.call_args.args[1], "http://127.0.0.1:8010/api/method/ping")
		self.assertEqual(request.call_args.kwargs["headers"], {"X-Frappe-Site-Name": SITE})

	def test_an_error_response_still_proves_the_server_runs(self) -> None:
		with mock.patch.object(site_url.http, "request", return_value=Response(404)):
			site_url.check(self.target())

	def test_a_port_without_a_listener_is_reported_without_a_request(self) -> None:
		self.listening.return_value = False

		with (
			mock.patch.object(site_url.http, "request") as request,
			self.assertRaises(ContractError) as raised,
		):
			site_url.check(self.target())

		message = str(raised.exception)
		self.assertIn("nothing is listening on 127.0.0.1:8010", message)
		self.assertIn("bench web server is not answering", message)
		self.assertIn("bench start", message)
		request.assert_not_called()

	def test_an_explicit_url_is_not_socket_checked(self) -> None:
		self.listening.return_value = False

		with mock.patch.object(site_url.http, "request", return_value=Response(200)):
			site_url.check(self.target(origin="explicit"))

		self.listening.assert_not_called()

	def test_a_listening_port_is_detected(self) -> None:
		with socket.socket() as server:
			server.bind(("127.0.0.1", 0))
			server.listen(1)
			port = server.getsockname()[1]

			self.assertTrue(self.real_listening("127.0.0.1", port, timeout=1))

	def test_a_closed_port_is_not_detected(self) -> None:
		with mock.patch.object(
			site_url.socket, "create_connection", side_effect=OSError("Connection refused")
		):
			self.assertFalse(self.real_listening("127.0.0.1", 8010, timeout=0.2))

	def test_a_refused_connection_names_the_bench_and_the_port(self) -> None:
		with (
			mock.patch.object(
				site_url.http, "request", side_effect=ConnectionFailure("Cannot reach: refused")
			),
			self.assertRaises(ContractError) as raised,
		):
			site_url.check(self.target())

		message = str(raised.exception)
		self.assertIn("bench web server is not answering", message)
		self.assertIn("http://127.0.0.1:8010", message)
		self.assertIn("port 8010 from Procfile", message)
		self.assertIn("bench start", message)
		self.assertIn("Nothing was sent to another port", message)

	def test_an_explicit_url_that_does_not_answer_is_reported(self) -> None:
		with (
			mock.patch.object(site_url.http, "request", side_effect=ConnectionFailure("refused")),
			self.assertRaises(ContractError) as raised,
		):
			site_url.check(self.target(origin="explicit"))

		self.assertIn("No server is answering at http://127.0.0.1:8010", str(raised.exception))
		self.assertIn("--url is correct", str(raised.exception))


class ResolveTest(BenchFixture):
	def setUp(self) -> None:
		super().setUp()
		self.add_site()
		self.add_procfile("web: bench serve --port 8010\n")
		self._check = mock.patch.object(site_url, "check")
		self.check = self._check.start()
		self.addCleanup(self._check.stop)

	def test_a_site_resolves_to_the_local_web_server(self) -> None:
		target = site_url.resolve(SITE, None, Console())

		self.assertEqual(target.url, "http://127.0.0.1:8010")
		self.assertEqual(target.site, SITE)
		self.assertEqual(target.port, 8010)
		self.assertEqual(target.origin, "discovered")
		self.assertEqual(target.headers, {"X-Frappe-Site-Name": SITE})
		self.check.assert_called_once_with(target)

	def test_an_explicit_url_takes_precedence_and_keeps_the_site(self) -> None:
		target = site_url.resolve(SITE, "https://api.example.com/", Console())

		self.assertEqual(target.url, "https://api.example.com")
		self.assertEqual(target.site, SITE)
		self.assertEqual(target.origin, "explicit")
		self.assertIsNone(target.port)
		self.assertEqual(target.headers, {"X-Frappe-Site-Name": SITE})

	def test_an_explicit_url_may_have_no_site(self) -> None:
		target = site_url.resolve(None, "https://api.example.com", Console())

		self.assertEqual(target.site, None)
		self.assertEqual(target.headers, {})

	def test_resolving_without_a_site_or_a_url_is_rejected(self) -> None:
		with self.assertRaises(ContractError) as raised:
			site_url.resolve(None, None, Console())

		self.assertIn("--site", str(raised.exception))

	def test_an_invalid_site_is_rejected_before_any_request(self) -> None:
		with self.assertRaises(ContractError):
			site_url.resolve("missing.localhost", None, Console())

		self.check.assert_not_called()


if __name__ == "__main__":
	unittest.main()
