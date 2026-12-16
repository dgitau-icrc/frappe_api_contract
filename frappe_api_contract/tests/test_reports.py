from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.utils import reports

CHANGELOG = json.dumps(
	[
		{
			"id": "api-path-removed-without-deprecation",
			"text": "API path removed without deprecation",
			"level": 3,
			"operation": "POST",
			"operationId": "old",
			"path": "/old",
			"section": "paths",
		},
		{
			"id": "request-parameter-became-required",
			"text": "the `query` request parameter `limit` became required",
			"comment": "Clients that do not send the parameter will now fail.",
			"level": 2,
			"operation": "GET",
			"operationId": "ping",
			"path": "/ping",
			"section": "paths",
		},
		{
			"id": "endpoint-added",
			"text": "endpoint added",
			"level": 1,
			"operation": "POST",
			"operationId": "new",
			"path": "/new",
			"section": "paths",
		},
	]
)
RENAMED_RESPONSE = json.dumps(
	[
		{
			"id": "response-optional-property-added",
			"text": "added the optional property `descriptions` to the response with the `200` status",
			"level": 1,
			"operation": "GET",
			"operationId": "thing",
			"path": "/thing",
			"section": "paths",
		},
		{
			"id": "response-optional-property-removed",
			"text": "removed the optional property `description` from the response with the `200` status",
			"level": 1,
			"operation": "GET",
			"operationId": "thing",
			"path": "/thing",
			"section": "paths",
		},
	]
)


def comparison(**overrides) -> reports.Comparison:
	values = {
		"app": "ucm",
		"api_folder": "ucm/api",
		"base_revision": "origin/develop",
		"base_commit": "0" * 40,
		"current_revision": "working tree",
		"timestamp": "2026-12-16T08:00:00+00:00",
		"oasdiff_version": "oasdiff version 1.45.0",
		"findings": reports.findings(CHANGELOG),
	}
	values.update(overrides)
	return reports.Comparison(**values)


