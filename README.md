# Frappe API Contract

Generate an OpenAPI 3 specification from the whitelisted Frappe methods you select, and
optional TypeScript declarations for the frontend that consumes them.

`frappe_api_contract` is a developer tool: it adds two bench commands and a read-only
`/swagger` page, with no DocTypes, database tables, scheduled jobs or runtime hooks.
Nothing is generated during `bench install-app`, `migrate` or site start-up; a contract is
produced only when a developer runs a command or a CI job does.

```
Python API modules (*only* the folder you pass)
        |
        v
API discovery      whitelisted functions, whitelist metadata, signatures, annotations
        |
        v
OpenAPI generator  /api/method/<dotted.path>, request/response schemas, components
        |
        v
sites/<site>/openapi/<app>.json   <- validated, deterministic, published for /swagger
        |
        v
openapi-typescript (installed in frappe_api_contract with yarn)
        |
        v
prettier           (the frontend's own, its config and plugins)
        |
        v
frontend/src/types/api/            <- committed with the frontend
├── index.ts            one namespace per module
├── user_access.ts      one file per API module, mirroring the api folder
└── reports/monthly.ts
```

The OpenAPI document is the single source of truth for the types: TypeScript is never
generated from Python annotations directly, so the frontend contract cannot drift from
the documented backend API. The specification itself is written into the site, not into
the application repository; only the frontend declarations are committed.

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

| Tool                 | Needed for                                                                     | Where it comes from                                 |
| -------------------- | ------------------------------------------------------------------------------ | --------------------------------------------------- |
| Frappe framework     | everything                                                                     | the bench                                           |
| `openapi-typescript` | TypeScript declarations                                                        | **this app**, installed with yarn                   |
| Node.js (`node`)     | running the bundled `openapi-typescript`                                       | the bench image / development container             |
| `prettier`           | formatting the declarations like the frontend repository does                  | the frontend folder's own installation              |
| `oasdiff` (>= 1.1)   | breaking-change detection                                                      | `<bench>/.tools`, `go install`, a release binary, or `--oasdiff PATH` |
| Swagger UI assets    | the `/swagger` page                                                            | `yarn build:swagger` copies them into `public/dist` |

`frappe_api_contract` never installs global packages and never edits another project's
`package.json` or lockfile: it runs its own copy of `openapi-typescript`, formats the
result with the prettier already installed in the frontend folder, and writes the result
where you point it. Without a prettier next to the declarations they are written exactly as
`openapi-typescript` emits them, and a warning says so.

## Commands

### `generate-api-contract`

| Argument            | Required | Description                                                                           |
| ------------------- | -------- | ------------------------------------------------------------------------------------- |
| `--app`             | yes      | Installed Frappe application to document.                                             |
| `--api-folder`      | yes      | The only directory scanned for API modules, from the app root (e.g. `ucm/api`).        |
| `--frontend-folder` | no       | Folder that receives the declarations, from the app root (e.g. `prot`). Default `<app>/frontend`. |
| `--frontend-output` | no       | Folder, relative to the frontend folder, that receives one `.ts` file per API module. Default `src/types/api`. |
| `--check`           | no       | Compare the committed declarations against the current code instead of writing.        |
| `--verbose`         | no       | Print discovery and generation diagnostics.                                           |

**Every path is read from the selected application's root** (`apps/<app>/`), never from
the bench. An absolute path is used exactly as it is. For `--app ucm` (root `apps/ucm/`):

| You pass                           | Resolved to                                    |
| ---------------------------------- | ---------------------------------------------- |
| `--api-folder ucm/api`             | `apps/ucm/ucm/api`                             |
| `--api-folder` (omitted, terminal) | suggests `ucm/api`                             |
| `--frontend-folder prot`           | `apps/ucm/prot`                                |
| `--frontend-folder` (omitted)      | `apps/ucm/frontend`, if it exists              |
| `--frontend-folder /home/me/web`   | `/home/me/web`, outside the app                |

A path inside the app is therefore passed from its base: `prot`, `frontend` or `ucm/api`,
never `apps/ucm/prot` or `apps/ucm/ucm/api`, which would be read as `apps/ucm/apps/ucm/...`.
An absolute path still points anywhere on disk, so a frontend, a documentation folder or an
API package that lives elsewhere keeps working. The API folder itself has to stay inside
the app's Python package, because that is what makes the dotted import paths resolvable; a
frontend folder can be anywhere.

