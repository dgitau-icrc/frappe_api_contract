# How the contract is generated

Discovery reads the code, the OpenAPI builder turns it into one document, validation rejects
anything structurally invalid, and the document is either written (site or `--spec-file`)
and/or sliced per module into TypeScript and formatted with the frontend's own prettier.

The document is the single source of truth for the types: TypeScript is never generated from
Python annotations directly, so the frontend cannot drift from the documented API.

## Scope and types

`--api-folder` is the hard boundary when you pass it: only `*.py` files below it are
examined. It is what most applications need: a dedicated API package.

Omit `--api-folder` and the whole application package is documented:

| Source                                              | Documented as |
| --------------------------------------------------- | ------------- |
| Module-level functions decorated with `@frappe.whitelist()` anywhere in the app, including `doctype/` folders | `/api/method/<dotted path>` |
| Whitelisted methods of DocType controllers (`.../doctype/<doctype>/<doctype>.py`) | the shared `POST /api/method/run_doc_method` operation |
| Everything else                                     | ignored |

With `--frontend-folder`, the declarations mirror the documented folder: pass `--api-folder`
and only that package is typed; omit it and every module with a module-level endpoint is
typed. A DocType controller never produces a declaration, so DocType controller methods are
always JSON-only. Without `--frontend-folder` nothing is typed at all.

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
- Every operation documents the status codes Frappe itself answers with, all of them with the
  shared `FrappeError` schema (`exc_type`, `exception`, `_server_messages`): `400` (missing
  CSRF token or an unparseable parameter), `401` (not authenticated), `403` (not permitted),
  `404` (`DoesNotExistError`, or a page or DocType that does not exist), `409` (duplicate
  name), `415` (unsupported media type), `417` (`frappe.throw`, the normal validation
  failure), `429` (rate limited) and `500` (unhandled exception). Documenting them keeps a
  runtime contract test from reporting Frappe's own error envelope as an undocumented status.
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
- The document goes to `sites/<site>/openapi/<app>.json` (what `/swagger` serves) or to
  `--spec-file`. Nothing is written implicitly, and `--check` writes neither.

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

- The module name is taken from the endpoint, so the split follows the documented folder
  exactly; a module with no whitelisted function produces no file, a nested package keeps its
  directory. DocType controller methods have no module endpoint, so they are always JSON
  only.
- Each file comes from a per-module slice of the document: that module's paths, and only the
  schemas they reference (transitively). Nothing repeats the whole contract and no `$ref`
  crosses files.
- Every file (and the `index.ts` barrel that re-exports each module as a namespace) is
  formatted with the frontend's own prettier and config, so the committed files are what the
  frontend's `prettier --check` and hooks expect. Without a prettier there, the files are
  written as `openapi-typescript` emits them and a warning says so.
- The folder is generated output: files of modules that no longer exist are deleted. Only
  `*.ts` files inside the configured folder are touched.
- The step only runs when `--frontend-folder` is passed.

## Check mode

`--check` runs the whole pipeline in memory and in a temporary directory: no repository
write, no site publish, no `--spec-file`, no output directory. It exits `1` when the
declarations are missing or differ, `--verbose` lists the changed and stale files, and
without `--frontend-folder` it validates the document and reports the declarations as
skipped.
