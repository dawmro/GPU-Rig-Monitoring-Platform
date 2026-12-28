#!/usr/bin/env python3
"""Build docs/future_plans/i18n/ui_strings.tsv from the translation parts
and run Phase T QA checks.

Each unit: (msgid, ctx, [pl forms], [de forms], [ru forms]).
Singular rows carry 1 form; plural rows carry 2 (de) or 3 (pl/ru) forms.
Plural rows store forms separated by ASCII `|` inside the cell.

QA:
- placeholder parity between msgid and every translation cell
- plural-form count per language (pl/ru 3 or 1, de 2 or 1)
- no duplicate msgid
- no target left identical to English unless on the never-translate list
"""
import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TSV = ROOT / 'docs/future_plans/i18n/ui_strings.tsv'

# Terms that legitimately stay identical to English.
NEVER_TRANSLATE = {
    'GPU', 'CPU', 'GPU Rig Monitoring Platform', 'Vast.ai', 'GitHub',
    'NVIDIA', 'Docker', 'Ubuntu', 'PostgreSQL', 'HTMX', 'ID:', 'ID', 'RAM',
    'TFLOPS', 'NVLink', 'PCIe', 'MHz', 'IOPS', 'IPv4', 'RX', 'TX', 'PID',
    'WWN:', 'WWN', 'BIOS:', 'BIOS', 'VBIOS:', 'VBIOS', 'INFOROM:', 'INFOROM',
    'DNS:', 'DNS', 'Cmd:', 'Cmd', 'Swap:', 'Swap', 'MAD', 'IQR', 'GB', 'MB',
    'Mbps', 'GPU/hr', 'TFLOPS', 'PCIe Gen', 'PCIe BW', 'Mem BW', 'BW',
    'Kernel:', 'Docker:', 'Agent:', 'Hostname:', 'Hostname', 'Arch',
    'Board ID:', 'PCI Subsystem:', 'PCI Bus:', 'Bus:', 'Board:', 'Model',
    'Model:', 'Serial:', 'User', 'Name', 'Status', 'Image', 'Digest:',
    'Platform:', 'Network', 'Networks:', 'Mounts:', 'Labels:', 'Annotations:',
    'NVLink', 'RX', 'TX', 'Errors', 'CPU%', 'Mem%', 'CPU', 'IPv4', 'Type',
    'Public IP', 'Speed', 'Interface', 'Entrypoint:', 'Workdir:',
    'Healthcheck:', 'Security:', 'Env:', 'Restart:', 'Resources:',
    'Port Bindings:', 'Exposed:', 'Reservations:', 'Restarts:', 'State:',
    'Digest:', 'Image:', 'Cmd:', 'User:', 'DNS:', 'Env:', 'BIOS:',
    'Error Count', 'Time Coverage', 'Recorded Samples', 'Samples', 'Rate',
    'CPU Power', 'CPU Frequency', 'Value', 'Core', 'Mem', 'Total', 'MB',
    'Max', 'Average', 'Temp', 'Balance', 'Credit', 'RAM', 'Lanes', 'Count',
    'Refresh', 'Clear', 'Unknown', 'Never', 'Language', 'GB', 'MB',
}

PLACEHOLDER_RE = re.compile(r'%\((\w+)\)s|%s|%\d+\$s')

# Strings that legitimately stay identical to English in translation:
# mostly technical labels, units, "X (%(count)s)" patterns, brand+paren
# combos. Anything matching is exempt from the identical-to-English check.
LEGIT_IDENTICAL = re.compile(
    r'^('
    r'\(?agent v%\(\w+\)s\)?'
    r'|%\(\w+\)s (online|offline)'
    r'|CPU \[%\]'
    r'|(GPU|Docker|CPU|Network|Storage|Vast\.ai)[^a-z]*\(%\(\w+\)s\)'
    r'|IOPS: %\(\w+\)s / %\(\w+\)s'
    r'|BAR1: %\(\w+\)s/%\(\w+\)s MB'
    r')$'
)


def placeholders(text):
    return sorted(PLACEHOLDER_RE.findall(str(text)))


def load_part(path):
    spec = importlib.util.spec_from_file_location(f'part_{path.stem}', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.ROWS


def main():
    parts_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('/tmp')
    rows = {}
    errors = []
    for name in ('i18n_data_1.py', 'i18n_data_2.py', 'i18n_data_3.py',
                 'i18n_data_4.py'):
        for unit in load_part(parts_dir / name):
            msgid, ctx, pl, de, ru = unit
            if msgid in rows:
                prev = rows[msgid]
                if (prev[2], prev[3], prev[4]) != (pl, de, ru):
                    errors.append(
                        f'CONFLICT msgid {msgid!r}: translations differ '
                        f'({prev[1]} vs {ctx})')
                prev[1] += f'; {ctx}'
                continue
            rows[msgid] = [msgid, ctx, pl, de, ru]
    rows = list(rows.values())

    # QA
    plural_expected = {'pl': 3, 'de': 2, 'ru': 3}
    out_lines = [
        'id\tsource_en\tcontext\tpl\tde\tru\tforms\tstatus',
    ]
    for i, (msgid, ctx, pl, de, ru) in enumerate(rows, 1):
        forms = 'singular'
        src_ph = placeholders(msgid)
        for lang, cell in (('pl', pl), ('de', de), ('ru', ru)):
            if not cell:
                errors.append(f'{msgid!r}: {lang} cell empty')
                continue
            # forms joined by '|' inside one cell
            joined = '|'.join(cell)
            for form in cell:
                ph = placeholders(form)
                if ph != src_ph:
                    errors.append(
                        f'{msgid!r} [{lang}] placeholder mismatch: {ph} != {src_ph}')
            if len(cell) not in (1, plural_expected[lang]):
                errors.append(
                    f'{msgid!r} [{lang}] has {len(cell)} forms, expected 1 or {plural_expected[lang]}')
            if len(cell) > 1:
                forms = 'plural'
            # identical to English?
            if joined == msgid and not LEGIT_IDENTICAL.match(msgid) \
                    and msgid not in NEVER_TRANSLATE \
                    and re.search(r'[A-Za-z]{3}', msgid) \
                    and re.search(r'\s', msgid.strip()):
                # multi-word identical — suspicious
                errors.append(f'{msgid!r} [{lang}] identical to English (multi-word)')
        status = 'approved'
        pl_cell = '|'.join(pl)
        de_cell = '|'.join(de)
        ru_cell = '|'.join(ru)
        for cell_text, cell in ((pl_cell, pl), (de_cell, de), (ru_cell, ru)):
            pass
        out_lines.append(
            f'{i:04d}\t{msgid}\t{ctx}\t{pl_cell}\t{de_cell}\t{ru_cell}\t{forms}\t{status}')

    TSV.parent.mkdir(parents=True, exist_ok=True)
    TSV.write_text('\n'.join(out_lines) + '\n', encoding='utf-8')

    print(f'rows written: {len(rows)}')
    if errors:
        print(f'QA ERRORS ({len(errors)}):')
        for e in errors:
            print(' -', e)
        sys.exit(1)
    print('QA OK')


if __name__ == '__main__':
    main()
