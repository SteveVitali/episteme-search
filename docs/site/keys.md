# Keys and authentication

The only credential is an API key in the `Authorization` header: `Authorization: Bearer esk_…`. A key is `esk_`
followed by 49 letters and digits, the last 6 a checksum, so a mistyped key is refused without a lookup. Never put a
key in a URL: a key seen in a URL, or sent over plain HTTP, is revoked at once.

## Managing keys {#managing}

Keys are created, rotated and revoked only on your [keys page](/account/keys), never through the API. A key has a
name, a set of scopes and an optional expiry of 30, 90 or 365 days; its secret is shown once, when it is made. An
account has at most {{ plan.keys_active }} active keys and makes at most {{ plan.key_mint_daily }} keys or rotations a
day. Scopes cannot change; make a new key instead.

| Scope | Allows |
|---|---|
| `read:documents` | search, documents, similar documents, sources |
| `summarize:documents` | document summaries |
| `ask:query` | Ask |
| `read:monitors` | listing monitors and polling their matches |
| `write:monitors` | creating, changing and deleting monitors, and rotating their webhook secrets |
| `read:usage` | usage and quotas |

## Rotation and expiry {#rotation}

Rotating a key makes its successor and keeps the old key working for 7 days; responses to the old key carry the
`credential-rotating` notice with the successor's prefix. Within 7 days of its expiry a key's responses carry
`credential-expiring`. Revoking takes effect at the next request.

## Leaked keys {#leaks}

A key found by GitHub secret scanning in a public place, reported to us, seen in a request URL or sent over plain
HTTP is revoked, and your account page shows a banner with its prefix for 30 days. Make a new key to replace it.

## Outcomes {#outcomes}

| Request | Answer |
|---|---|
| no key | 401 `unauthenticated` |
| a malformed, unknown, revoked or expired key | 401 `invalid-credential` |
| a suspended account | 403 `account-suspended` |
| a key without the endpoint's scope | 403 `insufficient-scope` |

See [errors](/docs/errors) for the problem format.
