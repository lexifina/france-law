"""Writes constitution/constitution-1958/notes.json: the status of the repealed articles of the Constitution of
4 October 1958 and, for every article, the official links of its versions ("Créé par", "Modifié par", "Abrogé par")
as the official consolidation records them.

Run from the repository root with standard-library Python 3.9 or later:

    python tools/constitution/append.py --legi DIR            # write notes.json and README.md
    python tools/constitution/append.py --legi DIR --check    # compare with HEAD
    python tools/constitution/append.py --legi DIR --commit   # write, then one commit

What it does:

1. Source. The LEGI database of the Direction de l'information légale et administrative (DILA), the data behind
   Légifrance, published at https://echanges.dila.gouv.fr/OPENDATA/LEGI/. DIR holds the XML files of the text
   JORFTEXT000000571356 (the Constitution) taken from the global dump named in DUMP; --fetch DIR streams that dump
   and keeps only those files (about 1.2 GB read, a few hundred small files kept).
2. Articles. Every article version file (LEGIARTI...xml) gives its number (NUM), state (ETAT: VIGUEUR, MODIFIE,
   ABROGE, MODIFIE_MORT_NE), start and end dates, and its links. Versions are grouped by article number.
3. Status. An article number with no version in force (VIGUEUR) and a version in state ABROGE is "repealed": "by" is
   the text named in that version's ABROGE link (or, if it has none, in the ABROGE link of the version it replaced),
   "date" the end date of that version (DATE_FIN), the day the repeal took effect; "by" is null where the database
   names no repealing text.
4. Notes. For every article number, each link of type CREE, MODIFIE or ABROGE on any of its versions becomes one note
   "Créé par / Modifié par / Abrogé par <text> - art. N" (the wording Légifrance prints), oldest first by the
   signing date of that text, without duplicates. Each note's source is the Légifrance page of the version.
5. --commit: author the publisher of the consolidation, with an address that cannot exist; author date noon
   (+01:00) on the day of the dump; committer Lexifina, dated now (never before HEAD's committer date).
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys
import tarfile
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

DUMP = 'https://echanges.dila.gouv.fr/OPENDATA/LEGI/Freemium_legi_global_20261108-140000.tar.gz'
DUMP_DAY = '2026-11-08'
KEY = 'JORFTEXT000000571356/'
OUT = Path('constitution/constitution-1958')
ART_URL = 'https://www.legifrance.gouv.fr/loda/article_lc/'
TEXT_URL = 'https://www.legifrance.gouv.fr/loda/id/LEGITEXT000006071194'
WORDS = {'CREE': 'Créé par', 'MODIFIE': 'Modifié par', 'ABROGE': 'Abrogé par'}
README = """# Constitution du 4 octobre 1958: notes

- `notes.json`: status of the repealed articles and, per article, the official "Créé par", "Modifié par" and
  "Abrogé par" links of its versions, from the LEGI database of the Direction de l'information légale et
  administrative ({dump}, dump of {day}), the data behind Légifrance ({text}). Rebuilt by
  `tools/constitution/append.py`.