When `--app` or `--api-folder` is omitted in an interactive terminal, the command asks for
it, suggesting `<package>/api` for the API folder. In CI, where stdin is not a terminal, a
missing option is a usage error and the command exits with status 2. When no
`apps/<app>/frontend` exists and no `--frontend-folder` is given, only the site
specification is written.

Exit codes: `0` success, `1` contract check failed or breaking change detected,
`2` invalid input, discovery, generation or validation failure.

### `compare-api-contract`

Compares the contract of a git revision with the working tree using `oasdiff`, without
touching the working tree.

| Argument       | Required | Description                                                     |
| -------------- | -------- | --------------------------------------------------------------- |
| `--app`        | yes      | Installed Frappe application to document.                       |
| `--api-folder` | yes      | Directory scanned for API modules, from the app root (e.g. `ucm/api`). |
| `--revision`   | no       | Git revision (commit, branch or tag) that provides the baseline. Default `HEAD`. |
| `--fail-on`    | no       | `ERR` (default) or `WARN`.                                      |
| `--oasdiff`    | no       | Path to the oasdiff binary. Defaults to `$OASDIFF_BIN`, then PATH. |
| `--verbose`    | no       | Print discovery and generation diagnostics.                     |

## Examples

A frontend folder inside the app is passed from the app root — `prot` here means
`apps/ucm/prot` — so one command documents the backend and writes the frontend
declarations:

```bash
bench --site dev.localhost generate-api-contract \
  --app ucm \
  --api-folder ucm/api \
  --frontend-folder prot
```

- `--app ucm` selects the installed application. Every other path is read from its root,
  `apps/ucm/`, never from the bench: `--api-folder ucm/api` is `apps/ucm/ucm/api` and
  `--frontend-folder prot` is `apps/ucm/prot`. Paths are passed from the app base
  (`prot`), never prefixed with it (`apps/ucm/prot`).
- `--api-folder ucm/api` is the only folder scanned and has to stay inside the Python
  package `apps/ucm/ucm/`. Omit it at a terminal and the command suggests `ucm/api`.
- `--frontend-folder prot` receives the declarations. Omit it and the command uses
  `apps/ucm/frontend`; when neither exists only the site specification is written. A
  frontend in another repository is passed as an absolute path, for example
  `/home/me/work/ucm_frontend`, which is used as it is.
- The specification is published to `sites/<site>/openapi/<app>.json`, which is what
  `/swagger` serves. `--frontend-output` defaults to `src/types/api`, always relative to
  the frontend folder, so the declarations land in `apps/ucm/prot/src/types/api`. Another
  folder such as `src/client/api` is accepted when the frontend expects them elsewhere: it
  is a folder, not a `.ts` file, and it cannot escape the frontend folder.

The command publishes one specification for the site and one declaration file per API
module, keeping the api folder layout:

```
apps/ucm/
├── ucm/
│   └── api/                     user_access.py, reports/monthly.py, ...
└── prot/
    └── src/
        └── types/
            └── api/             one file per module, same layout as the api folder
                ├── __init__.ts  endpoints defined in api/__init__.py, when present
                ├── index.ts     one namespace per module
                ├── reports/
                │   └── monthly.ts
                └── user_access.ts

sites/dev.localhost/openapi/ucm.json   published for /swagger
```

The specification is never written into `apps/ucm/` and never committed: it lives on the
site, and the TypeScript declarations are the artifact the repository carries. The same
command with `--check` compares those declarations against the current code instead of
writing them, and `compare-api-contract` with the same `--app` and `--api-folder` compares
the working tree against a git revision for breaking changes.

## Swagger at `/swagger`

Every contract the command publishes is served at `/swagger` for that site:

```
http://dev.localhost:8000/swagger
http://dev.localhost:8000/swagger?app=ucm
```

Generation publishes the specification to the site:

```
sites/dev.localhost/openapi/ucm.json     what /swagger serves
```

