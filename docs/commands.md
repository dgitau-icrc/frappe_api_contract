<!-- markdownlint-disable MD013 -->

# Command reference

| Command                 | Purpose                                                                                       |
| ----------------------- | --------------------------------------------------------------------------------------------- |
| `generate-api-contract` | Build the contract, write the JSON and the TypeScript declarations.                           |
| `compare-api-contract`  | Report API changes against a git revision (advisory) and validate the committed declarations. |
| `test-api-contract`     | Run the contract against a running site with Schemathesis and fail on violations.             |

All three accept `--verbose`. `--site` is a bench option, not a command option; the commands
work without one. Every relative path is read from the app root, `apps/<app>/`, never from the
bench. None of them needs the app installed on a site: installing it only adds the
`/swagger` page (see [swagger.md](swagger.md)).

## generate-api-contract

```bash
bench --site dev.localhost generate-api-contract --app ucm --api-folder ucm/api --frontend-folder prot
bench generate-api-contract --app ucm --api-folder ucm/api --spec-file openapi.json
bench generate-api-contract --app ucm --spec-file build/openapi.json
```

| Option              | Default         | Meaning                                                                                                                      |
| ------------------- | --------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| `--app`             | **required**    | Installed application to document. Prompted at a terminal, a usage error in CI.                                              |
| `--api-folder`      | —               | Scan only this folder. Omit it to document every whitelisted method of the application, DocType controller methods included. |
| `--frontend-folder` | —               | Write the declarations here. Omit it and no declarations are generated.                                                      |
| `--frontend-output` | `src/types/api` | Folder inside the frontend that receives one `.ts` per module. Needs `--frontend-folder`.                                    |
| `--spec-file`       | —               | Write the JSON to this `.json` file.                                                                                         |
| `--check`           | off             | Report whether the committed declarations are current; writes nothing, including no JSON.                                    |
| `--verbose`         | off             | Print discovery and generation diagnostics.                                                                                  |

### Where the output goes

| Output                             | Written when                                               |
| ---------------------------------- | ---------------------------------------------------------- |
| `sites/<site>/openapi/<app>.json`  | `bench --site` is used; this is what `/swagger` serves.    |
| `--spec-file`                      | Always when passed. `--check` never writes it.             |
| `<frontend>/src/types/api/**/*.ts` | `--frontend-folder` is passed. `--check` compares instead. |

One output is required when generating: `bench --site`, `--spec-file` or `--frontend-folder`
(any combination). Without any of them the command stops before doing any work:

> `Nothing to generate. Pass --site <site>, --spec-file <path>, or --frontend-folder <path>.`

`--check` is the exception because it writes nothing and needs no output.

### Paths

| You pass                           | Resolved to (`--app ucm`)         |
| ---------------------------------- | --------------------------------- |
| `--api-folder ucm/api`             | `apps/ucm/ucm/api`                |
| `--api-folder` (omitted)           | the whole `apps/ucm/ucm/` package |
| `--spec-file build/contract.json`  | `apps/ucm/build/contract.json`    |
| `--frontend-folder prot`           | `apps/ucm/prot`                   |
| `--frontend-folder /home/me/web`   | `/home/me/web`                    |
| `--frontend-output src/client/api` | `<frontend>/src/client/api`       |

Paths inside the app are passed from its base (`prot`, `ucm/api`), never prefixed with it.
The API folder must stay inside the app's Python package. `--spec-file` must be a `.json`
file, and `--frontend-output` cannot escape the frontend folder.

### Examples

```bash
# API package, published for /swagger, declarations in a sibling frontend.
bench --site dev.localhost generate-api-contract \
  --app ucm --api-folder ucm/api --frontend-folder prot

# Whole application, DocType methods included, JSON as a build artifact (no site).
bench generate-api-contract --app ucm --spec-file build/ucm-openapi.json

# Declarations and JSON, no site.
bench generate-api-contract \
  --app ucm --frontend-folder prot --spec-file build/ucm-openapi.json

# CI: the committed declarations must match the code (no site, no output destination).
bench generate-api-contract \
  --app ucm --api-folder ucm/api --frontend-folder prot --check
```

