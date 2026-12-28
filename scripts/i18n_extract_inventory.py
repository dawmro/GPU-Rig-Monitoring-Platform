#!/usr/bin/env python3
"""Extract the i18n string inventory (Phase T deliverable).

Templates are parsed with ``html.parser`` after Django tags/variables are
replaced by a sentinel, so text nodes and human-facing attributes come out
clean (no class fragments, no template syntax).  Python ``messages.*`` /
``gettext`` calls come from a regex, JS strings from an explicit per-file
list (``makemessages -d djangojs`` is the authority later).

Writes JSON rows to stdout:
    [{"id": "0001", "source": "...", "kind": "...", "refs": "..."}]

Usage:
    python3 scripts/i18n_extract_inventory.py > /tmp/inventory.json
"""
import json
import os
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / 'gpu_monitor'

TEMPLATE_GLOBS = ['templates/**/*.html', 'vast_ai/templates/**/*.html']

# Attributes that carry human-visible text.  `placeholder`, `title`,
# `aria-label`, `alt` are UI text; `value` is form data (translated at the
# template level, not here).
TEXT_ATTRS = {'title', 'placeholder', 'aria-label', 'alt'}

PY_MSG_RE = re.compile(
    r'(?:messages\.(?:success|error|info|warning|add_message)|gettext_lazy|gettext'
    r'|pgettext_lazy|pgettext|ngettext|gettext_noop)\s*\(\s*'
    r"(?:[a-zA-Z_]+\s*,\s*)?['\"]([^'\"]{2,400})['\"]"
)

# JS UI strings used as visible text (later wrapped in gettext/ngettext).
JS_STRINGS = {
    'static/js/app-base.js': [
        'Loaded @ ', 'Refreshed @ ', 'Show emails', 'Hide emails',
    ],
    'static/js/chart-base.js': [
        'Active job', 'No active job', 'Unnamed series',
        'Temperature', 'Power draw', 'Fan speed', 'Clock speed',
        'Memory used', 'GPU utilization', 'Memory utilization',
    ],
    'static/js/chart-runtime.js': [
        'Loading chart data...', 'Loading %s chart...', 'Loading %s charts...',
        'Unable to load chart data.',
        'Unable to load chart data. Reload the chart to retry.',
        'No data available for this period.', 'charts loaded',
        'without data', 'failed', 'errors',
    ],
    'static/js/chart-loaders.js': [
        'Invalid chart API response.', 'Invalid dataset at index',
        'Dataset length does not match chart labels.',
        'Chart dataset contains an invalid value.',
        'Chart datasets use different time ranges.',
        'The chart API returned invalid JSON.',
        'Read', 'Write', 'RX', 'TX', 'Errors',
    ],
    'static/js/chart-registry.js': ['MHz', 'IOPS', 'days'],
}

SKIP_EXACT = {
    '{', '}', '—', '-', ':', '/', '|', '·', '%', 'N/A', 'auto', 'None', 'n/a',
}


def looks_translatable(s):
    if not s or len(s) < 2 or s in SKIP_EXACT:
        return False
    if not re.search(r'[A-Za-z]{2,}', s):
        return False
    if re.match(r'^(https?://|/|#|\.)', s):
        return False
    if re.fullmatch(r'[a-z0-9_\-\s.%/]+', s):      # snake_case / paths / units
        return False
    if re.search(r'[{}<>]', s):
        return False
    return True


class TemplateTextExtractor(HTMLParser):
    """Collect visible text nodes + human-facing attribute values."""

    def __init__(self, sink):
        super().__init__(convert_charrefs=True)
        self.sink = sink
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.skip_depth += 1
            return
        if tag == 'pre':
            self.skip_depth += 1
            return
        for name, value in attrs:
            if name in TEXT_ATTRS and value:
                self.sink(value, 'attr')

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'pre') and self.skip_depth:
            self.skip_depth -= 1

    def handle_data(self, data):
        if self.skip_depth:
            return
        self.sink(data, 'template')


def add(store, text, ref, kind):
    text = re.sub(r'\s+', ' ', text).strip()
    if not looks_translatable(text):
        return
    entry = store.setdefault(text, {'source': text, 'kind': kind, 'refs': []})
    if ref not in entry['refs'] and len(entry['refs']) < 3:
        entry['refs'].append(ref)


def strip_template_syntax(raw):
    raw = re.sub(r'\{#.*?#\}', ' ', raw, flags=re.S)
    raw = re.sub(r'\{%.*?%\}', ' \x00 ', raw, flags=re.S)
    raw = re.sub(r'\{\{.*?\}\}', ' \x00 ', raw, flags=re.S)
    return raw


def scan_templates(store):
    for glob in TEMPLATE_GLOBS:
        for path in sorted(APP.glob(glob)):
            rel = str(path.relative_to(ROOT))
            raw = strip_template_syntax(path.read_text(encoding='utf-8'))
            parser = TemplateTextExtractor(
                lambda value, kind, rel=rel: add(store, value, rel, kind))
            parser.feed(raw)
            parser.close()


def scan_python(store):
    for path in sorted(APP.rglob('*.py')):
        rel = str(path.relative_to(ROOT))
        if any(p in rel for p in ('/migrations/', '/tests', 'staticfiles')):
            continue
        raw = path.read_text(encoding='utf-8')
        for m in PY_MSG_RE.finditer(raw):
            add(store, m.group(1), rel, 'python')


def scan_js(store):
    for rel, strings in JS_STRINGS.items():
        for s in strings:
            add(store, s, rel, 'js')


def main():
    store = {}
    scan_templates(store)
    scan_python(store)
    scan_js(store)
    rows = sorted(store.values(), key=lambda e: e['source'].lower())
    out = []
    for i, row in enumerate(rows, 1):
        out.append({
            'id': f'{i:04d}',
            'source': row['source'],
            'kind': row['kind'],
            'refs': ', '.join(row['refs']),
        })
    json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
    print(f'\n# units: {len(out)}', file=sys.stderr)


if __name__ == '__main__':
    main()
