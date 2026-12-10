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
openapi/openapi.json   <- validated, deterministic, committed
        |
        v
openapi-typescript (installed in frappe_api_contract with yarn)
        |
        v
frontend/src/generated/api.d.ts
```

The OpenAPI document is the single source of truth for the types: TypeScript is never
generated from Python annotations directly, so the frontend contract cannot drift from
the documented backend API.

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
| `oasdiff` (>= 1.1)   | breaking-change detection                                                      | CI image, or `go install github.com/oasdiff/oasdiff@latest` |
| Swagger UI assets    | the `/swagger` page                                                            | `yarn build:swagger` copies them into `public/dist` |

`frappe_api_contract` never installs global packages and never edits another project's
`package.json` or lockfile: it runs its own copy of `openapi-typescript` and writes the
result where you point it.

## Commands

### `generate-api-contract`

| Argument            | Required | Description                                                                           |
| ------------------- | -------- | ------------------------------------------------------------------------------------- |
| `--app`             | yes      | Installed Frappe application to document.                                             |
| `--api-folder`      | yes      | The only directory scanned for API modules, from the app root.                        |
| `--frontend-folder` | no       | Folder that receives `api.d.ts`, from the app root. Default `<app>/frontend`.          |
| `--output-folder`   | no       | Where `openapi.json` is written, from the app root. Default `openapi`.                 |
| `--frontend-output` | no       | Directory or file, relative to the frontend folder. Default `src/generated/api.d.ts`. |
| `--check`           | no       | Compare against the committed artifacts instead of writing.                           |
| `--verbose`         | no       | Print discovery and generation diagnostics.                                           |

**Paths are relative to the selected application's root** (`apps/<app>/`), not to the
bench:

| You pass                                         | Resolved to                                    |
| ------------------------------------------------ | ---------------------------------------------- |
| `--api-folder my_app/api`                        | `apps/my_app/my_app/api`                       |
| `--frontend-folder frontend`                     | `apps/my_app/frontend`                         |
| `--frontend-folder` (omitted)                    | `apps/my_app/frontend`, if it exists           |
| `--frontend-folder /home/me/web`                 | `/home/me/web`, outside the app                |
| `--output-folder doc/api`                        | `apps/my_app/doc/api`                          |

An absolute path is always used as it is, so a frontend, a documentation folder or an API
package that lives elsewhere still works. The API folder itself has to stay inside the
app's Python package, because that is what makes the dotted import paths resolvable; a
frontend folder can be anywhere.

When `--app` or `--api-folder` is omitted in an interactive terminal, the command asks for
it, suggesting `<package>/api` for the API folder. In CI, where stdin is not a terminal, a
missing option is a usage error and the command exits with status 2. When no
`<app>/frontend` exists and no `--frontend-folder` is given, only the OpenAPI document is
generated.

Exit codes: `0` success, `1` contract check failed or breaking change detected,
`2` invalid input, discovery, generation or validation failure.

### `compare-api-contract`

Compares a committed baseline with a freshly generated specification using `oasdiff`,
without touching the working tree.

| Argument       | Required | Description                                                     |
| -------------- | -------- | --------------------------------------------------------------- |
| `--app`        | yes      | Installed Frappe application to document.                       |
| `--api-folder` | yes      | Directory scanned for API modules, from the app root.           |
| `--baseline`   | no       | Committed specification, from the app root. Default `openapi/openapi.json`. |
| `--fail-on`    | no       | `ERR` (default) or `WARN`.                                      |
| `--verbose`    | no       | Print discovery and generation diagnostics.                     |

## Examples

The defaults are relative to the selected app, so most projects need only the app and the
API folder. A `frontend/` folder inside the app is picked up automatically:

```bash
bench --site dev.localhost generate-api-contract \
  --app ucm \
  --api-folder ucm/api
```

```
apps/ucm/
├── ucm/
│   └── api/
├── frontend/
│   └── src/
│       └── generated/
│           └── api.d.ts
└── openapi/
    └── openapi.json
```

Frontend somewhere else — a separate project, not a Frappe app. An absolute path leaves
the app entirely:

```bash
bench --site dev.localhost generate-api-contract \
  --app ucm \
  --api-folder ucm/api \
  --frontend-folder /home/me/work/ucm_frontend
```

Backend documentation only (an app without a `frontend/` folder, or with
`--frontend-folder` pointing nowhere it should write):

```bash
bench --site dev.localhost generate-api-contract \
  --app ucm \
  --api-folder ucm/api
```

Custom output locations — both are relative to the app root unless absolute;
`--frontend-output` is always relative to the frontend folder:

```bash
bench --site dev.localhost generate-api-contract \
  --app ucm \
  --api-folder ucm/api \
  --frontend-folder frontend \
  --output-folder docs/api \
  --frontend-output src/types/api
