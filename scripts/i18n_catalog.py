#!/usr/bin/env python3
"""Pure-Python .po/.mo toolchain for the GPU Rig Monitor i18n catalogs.

The development machine this was written on had no `gettext` binaries
(`msgfmt`/`xgettext`) available, so the catalogs are built and compiled by
this script.  It reads/writes standard GNU gettext formats, so a later
`msgfmt --check` / `msgmerge` / `django-admin makemessages` on a machine
with gettext installed will accept the files unchanged.

Commands:
    python3 scripts/i18n_catalog.py check      # structural + QA checks
    python3 scripts/i18n_catalog.py compile    # write .mo next to every .po
    python3 scripts/i18n_catalog.py stats      # translation coverage report

Plural rules follow the header `Plural-Forms:` line of each .po:
    pl/ru: 3 forms, de: 2 forms, en: 2 forms.
"""
from __future__ import annotations

import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCALE_DIR = ROOT / 'gpu_monitor' / 'locale'
TARGET_LANGS = ('pl', 'de', 'ru')

PLACEHOLDER_RE = re.compile(r'%\((\w+)\)s|%s|%\d+\$s')
PLURAL_NPLURALS_RE = re.compile(r'Plural-Forms:\s*nplurals=(\d+)[;\s]')


# ── .po parser ───────────────────────────────────────────────────────────────

def po_unescape(s: str) -> str:
    out = []
    i = 0
    while i < len(s):
        c = s[i]
        if c == '\\' and i + 1 < len(s):
            n = s[i + 1]
            out.append({'n': '\n', 't': '\t', 'r': '\r', '"': '"', '\\': '\\'}.get(n, n))
            i += 2
        else:
            out.append(c)
            i += 1
    return ''.join(out)


def po_escape(s: str) -> str:
    return (s.replace('\\', '\\\\').replace('"', '\\"')
             .replace('\n', '\\n').replace('\t', '\\t').replace('\r', '\\r'))


def parse_po(path: Path) -> list[dict]:
    """Parse a .po file into entries with msgctxt/msgid/msgid_plural/msgstr."""
    text = path.read_text(encoding='utf-8')
    entries: list[dict] = []
    cur: dict | None = None
    field = None  # current field key being continued

    def new_entry():
        return {
            'msgctxt': None, 'msgid': None, 'msgid_plural': None,
            'msgstr': {}, 'fuzzy': False, 'comments': [],
        }

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith('#,'):
            if cur is None:
                cur = new_entry()
            if 'fuzzy' in line:
                cur['fuzzy'] = True
            continue
        if line.startswith('#'):
            if cur is None:
                cur = new_entry()
            cur['comments'].append(line)
            continue
        m = re.match(r'^(msgctxt|msgid_plural|msgid|msgstr(?:\[(\d+)\])?)\s+"(.*)"$', line)
        if m:
            key, idx, val = m.group(1), m.group(2), m.group(3)
            if key == 'msgid':
                if cur is None:
                    cur = new_entry()
                elif cur['msgid'] is not None:
                    entries.append(cur)
                    cur = new_entry()
                cur['msgid'] = po_unescape(val)
                field = 'msgid'
            elif key == 'msgctxt':
                if cur is None:
                    cur = new_entry()
                cur['msgctxt'] = po_unescape(val)
                field = 'msgctxt'
            elif key == 'msgid_plural':
                if cur is None:
                    cur = new_entry()
                cur['msgid_plural'] = po_unescape(val)
                field = 'msgid_plural'
            else:
                if cur is None:
                    cur = new_entry()
                i = int(idx) if idx else 0
                cur['msgstr'][i] = po_unescape(val)
                field = f'msgstr[{i}]'
            continue
        if line.startswith('"') and line.endswith('"') and cur is not None:
            cont = po_unescape(line[1:-1])
            if field == 'msgid':
                cur['msgid'] += cont
            elif field == 'msgctxt':
                cur['msgctxt'] += cont
            elif field == 'msgid_plural':
                cur['msgid_plural'] += cont
            elif field and field.startswith('msgstr['):
                i = int(field[7:-1])
                cur['msgstr'][i] += cont
            continue
    if cur is not None and cur['msgid'] is not None:
        entries.append(cur)
    return entries


def parse_header(entries: list[dict]) -> dict:
    for e in entries:
        if e['msgid'] == '' and e.get('msgctxt') is None:
            return {'raw': e['msgstr'].get(0, '')}
    return {'raw': ''}


# ── .po writer (used by the TSV filler) ──────────────────────────────────────

def write_po(path: Path, entries: list[dict]) -> None:
    """Write entries in a msgfmt-compatible layout."""
    lines = []
    for e in entries:
        for c in e.get('comments', []):
            lines.append(c)
        if e.get('fuzzy'):
            lines.append('#, fuzzy')
        if e.get('msgctxt'):
            lines.append(f'msgctxt "{po_escape(e["msgctxt"])}"')
        if e.get('msgid_plural'):
            lines.append(f'msgid "{po_escape(e["msgid"])}"')
            lines.append(f'msgid_plural "{po_escape(e["msgid_plural"])}"')
            for i in sorted(e['msgstr']):
                lines.append(f'msgstr[{i}] "{po_escape(e["msgstr"][i])}"')
        else:
            lines.append(f'msgid "{po_escape(e["msgid"])}"')
            lines.append(f'msgstr "{po_escape(e["msgstr"].get(0, ""))}"')
        lines.append('')
    path.write_text('\n'.join(lines), encoding='utf-8')


