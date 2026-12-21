import re


def slugify(text: str) -> str:
    # BUG 2: keeps punctuation and doesn't collapse/strip hyphens
    return text.strip().lower().replace(' ', '-')


def generate_toc(markdown_text: str) -> str:
    lines = []
    # BUG 1: doesn't track fenced code blocks
    # BUG 3: doesn't deduplicate duplicate slugs with -1, -2
    for line in markdown_text.splitlines():
        m = re.match(r'^(#{1,6})\s+(.+)$', line)
        if m:
            level = len(m.group(1))
            title = m.group(2).strip()
            lines.append(f"{'  ' * (level - 1)}- [{title}](#{slugify(title)})")
    return '\n'.join(lines)
