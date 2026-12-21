"""Make an offline reading copy with embedded figures and downloadable data.

Uses the Distill / Sparks of Weight-Space Programming visual layout
(Source Sans 3, JetBrains Mono, full-bleed tinted title band, 3-column byline,
760px single column, light-weight h2 with tinted underline, .tldr summary box,
expandable .trace methods block, and Distill-style appendix).
"""
import base64
from pathlib import Path
import re

import markdown

HERE = Path(__file__).resolve().parent

DATA_FILES = [
    ("summary", "Summary"),
    ("pairs", "Matched pairs"),
    ("components", "Component ablations"),
    ("opencode_phase2", "OpenCode ablations"),
    ("open_weights", "Open-weight runs"),
    ("native_codex", "Native Codex pairs"),
    ("call_quality", "Call counters"),
]

STYLE_CSS = """\
:root {
  --text: #333333;
  --heading: #222222;
  --muted: #555555;
  --accent: #0d8a7e;
  --accent-hover: #72beb5;
  --accent-bg: #d9eeeb;
  --title-bg: #f2f8f7;
  --rule: rgba(0, 0, 0, 0.1);
  --font-sans: 'Source Sans 3', -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif;
  --font-mono: 'JetBrains Mono', 'Source Code Pro', Menlo, Monaco, Consolas, monospace;
}
* { box-sizing: border-box; }
html {
  font-family: var(--font-sans);
  color: var(--text);
  background: #ffffff;
  -webkit-font-smoothing: antialiased;
}
body {
  margin: 0;
  font-size: 17px;
  line-height: 1.55;
  color: var(--text);
  background: #ffffff;
}
@media (min-width: 1024px) { body { font-size: 18px; } }
.col {
  width: 100%;
  max-width: 808px;
  margin: 0 auto;
  padding: 0 24px;
}
code, kbd, pre, samp { font-family: var(--font-mono); }

.masthead { background: #ffffff; border-bottom: 1px solid var(--rule); }
.masthead-inner {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  padding: 16px 0;
  gap: 16px;
}
.masthead a { text-decoration: none; color: var(--muted); font-size: 15.5px; }
.masthead a:hover { color: var(--accent); }
.masthead .brand { color: var(--heading); font-size: 17px; font-weight: 700; letter-spacing: -0.01em; }
.masthead-nav { display: flex; gap: 22px; }

.title-band { background-color: var(--title-bg); padding: 48px 0 36px; }
.title-band h1 {
  margin: 0;
  font-size: clamp(32px, 4.6vw, 44px);
  font-weight: 700;
  line-height: 1.14;
  letter-spacing: -0.015em;
  color: var(--heading);
  text-wrap: balance;
}
.title-band .subtitle {
  margin: 10px 0 0;
  font-size: 20px;
  font-weight: 300;
  line-height: 1.4;
  color: var(--muted);
}

.post-byline {
  border-bottom: 1px solid var(--rule);
  padding: 1.4rem 0;
  font-size: 15px;
  line-height: 1.65;
}
.byline-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  column-gap: 12px;
}
.post-byline h3 {
  margin: 0 0 2px;
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--text);
}
.post-byline p { margin: 0; }
.post-byline a { color: var(--accent); text-decoration: none; }
.post-byline a:hover { color: var(--accent-hover); }
@media (max-width: 560px) { .byline-grid { grid-template-columns: 1fr; row-gap: 12px; } }

.article-body { padding-top: 28px; padding-bottom: 64px; }
.article-body p { margin: 0 0 1.1em; }
.article-body a {
  color: var(--accent);
  text-decoration: underline 1px var(--accent-hover);
  text-underline-offset: 3px;
}
.article-body a:hover { color: var(--accent-hover); }
.article-body code {
  padding: 1px 5px;
  font-size: 0.85em;
  color: var(--text);
  background-color: #f1f3f6;
  border-radius: 4px;
}
.article-body h2 {
  margin: 48px 0 18px;
  font-size: 28px;
  font-weight: 300;
  line-height: 1.2;
  color: var(--text);
  border-bottom: 2px solid var(--accent-bg);
  padding-bottom: 0.55rem;
}
@media (min-width: 1024px) { .article-body h2 { font-size: 34px; } }
.article-body h3 { margin: 30px 0 10px; font-size: 22px; font-weight: 300; line-height: 1.25; }

.tldr {
  margin: 0 0 30px;
  padding: 15px 20px 17px;
  font-size: 17px;
  line-height: 1.6;
  background-color: var(--title-bg);
  border: 1px solid #d5e7e4;
  border-radius: 10px;
}
.tldr > b:first-child {
  display: block;
  margin-bottom: 6px;
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--accent);
}
.tldr p { margin: 0; }

.article-body figure { margin: 26px 0 30px; width: 100%; }
.article-body figure img { display: block; width: 100%; height: auto; }
.article-body figcaption {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 12px;
  margin-top: 6px;
  font-size: 12.5px;
  line-height: 1.4;
  color: var(--muted);
}
.article-body figcaption a { color: var(--muted); text-decoration: none; }
.article-body figcaption a:hover { color: var(--accent); text-decoration: underline; }
.article-body figcaption .fig-num { font-weight: 600; color: var(--text); }

details.trace {
  margin: 44px 0 24px;
  border: 1px solid #d5e7e4;
  border-radius: 10px;
  background-color: #f9fcfb;
}
details.trace > summary {
  padding: 12px 18px;
  font-size: 16.5px;
  font-weight: 600;
  color: var(--accent);
  cursor: pointer;
  list-style: none;
}
details.trace > summary::-webkit-details-marker { display: none; }
details.trace > summary::before { content: "\\25B8\\00a0"; }
details.trace[open] > summary::before { content: "\\25BE\\00a0"; }
details.trace > summary:hover { color: var(--accent-hover); }
.trace-body { padding: 4px 20px 18px; font-size: 15.5px; line-height: 1.58; color: var(--text); }
.trace-body h2 {
  margin: 24px 0 10px;
  font-size: 20px;
  font-weight: 600;
  border-bottom: 1px solid var(--accent-bg);
  padding-bottom: 0.35rem;
}
.trace-body ul { margin: 0 0 12px; padding-left: 20px; }
.trace-body li { margin-bottom: 6px; }
.scroll { overflow-x: auto; margin: 12px 0 16px; }
table.results {
  width: 100%;
  border-collapse: collapse;
  font-size: 14.5px;
  line-height: 1.45;
  background: #ffffff;
}
table.results th, table.results td {
  padding: 7px 12px 7px 8px;
  text-align: left;
  vertical-align: top;
  border-bottom: 1px solid #e6e6e6;
}
table.results th { font-weight: 600; color: var(--heading); border-bottom: 1px solid #bbbbbb; }

.appendix {
  margin-top: 44px;
  padding: 32px 0 56px;
  border-top: 1px solid var(--rule);
  background-color: #fafcfc;
  font-size: 14.5px;
  line-height: 1.55;
  color: var(--text);
}
.appendix h3 {
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--heading);
}
.appendix-block { margin-bottom: 24px; }
.appendix-block:last-child { margin-bottom: 0; }
.appendix a {
  color: var(--accent);
  text-decoration: underline 1px var(--accent-hover);
  text-underline-offset: 3px;
}
.appendix a:hover { color: var(--accent-hover); }
.bibtex {
  margin: 6px 0 0;
  padding: 12px 14px;
  overflow-x: auto;
  font-size: 13px;
  line-height: 1.5;
  color: var(--heading);
  background: #ffffff;
  border: 1px solid #dde6e5;
  border-radius: 6px;
}
@media print {
  .masthead, .fig-links, .appendix, details:not([open]) { display: none; }
  .title-band { background: none; padding: 0 0 16px; }
  figure { break-inside: avoid; }
}
"""