```

`--frontend-output src/types/api` writes `src/types/api/api.d.ts`;
`--frontend-output src/types/api.d.ts` writes that file. Paths that escape the
frontend folder are rejected.

Check whether the committed artifacts are current:

```bash
bench --site dev.localhost generate-api-contract \
  --app ucm \
  --api-folder ucm/api \
  --check
```

Detect breaking changes against the committed baseline:

```bash
bench --site dev.localhost compare-api-contract \
  --app ucm \
  --api-folder ucm/api
```

## Swagger at `/swagger`

Every contract the command publishes is served at `/swagger` for that site:

```
http://dev.localhost:8000/swagger
http://dev.localhost:8000/swagger?app=ucm
```

Generation writes the specification into the application **and** publishes a copy to the
site:

```
apps/ucm/openapi/openapi.json            committed, the source of truth
sites/dev.localhost/openapi/ucm.json     published, what /swagger serves
```

`/swagger` lists only the applications whose contract was published **for the current
site**, with an application selector, the endpoint count and the file it read. The
document is rendered by Swagger UI, so endpoints can be expanded and tried against the
site. It requires a logged-in user (guests are sent to the login page), is never cached
and is not added to the sitemap. When nothing has been published yet it shows the site
name, the folder it reads and the exact command to run.

`--check` never publishes: it only compares the repository artifacts, so CI stays
read-only. If the site folder cannot be resolved, the command prints a warning and writes
the specification only.

Swagger UI itself is bundled by the app:

```bash
cd apps/frappe_api_contract
yarn install
yarn build:swagger     # copies swagger-ui into frappe_api_contract/public/dist/swagger-ui
```

The copy lands in `public/dist`, which the app's `.gitignore` treats as build output, so it
is a local (or image build) step rather than a commit. When the files or the
`/assets/frappe_api_contract` symlink are missing, the page falls back to the pinned
`swagger-ui-dist` CDN, so `/swagger` works either way. Specifications written to a custom
`--output-folder` are not picked up; only the default `<app>/openapi/openapi.json` is
published.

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
- The same document is also published to `sites/<site>/openapi/<app>.json`, which is what
  `/swagger` serves. `--check` never writes that copy, so CI stays read-only.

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

## Check mode

`--check` runs the whole pipeline in memory and in a temporary directory:

```
API contract check

[PASS] API discovery (12 endpoint(s))
[PASS] OpenAPI generation
[PASS] OpenAPI validation
[PASS] OpenAPI specification is up to date: apps/my_app/openapi/openapi.json
[PASS] TypeScript declarations are up to date: apps/my_frontend/src/generated/api.d.ts

Contract validation successful.
```

Any difference is reported as `[FAIL] ... is outdated` or `[FAIL] ... is missing`, a hint
to regenerate is printed and the command exits with status 1. Check mode never writes into
the repository, never creates output directories, never touches package files, and its
temporary directory is removed even when generation fails. `--verbose` adds a unified
diff of the differences. Without `--frontend-folder` only the OpenAPI artifact is checked.

## Breaking-change detection with oasdiff

`compare-api-contract` regenerates the specification into a temporary file and compares it
with the **committed** baseline:

```bash
bench --site dev.localhost compare-api-contract \
  --app ucm \
  --api-folder apps/ucm/ucm/api \
  --baseline apps/ucm/openapi/openapi.json \
  --fail-on ERR
```

It runs `oasdiff breaking <baseline> <current> --fail-on <ERR|WARN>` and exits with status
1 when oasdiff reports a change at or above that level: removed endpoints, removed or
newly required parameters, removed response properties, incompatible type changes and the
other checks oasdiff defines. `--fail-on WARN` also fails on changes oasdiff cannot
confirm from the specification alone. The comparison is always against the committed
baseline, never against a previous temporary file, and it stays separate from ordinary
generation.

## CI integration

[`docs/ci.md`](docs/ci.md) has ready-to-copy GitHub Actions workflows for the two levels of
validation:

- **Pull request validation** — `generate-api-contract --check` proves the committed
  OpenAPI and TypeScript files match the code, `compare-api-contract` fails the build on a
  breaking change, and `tsc --noEmit` type-checks the frontend against the generated
  declarations. CI never regenerates and commits artifacts; developers do that.
- **Integration validation** — an isolated bench (the project's own container setup, not a
  new one) installs the apps, migrates a disposable site, generates into a temporary
  directory and compares the result with the committed artifacts.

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
modules, annotation conversion, OpenAPI structure and validation, TypeScript generation
and package-manager detection, check mode (including "no file is modified"), the CLI
options and prompts, and an end-to-end run that detects a changed contract and a breaking
change.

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
