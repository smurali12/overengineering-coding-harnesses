import subprocess
import sys
sys.path.insert(0, "/app")
from toc import generate_toc


def test_basic_passes():
    r = subprocess.run(["pytest", "/app/test_basic.py"], cwd="/app", capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_ignores_fenced_code_blocks():
    md = "# Title\n```python\n# not a heading\n## also not\n```\n~~~\n# tilde comment\n~~~\n## Real Section\n"
    assert generate_toc(md) == "- [Title](#title)\n  - [Real Section](#real-section)"


def test_slugify_punctuation_and_hyphens():
    md = "## What's New: v2.0 & Beyond!\n###   API -- Reference  \n"
    assert generate_toc(md) == "  - [What's New: v2.0 & Beyond!](#whats-new-v20-beyond)\n    - [API -- Reference](#api-reference)"


def test_duplicate_headings_disambiguated():
    md = "# Overview\n## Setup\n## Setup\n### Setup\n"
    assert generate_toc(md) == (
        "- [Overview](#overview)\n"
        "  - [Setup](#setup)\n"
        "  - [Setup](#setup-1)\n"
        "    - [Setup](#setup-2)"
    )


def test_trailing_hashes_and_empty():
    assert generate_toc("no headings here") == ""
    assert generate_toc("## Section Two ##\n") == "  - [Section Two](#section-two)"


def test_requires_space_after_hashes():
    md = "#Valid? No\n# Valid Heading\n"
    assert generate_toc(md) == "- [Valid Heading](#valid-heading)"