class FindingsTest(unittest.TestCase):
	def test_the_timestamp_is_utc(self) -> None:
		self.assertIsNotNone(datetime.fromisoformat(reports.timestamp()).tzinfo)

	def test_only_errors_and_warnings_are_reported(self) -> None:
		found = reports.findings(CHANGELOG)

		self.assertEqual([finding.path for finding in found], ["/old", "/ping"])
		self.assertEqual({finding.oasdiff_severity for finding in found}, {"ERR", "WARN"})

	def test_errors_are_warnings_flagged_as_breaking(self) -> None:
		found = reports.findings(CHANGELOG)

		self.assertTrue(found[0].breaking)
		self.assertEqual(found[0].kind, "breaking")
		self.assertFalse(found[1].breaking)
		self.assertEqual(found[1].kind, "potential")

	def test_the_endpoint_is_the_method_and_path(self) -> None:
		found = reports.findings(CHANGELOG)

		self.assertEqual(found[0].endpoint, "POST /old")
		self.assertEqual(found[0].check, "api-path-removed-without-deprecation")

	def test_the_oasdiff_comment_explains_the_warning(self) -> None:
		found = reports.findings(CHANGELOG)

		self.assertEqual(found[1].explanation, "Clients that do not send the parameter will now fail.")

	def test_a_rename_is_one_warning_not_a_removal_and_an_addition(self) -> None:
		found = reports.findings(RENAMED_RESPONSE)

		self.assertEqual(len(found), 1)
		self.assertEqual(found[0].check, "renamed-response-property")
		self.assertEqual(found[0].text, "renamed the response property `description` to `descriptions`")
		self.assertFalse(found[0].breaking)
		self.assertEqual(found[0].oasdiff_severity, "WARN")

	def test_a_request_property_rename_keeps_its_warning(self) -> None:
		payload = json.dumps(
			[
				{
					"id": "request-property-removed",
					"text": "removed the request property `note`",
					"level": 2,
					"operation": "POST",
					"path": "/thing",
				},
				{
					"id": "new-optional-request-property",
					"text": "added the new optional request property `notes`",
					"level": 1,
					"operation": "POST",
					"path": "/thing",
				},
			]
		)

		self.assertEqual(
			[finding.check for finding in reports.findings(payload)],
			["renamed-request-property"],
		)

	def test_a_parameter_rename_is_one_warning(self) -> None:
		payload = json.dumps(
			[
				{
					"id": "request-parameter-removed",
					"text": "deleted the `query` request parameter `status`",
					"level": 2,
					"operation": "GET",
					"path": "/thing",
				},
				{
					"id": "new-optional-request-parameter",
					"text": "added the new optional `query` request parameter `state`",
					"level": 1,
					"operation": "GET",
					"path": "/thing",
				},
			]
		)

		found = reports.findings(payload)

		self.assertEqual(len(found), 1)
		self.assertEqual(found[0].text, "renamed the request parameter `status` to `state`")

	def test_a_rename_reported_twice_is_one_breaking_warning(self) -> None:
		"""A required addition and an optional one for the same name are one rename."""
		payload = json.dumps(
			[
				{
					"id": "response-optional-property-added",
					"text": "added the optional property `message/items/descriptions` to the response with the `200` status",
					"level": 1,
					"operation": "GET",
					"path": "/search",
				},
				{
					"id": "response-required-property-added",
					"text": "added the required property `message/items/descriptions` to the response with the `200` status",
					"comment": "The object had `additionalProperties: false`, so a client that validates the response rejects the new property.",
					"level": 3,
					"operation": "GET",
					"path": "/search",
				},
				{
					"id": "response-optional-property-removed",
					"text": "removed the optional property `message/items/description` from the response with the `200` status",
					"level": 1,
					"operation": "GET",
					"path": "/search",
				},
			]
		)

		found = reports.findings(payload)

		self.assertEqual(len(found), 1)
		self.assertEqual(found[0].check, "renamed-response-property")
		self.assertEqual(
			found[0].text,
			"renamed the response property `message/items/description` to `message/items/descriptions`",
		)
		self.assertTrue(found[0].breaking)
		self.assertIn("additionalProperties", found[0].explanation)

	def test_a_required_field_rename_is_breaking(self) -> None:
		payload = json.dumps(
			[
				{
					"id": "response-required-property-removed",
					"text": "removed the required property `note` from the response with the `200` status",
					"level": 3,
					"operation": "GET",
					"path": "/thing",
				},
				{
					"id": "response-optional-property-added",
					"text": "added the optional property `notes` to the response with the `200` status",
					"level": 1,
					"operation": "GET",
					"path": "/thing",
				},
			]
		)

		found = reports.findings(payload)

		self.assertEqual(len(found), 1)
		self.assertTrue(found[0].breaking)

	def test_a_rename_with_a_typo_suffix_is_one_warning(self) -> None:
		payload = json.dumps(
			[
				{
					"id": "response-optional-property-added",
					"text": "added the optional property `message/items/imagesssk` to the response with the `200` status",
					"comment": "The object had `additionalProperties: false`, so a client that validates the response rejects the new property.",
					"level": 3,
					"operation": "GET",
					"path": "/search",
				},
				{
					"id": "response-optional-property-removed",
					"text": "removed the optional property `message/items/image` from the response with the `200` status",
					"level": 1,
					"operation": "GET",
					"path": "/search",
				},
			]
		)

		found = reports.findings(payload)

		self.assertEqual(len(found), 1)
		self.assertEqual(
			found[0].text,
			"renamed the response property `message/items/image` to `message/items/imagesssk`",
		)
		self.assertTrue(found[0].breaking)

	def test_differently_shaped_fields_are_not_a_rename(self) -> None:
		payload = json.dumps(
			[
				{
					"id": "response-required-property-removed",
					"text": "removed the required property `start_date` from the response with the `200` status",
					"level": 3,
					"operation": "GET",
					"path": "/thing",
				},
				{
					"id": "response-required-property-added",
					"text": "added the required property `end_date` to the response with the `200` status",
					"level": 3,
					"operation": "GET",
					"path": "/thing",
				},
			]
		)

		self.assertEqual(len(reports.findings(payload)), 2)

	def test_short_names_are_not_matched_by_shape(self) -> None:
		payload = json.dumps(
			[
				{
					"id": "response-required-property-removed",
					"text": "removed the required property `id` from the response with the `200` status",
					"level": 3,
					"operation": "GET",
					"path": "/thing",
				},
				{
					"id": "response-required-property-added",
					"text": "added the required property `uid` to the response with the `200` status",
					"level": 3,
					"operation": "GET",
					"path": "/thing",
				},
			]
		)

		self.assertEqual(len(reports.findings(payload)), 2)

	def test_unrelated_fields_are_not_merged(self) -> None:
		payload = json.dumps(
			[
				{
					"id": "request-property-removed",
					"text": "removed the request property `note`",
					"level": 2,
					"operation": "POST",
					"path": "/thing",
				},
				{
					"id": "new-optional-request-property",
					"text": "added the new optional request property `customer`",
					"level": 1,
					"operation": "POST",
					"path": "/thing",
				},
			]
		)

		self.assertEqual(
			[finding.check for finding in reports.findings(payload)],
			["request-property-removed"],
		)

	def test_a_short_field_name_is_not_treated_as_a_rename(self) -> None:
		self.assertFalse(reports._similar("id", "pid"))
		self.assertTrue(reports._similar("note", "notes"))

	def test_an_empty_entry_is_skipped(self) -> None:
		self.assertEqual(reports.findings(json.dumps([None, {}])), ())

	def test_no_changes_is_an_empty_tuple(self) -> None:
		self.assertEqual(reports.findings("[]"), ())

	def test_an_unreadable_changelog_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			reports.findings("not json")

		self.assertIn("unreadable changelog", str(raised.exception))

	def test_a_changelog_that_is_not_a_list_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			reports.findings("{}")

		self.assertIn("expected a list", str(raised.exception))


