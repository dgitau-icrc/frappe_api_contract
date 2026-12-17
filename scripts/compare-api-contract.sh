#!/usr/bin/env bash
#
# Compare an application's OpenAPI contract with the specification committed in git and,
# when asked, write advisory API change reports (html, markdown and json) inside the
# application's repository. The reports are ordinary files, so they can be committed.
#
# Findings never fail this script: breaking changes are reported, not enforced. The
# OpenAPI synchronization gate is `bench generate-api-contract ... --check`. A failed
# comparison or a failed report publication still exits non-zero, so a broken run is
# never mistaken for a clean one.
#
# No git operation is performed: nothing is staged, committed, pushed or checked out,
# and the working tree is never modified.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
PROG="$(basename -- "${BASH_SOURCE[0]}")"

APP="${API_CONTRACT_APP:-$(basename -- "${APP_ROOT}")}"
API_FOLDER="${API_CONTRACT_API_FOLDER:-}"
REVISION="${API_CONTRACT_REVISION:-}"
REPOSITORY="${API_CONTRACT_REPOSITORY:-}"
REPORT_DIR="${API_CONTRACT_REPORT_DIR:-}"
REPORT="${API_CONTRACT_REPORT:-0}"
SUMMARY_FILE="${API_CONTRACT_SUMMARY_FILE:-}"
FRONTEND_FOLDER="${API_CONTRACT_FRONTEND_FOLDER:-}"
FRONTEND_OUTPUT="${API_CONTRACT_FRONTEND_OUTPUT:-}"
OASDIFF_BINARY="${OASDIFF_BIN:-}"
BENCH="${FRAPPE_BENCH:-}"
VERBOSE=0

case "${REPORT}" in
	"" | 0 | false | no | off) REPORT=0 ;;
	*) REPORT=1 ;;
esac

usage() {
	cat <<EOF
Usage: ${PROG} [options]

Generate the OpenAPI specification of the code at a git revision, generate the one of the
working tree, and list the warnings between them. Only errors and warnings are reported,
renames count as one change, and the warnings never fail this script.

Options:
  --app NAME             Frappe application to compare (default: ${APP})
  --api-folder PATH      API folder from the app root, for example ${APP}/api
  --revision REF         Git revision whose code generates the baseline. Defaults to the branch
                         the checkout tracks, then to HEAD. A missing remote/branch is
                         fetched first.
  --repository PATH      Git repository whose history provides the baseline
                         (default: the repository of the application)
  --report               Save the warnings as one .md file named after this run, under
                         api-contract/reports. Nothing is saved when there are no warnings.
  --report-dir DIR       Save the warnings as <run>.md in DIR, or at this exact .md path,
                         relative to the repository root or absolute. Nothing is saved
                         unless --report or --report-dir is passed.
  --summary-file PATH    Append the Markdown summary here (default: \$GITHUB_STEP_SUMMARY)
  --frontend-folder PATH Check this frontend's committed TypeScript declarations too
  --frontend-output PATH Declaration folder inside the frontend (default: src/types/api)
  --oasdiff PATH         oasdiff binary (default: \$OASDIFF_BIN, then PATH, then the
                         release pinned in pyproject.toml)
  --bench PATH           Bench root (default: \$FRAPPE_BENCH, then the enclosing bench)
  --verbose              Print discovery, git and generation diagnostics
  -h, --help             Show this help

Environment: API_CONTRACT_APP, API_CONTRACT_API_FOLDER, API_CONTRACT_REVISION, API_CONTRACT_REPOSITORY, API_CONTRACT_REPORT,
API_CONTRACT_REPORT_DIR, API_CONTRACT_SUMMARY_FILE,
API_CONTRACT_FRONTEND_FOLDER, API_CONTRACT_FRONTEND_OUTPUT, OASDIFF_BIN, FRAPPE_BENCH.

Examples:
  ${PROG} --report
  ${PROG} --revision origin/develop --report-dir api-contract/reports
  ${PROG} --app ucm --api-folder ucm/api --report

Exit status: 0 when the comparison ran, whatever it found; 1 when the committed
TypeScript declarations are outdated (--frontend-folder); 2 for an invalid option, a
failed comparison or a report that could not be written.
EOF
}