"""


def fetch(dest):
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(DUMP, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=120) as resp:
        tf = tarfile.open(fileobj=resp, mode='r|gz')
        for m in tf:
            if KEY in m.name and m.isfile():
                (dest / m.name.replace('/', '__')[-180:]).write_bytes(tf.extractfile(m).read())


def versions(legi):
    out = []
    for f in sorted(glob.glob(os.path.join(legi, '*LEGIARTI*.xml'))):
        root = ET.parse(f).getroot()
        meta = root.find('META/META_SPEC/META_ARTICLE')
        links = [dict(type=l.get('typelien'), text=' '.join((l.text or '').split()), date=l.get('datesignatexte') or '',
                      cid=l.get('cidtexte'))
                 for l in root.iter('LIEN') if l.get('sens') == 'cible' and l.get('typelien') in WORDS]
        out.append(dict(id=root.findtext('META/META_COMMUN/ID'), num=(meta.findtext('NUM') or '').strip(),
                        state=meta.findtext('ETAT'), start=meta.findtext('DATE_DEBUT'),
                        end=meta.findtext('DATE_FIN'), links=links))
    if not out:
        sys.exit('no article file in ' + legi)
    return out


def sort_key(num):
    return [(0, int(x), '') if x.isdigit() else (1, 0, x) for x in re.split(r'[-\s]', num)]


def build(legi):
    vs = versions(legi)
    by = {}
    for v in vs:
        by.setdefault(v['num'], []).append(v)
    status, notes = [], []
    for num in sorted(by, key=sort_key):
        group = sorted(by[num], key=lambda v: v['start'])
        label = num if num.lower().startswith('pr') else 'Article ' + num
        if not any(v['state'] == 'VIGUEUR' for v in group):
            ab = [v for v in group if v['state'] == 'ABROGE']
            if ab:
                last = ab[-1]
                links = [l for l in last['links'] if l['type'] == 'ABROGE']
                if not links:
                    links = [l for v in group for l in v['links'] if l['type'] == 'ABROGE']
                status.append(dict(provision=label, state='repealed',
                                   by=links[-1]['text'] if links else None, date=last['end'],
                                   source=ART_URL + last['id']))
        seen = set()
        for v in group:
            for l in sorted(v['links'], key=lambda l: l['date']):
                note = '%s %s' % (WORDS[l['type']], l['text'])
                if note not in seen:
                    seen.add(note)
                    notes.append(dict(provision=label, note=note, date=l['date'], source=ART_URL + v['id']))
    for n in notes:
        n.pop('date')
    data = dict(status=status, notes=notes, source=dict(
        publisher="Direction de l'information légale et administrative (LEGI database)", dump=DUMP,
        dump_day=DUMP_DAY, text=TEXT_URL))
    return json.dumps(data, ensure_ascii=False, indent=2) + '\n'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--legi', required=True)
    ap.add_argument('--fetch', action='store_true')
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--commit', action='store_true')
    args = ap.parse_args()
    if args.fetch:
        fetch(args.legi)
    files = {'notes.json': build(args.legi), 'README.md': README.format(dump=DUMP, day=DUMP_DAY, text=TEXT_URL)}
    if args.check:
        ok = sum(subprocess.run(['git', 'show', 'HEAD:%s/%s' % (OUT.as_posix(), n)], capture_output=True)
                 .stdout.decode('utf-8') == t for n, t in files.items())
        print('%d/%d files match HEAD' % (ok, len(files)))
        return
    for n, t in files.items():
        (OUT / n).write_bytes(t.encode('utf-8'))
    d = json.loads(files['notes.json'])
    print(len(d['status']), 'status entries,', len(d['notes']), 'notes')
    if args.commit:
        head = int(subprocess.run(['git', 'log', '-1', '--format=%ct'], capture_output=True, text=True).stdout)
        env = dict(os.environ, GIT_AUTHOR_NAME="Direction de l'information legale et administrative",
                   GIT_AUTHOR_EMAIL='legi-constitution-1958@dila.invalid',
                   GIT_AUTHOR_DATE=DUMP_DAY + 'T12:00:00+01:00',
                   GIT_COMMITTER_DATE='@%d +0000' % max(int(time.time()), head + 1))
        subprocess.run(['git', 'add', '--sparse', '--', (OUT / 'notes.json').as_posix(),
                        (OUT / 'README.md').as_posix(), 'tools/constitution/append.py'], check=True)
        msg = ('Constitution du 4 octobre 1958: status and amendment notes\n\n'
               'Repealed articles and the "Créé par", "Modifié par" and "Abrogé par" links of every article, from '
               "the LEGI database of the Direction de l'information légale et administrative.\n\n"
               'In-force: %s\nSource: %s\nKind: documentation\n') % (DUMP_DAY, DUMP)
        subprocess.run(['git', '-c', 'user.name=Lexifina', '-c', 'user.email=france-law@lexifina.com',
                        'commit', '-q', '-m', msg], check=True, env=env)


if __name__ == '__main__':
    main()