class ComparisonTest(unittest.TestCase):
	def test_warnings_are_counted_by_kind(self) -> None:
		compared = comparison()

		self.assertEqual(compared.warnings, 2)
		self.assertEqual(compared.breaking, 1)
		self.assertEqual(compared.potential, 1)
		self.assertEqual(compared.counts, {"warnings": 2, "breaking": 1, "potential": 1})

	def test_the_result_describes_the_warnings(self) -> None:
		self.assertEqual(comparison().result, "Completed — 2 warnings (1 breaking, 1 potential)")
		self.assertEqual(comparison(findings=()).result, "Completed — no warnings")


class MarkdownTest(unittest.TestCase):
	def test_the_report_lists_only_warnings(self) -> None:
		text = reports.render_markdown(comparison())

		self.assertIn("# API Warnings", text)
		self.assertIn("**Application:** `ucm`", text)
		self.assertIn("**API folder:** `ucm/api`", text)
		self.assertIn("2 warnings (1 breaking, 1 potential)", text)
		self.assertIn("- **breaking** `POST /old` — API path removed without deprecation", text)
		self.assertIn(
			"- **potential** `GET /ping` — the `query` request parameter `limit` became required",
			text,
		)
		self.assertIn("Clients that do not send the parameter will now fail.", text)
		self.assertNotIn("/new", text)
		self.assertIn("advisory", text)

	def test_a_clean_comparison_says_so(self) -> None:
		text = reports.render_markdown(comparison(findings=()))

		self.assertIn("**Result:** Completed — no warnings", text)
		self.assertIn("No warnings reported.", text)

	def test_the_footer_names_the_artifact(self) -> None:
		self.assertIn(reports.ARTIFACT_NAME, reports.render_markdown(comparison()))


class WriteChangelogTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-report-")
		self.path = Path(self._temporary.name) / "run.md"
		self.addCleanup(self._temporary.cleanup)

	def test_the_report_is_one_markdown_file(self) -> None:
		path = reports.write_changelog(self.path, comparison())

		self.assertEqual(path, self.path)
		self.assertEqual(sorted(item.name for item in self.path.parent.iterdir()), ["run.md"])
		self.assertEqual(path.read_text(encoding="utf-8"), reports.render_markdown(comparison()))

	def test_a_clean_run_still_writes_the_markdown_file(self) -> None:
		path = reports.write_changelog(self.path, comparison(findings=()))

		self.assertIn("No warnings reported.", path.read_text(encoding="utf-8"))

	def test_a_folder_that_cannot_be_created_is_reported(self) -> None:
		blocked = Path(self._temporary.name) / "blocked"
		blocked.write_text("not a directory", encoding="utf-8")

		with self.assertRaises(ContractError) as raised:
			reports.write_changelog(blocked / "run.md", comparison())

		self.assertIn("Cannot write the API changelog", str(raised.exception))

	def test_a_file_that_cannot_be_written_is_reported(self) -> None:
		with mock.patch.object(Path, "write_text", side_effect=OSError("disk full")):
			with self.assertRaises(ContractError) as raised:
				reports.write_changelog(self.path, comparison())

		self.assertIn("disk full", str(raised.exception))


class SummaryTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-summary-")
		self.target = Path(self._temporary.name) / "step-summary.md"
		self.addCleanup(self._temporary.cleanup)

	def test_the_summary_is_appended(self) -> None:
		reports.write_summary(self.target, comparison())
		reports.write_summary(self.target, comparison(findings=()))

		text = self.target.read_text(encoding="utf-8")
		self.assertEqual(text.count("# API Warnings"), 2)
		self.assertIn("advisory", text)

	def test_the_parent_folder_is_created(self) -> None:
		target = Path(self._temporary.name) / "nested" / "summary.md"

		reports.write_summary(target, comparison())

		self.assertTrue(target.is_file())

	def test_a_summary_that_cannot_be_written_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			reports.write_summary(Path(self._temporary.name), comparison())

		self.assertIn("Cannot write the API warning summary", str(raised.exception))


if __name__ == "__main__":
	unittest.main()
