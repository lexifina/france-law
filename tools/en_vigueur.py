"""Prints an article, or a whole text, as it stood on a given day, from this repository's history.

    python tools/en_vigueur.py 2000-01-01 constitution-1958 89      # article 89 of the Constitution on 1 January 2000
    python tools/en_vigueur.py 2010-06-01 code-civil 1382           # article 1382 of the Code civil on 1 June 2010
    python tools/en_vigueur.py 2020-01-01 code-civil                # the whole Code civil on 1 January 2020
    python tools/en_vigueur.py 2020-01-01 codes/code-du-travail/L1234-1.md
    python tools/en_vigueur.py 2020-01-01 textes --list             # every file under textes/, with its blob id

A text is named by its folder (constitution/<name>, codes/<name>, textes/<nature>/<year>/<name>) or just its last part
when that is unambiguous. An article is its number as written ("L. 1234-1", "1382", "R*121-1"), or a file name.

Each law commit carries the day its change took effect in an `In-force:` trailer (git cannot store dates before 1970,
so the trailer, not the commit date, is the source of truth). The text in force on a day is the last commit whose
In-force day is on or before it. A folder holding more than 2,000 files is listed (path and blob id) rather than
printed; add --text to print it anyway. Standard library only; works in a bare clone.

Correction commits (Kind: correction) whose `Corrects: <text> <from>..<to>` range lies in the past are applied: on a
day inside the range, each file the correction names (Files:, else the .md files it changes under its Act-path)
takes the correction's version, or is absent when the correction's tree lacks it. Corrections of the current text
("N file(s) under ... as published on main") take effect on their own In-force day like any commit. So a read does
not scan the whole history, the ranged corrections are listed in data/corrections.tsv, complete through the commit
its first line names; only commits after that one are scanned. `python tools/en_vigueur.py --index` rewrites it.
"""
import datetime as dt
import re
import subprocess
import sys
import unicodedata

LIST_ABOVE = 2000


def git(*args: str) -> str:
    return subprocess.run(['git', *args], capture_output=True, text=True, encoding='utf-8', check=True).stdout


def article_slug(num: str) -> str:
    """The file name the build gives an article number: 'L. 123-4' -> L123-4."""
    s = unicodedata.normalize('NFKD', num).encode('ascii', 'ignore').decode()
    s = re.sub(r'\b([LRDA])\s*\.?\s*\*?\s*(?=\d)', r'\1', s)
    return re.sub(r'[^A-Za-z0-9\-]+', '-', s).strip('-')[:80]


def commit_on(day: str) -> str:
    """The last law commit in force on `day`. Commits after 1970 are dated noon in Paris on their In-force day, so git
    can find the candidate by date; the trailer confirms it. Earlier days are read from the clamped commits' trailers."""
    if day >= '1970-01-02':
        h = git('rev-list', '-1', f'--before={day}T23:59:59+02:00', 'main').strip()
        while h:
            body = git('log', '-1', '--format=%(trailers:key=In-force,valueonly,separator=)', h).strip()
            if body and body <= day:
                return h
            h = git('rev-list', '-1', f'{h}~1').strip() if git('rev-list', '--count', h).strip() != '1' else ''
        return ''
    out = git('log', '--before=1970-01-02T00:00:00Z', '--format=%H%x09%(trailers:key=In-force,valueonly,separator=)', 'main')
    for line in out.splitlines():
        h, _, d = line.partition('\t')
        if d.strip() and d.strip() <= day:
            return h
    return ''


def folder_of(commit: str, name: str) -> str:
    name = name.strip('/')
    if name.endswith('.md') or re.match(r'^(constitution|codes|textes)(/|$)', name):
        return name
    for top in ('constitution', 'codes'):
        if git('ls-tree', '--name-only', commit, f'{top}/{name}').strip():
            return f'{top}/{name}'
    hits = [l for l in git('ls-tree', '-r', '-d', '--name-only', commit, 'textes/').splitlines() if l.endswith('/' + name)]
    if len(hits) == 1:
        return hits[0]
    sys.exit(f'{name}: {"ambiguous: " + ", ".join(hits[:5]) if hits else "no such text"}')


INDEX = 'data/corrections.tsv'
COLUMNS = ['commit', 'text', 'from', 'to', 'act_path', 'file', 'blob']
CORRECTIONS_FORMAT = ('%H%x1e%(trailers:key=Corrects,valueonly,separator=%x1f)%x1e'
                      '%(trailers:key=Act-path,valueonly,separator=%x1f)%x1e%(trailers:key=Files,valueonly,separator=%x1f)%x1d')


def _under(path: str, base: str) -> bool:
    return path == base or path.startswith(base + '/')