`/swagger` lists only the applications whose contract was published **for the current
site**, with an application selector, the endpoint count and the file it read. The
document is rendered by Swagger UI, so endpoints can be expanded and tried against the
site. It requires a logged-in user (guests are sent to the login page), is never cached
and is not added to the sitemap. When nothing has been published yet it shows the site
name, the folder it reads and the exact command to run.

`--check` never publishes, so CI stays read-only. If the site folder cannot be resolved,
the command prints a warning and only writes the TypeScript declarations.

Swagger UI itself is bundled by the app:

```bash
cd apps/frappe_api_contract
yarn install
yarn build:swagger     # copies swagger-ui into frappe_api_contract/public/dist/swagger-ui
```

The copy lands in `public/dist`, which the app's `.gitignore` treats as build output, so it
is a local (or image build) step rather than a commit. When the files or the
`/assets/frappe_api_contract` symlink are missing, the page falls back to the pinned
`swagger-ui-dist` CDN, so `/swagger` works either way. The page reads the copy published
by the command, `sites/<site>/openapi/<app>.json`.

## What the generator reads

### API discovery

- The API folder is the hard boundary. Only `*.py` files below it are examined, and a
  file whose resolved path leaves the folder (a symlink, for example) is rejected.
- A file is inspected with `ast` first. Modules without a `@frappe.whitelist`-decorated
  module-level function are never imported, so unrelated code does not run.
- For each decorated function the module is imported through its real dotted path
  (`<app>.<path inside the app package>`), and the function is accepted only when Frappe
  itself lists it as whitelisted. Private helpers, non-whitelisted functions, functions
  from other directories and functions from other apps are never included.
- Whitelist metadata comes from the running framework: allowed HTTP methods
  (`allowed_http_methods_for_whitelisted_func`), guest access (`guest_methods`) and the
  real signature (`inspect.signature` / `get_type_hints` on the unwrapped function).
  Literal `methods=` / `allow_guest=` decorator arguments parsed from the source are the
  fallback when the framework exposes no entry.
- A module that fails to import aborts generation with the module, file and exception, so
  a half-documented API is never written.

### OpenAPI generation

- One path per method: `/api/method/<dotted.python.path>`.
- GET/HEAD/DELETE/OPTIONS document the parameters as query parameters; POST/PUT/PATCH
  document them as a JSON request body. Both follow `frappe.form_dict`.
- Every response wraps the return value in Frappe's envelope: `{"message": <return type>}`.
  `403` and `500` reference the shared `FrappeError` schema (Frappe answers failures with
  `exc_type`, `exception`, `_server_messages`).
- `operationId` is `<dotted path with underscores>_<method>`: stable and unique.
- Guest methods get `x-frappe-allow-guest: true` and a `security` list that includes `{}`
  (anonymous allowed). Every other operation inherits the document's `frappe_session`
  (cookie `sid`) and `frappe_token` (`Authorization: token key:secret`) schemes.
- Reusable schemas live in `components.schemas`, named after the Python class and
  prefixed with the module tail on a collision.
- Output is deterministic: paths, operations, schemas and keys are sorted, there are no
  timestamps, no absolute paths and no runtime identifiers.
  `json.dumps(document, indent=2, sort_keys=True)` plus a trailing newline is the format.
- The document is validated before it is written (OpenAPI version, `info`, paths,
  parameters, request bodies, responses, unique operation ids, resolvable local `$ref`s,
  schema shapes). Generation fails instead of writing an invalid document.
- The document is published to `sites/<site>/openapi/<app>.json`, which is what `/swagger`
  serves, and is not written into the application repository. `--check` never writes that
  copy, so CI stays read-only.

## Supported annotations

