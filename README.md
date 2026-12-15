# Frappe API Contract

Generate an OpenAPI 3 specification for the whitelisted methods of a Frappe application,
publish it at `/swagger`, and generate the TypeScript declarations a frontend consumes.

`frappe_api_contract` is a developer tool: two bench commands and a read-only website page,
with no DocTypes, database tables, scheduled jobs or runtime hooks. Nothing is generated
during `bench install-app`, `migrate` or site start-up; a contract exists only when a
developer or a CI job runs a command.

- **Site optional.** With `--site` the document is published for `/swagger`. Without it
  nothing is published, and the command still writes the frontend types and/or a JSON file.
- **Two scopes.** Document one API package (`--scope api`), or every whitelisted method of
  the application, DocType controller methods included (`--scope app`).
- **Types only where they belong.** TypeScript is generated for the API folder; DocType
  methods are documented in the JSON and never typed.
- **A real navigation.** `/swagger` ships a searchable sidebar, per-module groups,
  deep-linkable operations, dark mode and a JSON download.

## Quick start

```bash
# 1. Document the API package, publish for /swagger, refresh the frontend types.
bench --site dev.localhost generate-api-contract \
  --app ucm \
  --api-folder ucm/api \
  --frontend-folder prot

# 2. Document every whitelisted method of the app, DocType methods included, as JSON only.
bench generate-api-contract --app ucm --scope app --spec-file build/ucm-openapi.json

# 3. Types only: no site, no JSON file.
bench generate-api-contract --app ucm --api-folder ucm/api --frontend-folder prot

# 4. Prove the committed types match the code (safe in CI, never writes).
bench generate-api-contract --app ucm --api-folder ucm/api --check
```

Every relative path is read from the application root, `apps/<app>/`, never from the bench.
`--api-folder ucm/api` is `apps/ucm/ucm/api`, `--frontend-folder prot` is `apps/ucm/prot`,
and `--spec-file build/openapi.json` is `apps/ucm/build/openapi.json`.

## What it generates

```text
Python API modules (*only* the folder you pass, or the whole app with --scope app)
        |
        v
API discovery      whitelisted functions, DocType controller methods, signatures, annotations
        |
        v
OpenAPI generator  /api/method/<dotted.path>, run_doc_method, schemas, components
        |
        +--> sites/<site>/openapi/<app>.json   published for /swagger (with --site)
        +--> build/openapi.json                JSON artifact (--spec-file)
        |
        v
openapi-typescript  one document slice per API module (API folder only)
        |
        v
prettier            the frontend's own installation, config and plugins
        |
        v
frontend/src/types/api/
├── index.ts            one namespace per module
├── user_access.ts      one file per API module, mirroring the api folder
└── reports/monthly.ts
```

| Output                            | Written when                                            |
| --------------------------------- | ------------------------------------------------------- |
| `sites/<site>/openapi/<app>.json` | `--site` is passed; this is what `/swagger` serves.     |
| `--spec-file`                     | Always when requested, with or without a site.          |
| `frontend/src/types/api/**/*.ts`  | A frontend and an API folder are resolved, and `--skip-frontend-types` is not passed. |

The OpenAPI document is the single source of truth for the types: TypeScript is never
generated from Python annotations directly, so the frontend contract cannot drift from the
documented backend API. The specification is not written into the application repository
unless you ask for `--spec-file`; the declarations are what the repository carries.


## Scopes

### `--scope api` (default)

`--api-folder` is the hard boundary. Only `*.py` files below it are examined, and that same
folder is what the TypeScript declarations mirror. This is the right scope for an
application that keeps its frontend APIs in one package.

### `--scope app`

The whole application package is examined:

- every module-level `@frappe.whitelist()` function anywhere in the app becomes a real
  `/api/method/<dotted.path>` endpoint — including functions that live in
  `<module>/doctype/...` modules;
- the whitelisted methods of DocType controllers are collected and documented in one
  `POST /api/method/run_doc_method` operation, with `dt`/`method` enums, argument schemas and
  a `DocType | Method | Arguments | Access` table in its description;
- tests, patches, translations, templates, public assets and `__pycache__` are skipped.

With `--scope app`, `--api-folder` is no longer scanned: it only tells the generator which
modules may become TypeScript declarations. Since a DocType controller never lives in the
API folder, **DocType methods appear in the JSON and never in the TypeScript**. Use
`--exclude-doctype-methods` to leave them out of the JSON too, and `--skip-frontend-types`
to write only the JSON.