def url(path):
    kind = {"png": "image/png", "csv": "text/csv", "svg": "image/svg+xml"}[path.suffix[1:]]
    return "data:" + kind + ";base64," + base64.b64encode(path.read_bytes()).decode()


def download(path, label, aria_label=None):
    extra = f' aria-label="{aria_label}"' if aria_label else ""
    return f'<a href="{url(path)}" download="{path.name}"{extra}>{label}</a>'


FIGURE_NUMBER = 0


def figure(match):
    global FIGURE_NUMBER
    FIGURE_NUMBER += 1
    alt = match[1]
    path = HERE / match[2]
    links = " &nbsp;&middot;&nbsp; ".join(
        download(path.with_suffix("." + ext), ext.upper(), f"Download {path.stem} chart ({ext.upper()})")
        for ext in ("png", "svg")
    )
    return (f'<figure><img src="{url(path)}" alt="{alt}">'
            f'<figcaption><span class="fig-num">Figure {FIGURE_NUMBER}</span>'
            f'<span class="fig-links">{links}</span></figcaption></figure>')


def render():
    source = (HERE / "REPORT.md").read_text().split("\n---\n\n[Methods and exclusions]")[0].strip()
    lines = source.splitlines()
    title = lines[0].lstrip("# ").strip()
    rest = "\n".join(lines[1:]).strip()
    summary_para, sections_md = rest.split("\n\n", 1)

    summary_html = markdown.markdown(summary_para, extensions=["tables"])
    sections_html = markdown.markdown(sections_md, extensions=["tables"])
    sections_html = re.sub(r'<p><img alt="([^"]*)" src="([^"]+)"\s*/?></p>', figure, sections_html)
    assert sections_html.count("<figure>") == 6, f"Expected 6 figures, found {sections_html.count('<figure>')}"

    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600&family=Source+Sans+3:ital,wght@0,300..700;1,300..700&display=swap">
  <style>
{STYLE_CSS}
  </style>
</head>
<body id="top">
  <header class="masthead">
    <div class="col masthead-inner">
      <a class="brand" href="#top">Sriram Murali</a>
      <nav class="masthead-nav">
        <a href="https://github.com/smurali12/overengineering-coding-harnesses">GitHub</a>
      </nav>
    </div>
  </header>

  <div class="title-band">
    <div class="col">
      <h1>{title}</h1>
    </div>
  </div>

  <div class="post-byline">
    <div class="col byline-grid">
      <div>
        <h3>Authors</h3>
        <p><a href="https://www.linkedin.com/in/sriramurali">Sriram Murali</a></p>
        <p><a href="https://www.linkedin.com/in/mohammadaislam/">Mohammad Islam</a></p>
      </div>
      <div>
        <h3>Affiliations</h3>
        <p>MIT</p>
        <p>Meta</p>
      </div>
      <div>
        <h3>Published</h3>
        <p>December 2026</p>
      </div>
    </div>
  </div>

  <main class="col article-body">
    <div class="tldr">
      <b>Summary</b>
      {summary_html}
    </div>
{sections_html}
  </main>
</body>
</html>
"""
    (HERE / "report.html").write_text(page)
    (HERE.parents[1] / "index.html").write_text(page)  # GitHub Pages root


if __name__ == "__main__":
    render()
