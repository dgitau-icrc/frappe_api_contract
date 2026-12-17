<!-- markdownlint-disable MD013 -->

# Frappe API Contract

`frappe_api_contract` is a developer tooling for Frappe apps that automatically discovers whitelisted API methods, generates OpenAPI specifications, produces TypeScript declarations for frontend consumers, and validates API contracts to detect breaking changes. Includes an interactive, searchable Swagger documentation interface for exploring and testing published APIs.

- **One source of truth.** Python source → OpenAPI → TypeScript. The types come from the
  contract, never from the annotations directly, so the frontend cannot drift from the
  documented API.
- **Two scopes.** `--api-folder` documents one API package; omit it to document every
  whitelisted method of the application, DocType controller methods included.
- **Three outputs.** Publish the JSON to a site (`bench --site …`), write it to a file
  (`--spec-file`), generate the declarations (`--frontend-folder`). Any combination works;
  at least one is required when generating, and `--check` writes nothing.
- **Examples included.** Request bodies and responses carry example JSON derived from
  defaults and annotations, so Swagger UI is usable without writing examples by hand.
- **A tool, not an app.** Three bench commands, no DocTypes, no tables, no hooks, no scheduled
  jobs. Nothing runs on install, migrate or request.

What is documented:

| Source                                       | Becomes                                                                                                      |
| -------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `@frappe.whitelist()` module-level functions | `GET`/`POST`/… `/api/method/<dotted.path>`                                                                   |
| Whitelisted DocType controller methods       | the shared `POST /api/method/run_doc_method` operation, with a `DocType / Method / Arguments / Access` table |
| Everything else                              | ignored                                                                                                      |

DocType controller methods are JSON-only; they never produce TypeScript.

