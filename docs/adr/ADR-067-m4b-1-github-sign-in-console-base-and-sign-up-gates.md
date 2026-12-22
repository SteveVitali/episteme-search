# ADR-067: M4b.1: GitHub sign-in, the console base, the sign-up gates and the ban upsert

- **Status:** Accepted
- **Date:** 2026-12-22
- **Ticket:** M4b.1
- **Requirement ids:** REQ-C6-01, REQ-C6-02, REQ-C6-03, REQ-C6-04, REQ-C6-05, REQ-B2-28, REQ-B2-44 (and the late
  REQ-B2-27, REQ-D1-09 GitHub row)
- **Spec:** Part 08 opening, §8.1, §8.2 ("Session", "CSRF"), §8.5, §8.9, §8.11; Part 02 §2.11; Part 03 §3.6.1; Part 09
  §9.7, §9.8; Part 10 §10.5; Part 11 §11.4.5, §11.5.2

## Context

M4b.1 builds the console's first routes: GitHub sign-in, the seven sign-up gates, the ban helpers, the session mint and
the CSRF check that M4b.2 then applies everywhere. The spec fixes the flow, the cookies, the derivations and the gates.
It leaves open the shape of the `es-github-oauth` secret file, how the console's routes sit beside the REST registry,
the status codes of the failure pages, when the token is revoked relative to the response, what happens while the
terms version is unset (its writer is M4b.3's), and how the ban upsert treats a row that has expired but is not yet
purged. Those choices are recorded here.

## Decision

1. **`es-github-oauth` is a JSON object with exactly `client_id` and `client_secret`** (non-empty strings; the id holds
   no URL delimiter). A parse error names the file and the rule, never a value; `GitHubCredentials` keeps the secret
   out of its `repr`. The file is read when the client is first built (the first `/auth/github/start` or callback),
   not at process start, so an API without GitHub configured still serves REST and MCP; `cookie_key` and
   `identity_key` are read at start (they join `API_SECRETS`) because the routes cannot run without them.
2. **The GitHub client** (`es/vendors/github.py`) follows M1.5's vendor-client pattern: `VendorSpec("github",
   HostPin.https("github", ["github.com", "api.github.com"]), "es-github-oauth")`, the real-client rule, a 10 s
   timeout per call and no redirect followed. `GitHubError(step, kind)` carries the step and the failure's class only,
   never request or response text.
3. **The console's routes are Starlette `Route`s mounted on every application, outside the REST registry and the
   OpenAPI document** (`es/console/routes.py`, `CONSOLE_PATHS`). `create_app(console=None)` keeps them mounted; with
   no `Console` each answers a 503 HTML page. A routing refusal on one of those exact paths (a 405) renders the HTML
   error page instead of a problem document. The canary coverage enumerates them as `route:` surfaces.
4. **Pages.** One Jinja2 environment (autoescape on, `StrictUndefined`), a base layout, one stylesheet at
   `/static/console.css` (`Cache-Control: public, max-age=3600`) and no script. The service name comes from
   `config/brand.toml`. The callback's one generic page is **400**; a refusal (type, ban, cooldown, closed, too new)
   is **403** and names when to try again; a GCRA refusal is **429** with `Retry-After`; an expired sign-up page is
   400 and a CSRF refusal 403 ("Nothing was changed").
5. **Revocation runs after the response is sent**, as a `BackgroundTask` attached to the response, so the page does
   not wait on GitHub ("without waiting for the answer"). It runs on every path once a token exists, including a
   failed `GET /user`. A failed revocation is logged with its class only.
6. **Sign-up counts as open only when `signup_open` is true, `signup_min_github_age_days` is set and a terms version
   is in force.** M4b.3 owns `terms_version`'s writer; until a version exists, gate 1 refuses. Tests seed it through
   `seed_policy` and set `signup_open` only through `set_policy` (the audited write path). `signup_open` is declared
   with `command="signup"`, the operator command M4b.4 builds; `signup_min_github_age_days` is an integer with a
   minimum of 0 and no maximum.
7. **Clocks.** Bans, sessions and the GCRA use the database clock (`now()`). The age gate and the pending cookie's
   15-minute window use the application `Clock` (the fake clock in tests), with 60 s of skew allowed on `issued_at`.
8. **The ban upsert** (`upsert_ban`, one SQL statement): a second ban keeps the later `expires_at`; `abuse` replaces
   `deletion_cooldown`, never the reverse; an expired row not yet purged is replaced whole. A cooldown expires at the
   next 00:00 UTC (`date_trunc('day', now(), 'UTC') + 24 h`), an abuse ban 12 months on. `purge_limits` deletes
   expired rows hourly (`PURGE_BANS_SQL`).
9. **The callback URL is derived**: `Brand.oauth_callback_url` is `public_base_url + "/auth/github/callback"`, not a
   new brand key.
10. **A session lands on `/account`**, M4b.2's page; until M4b.2 that path is not routed and answers the API's 404
    problem document.
11. **The client address may be unknown** (no trusted hop): gate 6 is then skipped and gate 7 still charged, as the
    key-mint limiter does.
12. **GitHub's two routes are GET only.** Starlette adds HEAD to a GET route, and a HEAD would run the route's side
    effects (a new state cookie; a code exchange, an account write and a session). HEAD is removed from both, so it
    answers the HTML 405 page; `/signin` and the stylesheet keep HEAD.
13. **A failure of ours behind a console page** (the database, most likely) is logged with its traceback and answered
    with the 503 HTML page, never Starlette's plain-text 500. In the callback the token is still revoked and the state
    cookie still cleared. Any `httpx.RequestError` from GitHub (a decoding error included) is a `GitHubError`.
14. **Times a person may come back** (the eligible date, the reopening time, a GCRA retry) are printed in UTC to the
    minute, rounded up, so a page is never early.

## Consequences

- An API without `es-github-oauth` starts and serves REST and MCP; `/auth/github/*` answers 503 until the file exists.
- Production's `compose.prod.yaml` api service must mount `cookie_key`, `identity_key` and `es-github-oauth`; that file
  is M4c.3a's (the local `compose.yaml` mounts the two keys now).
- Sign-up cannot open in production before M4b.3 publishes a terms version; that is the order the spec wants.
- The local-run redirect URI for the development OAuth app (HUMAN-H11) is not built here; CI uses FakeGitHub only.

## Alternatives considered

- **Two secret files for the client id and secret**: rejected; one file per vendor is the pattern of §9.8's table.
- **Console routes in the registry**: rejected; the registry is the REST surface with an OpenAPI shape and problem
  documents, and the console answers HTML.
- **Revoke before responding**: rejected; it adds GitHub's latency to every sign-in for nothing the person sees.
- **Open sign-up with no terms version**: rejected; the account row's `tos_version` is NOT NULL and the box links to
  terms that must exist.
- **A failed callback as 403**: rejected; the failure is the request's (a stale or foreign state), not a refusal.

## Revisit trigger

M4b.2 changes the session or CSRF shape; M4b.3 lands `terms_version`'s writer (decision 6's seed goes); M4c.3a writes
the production mounts; or GitHub changes the token-revocation or `/user` API version.