| Annotation                                                                  | Schema                                                                       |
| --------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| `str`, `int`, `float`, `bool`                                               | `string`, `integer`, `number`, `boolean`                                     |
| `bytes`, `date`, `datetime`, `time`, `timedelta`, `Decimal`, `UUID`, `Path` | `string` (with `format`/description), `number` for durations and decimals    |
| `None` / `-> None`                                                          | `{"nullable": true}`                                                         |
| `Optional[X]`, `X \| None`                                                  | `X` with `nullable: true` (an `allOf` wrapper when `X` is a `$ref`)          |
| `Union[A, B]`, `A \| B`                                                     | `anyOf`                                                                      |
| `list[X]`, `set[X]`, `frozenset[X]`, `Sequence[X]`, `Iterable[X]`           | `array` (`uniqueItems` for sets); bare `list` becomes an array of open items |
| `dict[K, V]`, `Mapping[K, V]`                                               | `object` with `additionalProperties` describing `V`                          |
| `tuple[X, Y]`, `tuple[X, ...]`                                              | fixed-length `array` (`minItems`/`maxItems`) or an `array` of `X`            |
| `Literal[...]`                                                              | `enum` with the inferred primitive type                                      |
| `Enum` subclasses                                                           | component schema with `enum` and the member value type                       |
| `Annotated[X, "text"]`                                                      | `X` plus the string as `description`                                         |
| `TypedDict` (nested ones too)                                               | component `object` with `required`, `additionalProperties: false`            |
| dataclasses                                                                 | component `object`, defaults for fields with a default                       |
| Pydantic models (`model_fields`)                                            | component `object` with descriptions and defaults                            |
| `TypeVar`, `NewType`                                                        | bound/constraints, or the supertype                                          |

`Any`, unresolved forward references and unsupported classes become an open object
(`{}`) **plus a diagnostic**; nothing is silently turned into a string. Such annotations
never abort generation, but they are always reported, and `--verbose` prints them.

## TypeScript generation

Each API module becomes its own declaration file, at the same relative path as its Python
module:

| Python | TypeScript |
| --- | --- |
| `ucm/api/user_access.py` | `src/types/api/user_access.ts` |
| `ucm/api/reports/monthly.py` | `src/types/api/reports/monthly.ts` |
| `ucm/api/__init__.py` | `src/types/api/__init__.ts` |
| — | `src/types/api/index.ts` |

* The module name is taken from the endpoint, so the split follows `--api-folder` exactly;
  a module with no whitelisted function produces no file, a nested package keeps its
  directory.
* Each file is produced by `openapi-typescript` from a per-module slice of the generated
  document: only that module's paths, and only the component schemas those paths reference
  (transitively). No file repeats the whole contract, and no `$ref` crosses files.
* Every file (and `index.ts`) is then formatted with the prettier of the frontend folder —
  its own `node_modules/.bin/prettier`, its `.prettierrc` and its plugins — so the committed
  declarations are exactly what the frontend's `prettier --check` and pre-commit hook expect.
  `--check` formats from the committed folder, so a verification run reproduces the same
  output as a real one. Without a prettier in the frontend folder the files are written as
  `openapi-typescript` emits them and a warning is printed; run the frontend's dependency
  install first if its hooks format `src/types/api`.
* `index.ts` re-exports every module under its own namespace, so a single import reaches
  everything without name clashes:

  ```ts
  import type { user_access, reports_monthly } from "@/types/api";

  type Paths = user_access.paths;                  // this module only
  type Search = reports_monthly.operations["ucm_api_reports_monthly_get_get"];
  ```
* The folder is generated output: files of modules that no longer exist are deleted, so an
  orphan never lingers. Only `*.ts` files inside the configured folder are touched.
* Everything is still driven by the OpenAPI document — the split is a slice of it, never a
  second generator.

## Check mode

`--check` runs the whole pipeline in memory and in a temporary directory:

```
API contract check

[PASS] API discovery (12 endpoint(s))
[PASS] OpenAPI generation
[PASS] OpenAPI validation
[PASS] TypeScript declarations are up to date: apps/my_frontend/src/types/api (14 file(s))

Contract validation successful.
```

Any difference is reported as `[FAIL] TypeScript declarations are outdated` (with the
number of changed and stale files) or `[FAIL] TypeScript declarations are missing`, a hint
to regenerate is printed and the command exits with status 1. Check mode never writes into
the repository, never publishes to the site, never creates output directories, never
touches package files, and its temporary directory is removed even when generation fails.
`--verbose` lists the changed and stale files and shows the first diff. Without
`--frontend-folder` there is no committed artifact to compare, so the document is
generated and validated and the declarations are skipped.

## Breaking-change detection with oasdiff

`compare-api-contract` compares the working tree with the contract of a **git revision**:

```bash
bench --site dev.localhost compare-api-contract \
  --app ucm \
  --api-folder ucm/api \
  --revision HEAD \
  --fail-on ERR
```