# ── .mo compiler ─────────────────────────────────────────────────────────────

def compile_mo(entries: list[dict], out_path: Path) -> None:
    """Compile entries into a little-endian GNU .mo file."""
    pairs = []
    for e in entries:
        if e['msgid'] == '':
            continue
        if e.get('fuzzy'):
            continue
        ctx = e.get('msgctxt')
        if e.get('msgid_plural'):
            key = (ctx.encode() + b'\x04' if ctx else b'') + e['msgid'].encode()
            key += b'\x00' + e['msgid_plural'].encode()
            forms = [e['msgstr'].get(i, '') for i in range(max(e['msgstr']) + 1)] if e['msgstr'] else ['']
            if not any(forms):
                continue
            val = '\x00'.join(forms).encode()
        else:
            key = (ctx.encode() + b'\x04' if ctx else b'') + e['msgid'].encode()
            val = e['msgstr'].get(0, '').encode()
            if not val:
                continue
        pairs.append((key, val))

    # System messages header
    header = ''
    for e in entries:
        if e['msgid'] == '':
            header = e['msgstr'].get(0, '')
            break
    pairs.append((b'', header.encode()))
    pairs.sort(key=lambda kv: kv[0])

    n = len(pairs)
    keystart = 7 * 4
    valstart = keystart + n * 8
    koffsets = []
    voffsets = []
    pos = valstart + n * 8
    for key, _ in pairs:
        koffsets.append((len(key), pos))
        pos += len(key) + 1
    for _, val in pairs:
        voffsets.append((len(val), pos))
        pos += len(val) + 1

    out = bytearray()
    out += struct.pack('<IiiIIII', 0x950412DE, 0, n, keystart, valstart, 0, 0)
    for length, off in koffsets:
        out += struct.pack('<ii', length, off)
    for length, off in voffsets:
        out += struct.pack('<ii', length, off)
    for key, _ in pairs:
        out += key + b'\x00'
    for _, val in pairs:
        out += val + b'\x00'
    out_path.write_bytes(bytes(out))


# ── QA checks ────────────────────────────────────────────────────────────────

def check_po(path: Path) -> list[str]:
    problems = []
    entries = parse_po(path)
    header = parse_header(entries)['raw']
    m = PLURAL_NPLURALS_RE.search(header)
    nplurals = int(m.group(1)) if m else 2

    seen = set()
    for e in entries:
        if e['msgid'] == '':
            continue
        ctx = e.get('msgctxt')
        key = (ctx, e['msgid'])
        if key in seen:
            problems.append(f'{path}: duplicate msgid {e["msgid"]!r}')
        seen.add(key)

        src = e['msgid']
        if e.get('msgid_plural'):
            if len(e['msgstr']) != nplurals:
                problems.append(
                    f'{path}: plural {src!r} has {len(e["msgstr"])} forms, expected {nplurals}')
            forms = [e['msgstr'].get(i, '') for i in range(nplurals)]
            if e.get('fuzzy'):
                continue
            for form in forms:
                if not form:
                    problems.append(f'{path}: plural {src!r} has an empty form')
                    break
                if sorted(PLACEHOLDER_RE.findall(form)) != sorted(PLACEHOLDER_RE.findall(src)):
                    problems.append(f'{path}: plural placeholder mismatch {src!r} -> {form!r}')
        else:
            tgt = e['msgstr'].get(0, '')
            if e.get('fuzzy'):
                continue
            if tgt and sorted(PLACEHOLDER_RE.findall(tgt)) != sorted(PLACEHOLDER_RE.findall(src)):
                problems.append(f'{path}: placeholder mismatch {src!r} -> {tgt!r}')
    return problems


def cmd_check() -> int:
    problems = []
    for path in sorted(LOCALE_DIR.glob('*/LC_MESSAGES/*.po')):
        problems.extend(check_po(path))
    for p in problems:
        print(p)
    print(f'{len(problems)} problem(s)')
    return 1 if problems else 0


def cmd_compile() -> int:
    count = 0
    for path in sorted(LOCALE_DIR.glob('*/LC_MESSAGES/*.po')):
        entries = parse_po(path)
        out = path.with_suffix('.mo')
        compile_mo(entries, out)
        count += 1
    print(f'compiled {count} catalog(s)')
    return 0


def cmd_stats() -> int:
    for path in sorted(LOCALE_DIR.glob('*/LC_MESSAGES/*.po')):
        entries = [e for e in parse_po(path) if e['msgid']]
        done = 0
        for e in entries:
            tgts = e['msgstr'].values()
            if any(t for t in tgts) and not e.get('fuzzy'):
                done += 1
        print(f'{path.relative_to(ROOT)}: {done}/{len(entries)} translated')
    return 0


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'check'
    return {
        'check': cmd_check,
        'compile': cmd_compile,
        'stats': cmd_stats,
    }[cmd]()


if __name__ == '__main__':
    raise SystemExit(main())