`--check` prints a `[PASS]`/`[FAIL]` line per step and exits `1` when the declarations are
missing or outdated, with the changed and stale files under `--verbose`.

## compare-api-contract

```bash
bench compare-api-contract --app ucm --api-folder ucm/api
bench compare-api-contract \
  --app ucm --api-folder ucm/api --report
bench compare-api-contract --app ucm --api-folder ucm/api --revision upstream/develop
```

It generates the specification from the code at `--revision`, generates the one from the
working tree, and lists the **warnings** between them. The baseline is never read from a
committed JSON. Only errors and warnings are reported, and a renamed field is one warning
instead of a removal plus an addition: a dropped name and an added one on the same endpoint
are paired when they differ by a couple of characters or one continues the other, so
`image` → `imagesssk` is a rename, not an unknown field. The comparison is **advisory**:
oasdiff is never given `--fail-on`, so `ERR` and `WARN` changes are shown as warnings and the
command exits `0`. Informational changes stay in the detailed oasdiff changelog. A run
without warnings is not proof that the API is backward compatible.

With `--frontend-folder` the committed TypeScript declarations are validated too. That check,
like `generate-api-contract --check`, exits `1` when the declarations are missing or stale: it
is the synchronization gate, not the advisory comparison.

| Option              | Default                             | Meaning                                                                                                                                                                                                                                                                                                                        |
| ------------------- | ----------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `--app`             | **required**                        | Installed application to compare.                                                                                                                                                                                                                                                                                              |
| `--api-folder`      | required (prompted)                 | Folder that defines the API contract, from the app root.                                                                                                                                                                                                                                                                       |
| `--revision`        | the tracked branch                  | Commit, branch or tag whose code generates the baseline contract. Defaults to the branch the checkout tracks, on whichever remote it tracks (for example `upstream/develop`, never a hard-coded `origin/develop`), then to the current branch of the first remote, then `HEAD`. A missing `remote/branch` is fetched first. |
| `--repository`      | the app's repository                | Git repository whose history provides the baseline. CI passes the pull-request checkout, whose history is complete. |
| `--report`          | off                                 | Save the warnings as `<run>.md` under `api-contract/reports`, named after the run's time and base revision. Nothing is saved when there are no warnings. |
| `--report-dir`      | —                                   | Save `<run>.md` in this folder, or at this exact `.md` path, relative to the repository root or absolute. Implies `--report`. |
| `--summary-file`    | `$GITHUB_STEP_SUMMARY`              | Append the Markdown summary here.                                                                                                                                                                                                                                                                                              |
| `--frontend-folder` | —                                   | Validate this frontend's committed declarations too.                                                                                                                                                                                                                                                                           |
| `--frontend-output` | `src/types/api`                     | Folder inside the frontend. Needs `--frontend-folder`.                                                                                                                                                                                                                                                                         |
| `--oasdiff`         | —                                   | Path to the binary; defaults to `$OASDIFF_BIN`, then `PATH`, then the usual install locations. Verified with `--version` before the comparison runs.                                                                                                                                                                           |
| `--verbose`         | off                                 | Print diagnostics, including the fetch of a missing base branch.                                                                                                                                                                                                                                                               |

```text
API warnings against 'upstream/develop' (a1b2c3d4e5f6)
  2 warnings (1 breaking, 1 potential) — advisory only, they never fail this command.
  Advisory: review the warnings; the comparison does not block CI.
  Report: api-contract/reports/2026-12-16T053907Z-origin-develop-a1b2c3d4e5f6.md
[PASS] TypeScript declarations are up to date: apps/ucm/prot/src/types/api (14 file(s))
```

### Reports

The run saves one file, named after its time and base revision
(`api-contract/reports/2026-12-16T053907Z-origin-develop-a1b2c3d4e5f6.md`):

