#!/usr/bin/env python3
"""In den deutschsprachigen Mediatheken (ARD, ZDF, arte, 3sat, ...) suchen.

Nutzt die API von mediathekviewweb.de (Filmliste von MediathekView).

Beispiele:
    mediathek.py tatort münster
    mediathek.py tatort --sender ard,zdf --min 80
    mediathek.py --thema "sendung mit der maus" --anzahl 5 --video hd
    mediathek.py klimawandel --beschreibung --sort dauer -v

Mehrere Suchbegriffe müssen alle in Thema oder Titel vorkommen,
mehrere Sender sind ODER-verknüpft.
"""

import argparse
import datetime
import json
import sys
import textwrap
import urllib.error
import urllib.request

URL = 'https://mediathekviewweb.de/api/query'
USER_AGENT = 'Mozilla/5.0 (compatible; mediathek-script)'

WOCHENTAGE = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So']
SORTIERUNG = {'datum': 'timestamp', 'dauer': 'duration', 'sender': 'channel'}
VIDEO = {'hd': 'url_video_hd', 'mittel': 'url_video', 'klein': 'url_video_low'}


def baue_query(begriffe=(), sender=(), thema=None, beschreibung=False,
               min_minuten=None, max_minuten=None, sort='datum',
               anzahl=20, zukunft=False):
    """Abfrage-JSON für die API zusammensetzen.

    Queries mit gleichen Feldern verknüpft die API mit ODER,
    solche mit verschiedenen Feldern mit UND.

    >>> q = baue_query(['tatort', 'münster'], ['ard', 'zdf'], min_minuten=80)
    >>> q['queries']
    [{'fields': ['title', 'topic'], 'query': 'tatort münster'}, \
{'fields': ['channel'], 'query': 'ard'}, {'fields': ['channel'], 'query': 'zdf'}]
    >>> q['duration_min'], q['duration_max'], q['sortBy'], q['sortOrder']
    (4800, None, 'timestamp', 'desc')
    >>> baue_query(['x'], beschreibung=True, sort='sender')['queries'][0]['fields']
    ['title', 'topic', 'description']
    >>> baue_query(sort='sender')['sortOrder']
    'asc'
    """
    queries = []
    if begriffe:
        felder = ['title', 'topic'] + (['description'] if beschreibung else [])
        queries.append({'fields': felder, 'query': ' '.join(begriffe)})
    if thema:
        queries.append({'fields': ['topic'], 'query': thema})
    for s in sender:
        queries.append({'fields': ['channel'], 'query': s})
    return {
        'queries': queries,
        'sortBy': SORTIERUNG[sort],
        'sortOrder': 'asc' if sort == 'sender' else 'desc',
        'future': zukunft,
        'offset': 0,
        'size': anzahl,
        'duration_min': min_minuten * 60 if min_minuten else None,
        'duration_max': max_minuten * 60 if max_minuten else None,
    }


def suche(query):
    """Abfrage senden, liefert (treffer, gesamtzahl)."""
    req = urllib.request.Request(
        URL, data=json.dumps(query).encode('utf-8'),
        headers={'Content-Type': 'text/plain', 'User-Agent': USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as r:
        antwort = json.load(r)
    if antwort.get('err'):
        raise RuntimeError(f'API-Fehler: {antwort["err"]}')
    ergebnis = antwort['result']
    return ergebnis['results'], ergebnis['queryInfo']['totalResults']


def format_dauer(sek):
    """Dauer in Sekunden als H:MM:SS bzw. M:SS.

    >>> format_dauer(5289), format_dauer(95), format_dauer(None)
    ('1:28:09', '1:35', '')
    """
    if not sek:
        return ''
    h, rest = divmod(int(sek), 3600)
    m, s = divmod(rest, 60)
    return f'{h}:{m:02d}:{s:02d}' if h else f'{m}:{s:02d}'


def format_datum(ts):
    """Unix-Zeitstempel als lokales Datum mit Wochentag.

    >>> format_datum(None)
    ''
    """
    if not ts:
        return ''
    d = datetime.datetime.fromtimestamp(int(ts))
    return f'{WOCHENTAGE[d.weekday()]}. {d:%d.%m.%Y %H:%M}'


def ausgeben(treffer, gesamt, links=False, video=None, beschreibung=False):
    """Eine Zeile je Treffer, optional Links und Beschreibung darunter."""
    breite = max(len(t.get('channel') or '') for t in treffer)
    for t in treffer:
        print(f'{format_datum(t.get("timestamp")):<20}  '
              f'{format_dauer(t.get("duration")):>7}  '
              f'{t.get("channel", ""):<{breite}}  '
              f'{t.get("topic", "")} – {t.get("title", "")}')
        if beschreibung and t.get('description'):
            print(textwrap.indent(textwrap.fill(t['description'], 76), '    '))
        if links and t.get('url_website'):
            print(f'    {t["url_website"]}')
        if video:
            url = t.get(VIDEO[video]) or t.get('url_video')
            if url:
                print(f'    {url}')
    print(f'\n{len(treffer)} von {gesamt} Treffern')


def main():
    ap = argparse.ArgumentParser(
        description='Suche in den Mediatheken via mediathekviewweb.de')
    ap.add_argument('begriffe', nargs='*', help='Suchbegriffe (Thema/Titel, alle müssen passen)')
    ap.add_argument('--sender', default='',
                    help='Sender, kommagetrennt, z.B. ard,zdf,arte (ODER)')
    ap.add_argument('--thema', help='nur im Thema (Sendereihe) suchen')
    ap.add_argument('--beschreibung', action='store_true',
                    help='Suchbegriffe auch in der Beschreibung suchen')
    ap.add_argument('--min', type=int, help='Mindestdauer in Minuten')
    ap.add_argument('--max', type=int, help='Höchstdauer in Minuten')
    ap.add_argument('--sort', choices=SORTIERUNG, default='datum',
                    help='Sortierung (Default: datum, neueste zuerst)')
    ap.add_argument('--anzahl', type=int, default=20, help='max. Treffer (Default: 20)')
    ap.add_argument('--zukunft', action='store_true', help='auch künftige Sendungen')
    ap.add_argument('--links', action='store_true', help='Link zur Mediathek-Seite ausgeben')
    ap.add_argument('--video', nargs='?', const='hd', choices=VIDEO,
                    help='direkte Video-URL ausgeben (Default-Qualität: hd)')
    ap.add_argument('-v', '--beschreibung-zeigen', action='store_true',
                    help='Beschreibung ausgeben')
    args = ap.parse_args()

    sender = [s.strip() for s in args.sender.split(',') if s.strip()]
    if not (args.begriffe or args.thema or sender):
        ap.error('Suchbegriff, --thema oder --sender angeben')

    query = baue_query(args.begriffe, sender, args.thema, args.beschreibung,
                       args.min, args.max, args.sort, args.anzahl, args.zukunft)
    try:
        treffer, gesamt = suche(query)
    except (urllib.error.URLError, RuntimeError) as e:
        sys.exit(f'Fehler: {e}')

    if not treffer:
        print('Keine Treffer.')
        return
    ausgeben(treffer, gesamt, args.links, args.video, args.beschreibung_zeigen)


if __name__ == '__main__':
    main()
