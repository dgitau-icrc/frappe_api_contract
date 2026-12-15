<!-- markdownlint-disable MD013 -->

# Security policy

## Supported versions

The `develop` branch and the latest release receive fixes. Older branches are not maintained
unless a downstream project requests it.

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's **Report a vulnerability** (Security →
Advisories) on this repository, or email `dgitau@icrc.org` with:

- the affected command or page and the app version,
- a minimal reproduction (the command and, when relevant, the API module involved),
- the impact you see.

You get an acknowledgement within a few working days. Once a fix is available, the advisory is
published and credit is given unless you prefer otherwise.

## What this app touches

- It reads Python source and imports the modules that declare whitelisted methods, the same
  way Frappe does at request time. Only run it against code you would run on the site.
- It writes only the outputs you request: `sites/<site>/openapi/<app>.json`, a `--spec-file`
  and the declarations under `--frontend-folder`. It never commits and never pushes.
- It does not store credentials. `/swagger` uses the existing session and CSRF token, sends
  them only back to the page's own origin, and never logs them. API keys are entered in
  Swagger UI and stay in the browser.
- The generated contract describes your API, including parameter names and DocType methods.
  Treat a published `openapi/<app>.json` as you would treat the API itself.