See [docs/generation.md](docs/generation.md#scopes) for the full discovery rules and for how
controller methods are shaped in the document.

## Commands

| Command                 | Purpose                                                       |
| ----------------------- | ------------------------------------------------------------- |
| `generate-api-contract` | Discover APIs, build the document, write the outputs.         |
| `compare-api-contract`  | Fail on a breaking change against a git revision, with `oasdiff`. |

`generate-api-contract`, in short:

| Option                                                   | Default          | Description |
| -------------------------------------------------------- | ---------------- | ----------- |
| `--app`                                                  | required         | Application to document. |
| `--scope [api\|app]`                                       | `api`            | API folder only, or every whitelisted method of the application. |
| `--api-folder`                                           | `<package>/api`  | Scanned folder (scope `api`); TypeScript boundary (scope `app`). |
| `--include-doctype-methods` / `--exclude-doctype-methods` | included         | Scope `app` only; JSON only. |
| `--frontend-folder`                                      | `<app>/frontend` | Receives the declarations; absolute paths are allowed. |
| `--frontend-output`                                      | `src/types/api`  | Folder, relative to the frontend, that receives one `.ts` per module. |
| `--skip-frontend-types`                                  | off              | Never write the declarations. |
| `--spec-file`                                            | —                | Also write the JSON document to this `.json` file. |
| `--check`                                                | off              | Verify without writing; exit 1 when outdated. |
| `--verbose`                                              | off              | Print discovery and generation diagnostics. |

Exit codes: `0` success, `1` check failed or breaking change, `2` invalid input or a
generation failure. The complete reference — path resolution, prompts, every option, every
example — is in [docs/commands.md](docs/commands.md).

## The `/swagger` page

```text
http://dev.localhost:8000/swagger
http://dev.localhost:8000/swagger?app=ucm
```

`/swagger` serves the contracts published **for the current site**, with:

- a sticky top bar: application selector, contract version and operation count, search,
  expand/collapse all, JSON download and a light/dark theme;
- a sidebar listing every published app, clickable HTTP-method filters with counts, and
  every endpoint grouped by tag, with method badges and summaries;
- live search while typing (path, method, summary and tag; every term must match; matches
  highlighted) that combines with the method filters; `/` focuses the search, `Esc` clears
  the filters and `↑`/`↓`/`Enter` walk the visible endpoints;
- expand/collapse all from the top bar for the Swagger UI operations, and from the sidebar
  heading for the navigation groups (each control leaves the other side alone);
- clicking an endpoint expands its tag and operation and scrolls the main pane to it, below
  the sticky top bar; the hash becomes `#/<tag>/<operationId>`;
- Swagger UI wired for the page: no server selector or base URL is rendered (the document's
  `servers` is dropped), the session cookie is sent, non-GET requests carry
  `X-Frappe-CSRF-Token`, **Authorize** supports the `frappe_token` scheme, and every
  operation shows example JSON built from the annotations and defaults;
- a `DocType methods` group when the contract was generated with `--scope app`.

It requires a logged-in user, is never cached and is not in the sitemap. It never prints a
site name, a folder path or a base URL. When nothing has been published it shows the exact
command to run. Details and troubleshooting: [docs/swagger.md](docs/swagger.md).


## Check mode and CI

`--check` runs the whole pipeline in memory and in a temporary directory:

```text
API contract check

[PASS] API discovery (12 endpoint(s))
[PASS] DocType controller methods (4 method(s))
[PASS] OpenAPI generation
[PASS] OpenAPI validation
[PASS] TypeScript declarations are up to date: apps/ucm/prot/src/types/api (14 file(s))

Contract validation successful.
```

Any difference is reported as `[FAIL] TypeScript declarations are outdated` (with the
number of changed and stale files) or `[FAIL] TypeScript declarations are missing`, a hint
to regenerate is printed and the command exits with status 1. Check mode never writes into
the repository, never publishes to the site, never writes `--spec-file`, never creates output
directories and never touches package files; its temporary directory is removed even when
generation fails. `--verbose` lists the changed and stale files and shows the first diff.

Check mode also works **without a site**, which makes CI jobs simpler:

```bash
bench generate-api-contract --app ucm --api-folder ucm/api --check
bench compare-api-contract --app ucm --api-folder ucm/api --revision origin/develop
```

Ready-to-copy GitHub Actions workflows are in [docs/ci.md](docs/ci.md).

## Annotations and TypeScript

Annotations drive the schemas: primitives, `Optional`/`Union`, `Literal`, enums,
`TypedDict`, dataclasses, Pydantic models, `Annotated` descriptions, collections, tuples,
`TypeVar` and `NewType`. `Any`, unresolved forward references and unsupported classes become
an open object **plus a diagnostic**; nothing is silently turned into a string. The full
table is in [docs/generation.md](docs/generation.md#supported-annotations).

TypeScript declarations mirror the API folder, one file per module plus an `index.ts` barrel
that exposes every module under its own namespace:

```ts
import type { user_access, reports_monthly } from "@/types/api";

type Paths = user_access.paths;
type Search = reports_monthly.operations["ucm_api_reports_monthly_get_get"];
```

They are produced by `openapi-typescript` from a per-module slice of the document, formatted
with the frontend's own prettier, and stale files are pruned. Details:
[docs/generation.md](docs/generation.md#typescript-generation).

## Installation

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app https://github.com/icrc/frappe_api_contract --branch develop
bench install-app frappe_api_contract
cd apps/frappe_api_contract && yarn install
```

The app ships no Python dependencies of its own: it uses the Frappe framework and the
standard library, and it owns the Node tooling it needs. Run `yarn install` once after
`get-app` (and again after a `yarn.lock` change) so `openapi-typescript` is available.

| Tool                 | Needed for                                                        | Where it comes from |
| -------------------- | ----------------------------------------------------------------- | ------------------- |
| Frappe framework     | everything                                                        | the bench |
| `openapi-typescript` | TypeScript declarations                                           | **this app**, installed with yarn |
| Node.js (`node`)     | running the bundled `openapi-typescript`                          | the bench image / development container |
| `prettier`           | formatting the declarations like the frontend repository does     | the frontend folder's own installation |
| `oasdiff` (>= 1.1)   | breaking-change detection                                         | `<bench>/.tools`, `go install`, a release binary, or `--oasdiff PATH` |
| Swagger UI assets    | the `/swagger` page                                               | `yarn build:swagger` copies them into `public/dist` |

`frappe_api_contract` never installs global packages and never edits another project's
`package.json` or lockfile: it runs its own copy of `openapi-typescript`, formats the result
with the prettier already installed in the frontend folder, and writes the result where you
point it. Without a prettier next to the declarations they are written exactly as
`openapi-typescript` emits them, and a warning says so.


## Documentation

| Document                                   | Contents |
| ------------------------------------------ | -------- |
| [docs/commands.md](docs/commands.md)       | Complete CLI reference: options, path resolution, prompts, exit codes, examples, `compare-api-contract`. |
| [docs/generation.md](docs/generation.md)   | Discovery rules for both scopes, DocType controller methods, the OpenAPI shape, supported annotations, TypeScript layout, check mode. |
| [docs/swagger.md](docs/swagger.md)         | The `/swagger` page: navigation, search, themes, deep links, Try it out, assets, troubleshooting. |
| [docs/ci.md](docs/ci.md)                   | Pull-request and integration workflows, `oasdiff`, rules for CI. |

## Tests

```bash
bench --site test_site run-tests --app frappe_api_contract
```

The suite is database-free: when the framework is present it is used as is, otherwise
`tests/support.py` installs a minimal `frappe` stub, so the same tests also run with plain
`python -m unittest`:

```bash
cd apps/frappe_api_contract
python -m unittest discover -s frappe_api_contract/tests -t .
```

Covered: discovery and its boundaries, both scopes and DocType controller methods, decorator
metadata, import failures, duplicate modules, annotation conversion, OpenAPI structure and
validation (including `run_doc_method`), TypeScript generation, prettier and package-manager
detection, check mode (including "no file is modified"), the CLI options, prompts, site-less
runs, `--spec-file`, `--skip-frontend-types`, the git-history baseline used by
`compare-api-contract`, the `/swagger` context and navigation, and an end-to-end run that
detects a changed contract and a breaking change.

## Known limitations

- Generation needs Frappe importable so application modules can be imported the way Frappe
  imports them at request time. A site is not required, but the app has to be part of the
  bench (`bench --site` connects when a site is given so publishing works).
- `--scope app` imports every module that declares a whitelisted method. A module with
  import-time side effects is executed, so keep such work out of import time.
- Only whitelisted module-level functions and DocType controller methods are documented.
  Whitelisted methods of other classes are not reachable over HTTP and are therefore skipped.
- Annotations are read from the running function. Unresolvable forward references become
  open objects with a diagnostic rather than a guessed schema.
- Frappe delivers request values as strings, so a documented `integer` query parameter
  still reaches Python as text unless the method validates it; the schema describes the
  intended contract.
- Validation covers structure and reference integrity, not the full OpenAPI meta-schema.
  `--check` plus `oasdiff` is the intended protection in CI.
- `openapi-typescript` comes from this app (`yarn install` in `apps/frappe_api_contract`).
  The command never installs packages globally and never edits another project's manifest.
- `/swagger` serves the copy published at generation time,
  `sites/<site>/openapi/<app>.json`. Run the command once per site; a site that never ran it
  shows the empty state with the command to use. `--spec-file` is a build artifact, not a
  published contract.

## Licence

gpl-3.0