## Installation

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app https://github.com/icrc/frappe_api_contract --branch develop
cd apps/frappe_api_contract && yarn install   # openapi-typescript and Swagger UI
```

The three commands work on any site of the bench, and without a site at all: the app does not
have to be installed on a site to generate, compare or test contracts. Install it only to
serve the `/swagger` page, which is a website route of the app:

```bash
bench --site dev.localhost install-app frappe_api_contract
```

No Python dependencies of its own; it never installs global packages and never edits another
project's manifest. Breaking-change detection needs the external `oasdiff` CLI: the command
downloads the release pinned in `pyproject.toml` into `<bench>/.tools` (checksum verified) the
first time it runs, so there is no manual step. `--oasdiff PATH` or `$OASDIFF_BIN` reuse an
existing binary, and `OASDIFF_AUTO_INSTALL=0` turns the download off.

```bash
# optional: install it yourself instead of letting the command do it
go install github.com/oasdiff/oasdiff@latest     # into $(go env GOPATH)/bin
oasdiff --version                                # proves the installation
```

Alternatively unpack a release from
[oasdiff releases](https://github.com/oasdiff/oasdiff/releases) onto `PATH` or into
`<bench>/.tools`, which both the host and the containers see.

| Tool                 | Used for                     | Comes from                                                                                        |
| -------------------- | ---------------------------- | ------------------------------------------------------------------------------------------------- |
| Frappe framework     | everything                   | the bench                                                                                         |
| `openapi-typescript` | TypeScript declarations      | this app (`yarn install`)                                                                         |
| `prettier`           | formatting the declarations  | the frontend folder's own install                                                                 |
| `oasdiff`            | breaking-change detection    | automatic into `<bench>/.tools`, pinned in `pyproject.toml`; or `--oasdiff PATH` / `$OASDIFF_BIN` |
| `schemathesis`       | runtime contract testing     | an existing installation, `$SCHEMATHESIS_BIN`, `PATH`, the bench, or `uvx` — never installed     |
| Swagger UI assets    | the `/swagger` page          | `yarn build:swagger` (falls back to the pinned CDN)                                               |

## Contract generation

```bash
bench generate-api-contract --app <app> [--api-folder <folder>] [--frontend-folder <path>] [--spec-file <file>]
```

Pick any combination of outputs — at least one is required:

| Goal                                  | Command                                                                                                  |
| ------------------------------------- | -------------------------------------------------------------------------------------------------------- |
| Served at `/swagger` + frontend types | `bench --site dev.localhost generate-api-contract --app ucm --api-folder ucm/api --frontend-folder prot` |
| JSON artifact for another tool        | `bench generate-api-contract --app ucm --spec-file build/ucm-openapi.json`                               |
| Frontend types only, no JSON          | `bench generate-api-contract --app ucm --api-folder ucm/api --frontend-folder prot`                      |
| Whole app, DocType methods included   | `bench generate-api-contract --app ucm --spec-file build/ucm-openapi.json` (no `--api-folder`)           |
| CI: declarations must be current      | `bench generate-api-contract --app ucm --api-folder ucm/api --frontend-folder prot --check`              |

| Option              | Default         | Meaning                                                                         |
| ------------------- | --------------- | ------------------------------------------------------------------------------- |
| `--app`             | **required**    | Installed application to document.                                              |
| `--api-folder`      | —               | Document only this folder. Omit it for the whole application.                   |
| `--frontend-folder` | —               | Write the TypeScript declarations here. Omit it to skip them.                   |
| `--frontend-output` | `src/types/api` | Folder inside the frontend for one `.ts` per module. Needs `--frontend-folder`. |
| `--spec-file`       | —               | Write the JSON to this file.                                                    |
| `--check`           | off             | Validate the committed declarations without writing anything.                   |
| `--verbose`         | off             | Print discovery and generation diagnostics.                                     |

| Output                             | Written when                                               |
| ---------------------------------- | ---------------------------------------------------------- |
| `sites/<site>/openapi/<app>.json`  | `bench --site` is used; this is what `/swagger` serves.    |
| `--spec-file`                      | Passed. `--check` never writes it.                         |
| `<frontend>/src/types/api/**/*.ts` | `--frontend-folder` is passed. `--check` compares instead. |

Every relative path is read from the app root, `apps/<app>/`: `--api-folder ucm/api` is
`apps/ucm/ucm/api`, `--frontend-folder prot` is `apps/ucm/prot`, and
`--spec-file build/openapi.json` is `apps/ucm/build/openapi.json`. The API folder must stay
inside the app's Python package.

`--check` runs the whole pipeline in memory: it never writes, publishes or commits, and exits
`1` when the declarations are missing or differ. It needs no output destination. Details:
[docs/commands.md](docs/commands.md#generate-api-contract), rules:
[docs/generation.md](docs/generation.md).

## Contract comparison

```bash
bench compare-api-contract --app <app> --api-folder <folder> \
  [--report | --report-dir api-contract/reports]
```

It generates the contract from the code at `--revision`, generates the one from the working
tree, and lists the **warnings** between them. Nothing is read from a committed JSON: the
baseline is what the code at that revision produces. Only errors and warnings are reported —
informational changes stay in the detailed oasdiff changelog — and a renamed field is one
warning, not a removal plus an addition. A dropped name and an added one on the same endpoint
are paired when they differ by a couple of characters or one continues the other, so
`image` → `imagesssk` counts as a rename.

**The comparison is advisory.** oasdiff is never given `--fail-on`, so breaking (`ERR`) and
potentially breaking (`WARN`) changes are reported as warnings and the command exits `0`.
Review them and decide; they do not block CI. A run without warnings is not proof that the
API is backward compatible.

| Question                                | How                                                                                                                                                                                                                     |
| --------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Which warnings does the API raise?      | `oasdiff changelog`, `oasdiff breaking` and `oasdiff diff`, as short warning reports.                                                                                                                                   |
| What is the baseline?                   | The specification generated from the code at `--revision`; a newly added API folder is compared against an empty contract.                                                                                              |
| Are the committed declarations current? | With `--frontend-folder`: regenerate from the code into a temporary directory and compare with the committed files. That check, like `generate-api-contract --check`, still exits `1` — it is the synchronization gate. |

Without `--revision` the baseline is the branch the checkout tracks (`upstream/develop`,
`origin/main`, …), then the current branch of the first remote, then `HEAD`. A missing
`remote/branch` is fetched first, so a pull request can compare against its target branch.

```text
API warnings against 'upstream/develop' (a1b2c3d4e5f6)
  3 warnings (2 breaking, 1 potential) — advisory only, they never fail this command.
  Advisory: review the warnings; the comparison does not block CI.
  Report: api-contract/reports/2026-12-16T053907Z-origin-develop-a1b2c3d4e5f6.md
