#!/usr/bin/env python3
"""Dump candidate i18n units grouped by file (Phase T curation helper).

Text runs are merged across inline tags (strong/em/code/a) and flushed at
block-level boundaries and ``{% %}`` tags, so sentences split around HTML
(audit log fragments) come out as whole units. Template variables stay
inline (``{{ x }}``) — they become blocktranslate placeholders.

Usage: python3 scripts/i18n_dump_units.py > /tmp/units.txt
"""
import os
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / 'gpu_monitor'

sys.path.insert(0, str(APP))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'gpu_monitor.settings')

TEMPLATE_GLOBS = ['templates/**/*.html', 'vast_ai/templates/**/*.html']
TEXT_ATTRS = {'title', 'placeholder', 'aria-label', 'alt'}
INLINE_TAGS = {'strong', 'em', 'b', 'i', 'code', 'a', 'span', 'small', 'abbr', 'kbd'}
BLOCK_TAGS = {'p', 'li', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'td', 'th', 'button',
              'label', 'dt', 'dd', 'option', 'title', 'div', 'tr', 'summary',
              'legend', 'caption'}

UNIT_RE = re.compile(r'\x01UNIT\x02')


class Extractor(HTMLParser):
    def __init__(self, path, out):
        super().__init__(convert_charrefs=True)
        self.path = path
        self.out = out
        self.buf = []
        self.skip_depth = 0

    def flush(self):
        text = re.sub(r'\s+', ' ', ''.join(self.buf)).strip()
        self.buf = []
        if len(text) >= 2 and re.search(r'[A-Za-z]{2}', text):
            self.out.append(('text', text))

    def emit_attr(self, value):
        text = re.sub(r'\s+', ' ', value).strip()
        if len(text) >= 2 and re.search(r'[A-Za-z]{2}', text):
            self.out.append(('attr', text))

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'pre'):
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if tag in BLOCK_TAGS:
            self.flush()
        elif tag not in INLINE_TAGS:
            self.flush()
        for name, value in attrs:
            if name in TEXT_ATTRS and value:
                self.emit_attr(value)

    def handle_startendtag(self, tag, attrs):
        if tag in ('script', 'style', 'pre') or self.skip_depth:
            return
        self.flush()
        for name, value in attrs:
            if name in TEXT_ATTRS and value:
                self.emit_attr(value)

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'pre') and self.skip_depth:
            self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if tag in BLOCK_TAGS or tag not in INLINE_TAGS:
            self.flush()

    def handle_data(self, data):
        if self.skip_depth:
            return
        data = UNIT_RE.sub(' ', data)          # {% %} marker -> boundary
        if UNIT_RE.search(data):
            self.flush()
            data = UNIT_RE.sub(' ', data)
        self.buf.append(data)


def main():
    for glob in TEMPLATE_GLOBS:
        for path in sorted(APP.glob(glob)):
            rel = str(path.relative_to(ROOT))
            raw = path.read_text(encoding='utf-8')
            raw = re.sub(r'\{#.*?#\}', ' ', raw, flags=re.S)
            raw = re.sub(r'\{%.*?%\}', '\x01UNIT\x02', raw, flags=re.S)
            out = []
            ex = Extractor(rel, out)
            ex.feed(raw)
            ex.close()
            ex.flush()
            if out:
                print(f'\n===== {rel} =====')
                for kind, text in out:
                    print(f'[{kind}] {text}')


if __name__ == '__main__':
    main()