The baseline is not a committed file. The command exports the application from git at
`--revision` (default `HEAD`, or any branch, tag or commit such as `origin/develop`) into a
temporary directory, generates the specification of the API folder there, generates the
specification of the working tree, writes both documents to temporary files and runs
oasdiff on them. The temporary directory is always removed: nothing is written into the
repository, nothing is committed and the working tree is never modified, so it is equally
safe to compare uncommitted changes with `HEAD` or a pull request with its target branch.
The application has to be a git checkout, and the revision has to exist locally: in CI,
fetch the target branch before comparing with it.

It runs `oasdiff breaking <baseline> <current> --fail-on <ERR|WARN>` and exits with status
1 when oasdiff reports a change at or above that level: removed endpoints, removed or
newly required parameters, removed response properties, incompatible type changes and the
other checks oasdiff defines. `--fail-on WARN` also fails on changes oasdiff cannot
confirm from the specification alone. The comparison is always against the revision's
contract, never against an artifact produced earlier in the same run, and it stays
separate from ordinary generation.

The binary is looked up in this order: `--oasdiff PATH`, `$OASDIFF_BIN`, `PATH`, then the
usual install locations (`$GOBIN`, `<bench>/.tools`, `<bench>/env/bin`, `~/go/bin`,
`~/.local/bin`, `/usr/local/bin`, `/usr/bin`). A missing binary is reported before
discovery runs, with the install options:

```bash
# inside the dev container: <bench>/.tools is the same folder on the host and in the container
mkdir -p ~/frappe-bench/.tools
curl -sSfL https://github.com/oasdiff/oasdiff/releases/download/v1.43.0/oasdiff_1.43.0_linux_amd64.tar.gz \
  | tar -xz -C /tmp oasdiff
install -m 0755 /tmp/oasdiff ~/frappe-bench/.tools/

# or point at an existing binary
bench --site dev.localhost compare-api-contract --app ucm --api-folder ucm/api \
  --oasdiff /opt/tools/oasdiff
```

`<bench>/.tools` is the recommended place in a container: the bench directory is mounted
into the container, so one binary serves the host and every container, and no `PATH`
change is needed.

## CI integration

[`docs/ci.md`](docs/ci.md) has ready-to-copy GitHub Actions workflows for the two levels of
validation:

- **Pull request validation** — `generate-api-contract --check` proves the committed
  TypeScript declarations match the code, `compare-api-contract` fails the build on a
  breaking change against the target branch, and `tsc --noEmit` type-checks the frontend
  against the generated declarations. CI never regenerates and commits artifacts;
  developers do that.
- **Integration validation** — an isolated bench (the project's own container setup, not a
  new one) installs the apps, migrates a disposable site, generates the declarations into
  a temporary directory and compares the working tree with git history.

This repository's own workflow (`.github/workflows/ci.yml`) also runs the command end to
end against `frappe_api_contract/tests/fixtures/api`.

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

Covered: discovery and its boundaries, decorator metadata, import failures, duplicate
modules, annotation conversion, OpenAPI structure and validation, TypeScript generation,
prettier formatting and package-manager detection, check mode (including "no file is
modified"), the CLI options and prompts, the git-history baseline used by
`compare-api-contract`, and an end-to-end run that detects a changed contract and a
breaking change.

## Known limitations

- Generation needs a site (`bench --site ...`) so application modules can be imported the
  way Frappe imports them at request time.
- Only module-level functions are documented. Whitelisted methods on DocType controllers
  and other classes are outside the scope of an API folder.
- Annotations are read from the running function. Unresolvable forward references become
  open objects with a diagnostic rather than a guessed schema.
- Frappe delivers request values as strings, so a documented `integer` query parameter
  still reaches Python as text unless the method validates it; the schema describes the
  intended contract.
- Validation covers structure and reference integrity, not the full OpenAPI meta-schema.
  `--check` plus `oasdiff` is the intended protection in CI.
- `openapi-typescript` comes from this app (`yarn install` in
  `apps/frappe_api_contract`). The command never installs packages globally and never
  edits another project's manifest.
- `/swagger` serves the copy published at generation time,
  `sites/<site>/openapi/<app>.json`. Run the command once per site; a site that never ran
  it shows the empty state with the command to use.

## Licence

gpl-3.0