```

### Reports

Nothing is written unless a report is asked for, and only when there are warnings:

```bash
bench compare-api-contract ... --report              # one .md file per run, under api-contract/reports
bench compare-api-contract ... --report-dir api-contract/reports
```

`--report` creates one Markdown file for this run, named after its time and base revision
(`api-contract/reports/2026-12-16T053907Z-origin-develop-a1b2c3d4e5f6.md`), inside the
selected application's repository. A run without warnings saves nothing. `--report-dir DIR`
writes `<run>.md` into that folder, or at the exact `.md` path passed.

| File | Content |
| ---- | ------- |
| `<time>-<revision>-<commit>.md` | The warnings: context, the count, and one line per warning tagged `breaking` or `potential`, with oasdiff's explanation. |

Each finding is shown as a warning with a `breaking` (oasdiff `ERR`) or `potential`
(`WARN`) tag. The file is an ordinary Markdown file inside the application's repository:
commit it if the project keeps it, ignore it if it does not. Nothing is added to git
automatically.

### The script

`scripts/compare-api-contract.sh` is what developers and CI run; it forwards to the command.

```bash
./scripts/compare-api-contract.sh --report                          # one .md file per run, committable
./scripts/compare-api-contract.sh --report-dir api-contract/reports
./scripts/compare-api-contract.sh --revision origin/develop --report
```

Every option has an `API_CONTRACT_*` environment variable (`API_CONTRACT_REPORT`,
`API_CONTRACT_REPORT_DIR`, `API_CONTRACT_REVISION`, …); `--help` lists them. Settings:
application, API folder, base revision, report location, whether reports are saved, and the
GitHub Actions summary file (`$GITHUB_STEP_SUMMARY` by default).

A failed comparison — unavailable revision, code that cannot be generated, missing oasdiff,
failed report publication — still exits `2`. Only the outcome "the comparison ran and found
warnings" is advisory.

In CI the comparison follows the `--check` gate, saves each run as
`api-contract/reports/<run>.md` with `--report`, appends the summary to the run and uploads
`api-contract/reports` as the `api-contract-report` artifact; see [docs/ci.md](docs/ci.md).

The command installs `oasdiff` into `<bench>/.tools` from the release pinned in
`pyproject.toml` (`[tool.frappe-api-contract]`) when it is not already available, then runs
`oasdiff --version` to prove the binary works before comparing. Point at an existing binary
with `--oasdiff PATH` or `$OASDIFF_BIN`; otherwise it is looked up on `PATH`, then in `$GOBIN`,
`<bench>/.tools`, `<bench>/env/bin`, `~/go/bin`, `~/.local/bin`, `/usr/local/bin` and
`/usr/bin`. Set `OASDIFF_AUTO_INSTALL=0` to forbid the download on an air-gapped bench.

Options and CI usage: [docs/commands.md](docs/commands.md#compare-api-contract),
[docs/ci.md](docs/ci.md).

## Runtime contract testing

```bash
bench --site development.localhost test-api-contract --app <app> --api-folder <folder> \
  [--auth guest|password|token|custom]
```

It runs the contract against the **running site**: [Schemathesis](https://schemathesis.readthedocs.io/)
generates requests for every documented operation and verifies the responses against the
schema, so server errors, undocumented status codes, wrong content types and schema
violations are caught. The specification is the one the app already generates, or the file
`--spec-file` names — which is never regenerated.

`--site` alone is enough: the command reads the bench, validates the site, finds the web port
in the `Procfile` (`webserver_port` as the fallback, `8000` last), proves the port answers,
and sends the requests to `http://127.0.0.1:<port>` with `X-Frappe-Site-Name`, so multi-site
benches and names local DNS cannot resolve work. The production `nginx_port` is never used,
and a site's public `host_name` is never the local target. `--url` overrides the discovery.

