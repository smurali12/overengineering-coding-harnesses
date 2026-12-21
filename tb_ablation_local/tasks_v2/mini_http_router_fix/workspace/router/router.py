class Router:
    def __init__(self):
        self.routes = []  # list of (method, pattern, handler_name)

    def add(self, method: str, pattern: str, handler_name: str) -> None:
        self.routes.append((method.upper(), pattern, handler_name))

    def resolve(self, method: str, raw_path: str):
        # BUGS: no query parsing, no trailing slash norm, insertion-order matching instead of static>param>wildcard, no 405 Allow
        for m, pat, handler in self.routes:
            if m != method.upper():
                continue
            p_segs = [s for s in pat.strip('/').split('/') if s]
            r_segs = [s for s in raw_path.strip('/').split('/') if s]
            if len(p_segs) != len(r_segs):
                continue
            params = {}
            ok = True
            for ps, rs in zip(p_segs, r_segs):
                if ps.startswith(':'):
                    params[ps[1:]] = rs
                elif ps != rs:
                    ok = False
                    break
            if ok:
                return (200, {}, handler, params, {})
        return (404, {}, None, {}, {})
