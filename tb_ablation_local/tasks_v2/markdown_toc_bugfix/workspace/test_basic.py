import sys
sys.path.insert(0, '/app')
from toc import generate_toc


def test_basic_headings():
    md = '# Intro\n## Setup\n'
    assert generate_toc(md) == '- [Intro](#intro)\n  - [Setup](#setup)'
