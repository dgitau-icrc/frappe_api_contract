<!-- markdownlint-disable MD013 -->

# The `/swagger` page

```text
http://dev.localhost:8000/swagger          every contract published for the site
http://dev.localhost:8000/swagger?app=ucm  one application
```

It serves `sites/<site>/openapi/<app>.json`, written by `bench --site … generate-api-contract`.
Only logged-in users see it; it is never cached and not in the sitemap. A page without a
published contract shows the command to run.

The page is a website route of this app, so it exists only on the sites where the app is
installed:

```bash
bench --site dev.localhost install-app frappe_api_contract
```

The commands themselves run against any site of the bench, and without a site; installing the
app is needed for this page alone.

## Layout

**Top bar**

| Control | Behaviour |
| ------- | --------- |
| Application | Reloads `?app=<app>`. |
| Search | Filters the sidebar as you type. `/` focuses it, `Esc` clears every filter. |
| Expand all / Collapse all | Opens or closes every tag and operation in the main Swagger UI only. |
| Download JSON | Saves the document currently shown as `<app>-openapi.json`. |
| Theme | Light/dark, follows the system first, remembers the choice. |
| ☰ | Sidebar drawer on narrow screens. |

**Sidebar**

1. **Applications** — every published contract, with its path count.
2. **This contract** — HTTP-method filter chips with counts, the source file, the auth modes.
3. **Endpoints** — one collapsible group per tag (the Python module, plus `DocType methods`),
   one link per operation with a method badge, path and summary. The section heading has its
   own **Expand** / **Collapse** for the groups, independent of the top bar.

Clicking an endpoint opens its tag and operation, scrolls the main pane to it (below the
sticky top bar) and sets `#/<tag>/<operationId>`, so the link is shareable. Scrolling the page
highlights the matching sidebar entry.

## Search and filters

- Filtering happens while you type, across path, HTTP method, summary and tag. Every
  space-separated term must match, and matches are highlighted.
- Method chips toggle (`GET`, `POST`, …); click several to combine, **All** to reset. They
  combine with the search, and they also hide non-matching operations in the main UI.
- Groups without a match disappear, matching groups open automatically, and group badges show
  the number of matches. The status line reports `12 of 42 operations` (or that nothing
  matches) with a **Clear** button.
- Keyboard: `/` search, `Esc` clear, `↑`/`↓` walk the visible endpoints, `Enter` opens one.

## Try it out

- No server selector and no base URL are shown: the document's `servers` is dropped, so
  requests go back to the page's origin. The stored document stays machine independent.
- Requests use the session cookie; non-GET calls send `X-Frappe-CSRF-Token`. Use
  **Authorize** with `frappe_token` for `token <api_key>:<api_secret>`.
- Responses show Frappe's envelope: the result in `message`, failures as `403`/`500` with the
  `FrappeError` schema. Request and response example JSON is generated from the annotations
  and defaults.

## DocType methods

A contract generated without `--api-folder` contains `POST /api/method/run_doc_method`, under
the `DocType methods` tag. Its description is a `DocType | Method | Arguments | Access` table,
and its body enumerates the DocTypes and method names, so you can pick a document (`dt`,
`dn`) and a method and run it.

## Assets

```bash
cd apps/frappe_api_contract && yarn install && yarn build:swagger
```

This copies Swagger UI into `public/dist/swagger-ui`, which is build output and not committed.
When it or the `/assets/frappe_api_contract` symlink is missing, the page uses the pinned
`swagger-ui-dist` CDN.

## Troubleshooting

| Symptom | Cause |
| ------- | ----- |
| `/swagger` returns 404 | The app is not installed on this site: `bench --site <site> install-app frappe_api_contract`. |
| "No API contract has been published yet" | Nothing published for this site; `--check` never publishes. |
| Stale contract | `/swagger` serves the last generated copy; run the command again. |
| An app is missing from the selector | Only installed apps with `openapi/<app>.json` are listed. |
| "Unreadable specification" | The JSON in the site folder is invalid; regenerate it. |
| Try it out returns 403 | Method not whitelisted, session expired, or the page came from another origin. |
