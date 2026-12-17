<!-- markdownlint-disable MD013 -->

# Runtime contract testing

`generate-api-contract` proves the specification matches the code. `test-api-contract`
proves the **running site** matches the specification: it sends real HTTP requests generated
by [Schemathesis](https://schemathesis.readthedocs.io/) and fails when a response contradicts
the contract.

```bash
bench --site development.localhost test-api-contract --app ucm --api-folder ucm/api
```

That is the normal invocation: `--site` names the Frappe site, and the command finds the bench,
the port its web server listens on, and the local URL by itself. Add `--auth password` (with
`FRAPPE_USERNAME`/`FRAPPE_PASSWORD`) or `--auth token` (with `FRAPPE_API_KEY`/`FRAPPE_API_SECRET`)
when the endpoints need a logged-in user.

The specification is the one the app already generates: `--app` reuses the contract
generator and its API-folder selection, and `--spec-file` accepts a specification produced
earlier. There is no second discovery or schema-generation implementation.

> Schemathesis generates requests that can **create, modify and delete records**, and a
> password or token authentication exercises exactly the permissions of that Frappe user.
> Point it at a disposable test site only, never at production.

## What it checks

Schemathesis derives test cases from every documented operation and verifies the response
against the schema, so it catches what a diff cannot:

| Signal                   | Example                                                              |
| ------------------------ | -------------------------------------------------------------------- |
| Server errors            | `500` where the contract documents `200`                             |
| Status-code conformance  | a status code the operation does not declare                         |
| Content type conformance | `text/html` where the contract documents `application/json`          |
| Response schema          | a missing required field, or a field of the wrong type               |
| Header conformance       | a documented response header that is absent                          |
| Negative data rejection  | a request the schema forbids that the API accepts anyway             |
| Positive data acceptance | a request the schema allows that the API rejects                     |

Violations fail the command (exit `1`). The comparison in `compare-api-contract` stays
advisory; runtime testing is the enforcement point for the contract of a running site.

## Automatic site URL discovery

Only `--site` is needed. The command resolves the rest, and refuses to guess:

| Step | What happens                                                                                                                                                                     |
| ---- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1    | **Bench** — the bench root comes from the running Frappe context; a directory without `sites/` and `apps/` is rejected rather than assumed.                                       |
| 2    | **Site** — `<bench>/sites/<site>/site_config.json` must exist, so a typo cannot silently test another site. Site names are validated, so they cannot escape `sites/`.            |
| 3    | **Port** — the `web` line of `<bench>/Procfile` is read (`web: bench serve --port 8010`, `--port=8010`, `-p 8010`, `--bind 127.0.0.1:8010`). Otherwise `webserver_port` from `sites/common_site_config.json`, otherwise the `bench serve` default `8000`. |
| 4    | **Connectivity** — a TCP connection proves a listener is on the port, then one HTTP request proves it answers (HTTP error responses count, so a 401 still means the server runs). A proxy cannot stand in for a dead bench. If it does not answer, the command stops with the port, where it came from and how to start the server; it never scans other ports. |
| 5    | **Address** — requests go to `http://127.0.0.1:<port>`, and the site identity travels in the `X-Frappe-Site-Name` header, which `frappe.app` consults before `Host`. That is what makes multi-site benches and site names local DNS does not resolve work. |
| 6    | **Explicit URL** — `--url` skips the port discovery entirely, keeps `--site` for routing, and is validated for format and connectivity.                                            |

```text
$ bench --site development.localhost test-api-contract --app ucm --api-folder ucm/api --verbose
  Web port 8010 from Procfile
  Target: http://127.0.0.1:8010 (bench web server: port 8010 from Procfile), site development.localhost
```

The production Nginx configuration is never read: `nginx_port` belongs to the proxy, not to
the development web server, and a site's public `host_name` is never used as the local
target — that could send the fuzzing to a remote server.

When discovery fails the message says what to do:

```text
Error: The bench web server is not answering at http://127.0.0.1:8010
(site development.localhost, port 8010 from Procfile): Cannot reach ...: Connection refused.
Start it with `bench start`, or `bench --site development.localhost serve --port 8010`,
then run the command again. Nothing was sent to another port; the check timed out after 5s.
```

An explicit URL is useful for a container, a remote test site, or a proxy in front of the
bench:

```bash
bench test-api-contract --app ucm --site development.localhost \
  --url http://contracts.internal:8080
```

`--site` still routes the request to `development.localhost` on that host; pass only `--url`
when the target serves a single site.

When the bench command already names a site — `bench --site development.localhost
test-api-contract …` — that site is used for the discovery and the routing when the command's
own `--site` is omitted, so the short form keeps working.

## Authentication

`--auth` selects one of four modes. Credentials come from the environment unless an option
overrides them, so they stay out of the shell history and the process list:

| Mode       | Needs                                     | Sends                                              |
| ---------- | ----------------------------------------- | -------------------------------------------------- |
| `guest`    | nothing (default)                         | no credentials, no login request                   |
| `password` | `FRAPPE_USERNAME`, `FRAPPE_PASSWORD`      | the `sid` session cookie and `X-Frappe-CSRF-Token` |
| `token`    | `FRAPPE_API_KEY`, `FRAPPE_API_SECRET`     | `Authorization: token <api_key>:<api_secret>`      |
| `custom`   | one or more `--auth-header "Name: value"` | exactly those headers, with `${ENV_VAR}` expanded  |

**`--auth` may be omitted.** The credentials select the mode: `--username`/`--password` select
`password`, `--api-key`/`--api-secret` select `token`, and `--auth-header` selects `custom`.
Credentials from two modes without `--auth`, or credentials that contradict an explicit
`--auth`, are rejected before any request instead of being guessed or silently ignored, and
half of a pair is reported by name (`--username` without a password names
`--password`/`FRAPPE_PASSWORD`, an API key without its secret names
`--api-secret`/`FRAPPE_API_SECRET`).

### Guest

```bash
bench --site development.localhost test-api-contract --app ucm --api-folder ucm/api
```

No login request is made and no authentication header is attached. The site routing header
is still sent, so the requests reach the right site.

### Password

```bash
export FRAPPE_USERNAME="contract-tester@example.com"
export FRAPPE_PASSWORD="..."     # or --username/--password, which are visible in `ps`
bench --site development.localhost test-api-contract \
  --app ucm --api-folder ucm/api --auth password
```

Frappe session authentication is performed as a browser would do it:

1. `POST /api/method/login` with the username and password, form-encoded.
2. The `sid` cookie of the response is kept **in memory** and sent as `Cookie: sid=…`.
3. `GET /api/method/frappe.auth.get_logged_user` proves the session belongs to the expected
   user; a `Guest` answer is an authentication failure, not a test failure.
4. `GET /app` publishes the session CSRF token (`frappe.csrf_token = "…"`); it is sent as
   `X-Frappe-CSRF-Token` on every request, which Frappe requires for `POST`, `PUT`, `PATCH`
   and `DELETE`.
5. `POST /api/method/logout` ends the session **in a `finally` block**, so it also runs when
   Schemathesis fails, reports violations, or the command raises.

A failed login stops the run with exit `2`, names the user and Frappe's message
(`Invalid login credentials`), and never prints the password. If a login succeeds but no
CSRF token can be read — a site without the desk, for instance — the message suggests
`--auth token`, whose requests do not need CSRF.

### Token

```bash
export FRAPPE_API_KEY="..."
export FRAPPE_API_SECRET="..."
bench --site development.localhost test-api-contract \
  --app ucm --api-folder ucm/api --auth token
```

The two values are both required and are sent as `Authorization: token <key>:<secret>`.
Create the key on the *test* site (**User → API Access → Generate Keys**): it carries the
permissions of its user, and Schemathesis exercises every documented endpoint with it.

### Custom

```bash
export CONTRACT_BEARER="opaque-value"
bench --site development.localhost test-api-contract \
  --app ucm --api-folder ucm/api --auth custom \
  --auth-header "Authorization: Bearer ${CONTRACT_BEARER}" \
  --auth-header "X-Contract-Run: nightly"
```

`--auth-header` is repeatable, and `${NAME}` placeholders are expanded from the environment;
an unset variable is an error that names it. The values are treated as secrets and redacted
from the output and the reports, like the token and the session.

## Running it locally

```bash
# 1. start the bench, so its web process listens on the configured port
bench start

# 2. a small guest run against one API folder
bench --site development.localhost test-api-contract \
  --app ucm --api-folder ucm/api --max-examples 10 --workers 1

# 3. the same run as a user, with the credentials in the environment
FRAPPE_USERNAME=... FRAPPE_PASSWORD=... \
bench --site development.localhost test-api-contract \
  --app ucm --api-folder ucm/api --auth password

# 4. an existing specification, no application, a container address
bench test-api-contract --spec-file build/ucm-openapi.json \
  --url http://127.0.0.1:8000 --site development.localhost
```

`--max-examples` (default `10`) bounds the fuzzing per operation, and `--workers` (default
`1`) keeps the load predictable. The defaults are deliberately small: raise them
deliberately, on a site whose data can be lost.

`--spec-file` is read from the app root when `--app` is passed and from the current directory
otherwise; absolute paths are used as they are. `--report-dir` is resolved from the current
directory.

### Dry run

`--dry-run` resolves the target, validates the credentials (a password login is performed and
logged out again), applies the exclusions, proves the Schemathesis executable and prints the
command it would run. It sends **no test request**:

```text
$ bench --site development.localhost test-api-contract --app ucm --api-folder ucm/api --auth token --dry-run
Runtime contract test (dry run)
  Target: http://127.0.0.1:8010 (bench web server: port 8010 from Procfile)
  Site: development.localhost (routed with X-Frappe-Site-Name)
  Authentication: token
  Specification: generated from the application code (ucm)
  Operations: 12 selected
  Command: schemathesis --config-file /tmp/frappe-api-contract-runtime-xxxx/schemathesis.toml run ... --url http://127.0.0.1:8010 ...
  Schemathesis sends generated requests, including requests that create, modify or delete records. ...
  No test request was sent.
```

## Security

- Credentials are never logged: passwords, API secrets, session ids, CSRF tokens and custom
  header values are replaced by `<redacted>` in the console output, the Markdown report and
  the JSON report.
- Headers do not travel as command-line arguments. The command writes a temporary
  `schemathesis.toml` with owner-only permissions (`0600`) whose `[headers]` values are
  `${NAME}` placeholders, passes the values in the child's environment, and deletes the file
  with its temporary directory when the run ends.
- The session cookie lives only in memory: it is never written to disk, to a report or to a
  cache, and it is discarded after logout.
- Logout is always attempted for a password session, including when the run fails and when the
  login could not be verified or the CSRF token could not be read.
- `--url` refuses embedded credentials, so a token cannot end up in a URL that a report
  quotes.

## Why a runtime run can fail

Frappe is not a generic REST API, and the runtime test accounts for it:

- **The contract documents Frappe's own status codes.** Every operation lists `400`, `401`,
  `403`, `404`, `409`, `415`, `417`, `429` and `500` with the shared `FrappeError` schema, so
  a `frappe.throw` (`417`) or a missing document (`404`) is a documented answer, not an
  undocumented status.
- **Frappe's validation answers are accepted.** The generated `schemathesis.toml` tells
  Schemathesis that a well-formed request may legitimately be refused with `400`, `404`,
  `409`, `415` or `417`, so a healthy endpoint is not reported as "schema-valid request
  rejected".
- **Type strictness is not part of Frappe's contract.** Frappe hands query and form values to
  the method as strings and its handlers coerce them (`cint`, `sbool`), so `keep_order=0.5` is
  a normal request for a typed parameter. The "schema-violating request accepted" check
  (`ST201`) is off by default; `--test-invalid-input` turns it on for endpoints that validate
  their own input strictly.

What remains is a real finding:

| Failure code | Meaning                                                               | What to do                                                                 |
| ------------ | --------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| `ST101`      | a `5xx` on a request the contract allows                              | fix the method: it must validate its input instead of raising              |
| `ST103`      | a status code the operation does not document                        | document it, or fix the method; check it is not a `frappe.throw` misuse    |
| `ST202`      | a schema-valid request was rejected with a status Frappe never uses  | fix the method or widen the documented answer                              |
| `ST201`      | a schema-invalid request was accepted (only with `--test-invalid-input`) | validate the parameter, if strictness is wanted                          |
| schema       | a response body does not match the documented shape                   | align the return annotation with what the method returns                   |

For example, an endpoint that accepts `filters` as a string and calls `json.loads()` on it
answers `500` when a generated string is not JSON. That is a genuine contract violation: the
method should parse its input defensively and throw a `417` with a message. Documenting it
away would defeat the purpose of the run.

Every failure in the report carries the request that produced it, so the endpoint can be
reproduced with `curl` and fixed. `--exclude-path` skips an endpoint that must not be invoked
at all (it sends mail, calls an external system); it is not a way to silence a real finding.

## Reports

Nothing is written unless `--report-dir` is passed; the command then writes two files named
after the run and the application:

```bash
bench --site development.localhost test-api-contract ... --report-dir api-contract/runtime
# api-contract/runtime/2026-12-16T053907Z-ucm.md
# api-contract/runtime/2026-12-16T053907Z-ucm.json
```

| File         | Content                                                                                                                                                                                    |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `<run>.md`   | Target and site, authentication mode and user, application and API folder, specification, version, duration, operations, checks, violations, failed endpoints and reproduction information.  |
| `<run>.json` | The same facts as a machine-readable document: counts, violations with their operations, errors and exit code.                                                                             |

Neither file contains a credential. The reproduction command omits the configuration file —
it is generated per run — and says to pass the credentials again. The files are ordinary
files wherever `--report-dir` points; nothing is added to git, and Schemathesis runs in the
temporary directory so its example database and crash files never land in the checkout.

When `$GITHUB_STEP_SUMMARY` is set — as it is in GitHub Actions — the Markdown report is
appended to it.

## Exit codes

| Code | Meaning                                                                    |
| ---- | -------------------------------------------------------------------------- |
| `0`  | Every enabled check passed.                                                |
| `1`  | Runtime contract violations, or failed tests.                               |
| `2`  | A configuration, dependency, discovery, authentication or execution error.  |

Exit `2` covers: no `--site`/`--url`, an unknown or invalid site, a bench that cannot be
found, a port that does not answer, a malformed `--url`, missing credentials, a failed login,
a missing CSRF token, a missing or unusable Schemathesis, a specification that cannot be read
or documents no operation, an exclusion that leaves nothing to test, a report that cannot be
written, and a run Schemathesis could not complete (its own exit `2` or `130`).

Authentication failures are therefore never confused with contract violations: a rejected
login exits `2`, while a `500` response from a documented endpoint exits `1`.


## CI

A runtime run needs a reachable site, so it belongs to a job that starts one. GitHub Actions
gives the job a disposable site of its own, its own credentials, and the runtime report:

```yaml
- name: Start the bench web server
  working-directory: ~/frappe-bench
  run: |
    nohup bench start > /tmp/bench.log 2>&1 &
    sleep 20

- name: Run the runtime contract tests
  working-directory: ~/frappe-bench
  env:
    SCHEMATHESIS_BIN: /home/runner/.local/bin/schemathesis
    FRAPPE_USERNAME: ${{ secrets.API_CONTRACT_USER }}
    FRAPPE_PASSWORD: ${{ secrets.API_CONTRACT_PASSWORD }}
  run: |
    bench --site ${{ env.SITE }} test-api-contract \
      --app ${{ env.APP }} \
      --api-folder ${{ env.API_FOLDER }} \
      --auth password \
      --max-examples 10 --workers 1 \
      --exclude-path /api/method/run_doc_method \
      --report-dir api-contract/runtime

- name: Upload the runtime report
  if: always() && hashFiles('api-contract/runtime/**') != ''
  uses: actions/upload-artifact@v6
  with:
    name: api-contract-runtime
    path: api-contract/runtime
    retention-days: 14
    if-no-files-found: ignore
```

`--site` is a command option, not the bench global: the port comes from the runner's
`Procfile`, so no URL appears in the workflow. When the web server is a service container
instead, pass `--url http://service-alias:8000` and keep `--site` for routing.

Install Schemathesis in the job explicitly (`uvx schemathesis --version`,
`pipx install schemathesis`, or `pip install schemathesis`) so the step fails early and the
log shows no download. `$GITHUB_STEP_SUMMARY` needs no step: the command writes it. Exit `1`
fails the job on violations and exit `2` fails it on a broken run or a rejected login, so a
green job means every enabled check passed.

Run it after the `--check` gate of [ci.md](ci.md): the gate guarantees the committed
declarations match the code, and the runtime run proves the site matches those declarations.