```text
bench --site development.localhost test-api-contract --app ucm --api-folder ucm/api
bench --site development.localhost test-api-contract --app ucm --api-folder ucm/api --auth password
bench test-api-contract --spec-file build/ucm-openapi.json --url http://127.0.0.1:8000 --site development.localhost
```

| Mode       | Credentials                                   | Sent                                              |
| ---------- | --------------------------------------------- | ------------------------------------------------- |
| `guest`    | — (default)                                   | no credentials and no login request               |
| `password` | `FRAPPE_USERNAME`, `FRAPPE_PASSWORD`          | `sid` cookie and `X-Frappe-CSRF-Token`            |
| `token`    | `FRAPPE_API_KEY`, `FRAPPE_API_SECRET`         | `Authorization: token <key>:<secret>`             |
| `custom`   | `--auth-header "Name: value"` (repeatable)    | exactly those headers, `${ENV_VAR}` expanded      |

| Option           | Default               | Meaning                                                                                 |
| ---------------- | --------------------- | ---------------------------------------------------------------------------------------- |
| `--site`         | —                     | Frappe site name; the bench, port and URL are discovered from it. Required with no `--url`. |
| `--url`          | —                     | Explicit target; skips the port discovery. `--site` still routes the request.              |
| `--auth`         | auto (`guest`)        | `guest`, `password`, `token` or `custom`. Omit it: the credentials select the mode.        |
| `--username`     | `$FRAPPE_USERNAME`    | Password mode user.                                                                        |
| `--password`     | `$FRAPPE_PASSWORD`    | Password mode password; prefer the variable.                                               |
| `--api-key`      | `$FRAPPE_API_KEY`     | Token mode key.                                                                            |
| `--api-secret`   | `$FRAPPE_API_SECRET`  | Token mode secret.                                                                         |
| `--auth-header`  | —                     | Custom mode header; repeatable, `${ENV_VAR}` expanded.                                     |
| `--app`          | —                     | Application whose contract is tested. Required unless `--spec-file` is passed.              |
| `--api-folder`   | —                     | Test only this folder. Omit it for the whole application. Used with `--app`.                |
| `--spec-file`    | —                     | An existing OpenAPI JSON file, used as it is.                                              |
| `--max-examples` | `10`                  | Fuzzing examples per operation.                                                            |
| `--workers`      | `1`                   | Concurrent workers, 1 to 64.                                                               |
| `--seed`         | —                     | Seed for a reproducible run.                                                               |
| `--exclude-path` | —                     | Path to leave untested. Repeat for several.                                                |
| `--report-dir`   | —                     | Write `<run>.md` and `<run>.json` here. Nothing is saved otherwise.                         |
| `--dry-run`      | off                   | Resolve the URL and validate the credentials; send no test request.                         |
| `--schemathesis` | —                     | Executable path; defaults to `$SCHEMATHESIS_BIN`, `PATH`, the bench, then `uvx`.             |

**Authentication.** Password mode performs the real Frappe exchange: `POST /api/method/login`,
keep the `sid` cookie in memory, read the CSRF token the desk page publishes, verify with
`/api/method/frappe.auth.get_logged_user`, and log out in a `finally` block — also when the run
fails. A rejected login exits `2`, which is never confused with a contract violation.
`--auth` may be omitted: `--username`/`--password` select password authentication,
`--api-key`/`--api-secret` select token authentication and `--auth-header` selects custom;
conflicting credentials, or half of a pair, are rejected before any request.

