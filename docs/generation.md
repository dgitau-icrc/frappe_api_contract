# How the contract is generated

The pipeline is one direction only:

```text
Python source
   |
   v
discovery        whitelisted functions, DocType controller methods, metadata, signatures
   |
   v
OpenAPI builder  /api/method/<dotted.path>, run_doc_method, schemas, components
   |
   v
validation       structure, references, unique operation ids
   |
   v
sites/<site>/openapi/<app>.json   --spec-file   /swagger
   |
   v
openapi-typescript (the per-module slice of the document)
   |
   v
prettier (the frontend's own, its config and plugins)
   |
   v
frontend/src/types/api/**/*.ts
```

The OpenAPI document is the single source of truth for the types: TypeScript is never
generated from Python annotations directly, so the frontend contract cannot drift from the
documented backend API.

## Scopes

`--scope api` (default) treats `--api-folder` as the hard boundary: only `*.py` files
below it are examined. It is what most applications need: a dedicated API package.

`--scope app` documents the whole application package:

| Source                                              | Documented as |
| --------------------------------------------------- | ------------- |
| Module-level functions decorated with `@frappe.whitelist()` anywhere in the app, including `doctype/` folders | `/api/method/<dotted path>` |
| Whitelisted methods of DocType controllers (`.../doctype/<doctype>/<doctype>.py`) | the shared `POST /api/method/run_doc_method` operation |
| Everything else                                     | ignored |

With `--scope app`, `--api-folder` is no longer scanned. It only tells the generator which
modules may become TypeScript declarations: only modules inside the API folder are typed,
everything else is JSON-only. That is why DocType controller methods never produce
TypeScript.

Tests (`tests/`, `test_*.py`), patches (`patches/`), translations, templates, public assets,
`__pycache__` and `node_modules` are never scanned.

### DocType controller methods

A whitelisted controller method has no URL of its own: Frappe runs it through
`frappe.handler.run_doc_method`. The generator therefore documents all of them in one
`POST /api/method/run_doc_method` operation:

- `dt` lists every DocType that exposes one, as an `enum`;
- `method` lists every whitelisted method name, as an `enum`;
- `dn` is the document name (the DocType name for a single);
- `args` describes the arguments per method (`x-frappe-doctype-methods` carries the full
  detail: doctype, method, summary, description, HTTP methods, guest access and argument
  schema).

The operation description also renders a Markdown table of
`DocType | Method | Arguments | Access`, so Swagger UI shows exactly what is callable
without inventing a URL that does not exist.

## API discovery

- A file is inspected with `ast` first. Modules without a `@frappe.whitelist`-decorated
  function or controller method are never imported, so unrelated code does not run.
- For each decorated function the module is imported through its real dotted path, and the
  function is accepted only when Frappe itself lists it as whitelisted. Private helpers,
  non-whitelisted functions and functions of other apps are never included.
- Whitelist metadata comes from the running framework: allowed HTTP methods
  (`allowed_http_methods_for_whitelisted_func`), guest access (`guest_methods`) and the real
  signature (`inspect.signature` / `get_type_hints` on the unwrapped function). Literal
  `methods=` / `allow_guest=` decorator arguments parsed from the source are the fallback
  when the framework exposes no entry.
- A module that fails to import aborts generation with the module, file and exception, so a
  half-documented API is never written.
- Whitelisted methods of ordinary classes that are not DocType controllers are not
  documented: they are not reachable over HTTP. `--verbose` reports them.

## OpenAPI generation

- One path per method: `/api/method/<dotted.python.path>`.
- GET/HEAD/DELETE/OPTIONS document the parameters as query parameters; POST/PUT/PATCH
  document them as a JSON request body. Both follow `frappe.form_dict`.
- Every response wraps the return value in Frappe's envelope: `{"message": <return type>}`.
  `403` and `500` reference the shared `FrappeError` schema (Frappe answers failures with
  `exc_type`, `exception`, `_server_messages`).
