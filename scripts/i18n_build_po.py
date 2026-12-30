#!/usr/bin/env python3
"""Populate locale .po catalogs from the approved Phase T translation TSV.

Usage:
    python3 scripts/i18n_build_po.py            # write .po files
    python3 scripts/i18n_catalog.py check       # structural + QA checks
    python3 scripts/i18n_catalog.py compile     # write .mo next to every .po

The TSV (i18n/ui_strings.tsv) is the translation memory.
English plural forms are supplied below for the rows whose `forms` column is
`plural`; every other row is singular.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TSV = ROOT / 'i18n' / 'ui_strings.tsv'
LOCALE_DIR = ROOT / 'gpu_monitor' / 'locale'
LANGS = ('pl', 'de', 'ru')

# English plural (msgid_plural) for TSV rows that use plural forms.
PLURAL_EN = {
    'Transferred %(counter)s time': 'Transferred %(counter)s times',
    '%(counter)s rig': '%(counter)s rigs',
    '⚠️ This key is used by %(counter)s rigs. For better security, use a unique key per rig.':
        '⚠️ This key is used by %(counter)s rigs. For better security, use a unique key per rig.',
    '(%(counter)s rig affected)': '(%(counter)s rigs affected)',
    '%(counter)s state change': '%(counter)s state changes',
    '%(counter)s error': '%(counter)s errors',
    '%(counter)s change': '%(counter)s changes',
    'Loading %s chart...': 'Loading %s charts...',
    '%s chart loaded · %s without data · %s failed':
        '%s charts loaded · %s without data · %s failed',
    '%(counter)s offline': '%(counter)s offline',
    '%(counter)s online': '%(counter)s online',
    '%(counter)s stale': '%(counter)s stale',
    '%(counter)s time': '%(counter)s times',
    '⚠️ This key is used by %(counter)s rig. For better security, use a unique key per rig.':
        '⚠️ This key is used by %(counter)s rigs. For better security, use a unique key per rig.',
    ' days': ' days',
    ' errors': ' errors',
    'Last %(days)s day': 'Last %(days)s days',
    'Showing %(shown)s of %(total)s machines': 'Showing %(shown)s of %(total)s machines',
    'Daily Earnings (%(days)s day)': 'Daily Earnings (%(days)s days)',
    'Average daily earnings over the last %(days)s day':
        'Average daily earnings over the last %(days)s days',
}


def template_msgid(s: str) -> str:
    """Escape literal percent signs for Django template translation lookups.

    Django's {% translate %}/{% blocktranslate %} compile-time FilterExpression
    doubles every literal '%' in the msgid before calling gettext (leaving
    placeholders like %(name)s / %s intact), so template entries in django.po
    must carry the doubled form to match. Python gettext() strings keep a
    single '%'.
    """
    return re.sub(r'%(?![sd(])', '%%', s)


def esc(s: str) -> str:
    return (s.replace('\\', '\\\\').replace('"', '\\"')
             .replace('\n', '\\n').replace('\t', '\\t').replace('\r', '\\r'))


def header(lang: str, js: bool) -> str:
    kind = 'JavaScript' if js else 'Django'
    return (
        f'# {kind} translations for gpu_monitor.\n'
        'msgid ""\n'
        'msgstr ""\n'
        '"Project-Id-Version: gpu_monitor\\n"\n'
        '"Report-Msgid-Bugs-To: \\n"\n'
        '"POT-Creation-Date: 2026-12-29 00:00+0000\\n"\n'
        '"PO-Revision-Date: 2026-12-29 00:00+0000\\n"\n'
        '"Last-Translator: GPU Rig Monitor\\n"\n'
        f'"Language-Team: {lang}\\n"\n'
        f'"Language: {lang}\\n"\n'
        '"MIME-Version: 1.0\\n"\n'
        '"Content-Type: text/plain; charset=UTF-8\\n"\n'
        '"Content-Transfer-Encoding: 8bit\\n"\n'
        '"Plural-Forms: nplurals=3; plural=(n==1 ? 0 : n%10>=2 && n%10<=4 && '
        '(n%100<10 || n%100>=20) ? 1 : 2);\\n"\n'
    ) if lang == 'pl' else (
        f'# {kind} translations for gpu_monitor.\n'
        'msgid ""\n'
        'msgstr ""\n'
        '"Project-Id-Version: gpu_monitor\\n"\n'
        '"Report-Msgid-Bugs-To: \\n"\n'
        '"POT-Creation-Date: 2026-12-29 00:00+0000\\n"\n'
        '"PO-Revision-Date: 2026-12-29 00:00+0000\\n"\n'
        '"Last-Translator: GPU Rig Monitor\\n"\n'
        f'"Language-Team: {lang}\\n"\n'
        f'"Language: {lang}\\n"\n'
        '"MIME-Version: 1.0\\n"\n'
        '"Content-Type: text/plain; charset=UTF-8\\n"\n'
        '"Content-Transfer-Encoding: 8bit\\n"\n'
        '"Plural-Forms: nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && '
        'n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);\\n"\n'
    ) if lang == 'ru' else (
        f'# {kind} translations for gpu_monitor.\n'
        'msgid ""\n'
        'msgstr ""\n'
        '"Project-Id-Version: gpu_monitor\\n"\n'
        '"Report-Msgid-Bugs-To: \\n"\n'
        '"POT-Creation-Date: 2026-12-29 00:00+0000\\n"\n'
        '"PO-Revision-Date: 2026-12-29 00:00+0000\\n"\n'
        '"Last-Translator: GPU Rig Monitor\\n"\n'
        f'"Language-Team: {lang}\\n"\n'
        f'"Language: {lang}\\n"\n'
        '"MIME-Version: 1.0\\n"\n'
        '"Content-Type: text/plain; charset=UTF-8\\n"\n'
        '"Content-Transfer-Encoding: 8bit\\n"\n'
        '"Plural-Forms: nplurals=2; plural=(n != 1);\\n"\n'
    )


def build(lang: str, js: bool, rows: list[dict]) -> int:
    path = LOCALE_DIR / lang / 'LC_MESSAGES' / ('djangojs.po' if js else 'django.po')
    out = [header(lang, js)]
    count = 0
    for r in rows:
        ctx = r['context'] or ''
        is_js = '.js' in ctx or 'JavaScript' in ctx
        # django.po gets every row (templates/Python may share strings with JS);
        # djangojs.po only needs the JS rows.
        if js and not is_js:
            continue
        msgid = r['source_en']
        target = r[lang]
        context = ctx.strip()
        is_template = (not js) and '.html' in ctx
        if is_template:
            target = template_msgid(target)
        msgctxt = None
        if context.startswith('msgctxt:'):
            msgctxt = context.split(':', 1)[1].strip()
        elif 'short time unit' in context:
            msgctxt = 'short time unit'
            out.append(f'# Translators: {context}')
        elif context:
            out.append(f'# Translators: {context}')
        if msgctxt:
            out.append(f'msgctxt "{esc(msgctxt)}"')
        if r['forms'] == 'plural':
            plural = PLURAL_EN[msgid]
            if is_template:
                msgid = template_msgid(msgid)
                plural = template_msgid(plural)
            forms = target.split('|')
            if len(forms) < 2:
                raise SystemExit(f'plural row needs >=2 forms: {r["id"]} {lang}')
            out.append(f'msgid "{esc(msgid)}"')
            out.append(f'msgid_plural "{esc(plural)}"')
            for i, f in enumerate(forms):
                out.append(f'msgstr[{i}] "{esc(f)}"')
        else:
            if is_template:
                msgid = template_msgid(msgid)
            out.append(f'msgid "{esc(msgid)}"')
            out.append(f'msgstr "{esc(target)}"')
        out.append('')
        count += 1
    path.write_text('\n'.join(out), encoding='utf-8')
    return count


def main() -> int:
    rows = list(csv.DictReader(TSV.open(encoding='utf-8'), delimiter='\t'))
    for lang in LANGS:
        n1 = build(lang, False, rows)
        n2 = build(lang, True, rows)
        print(f'{lang}: django.po {n1} entries, djangojs.po {n2} entries')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