die() {
	printf '%s: %s\n' "${PROG}" "$*" >&2
	exit 2
}

bench_root() {
	if [[ -n "${BENCH}" ]]; then
		[[ -d "${BENCH}" ]] || die "--bench is not a directory: ${BENCH}"
		(cd -- "${BENCH}" && pwd)
		return 0
	fi

	local candidate="${APP_ROOT}"
	while [[ "${candidate}" != "/" ]]; do
		candidate="$(dirname -- "${candidate}")"
		if [[ -d "${candidate}/sites" && -d "${candidate}/apps" ]]; then
			printf '%s\n' "${candidate}"
			return 0
		fi
	done
	return 1
}

while [[ $# -gt 0 ]]; do
	case "$1" in
		--app) APP="${2:?--app needs a value}"; shift 2 ;;
		--api-folder) API_FOLDER="${2:?--api-folder needs a value}"; shift 2 ;;
		--revision) REVISION="${2:?--revision needs a value}"; shift 2 ;;
		--repository) REPOSITORY="${2:?--repository needs a value}"; shift 2 ;;
		--report) REPORT=1; shift ;;
		--report-dir) REPORT_DIR="${2:?--report-dir needs a value}"; REPORT=1; shift 2 ;;
		--summary-file) SUMMARY_FILE="${2:?--summary-file needs a value}"; shift 2 ;;
		--frontend-folder) FRONTEND_FOLDER="${2:?--frontend-folder needs a value}"; shift 2 ;;
		--frontend-output) FRONTEND_OUTPUT="${2:?--frontend-output needs a value}"; shift 2 ;;
		--oasdiff) OASDIFF_BINARY="${2:?--oasdiff needs a value}"; shift 2 ;;
		--bench) BENCH="${2:?--bench needs a value}"; shift 2 ;;
		--verbose) VERBOSE=1; shift ;;
		-h | --help) usage; exit 0 ;;
		*) usage >&2; die "Unknown option: $1" ;;
	esac
done

command -v bench >/dev/null 2>&1 ||
	die "bench was not found on PATH. Run this script inside a frappe-bench install."

BENCH_ROOT="$(bench_root)" ||
	die "Cannot find the bench: ${APP_ROOT} is not inside <bench>/apps/. Pass --bench or set FRAPPE_BENCH."

ARGS=(compare-api-contract --app "${APP}")
[[ -n "${API_FOLDER}" ]] && ARGS+=(--api-folder "${API_FOLDER}")
[[ -n "${REVISION}" ]] && ARGS+=(--revision "${REVISION}")
[[ -n "${REPOSITORY}" ]] && ARGS+=(--repository "${REPOSITORY}")
[[ -n "${SUMMARY_FILE}" ]] && ARGS+=(--summary-file "${SUMMARY_FILE}")
[[ -n "${FRONTEND_FOLDER}" ]] && ARGS+=(--frontend-folder "${FRONTEND_FOLDER}")
[[ -n "${FRONTEND_OUTPUT}" ]] && ARGS+=(--frontend-output "${FRONTEND_OUTPUT}")
[[ -n "${OASDIFF_BINARY}" ]] && ARGS+=(--oasdiff "${OASDIFF_BINARY}")
[[ "${VERBOSE}" -eq 1 ]] && ARGS+=(--verbose)

# The report is saved only when asked for: --report uses the default folder, --report-dir
# an explicit one. Without either, the command prints the warnings and writes nothing.
if [[ -n "${REPORT_DIR}" ]]; then
	ARGS+=(--report-dir "${REPORT_DIR}")
elif [[ "${REPORT}" -eq 1 ]]; then
	ARGS+=(--report)
fi

cd -- "${BENCH_ROOT}"
status=0
bench "${ARGS[@]}" || status=$?
exit "${status}"