def scan_corrections(span: str) -> list[list[str]]:
    """Index rows (COLUMNS) for the correction commits in `span` (a rev-list range), oldest first. Only Corrects
    lines with a <from>..<to> range give rows; an open range (<from>..) is written with an empty `to`."""
    out = git('-c', 'core.quotePath=false', 'log', '--no-merges', '--reverse', '--grep=^Kind: *correction',
              f'--format={CORRECTIONS_FORMAT}', span)
    rows = []
    for rec in out.split('\x1d'):
        h, cor, apath, named = (rec.strip('\n').split('\x1e') + [''] * 3)[:4]
        if not h:
            continue
        ranges = []
        for line in cor.split('\x1f'):
            parts = line.split()
            if len(parts) == 2 and '..' in parts[1] and re.fullmatch(r'\d{4}-\d\d-\d\d\.\.(\d{4}-\d\d-\d\d)?', parts[1]):
                a, _, b = parts[1].partition('..')
                ranges.append((parts[0], a, b))
        if not ranges:
            continue
        given = [p.strip().rstrip('/') for p in apath.split('\x1f') if p.strip()]
        listed = [p.strip() for p in named.split('\x1f') if p.strip()]
        for i, (text, a, b) in enumerate(ranges):
            base = given[i] if i < len(given) else text
            if listed:
                mine = [p for p in listed if _under(p, base)]
                have = {}
                if mine:
                    for line in git('-c', 'core.quotePath=false', 'ls-tree', '-r', h, '--', *mine).splitlines():
                        meta, _, p = line.partition('\t')
                        have[p] = meta.split()[2]
                files = [(p, have.get(p, '-')) for p in mine]
            else:
                files = []
                f = git('-c', 'core.quotePath=false', 'diff-tree', '-r', '-z', '--no-renames', '--no-commit-id',
                        f'{h}^', h, '--', base).split('\0')
                for meta, p in zip(f[0::2], f[1::2]):
                    m = meta.split()
                    if p.endswith('.md') and not p.endswith('/README.md'):
                        files.append((p, '-' if m[4] == 'D' else m[3]))
            rows += [[h, text, a, b, base, p, o] for p, o in files]
    return rows


def write_index() -> None:
    """Rewrites data/corrections.tsv in the working tree from main's whole history."""
    tip = git('rev-parse', 'main').strip()
    rows = scan_corrections('main')
    with open(INDEX, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(f'# complete through {tip}\n' + '\t'.join(COLUMNS) + '\n')
        fh.writelines('\t'.join(r) + '\n' for r in rows)
    print(f'{INDEX}: {len(rows)} file row(s) from {len({r[0] for r in rows})} correction(s), through {tip[:12]}')


def corrections() -> list[list[str]]:
    """Index rows for main: data/corrections.tsv, then a scan of the commits after the one it is complete through.
    With no usable index, the whole history is scanned (slow on this repository)."""
    try:
        text = git('show', f'main:{INDEX}')
    except subprocess.CalledProcessError:
        return scan_corrections('main')
    lines = text.splitlines()
    tip = lines[0].split()[-1] if lines and lines[0].startswith('# complete through ') else ''
    rows = [l.split('\t') for l in lines[2:] if l.strip()]
    ok = tip and subprocess.run(['git', 'merge-base', '--is-ancestor', tip, 'main'], capture_output=True).returncode == 0
    return rows + scan_corrections(f'{tip}..main') if ok else scan_corrections('main')


def range_end(row: list[str]) -> str:
    """The last day of a row's range; an open range ends the day before the text's next ordinary commit."""
    if row[3]:
        return row[3]
    later = [d for d in git('log', '--no-merges', '--format=%(trailers:key=In-force,valueonly,separator=)', 'main',
                            '--', row[4]).split() if d > row[2]]
    return (dt.date.fromisoformat(min(later)) - dt.timedelta(days=1)).isoformat() if later else '9999-12-31'


def corrected(day: str, target: str, files: dict[str, str]) -> dict[str, str]:
    """{path: blob} under `target` (a folder or one .md file) on `day`, with the ranged corrections applied."""
    for row in corrections():
        h, text, a, b, base, path, blob = row
        if not (_under(path, target) and a <= day):
            continue
        if day <= range_end(row):
            if blob == '-':
                files.pop(path, None)
            else:
                files[path] = blob
    return files


def order(path: str) -> tuple:
    name = path.rsplit('/', 1)[1][:-3]
    return tuple((0, int(p), '') if p.isdigit() else (1, 0, p) for p in re.split(r'(\d+)', name) if p)


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if '--index' in sys.argv:
        return write_index()
    if len(args) < 2:
        sys.exit(__doc__)
    day = args[0]
    dt.date.fromisoformat(day)
    commit = commit_on(day)
    if not commit:
        sys.exit(f'Nothing in the record is in force on {day}.')
    target = folder_of(commit, args[1])
    if len(args) > 2:
        target = f'{target}/{article_slug(args[2]) if not args[2].endswith(".md") else args[2]}'
        if not target.endswith('.md'):
            target += '.md'
    if target.endswith('.md'):
        rows = [l.split('\t') for l in git('-c', 'core.quotePath=false', 'ls-tree', commit, '--', target).splitlines()]
        found = corrected(day, target, {path: meta.split()[2] for meta, path in rows})
        if target not in found:
            sys.exit(f'{target} was not in force on {day}.')
        sys.stdout.write(git('cat-file', 'blob', found[target]))
        return
    rows = [l.split('\t') for l in git('-c', 'core.quotePath=false', 'ls-tree', '-r', commit, target + '/').splitlines()]
    found = corrected(day, target, {path: meta.split()[2] for meta, path in rows
                                    if path.endswith('.md') and not path.endswith('/index.md')})
    files = sorted(((blob, path) for path, blob in found.items()), key=lambda r: (r[1].rsplit('/', 1)[0], order(r[1])))
    if not files:
        sys.exit(f'{target} has no article in force on {day}.')
    if '--list' in sys.argv or (len(files) > LIST_ABOVE and '--text' not in sys.argv):
        for blob, path in files:
            print(f'{path}\t{blob}')
        return
    batch = subprocess.run(['git', 'cat-file', '--batch'], input=''.join(f'{b}\n' for b, _ in files).encode(),
                           capture_output=True, check=True).stdout
    pos, texts = 0, []
    while pos < len(batch):
        nl = batch.index(b'\n', pos)
        size = int(batch[pos:nl].split()[2])
        texts.append(batch[nl + 1:nl + 1 + size].decode('utf-8'))
        pos = nl + 1 + size + 1
    sys.stdout.write('\n'.join(texts))


if __name__ == '__main__':
    main()