```markdown
# API Warnings

**Application:** `ucm`
**Comparison:** `origin/develop` (a1b2c3d4e5f6) → working tree
**API folder:** `ucm/api`
**Result:** Completed — 2 warnings (1 breaking, 1 potential)

> These warnings are advisory and do not fail CI.

- **breaking** `POST /api/method/ucm.api.items.remove` — API path removed without deprecation
- **potential** `GET /api/method/ucm.api.items.list_items` — the `query` request parameter `status` became required
```

A finding is shown as a warning with a `breaking` (oasdiff `ERR`) or `potential` (`WARN`)
tag, with oasdiff's explanation. Informational changes are not part of the report.

Reports are saved only when asked for and when there are warnings: `--report` creates one
`<run>.md` file under `api-contract/reports`, `--report-dir DIR` writes `<run>.md` into that
folder or at the exact `.md` path passed. Without either, nothing is written and the command
says how to enable it. The file is an ordinary file inside the selected application's
repository, so it can be committed or ignored by the project as it prefers; nothing is added
to git automatically. `scripts/compare-api-contract.sh` wraps the command for developers and
CI.

### A new API folder

When `--api-folder` did not exist at `--revision`, the baseline is an empty contract: the
command says so, and the new endpoints are informational, so they do not appear as warnings.
A revision that cannot be resolved, a code base that cannot be generated, a missing oasdiff or
an unwritable report does fail the command (exit `2`).

### Getting oasdiff

`oasdiff` is an external CLI, not a Python package, so bench cannot install it with the app's
Python requirements. Nothing to do: the first `compare-api-contract` that cannot find it
downloads the release pinned in `pyproject.toml` (`oasdiff-version` plus `oasdiff-checksums`),
verifies the sha256 and installs it into `<bench>/.tools`, then runs `oasdiff --version` to
prove the binary works before comparing. The bench folder is mounted by the dev container, so
the host and every container share the same binary.

```bash
# reuse a binary that is already installed
bench compare-api-contract --app ucm --api-folder ucm/api --oasdiff /opt/tools/oasdiff

# air-gapped bench: install it yourself and forbid the download
OASDIFF_AUTO_INSTALL=0 bench compare-api-contract --app ucm --api-folder ucm/api
```

