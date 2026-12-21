# Markdown TOC Generator Specification

Fix `/app/toc.py` so `generate_toc(markdown_text: str) -> str` conforms to these rules:

1. **Fenced code blocks**: Ignore lines inside fenced code blocks (`` ``` `` or `~~~`). `# comment` inside a code block is NOT a heading.
2. **ATX headings**: Match `#` through `######` followed by at least one space and heading text (strip optional trailing `#` characters and whitespace).
3. **Slugification**:
   - Lowercase the heading text.
   - Replace whitespace with `-`.
   - Remove any character not in `[a-z0-9_-]` (after lowercasing and space->`-`).
   - Collapse consecutive `-` (`--` -> `-`) and strip leading/trailing `-`.
4. **Duplicate heading disambiguation**:
   - If a slug has appeared before, append `-1`, `-2`, ... (e.g. `setup`, `setup-1`, `setup-2`).
5. **Output format**:
   - One line per heading: `{'  ' * (level - 1)}- [{title}](#{slug})`.
   - Join lines with `\n` (empty string `""` if no headings).
