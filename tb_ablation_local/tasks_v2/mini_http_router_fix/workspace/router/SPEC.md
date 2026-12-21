# Mini HTTP Router Specification

Fix `/app/router/router.py` so `Router.resolve(method, raw_path)` returns `(status, headers, handler_name, params, query)`:

1. **Query string stripping & parsing**:
   - Strip `?query` before matching the path; parse query parameters into a `dict[str, str]` using URL decoding (e.g. `urllib.parse.parse_qsl`, keeping the last value if a key repeats). If no query string, `query = {}`.
2. **Trailing slash normalization**:
   - Strip trailing `/` from non-root paths (e.g. `/users/` -> `/users`, while `/` stays `/`). Same for registered patterns.
3. **Path segment types & precedence**:
   - Segments can be static (`users`), `:param` (`:id`, matches 1 segment, URL-decoded), or trailing `*wildcard` (`*filepath`, matches 1 or more remaining segments joined with `/`, each URL-decoded via `unquote`).
   - Precedence at every segment depth: **static > `:param` > `*wildcard`** regardless of route registration order.
4. **HTTP Method matching & 405**:
   - Method comparison is case-insensitive (normalized uppercase).
   - If the path matches one or more routes, and the requested method is registered, return `(200, {}, handler_name, params, query)`.
   - If the path matches routes for OTHER methods only, return `(405, {'Allow': '<sorted comma-space methods>'}, None, {}, query)` (e.g. `'GET, POST'`).
   - If no route path matches, return `(404, {}, None, {}, query)`.