The lookup order is `--oasdiff PATH`, `$OASDIFF_BIN`, `PATH`, then `$GOBIN`,
`<bench>/.tools`, `<bench>/env/bin`, `~/go/bin`, `~/.local/bin`, `/usr/local/bin` and
`/usr/bin`; only when all of them miss does it download. When the download is impossible (no
network, unsupported platform, read-only bench) the command stops with the manual
alternatives: `go install github.com/oasdiff/oasdiff@latest`, a release from
[oasdiff releases](https://github.com/oasdiff/oasdiff/releases) unpacked onto `PATH` or into
`<bench>/.tools`, the container image, or `--oasdiff` / `$OASDIFF_BIN`. Nothing checks the
dependency on install, migrate or a request.

CI can let the command install it (the default) or install it explicitly and point at it:

```yaml
- name: Install oasdiff
  run: |
    curl -sSfL https://raw.githubusercontent.com/oasdiff/oasdiff/main/install.sh \
      | sh -s -- -b /usr/local/bin v1.45.0
    oasdiff --version
```

## test-api-contract

```bash
bench test-api-contract --app ucm --api-folder ucm/api \
  --url http://test.localhost:8000 \
  --auth-header "Authorization: token $TOKEN"
bench test-api-contract --spec-file build/ucm-openapi.json --url http://test.localhost:8000
bench test-api-contract --app ucm --api-folder ucm/api --url http://test.localhost:8000 --dry-run
```

It generates the specification with the same generator as `generate-api-contract`, writes a
copy whose `servers` are replaced by `--url`, and runs [Schemathesis](https://schemathesis.readthedocs.io/)
against the running site. With `--spec-file` the specification is used as it is: it is never
regenerated. Violations fail the command (exit `1`), unlike the advisory comparison.

> Schemathesis sends generated requests that can create, modify and delete records. Target a
> disposable test site only; `--url` has no default and must always be passed.

| Option              | Default | Meaning                                                                                                                   |
| ------------------- | ------- | ------------------------------------------------------------------------------------------------------------------------- |
| `--app`             | —       | Application whose contract is tested. Required unless `--spec-file` is passed.                                            |
| `--api-folder`      | —       | Test only this folder. Omit it to test every whitelisted method of the application. Only used with `--app`.               |
| `--spec-file`       | —       | Use this `.json` OpenAPI document, written earlier. It is never regenerated.                                              |
| `--url`             | **required** | Base URL of the running site. Overrides the `servers` of the specification.                                          |
| `--auth-header`     | —       | One header as `Name: value`, sent with every request. Redacted from logs and reports.                                      |
| `--max-examples`    | `10`    | Fuzzing examples per operation. Larger finds more, on a site that can lose its data.                                      |
| `--workers`         | `1`     | Concurrent workers, 1 to 64.                                                                                              |
| `--seed`            | —       | Random seed, so a failing run can be repeated.                                                                            |
| `--exclude-path`    | —       | Documented path to leave untested. Repeat for several.                                                                    |
| `--report-dir`      | —       | Write `<run>.md` and `<run>.json` here. Nothing is saved otherwise.                                                       |
| `--dry-run`         | off     | Validate the specification, the exclusions and the execution configuration; send no request.                              |
| `--schemathesis`    | —       | Path to the executable. Defaults to `$SCHEMATHESIS_BIN`, then `PATH`, the bench, then `uvx`. Nothing is installed.          |
| `--verbose`         | off     | Print discovery, generation and execution diagnostics.                                                                    |

```text
Runtime contract test
  Target: http://test.localhost:8000
  Operations: 12 selected
  Schemathesis sends generated requests, including requests that create, modify or delete records. ...
Runtime contract test: Failed — 3 failed checks across 1 operation
  Target: http://test.localhost:8000
  Operations tested: 12 (10 passed, 3 failed checks)
  Duration: 18.4 s
  Report: api-contract/runtime/2026-12-16T053907Z-ucm.md (+ 2026-12-16T053907Z-ucm.json)
  Runtime contract violations fail this command; fix them or exclude the endpoint.
```

### Reports

`--report-dir DIR` writes two files per run, named after its time and the application: a
Markdown report for humans and a JSON report for tools. Both list the target URL, the
application and API folder, the specification used, the Schemathesis version, the number of
operations tested, the passing and failing checks, the contract violations with their
operations, the failed endpoints, the duration, the seed and a reproduction command. The
authentication header never appears in either file. When `$GITHUB_STEP_SUMMARY` is set, the
Markdown report is appended to it.

### Schemathesis

`schemathesis` is an external CLI, not a Frappe dependency, and the app never installs it.
`--schemathesis PATH`, `$SCHEMATHESIS_BIN`, `PATH`, `<bench>/.tools`, `<bench>/env/bin`,
`~/.local/bin`, `/usr/local/bin`, `/usr/bin`, then `uvx`, in that order. The executable is
proven with `--version` before any request; when it is missing the command stops with the
installation options (`uvx schemathesis`, `pip install schemathesis`, `pipx install
schemathesis`). Schemathesis 4.x is required. Full guide: [runtime.md](runtime.md).

## Exit codes

| Code | Meaning                                                                                                                                                                        |
| ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `0`  | Success: the comparison ran, whatever it reported; declarations current; every runtime check passed.                                                                           |
| `1`  | TypeScript declarations missing or outdated (`--check` and `compare-api-contract --frontend-folder`), or runtime contract violations (`test-api-contract`).                    |
| `2`  | Invalid input, unknown app, missing option, discovery/generation/validation/write failure, missing oasdiff or schemathesis, or a failed comparison/run/report.                  |
