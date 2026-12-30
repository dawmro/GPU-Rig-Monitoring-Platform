#!/usr/bin/env python3
"""Report translatable strings used in code that are missing from the TSV catalog.

Scans:
  * templates: {% translate "..." %} and {% blocktranslate %} (via Django's own
    template parser so trimmed whitespace and placeholders match makemessages),
  * Python: gettext/gettext_lazy/ngettext calls,
  * JS: gettext()/ngettext()/interpolate(gettext(...)) calls.

Exits non-zero when any msgid is absent from
i18n/ui_strings.tsv (run via the project venv python).
"""
from __future__ import annotations

import csv
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TSV = ROOT / 'i18n' / 'ui_strings.tsv'

# Strings that must never be translated / are code artifacts.
IGNORE = {'GPU Rig Monitor', 'Vast.ai', 'GitHub', 'NVIDIA', 'Docker'}

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'gpu_monitor.settings')
os.environ.setdefault('DJANGO_SECRET_KEY', 'audit')
os.environ.setdefault('API_KEY_LOOKUP_SECRET', 'audit')
sys.path.insert(0, str(ROOT / 'gpu_monitor'))
try:
    import django
    django.setup()
    from django.template import Template
    from django.templatetags.i18n import BlockTranslateNode
except Exception as exc:  # pragma: no cover
    raise SystemExit(f'Django unavailable — run with the project venv python: {exc}')


def walk(nodes):
    for n in nodes:
        if isinstance(n, BlockTranslateNode):
            yield n
        for attr in getattr(n, 'child_nodelists', ()) or ():
            yield from walk(getattr(n, attr, []) or [])


def template_messages() -> dict[str, str]:
    found: dict[str, str] = {}
    for f in (ROOT / 'gpu_monitor').rglob('*.html'):
        parts = f.parts
        if 'templates' not in parts or 'staticfiles' in parts or '__pycache__' in parts:
            continue
        src = f.read_text(errors='ignore')
        rel = str(f.relative_to(ROOT / 'gpu_monitor'))
        for m in re.finditer(r'\{%\s*translate\s+"((?:[^"\\]|\\.)*)"', src):
            found.setdefault(m.group(1).replace('\\"', '"'), rel)
        t = Template(src)
        for n in walk(t.nodelist):
            parts = []
            for tok in n.singular:
                if tok.token_type.name == 'TEXT':
                    parts.append(tok.contents)
                else:
                    parts.append('%%(%s)s' % tok.contents)
            msg = ''.join(parts)
            if getattr(n, 'trimmed', False):
                msg = ' '.join(msg.split())
            found.setdefault(msg, rel)
    return found


def python_messages() -> dict[str, str]:
    found: dict[str, str] = {}
    pat = re.compile(r'(?<![A-Za-z0-9_])(?:gettext_lazy|gettext|ngettext)\s*\(\s*(?:f?["\'])(.*?)["\']\s*[,)]'
                     r'|(?<![A-Za-z0-9_])_\s*\(\s*(?:f?["\'])(.*?)["\']\s*[,)]')
    for f in (ROOT / 'gpu_monitor').rglob('*.py'):
        if f.name.startswith('tests') or '/tests/' in str(f) or f.name == 'tests.py':
            continue
        src = f.read_text(errors='ignore')
        for m in pat.finditer(src):
            msg = m.group(1) if m.group(1) is not None else m.group(2)
            found.setdefault(msg, str(f.relative_to(ROOT / 'gpu_monitor')))
    return found


def js_messages() -> dict[str, str]:
    found: dict[str, str] = {}
    for f in (ROOT / 'gpu_monitor/static/js').rglob('*.js'):
        src = f.read_text(errors='ignore')
        rel = str(f.relative_to(ROOT / 'gpu_monitor'))
        for m in re.finditer(r"gettext\(\s*'((?:[^'\\]|\\.)*)'", src):
            found.setdefault(m.group(1), rel)
        for m in re.finditer(r"ngettext\(\s*'((?:[^'\\]|\\.)*)'\s*,\s*'([^']*)'", src):
            # plural English is declared in i18n_build_po.py PLURAL_EN, not in the TSV
            found.setdefault(m.group(1), rel)
    return found


def main() -> int:
    rows = list(csv.DictReader(TSV.open(encoding='utf-8'), delimiter='\t'))
    have = {r['source_en'] for r in rows}
    groups = {'template': template_messages(), 'python': python_messages(), 'js': js_messages()}
    missing = 0
    for kind, found in groups.items():
        ids = sorted(k for k in found if k not in have and k not in IGNORE)
        if ids:
            print(f'-- {kind}: {len(ids)} missing')
            for k in ids:
                print(f'   {found[k]}: {k!r}')
        missing += len(ids)
    print(f'{missing} missing msgid(s) not in TSV')
    return 1 if missing else 0


if __name__ == '__main__':
    raise SystemExit(main())
