#!/usr/bin/env bash
set -euo pipefail
cat > /app/toc.py <<'PY'
import re


def slugify(text: str) -> str:
    s = text.strip().lower()
    s = re.sub(r"\s+", "-", s)
    s = re.sub(r"[^a-z0-9_-]", "", s)
    s = re.sub(r"-+", "-", s).strip("-")
    return s


def generate_toc(markdown_text: str) -> str:
    lines = []
    seen: dict[str, int] = {}
    in_fence = None
    for raw in markdown_text.splitlines():
        stripped = raw.lstrip()
        if in_fence is None:
            if stripped.startswith("```"):
                in_fence = "```"
                continue
            if stripped.startswith("~~~"):
                in_fence = "~~~"
                continue
        else:
            if stripped.startswith(in_fence):
                in_fence = None
            continue

        m = re.match(r"^(#{1,6})\s+(.+?)(?:\s+#+\s*)?$", raw)
        if not m:
            continue
        level = len(m.group(1))
        title = m.group(2).strip()
        base = slugify(title)
        if base in seen:
            seen[base] += 1
            slug = f"{base}-{seen[base]}"
        else:
            seen[base] = 0
            slug = base
        lines.append(f"{'  ' * (level - 1)}- [{title}](#{slug})")
    return "\n".join(lines)
PY
