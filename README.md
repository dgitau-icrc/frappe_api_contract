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
- **A tool, not an app.** Two bench commands, no DocTypes, no tables, no hooks, no scheduled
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

The two commands work on any site of the bench, and without a site at all: the app does not
have to be installed on a site to generate or compare contracts. Install it only to serve the
`/swagger` page, which is a website route of the app:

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

| Tool                 | Used for                    | Comes from                                                     |
| -------------------- | --------------------------- | -------------------------------------------------------------- |
| Frappe framework     | everything                  | the bench                                                      |
| `openapi-typescript` | TypeScript declarations     | this app (`yarn install`)                                      |
| `prettier`           | formatting the declarations | the frontend folder's own install                              |
| `oasdiff`            | breaking-change detection   | automatic into `<bench>/.tools`, pinned in `pyproject.toml`; or `--oasdiff PATH` / `$OASDIFF_BIN` |
| Swagger UI assets    | the `/swagger` page         | `yarn build:swagger` (falls back to the pinned CDN)            |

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
bench compare-api-contract --app <app> --api-folder <folder> [--frontend-folder <path>] [--revision <git-ref>]
```

It reads the app from git at `--revision`, generates both contracts in a temporary directory
and runs `oasdiff breaking` for the baseline. Without `--revision` the baseline is the branch
the checkout tracks, on whichever remote it tracks (`upstream/develop`, `origin/main`, …), then
the current branch of the first remote, then `HEAD`:

| Question                                | How                                                                                                                 |
| --------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| Did the API break?                      | `oasdiff breaking` comparing `--revision` with the working tree (`--fail-on ERR` or `WARN`).                        |
| Are the committed declarations current? | With `--frontend-folder`: regenerate from the code into a temporary directory and compare with the committed files. |

Both checks fail the command with exit `1`. Nothing is written or committed.

```text
ERR new-required-request-parameter status /api/method/ucm.api.items.list_items
Breaking API changes detected against 'upstream/develop' (oasdiff --fail-on ERR).
[PASS] TypeScript declarations are up to date: apps/ucm/prot/src/types/api (14 file(s))
```

### What `--fail-on` does

`--fail-on` is passed straight to `oasdiff breaking` and chooses the levels that fail the
command. oasdiff grades each change: `ERR` is a definite break, `WARN` is a break it cannot
confirm from the specification alone, and `INFO` is not breaking. `oasdiff breaking` reports
`ERR` and `WARN`, so those are the two accepted values here.

| Value | Fails (exit `1`) on | Typical use |
| ----- | ------------------- | ----------- |
| `ERR` (default) | `ERR` changes: removed endpoints, newly required parameters, removed response properties, incompatible types. | The CI gate. |
| `WARN` | `ERR` and `WARN` changes: everything above, plus changes oasdiff cannot confirm. | A stricter gate. |

A definite `ERR` change exits `1` even when `--fail-on` is omitted, because `ERR` is the
default. With `ERR`, a report that contains only `WARN` lines is printed and the command exits
`0`; pass `WARN` to make that report fail too. The line after the report names the level used:

```text
Breaking API changes detected against 'upstream/develop' (oasdiff --fail-on ERR).
```

In CI the exit code is the gate:

```yaml
- name: No breaking API change
  run: |
    bench compare-api-contract \
      --app ucm --api-folder ucm/api \
      --revision origin/${{ github.base_ref }} \
      --fail-on ERR
```

`--fail-on` accepts `ERR` and `WARN` only; any other value is a usage error (exit `2`).

In CI the checkout is detached, so name the target branch; locally the default is the branch
the checkout tracks:

```bash
bench compare-api-contract --app ucm --api-folder ucm/api --revision upstream/develop
```

The command installs `oasdiff` into `<bench>/.tools` from the release pinned in
`pyproject.toml` (`[tool.frappe-api-contract]`) when it is not already available, then runs
`oasdiff --version` to prove the binary works before comparing. Point at an existing binary
with `--oasdiff PATH` or `$OASDIFF_BIN`; otherwise it is looked up on `PATH`, then in `$GOBIN`,
`<bench>/.tools`, `<bench>/env/bin`, `~/go/bin`, `~/.local/bin`, `/usr/local/bin` and
`/usr/bin`. Set `OASDIFF_AUTO_INSTALL=0` to forbid the download on an air-gapped bench.

Options and CI usage: [docs/commands.md](docs/commands.md#compare-api-contract),
[docs/ci.md](docs/ci.md).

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
validation, both commands (including the frontend check in `compare`), check mode, `oasdiff`,
and the `/swagger` context.

CI runs it twice: the full bench in `.github/workflows/ci.yml` (with a fixture contract
through both commands) and the standalone suite in `.github/workflows/unit.yml`, beside a
static check of the `/swagger` page. [CONTRIBUTING.md](CONTRIBUTING.md#continuous-integration)
lists every workflow.

## Documentation

| Document                                 | Contents                                                                                     |
| ---------------------------------------- | -------------------------------------------------------------------------------------------- |
| [docs/commands.md](docs/commands.md)     | Every option, output rule, paths, examples, exit codes, both commands.                       |
| [docs/generation.md](docs/generation.md) | Discovery rules, DocType methods, OpenAPI shape, annotations, TypeScript layout, check mode. |
| [docs/swagger.md](docs/swagger.md)       | The `/swagger` page: navigation, filters, Try it out, troubleshooting.                       |
| [docs/ci.md](docs/ci.md)                 | Pull-request and integration workflows.                                                      |
| [CONTRIBUTING.md](CONTRIBUTING.md)       | Local setup, tests, linting, how to propose a change.                                        |
| [SECURITY.md](SECURITY.md)               | Supported versions and how to report a vulnerability.                                        |
| [SUPPORT.md](SUPPORT.md)                 | Where to ask questions and what to include.                                                  |

## Licence

[gpl-3.0](license.txt)