- Request bodies and successful responses carry an `example`: request values come from the
  declared defaults and the parameter annotations, the response is `{"message": <example>}`
  built from the return annotation (`list[Item]` becomes `[{"name": "string"}]`, a
  `Literal["open", "closed"]` becomes `"open"`, and so on). Examples are deterministic,
  never include a site or a URL, and are absent when a value cannot be expressed.
- `operationId` is `<dotted path with underscores>_<method>`: stable and unique.
- Guest methods get `x-frappe-allow-guest: true` and a `security` list that includes `{}`
  (anonymous allowed). Every other operation inherits the document's `frappe_session`
  (cookie `sid`) and `frappe_token` (`Authorization: token key:secret`) schemes.
- Reusable schemas live in `components.schemas`, named after the Python class and prefixed
  with the module tail on a collision.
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

`Any`, unresolved forward references and unsupported classes become an open object (`{}`)
**plus a diagnostic**; nothing is silently turned into a string. Such annotations never
abort generation, but they are always reported, and `--verbose` prints them.

## TypeScript generation

Each API module of the API folder becomes its own declaration file, at the same relative
path as its Python module:

| Python | TypeScript |
| --- | --- |
| `ucm/api/user_access.py` | `src/types/api/user_access.ts` |
| `ucm/api/reports/monthly.py` | `src/types/api/reports/monthly.ts` |
| `ucm/api/__init__.py` | `src/types/api/__init__.ts` |
| — | `src/types/api/index.ts` |

- The module name is taken from the endpoint, so the split follows `--api-folder` exactly;
  a module with no whitelisted function produces no file, a nested package keeps its
  directory. Nothing outside the API folder is typed, which is why `--scope app` documents
  DocType controller methods in the JSON only.
- Each file is produced by `openapi-typescript` from a per-module slice of the generated
  document: only that module's paths, and only the component schemas those paths reference
  (transitively). No file repeats the whole contract, and no `$ref` crosses files.
- Every file (and `index.ts`) is then formatted with the prettier of the frontend folder —
  its own `node_modules/.bin/prettier`, its `.prettierrc` and its plugins — so the committed
  declarations are exactly what the frontend's `prettier --check` and pre-commit hook expect.
  `--check` formats from the committed folder, so a verification run reproduces the same
  output as a real one. Without a prettier in the frontend folder the files are written as
  `openapi-typescript` emits them and a warning is printed; run the frontend's dependency
  install first if its hooks format `src/types/api`.
- `index.ts` re-exports every module under its own namespace, so a single import reaches
  everything without name clashes:

  ```ts
  import type { user_access, reports_monthly } from "@/types/api";

  type Paths = user_access.paths;                  // this module only
  type Search = reports_monthly.operations["ucm_api_reports_monthly_get_get"];
  ```

- The folder is generated output: files of modules that no longer exist are deleted, so an
  orphan never lingers. Only `*.ts` files inside the configured folder are touched.
- Everything is still driven by the OpenAPI document — the split is a slice of it, never a
  second generator.
- `--skip-frontend-types` turns the whole step off, even when a frontend folder exists.


## Check mode

`--check` runs the whole pipeline in memory and in a temporary directory. It never writes
into the repository, never publishes to the site, never writes `--spec-file`, never creates
output directories and never touches package files; the temporary directory is removed even
when generation fails.

```text
API contract check

[PASS] API discovery (12 endpoint(s))
[PASS] DocType controller methods (4 method(s))
[PASS] OpenAPI generation
[PASS] OpenAPI validation
[PASS] TypeScript declarations are up to date: apps/ucm/prot/src/types/api (14 file(s))

Contract validation successful.
```

A difference is reported as `[FAIL] TypeScript declarations are outdated` (with the number
of changed and stale files) or `[FAIL] TypeScript declarations are missing`, followed by a
hint to regenerate; the command exits with status 1. `--verbose` lists the changed and stale
files and shows the first diff. Without a frontend folder, or with `--skip-frontend-types`,
the document is still generated and validated and the declarations are reported as skipped.

