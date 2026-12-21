#!/usr/bin/env bash
set -euo pipefail
cat > /app/router/router.py <<'PY'
from urllib.parse import parse_qsl, unquote


def _norm_path(p: str) -> list[str]:
    if p != "/" and p.endswith("/"):
        p = p.rstrip("/") or "/"
    return [s for s in p.split("/") if s]


class Router:
    def __init__(self):
        self.routes = []

    def add(self, method: str, pattern: str, handler_name: str) -> None:
        self.routes.append((method.upper(), _norm_path(pattern), handler_name))

    def _match(self, pat_segs: list[str], req_segs: list[str]):
        params = {}
        rank = []
        i = 0
        while i < len(pat_segs):
            ps = pat_segs[i]
            if ps.startswith("*"):
                if i >= len(req_segs):
                    return None
                params[ps[1:]] = "/".join(unquote(s) for s in req_segs[i:])
                rank.append(1)
                return rank, params
            if i >= len(req_segs):
                return None
            rs = req_segs[i]
            if ps.startswith(":"):
                params[ps[1:]] = unquote(rs)
                rank.append(2)
            elif ps == unquote(rs):
                rank.append(3)
            else:
                return None
            i += 1
        if len(req_segs) != len(pat_segs):
            return None
        return rank, params

    def resolve(self, method: str, raw_path: str):
        if "?" in raw_path:
            path_part, qs = raw_path.split("?", 1)
            query = dict(parse_qsl(qs, keep_blank_values=True))
        else:
            path_part, query = raw_path, {}

        req_segs = _norm_path(path_part)
        matches = []
        for m, pat_segs, handler in self.routes:
            res = self._match(pat_segs, req_segs)
            if res is not None:
                rank, params = res
                matches.append((rank, m, handler, params))

        if not matches:
            return (404, {}, None, {}, query)

        best_rank = max(x[0] for x in matches)
        best = [x for x in matches if x[0] == best_rank]
        req_m = method.upper()
        for _, m, handler, params in best:
            if m == req_m:
                return (200, {}, handler, params, query)

        allowed = ", ".join(sorted({m for _, m, _, _ in best}))
        return (405, {"Allow": allowed}, None, {}, query)
PY
