# The `/swagger` page

Every contract published for a site is served at `/swagger`:

```text
http://dev.localhost:8000/swagger
http://dev.localhost:8000/swagger?app=ucm
```

The page reads what the generator published for the **current site**:

```text
sites/<site>/openapi/<app>.json
```

A site with no published contract shows the exact command to run. A contract written with
`--spec-file` instead of `--site` is not served here.

## Access

- Only a logged-in user sees the page; guests are redirected to
  `/login?redirect-to=/swagger`.
- The page is never cached (`no_cache`) and is not added to the sitemap.
- The document is read from disk, so what you see is exactly what the last generation
  wrote — nothing is regenerated while rendering.

## Layout

```text
+--------------------------------------------------------------------------+
|  API  API contracts  [ucm API v1.2.3] [42 operations]                     |
|        Application [ucm v]  Search [/]  Expand  Collapse  Download  Theme |
+---------------------+----------------------------------------------------+
| Applications  (2)   |  ucm API                                           |
|  > ucm         (42) |  42 operation(s) · 7 DocType method(s)             |
|    prot        (11) |                                                    |
|                     |  Swagger UI: tags, operations, schemas, Try it out |
| This contract (42)  |                                                    |
|  GET 20  POST 18    |                                                    |
|                     |                                                    |
| Endpoints      (42) |                                                    |
|  ucm.api.user (6)   |                                                    |
|   GET /api/method/… |                                                    |
|  DocType methods (7)|                                                    |
+---------------------+----------------------------------------------------+
```

### Top bar

| Control            | Behaviour |
| ------------------ | --------- |
| Application select | Reloads `?app=<app>` and shows that contract. |
| Search             | Filters the sidebar tree as you type: every space-separated term must match the path, HTTP method, summary or tag, and matches are highlighted. Press `/` anywhere to focus it, `Esc` to clear every filter. |
| Expand all         | Opens every tag and operation in the main Swagger UI (the sidebar has its own Expand/Collapse). |
| Collapse all       | Closes every operation and tag in the main Swagger UI (the sidebar keeps its own state). |
| Download JSON      | Saves the OpenAPI document currently shown as `<app>-openapi.json`, ready for other tooling. |
| Theme              | Switches light/dark, follows the system preference first, remembers the choice. |
| ☰                  | On narrow screens the sidebar becomes a drawer. |

### Sidebar

1. **Applications** — every contract published for this site, with its path count. The
   current one is highlighted.
2. **This contract** — the HTTP method chips are filters: click `GET` to show only GET
   operations, click several to combine them, click **All** to reset. The status line below
   reports `12 of 42 operations · GET` (or *No operation matches …*) and offers **Clear**.
3. **Endpoints** — one collapsible group per OpenAPI tag (the Python module, plus
   `DocType methods`), and one link per operation with its method badge, path and summary.
   The **Expand** and **Collapse** buttons in the section heading open or close every group
   at once, and each group badge counts the operations that currently match the filters.

The page never prints a site name, a folder path or a base URL, and Swagger UI gets no
`servers` block, so no server selector is rendered. Operations still show **Example Value**:
every request body and every `message` response carries example JSON generated from the
annotations and the declared defaults.

### Filtering and search

- The search box filters **while you type** (no submit): paths, HTTP methods, summaries and
  tag names are searched, case-insensitively, and the matching text is highlighted in the
  sidebar.
- Terms are combined with AND: `user post` shows POST operations whose path or summary also
  mentions `user`.
- Method chips and the search combine: selecting `POST` and typing `report` shows only POST
  operations that match `report`.
- Groups with no match are hidden, matching groups open automatically, and the badge of a
  group shows how many operations matched.
- The method filter also applies to the main pane: Swagger UI hides every operation whose
  method is not selected, and sections that become empty disappear. Clearing the filter
  restores them.
- Keyboard: `/` focuses the search, `Esc` clears the search and the method filter, `↑`/`↓`
  move through the visible endpoints (also from the search box) and `Enter` opens the
  focused one.
- Clicking an endpoint scrolls the main pane to that operation, away from the sticky top
  bar, opening its tag and the operation itself. The URL hash becomes
  `#/<tag>/<operationId>`, so the link is shareable. While you scroll, the matching sidebar
  entry is highlighted.

### Try it out

Swagger UI is configured for this page:

- There is no server selector and no base URL on screen: the document's `servers` is dropped
  when it is rendered, so requests go back to the page they were sent from.
- Requests are sent with credentials (the session cookie), so an authenticated desk session
  is enough to call the API.
- Non-GET requests receive the session's `X-Frappe-CSRF-Token`, which is what Frappe
  requires for cookie-authenticated writes. The token is the one Frappe exposes to web
  pages; it is not a password and it is scoped to the current session.
- For API key authentication use the **Authorize** button and the `frappe_token` scheme:
  `token <api_key>:<api_secret>`.
- Responses document Frappe's envelope: the result is in `message`, failures use `403`/`500`
  with the `FrappeError` schema, and both requests and responses show example JSON.

### DocType methods

With `--scope app` the document contains one extra operation,
`POST /api/method/run_doc_method`. Its tag, `DocType methods`, is listed in the sidebar like
any other group. The operation description is a table of every whitelisted controller
method (`DocType | Method | Arguments | Access`), and its request body enumerates the
DocTypes and method names, so you can pick a document (`dt`, `dn`) and a method and run it
without guessing.

## Assets

Swagger UI is bundled by the app:

```bash
cd apps/frappe_api_contract
yarn install
yarn build:swagger     # copies swagger-ui into frappe_api_contract/public/dist/swagger-ui
```

The copy lands in `public/dist`, which the app's `.gitignore` treats as build output, so it
is a local (or image build) step rather than a commit. When the files or the
`/assets/frappe_api_contract` symlink are missing, the page falls back to the pinned
`swagger-ui-dist` CDN (`https://cdn.jsdelivr.net/npm/swagger-ui-dist@5`), so `/swagger`
works either way.

## Troubleshooting

| Symptom | Cause |
| ------- | ----- |
| The page shows "No API contract has been generated" | Nothing was published for this site: run `bench --site <site> generate-api-contract …`. A `--check` run never publishes. |
| The contract looks stale | `/swagger` serves the copy written by the last generation; run the command again. |
| An app is missing from the selector | Only apps installed on the site that have `openapi/<app>.json` are listed. |
| "Unreadable specification" notice | The JSON in the site folder is not valid JSON; regenerate it. |
| Try it out returns 403 | The method is not whitelisted for your user, the session expired, or the CSRF token was not sent because the page is open from another origin. |