**Frappe-aware tests.** The contract documents every status code Frappe answers with (`400`,
`401`, `403`, `404`, `409`, `415`, `417`, `429`, `500`) with the shared `FrappeError` schema,
and the generated `schemathesis.toml` accepts Frappe's validation answers (`417`, `404`, …)
for a well-formed request. A `frappe.throw` or a missing document is therefore not reported as
a contract violation; a `500` is — it means the method must validate its input. The
"schema-violating request accepted" check is off by default, because Frappe coerces query
values (`cint`, `sbool`); `--test-invalid-input` enables it for strictly validating endpoints.
Details and the failure codes: [docs/runtime.md](docs/runtime.md#why-a-runtime-run-can-fail).

**Safety.** Schemathesis generates requests that can create, modify and delete records, and
password or token authentication exercises the permissions of that Frappe user. Use a
disposable test site, never production: `--url` has no default, the specification copy names
the target as its only server, and `--exclude-path`, `--max-examples` and `--workers` bound
the run.

**Security.** Credentials never appear in logs or reports, and never in the Schemathesis
command line: headers travel through a temporary `schemathesis.toml` (`0600`, `${ENV}`
placeholders resolved in the child's environment) that is deleted after the run.

**Exit codes.** `0` when every enabled check passed, `1` for runtime contract violations, `2`
for a configuration, dependency, discovery, authentication or execution error. The comparison
stays advisory; this command is the enforcement point for a running site.

**Reports.** `--report-dir` writes a Markdown and a JSON report: target and site,
authentication mode and user, application and API folder, operations tested, passing and
failing checks, contract violations, failed endpoints, duration, seed and reproduction
information. `$GITHUB_STEP_SUMMARY` receives the Markdown report when it is set. Nothing is
written otherwise.

`schemathesis` is not a dependency of the app and is never installed by bench; an existing
installation or `uvx` is enough. Full guide: [docs/runtime.md](docs/runtime.md).

## Swagger UI

```text
http://dev.localhost:8000/swagger          every contract published for the site
http://dev.localhost:8000/swagger?app=ucm  one application
```

- Live search across path, method, summary and tag, with highlighted matches.
- Clickable HTTP-method filters that also hide non-matching operations in Swagger UI.
- Endpoints grouped by tag, expand/collapse per group or all at once, deep links, theme toggle,
  JSON download, example JSON and Try it out.
- No site name, folder path or server selector is shown; requests go back to the page's origin.
- Logged-in users only, never cached.

Full guide: [docs/swagger.md](docs/swagger.md).

## Tests

```bash
bench --site test_site run-tests --app frappe_api_contract --coverage  # in a bench
coverage run -m unittest discover -s frappe_api_contract/tests -t .    # standalone, with the frappe stub
coverage report                                                       # fails below 95%
```

The suite is database-free. It covers discovery and both scopes, DocType controller methods,
annotations and examples, OpenAPI structure and validation, TypeScript generation and
validation, all three commands (including the frontend check in `compare`), check mode,
`oasdiff` and its reports, Schemathesis detection, argument building, redaction, report
rendering and exit codes, bench/site/port discovery with its Procfile and configuration
fallbacks, the four authentication modes and the Frappe session lifecycle (login, CSRF,
verification and logout) — with the HTTP requests and the tool itself faked, so no site and
no API request is needed — and the `/swagger` context.

CI runs it twice: the full bench in `.github/workflows/ci.yml` (with a fixture contract
through both commands) and the standalone suite in `.github/workflows/unit.yml`, beside a
static check of the `/swagger` page. [CONTRIBUTING.md](CONTRIBUTING.md#continuous-integration)
lists every workflow.

## Documentation

| Document                                 | Contents                                                                                     |
| ---------------------------------------- | -------------------------------------------------------------------------------------------- |
| [docs/commands.md](docs/commands.md)     | Every option, output rule, paths, examples, exit codes, all three commands.                  |
| [docs/generation.md](docs/generation.md) | Discovery rules, DocType methods, OpenAPI shape, annotations, TypeScript layout, check mode. |
| [docs/runtime.md](docs/runtime.md)       | Runtime contract testing: Schemathesis, installation, authentication, safety, reports, CI.   |
| [docs/swagger.md](docs/swagger.md)       | The `/swagger` page: navigation, filters, Try it out, troubleshooting.                       |
| [docs/ci.md](docs/ci.md)                 | The `--check` gate, the advisory API change report, the summary and the artifact.            |
| [CONTRIBUTING.md](CONTRIBUTING.md)       | Local setup, tests, linting, how to propose a change.                                        |
| [SECURITY.md](SECURITY.md)               | Supported versions and how to report a vulnerability.                                        |
| [SUPPORT.md](SUPPORT.md)                 | Where to ask questions and what to include.                                                  |

## Licence

[gpl-3.0](license.txt)
