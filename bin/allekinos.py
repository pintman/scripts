#!/usr/bin/env python3
"""Kinoprogramm einer Stadt von allekinos.de abrufen und filtern.

Beispiele:
    allekinos.py
    allekinos.py --stadt Dortmund --tag morgen --ab 19:00 --kino uci
    allekinos.py --tag sa --film panem --links
    allekinos.py --tag morgen --sort kino,zeit
    allekinos.py --kino uci --film panem --url

robots.txt von allekinos.de verbietet Programm-URLs mit mehreren
Parametern. Daher wird nur ?stadt=X abgerufen und clientseitig gefiltert.
"""

import argparse
import datetime
import re
import urllib.parse
import urllib.request
from html.parser import HTMLParser

URL = 'https://allekinos.de/programm'
USER_AGENT = 'Mozilla/5.0 (compatible; kinoprogramm-script)'

MONATE = ['jan', 'feb', 'mär', 'apr', 'mai', 'jun',
          'jul', 'aug', 'sep', 'okt', 'nov', 'dez']
WOCHENTAGE = ['mo', 'di', 'mi', 'do', 'fr', 'sa', 'so']
SORTIERKRITERIEN = ['tag', 'zeit', 'kino', 'film']


def parse_tag(text, heute):
    """Tageskopf der Seite in ein Datum umwandeln.

    >>> parse_tag('Mi. 25. Nov.', datetime.date(2026, 11, 25))
    datetime.date(2026, 11, 25)
    >>> parse_tag('Fr. 2. Jan.', datetime.date(2026, 12, 29))
    datetime.date(2027, 1, 2)
    """
    m = re.search(r'(\d{1,2})\.\s*(\w+)', text)
    if not m:
        raise ValueError(f'Unbekannter Tageskopf: {text!r}')
    tag = int(m.group(1))
    monat = MONATE.index(m.group(2)[:3].lower()) + 1
    jahr = heute.year
    if monat < heute.month - 6:
        jahr += 1
    elif monat > heute.month + 6:
        jahr -= 1
    return datetime.date(jahr, monat, tag)


def parse_tag_arg(s, heute):
    """Tagesangabe von der Kommandozeile in ein Datum umwandeln.

    >>> h = datetime.date(2026, 11, 25)  # Mittwoch
    >>> parse_tag_arg('heute', h), parse_tag_arg('morgen', h)
    (datetime.date(2026, 11, 25), datetime.date(2026, 11, 26))
    >>> parse_tag_arg('Sa', h), parse_tag_arg('mi', h)
    (datetime.date(2026, 11, 28), datetime.date(2026, 11, 25))
    >>> parse_tag_arg('1.12.', h), parse_tag_arg('3.1', h)
    (datetime.date(2026, 12, 1), datetime.date(2027, 1, 3))
    """
    s = s.strip().lower()
    if s == 'heute':
        return heute
    if s == 'morgen':
        return heute + datetime.timedelta(days=1)
    if s[:2] in WOCHENTAGE and not s[0].isdigit():
        delta = (WOCHENTAGE.index(s[:2]) - heute.weekday()) % 7
        return heute + datetime.timedelta(days=delta)
    m = re.fullmatch(r'(\d{1,2})\.(\d{1,2})\.?(\d{4})?', s)
    if m:
        tag, monat = int(m.group(1)), int(m.group(2))
        if m.group(3):
            return datetime.date(int(m.group(3)), monat, tag)
        datum = datetime.date(heute.year, monat, tag)
        if datum < heute - datetime.timedelta(days=180):
            datum = datum.replace(year=heute.year + 1)
        return datum
    raise argparse.ArgumentTypeError(
        f'Unbekannter Tag: {s!r} (heute, morgen, mo..so, TT.MM.)')


def parse_zeit(s):
    """HH:MM prüfen und normalisieren.

    >>> parse_zeit('9:5')
    '09:05'
    """
    m = re.fullmatch(r'(\d{1,2}):?(\d{1,2})?', s.strip())
    if not m:
        raise argparse.ArgumentTypeError(f'Ungültige Zeit: {s!r} (HH:MM)')
    return f'{int(m.group(1)):02d}:{int(m.group(2) or 0):02d}'


class ProgrammParser(HTMLParser):
    """Liest Tagesköpfe und Vorstellungen aus der Programmseite.

    >>> html = ('<div class="day">Mi. 25. Nov.</div><div class="day">Do. 26. Nov.</div>'
    ...         '<div class="row"><div class="mt"><h2><a data-k="film" data-v="X">X</a> '
    ...         '(<a data-k="version" data-v="OV">OV</a>)</h2></div><p class="e"></p>'
    ...         '<div class="c"><a data-k="kino" data-v="K">K</a></div>'
    ...         '<p></p><p><a href="http://b">20:15</a></p></div>')
    >>> p = ProgrammParser(); p.feed(html)
    >>> p.tage
    ['Mi. 25. Nov.', 'Do. 26. Nov.']
    >>> p.vorstellungen
    [(1, '20:15', 'X', 'OV', 'K', 'http://b')]
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tage = []
        self.vorstellungen = []  # (tagesindex, zeit, film, version, kino, link)
        self._film = None
        self._version = None
        self._kino = None
        self._tagesindex = -1
        self._capture = None
        self._text = ''
        self._link = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        klassen = (a.get('class') or '').split()
        if tag == 'div' and 'day' in klassen:
            self._start_capture('day')
        elif tag == 'div' and 'row' in klassen:
            self._film, self._version, self._kino = None, None, None
            self._tagesindex = -1
        elif tag == 'div' and 'c' in klassen:
            self._tagesindex = -1
        elif tag == 'a' and a.get('data-k') == 'film':
            self._film = (a.get('data-v') or '').strip()
        elif tag == 'a' and a.get('data-k') == 'version':
            self._start_capture('version')
        elif tag == 'a' and a.get('data-k') == 'kino':
            self._kino = (a.get('data-v') or '').strip()
        elif tag == 'p' and self._kino and 'e' not in klassen:
            self._tagesindex += 1
        elif tag == 'a' and a.get('href') and self._kino and self._tagesindex >= 0:
            self._link = a['href']
            self._start_capture('zeit')

    def _start_capture(self, was):
        self._capture = was
        self._text = ''

    def handle_data(self, data):
        if self._capture:
            self._text += data

    def handle_endtag(self, tag):
        if not self._capture or tag not in ('a', 'div'):
            return
        text = self._text.strip()
        was, self._capture = self._capture, None
        if was == 'day':
            self.tage.append(text)
        elif was == 'version':
            self._version = text
        elif was == 'zeit':
            self.vorstellungen.append(
                (self._tagesindex, text, self._film, self._version, self._kino, self._link))


def programm_url(stadt, kino=None, film=None):
    """URL der Programmseite für Stadt, Kino und Film (wie links.js der Seite).

    >>> programm_url('Bochum')
    'https://allekinos.de/programm?stadt=Bochum'
    >>> programm_url('Bochum', 'UCI Bochum', 'Brute 1986')
    'https://allekinos.de/programm?stadt=Bochum&kino=UCI+Bochum&film=Brute+1986'
    """
    params = [(k, v) for k, v in (('stadt', stadt), ('kino', kino), ('film', film)) if v]
    return URL + '?' + urllib.parse.urlencode(params)


def fetch(stadt):
    url = programm_url(stadt)
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode('utf-8')


def programm(stadt, heute):
    """Liste von (datum, zeit, film, version, kino, link)."""
    p = ProgrammParser()
    p.feed(fetch(stadt))
    daten = [parse_tag(t, heute) for t in p.tage]
    return [(daten[i], zeit, film, version, kino, link)
            for i, zeit, film, version, kino, link in p.vorstellungen
            if i < len(daten)]


def main():
    heute = datetime.date.today()
    ap = argparse.ArgumentParser(description='Kinoprogramm von allekinos.de')
    ap.add_argument('--stadt', default='Bochum', help='Stadt (Default: Bochum)')
    ap.add_argument('--tag', type=lambda s: parse_tag_arg(s, heute),
                    help='heute, morgen, mo..so oder TT.MM. (Default: alle 7 Tage)')
    ap.add_argument('--ab', type=parse_zeit, help='frühester Beginn HH:MM')
    ap.add_argument('--bis', type=parse_zeit, help='spätester Beginn HH:MM')
    ap.add_argument('--kino', help='Kinoname (Teilstring, ohne Groß/Klein)')
    ap.add_argument('--film', help='Filmtitel (Teilstring, ohne Groß/Klein)')
    ap.add_argument('--sort', type=parse_sort, default=['tag', 'zeit'],
                    help='Sortierung, kommagetrennt aus tag, zeit, kino, film; '
                         'gruppiert nach dem ersten Kriterium (Default: tag,zeit)')
    ap.add_argument('--links', action='store_true', help='Buchungslinks ausgeben')
    ap.add_argument('--url', action='store_true',
                    help='statt des Programms die allekinos.de-URL(s) zu Stadt, '
                         '--kino und --film ausgeben')
    args = ap.parse_args()

    treffer = []
    for v in programm(args.stadt, heute):
        datum, zeit, film, version, kino, link = v
        if args.tag and datum != args.tag:
            continue
        if args.ab and zeit < args.ab:
            continue
        if args.bis and zeit > args.bis:
            continue
        if args.kino and args.kino.lower() not in (kino or '').lower():
            continue
        if args.film and args.film.lower() not in (film or '').lower():
            continue
        treffer.append(v)

    if not treffer:
        print('Keine Vorstellungen gefunden.')
        return

    if args.url:
        # exakte Namen der Treffer, da --kino/--film nur Teilstrings sind
        kombis = {(v[4] if args.kino else None, v[2] if args.film else None)
                  for v in treffer}
        for kino, film in sorted(kombis, key=lambda k: (k[0] or '', k[1] or '')):
            print(programm_url(args.stadt, kino, film))
        return

    ausgeben(treffer, args.sort, args.links)


def sortierschluessel(kriterien):
    """Sortierfunktion für Vorstellungen nach den angegebenen Kriterien.

    Tag und Zeit dienen immer als nachrangige Kriterien.

    >>> v1 = (datetime.date(2026, 11, 26), '18:00', 'B', None, 'Kino 1', '')
    >>> v2 = (datetime.date(2026, 11, 25), '20:00', 'A', None, 'Kino 2', '')
    >>> sorted([v1, v2], key=sortierschluessel(['film'])) == [v2, v1]
    True
    >>> sorted([v1, v2], key=sortierschluessel(['zeit'])) == [v1, v2]
    True
    """
    felder = {'tag': lambda v: v[0], 'zeit': lambda v: v[1],
              'film': lambda v: (v[2] or '').lower(),
              'kino': lambda v: (v[4] or '').lower()}
    reihenfolge = list(dict.fromkeys(kriterien + ['tag', 'zeit']))
    return lambda v: tuple(felder[k](v) for k in reihenfolge)


def parse_sort(s):
    """Kommagetrennte Sortierkriterien prüfen.

    >>> parse_sort('Kino, zeit')
    ['kino', 'zeit']
    """
    kriterien = [k.strip().lower() for k in s.split(',') if k.strip()]
    for k in kriterien:
        if k not in SORTIERKRITERIEN:
            raise argparse.ArgumentTypeError(
                f'Unbekanntes Sortierkriterium: {k!r} ({", ".join(SORTIERKRITERIEN)})')
    return kriterien


def ausgeben(treffer, kriterien, links):
    """Vorstellungen sortiert ausgeben, gruppiert nach dem ersten Kriterium."""
    def tag_text(d):
        return f'{WOCHENTAGE[d.weekday()].capitalize()}. {d:%d.%m.%Y}'

    gruppe = kriterien[0]
    kopf = {'tag': lambda v: tag_text(v[0]), 'zeit': lambda v: v[1],
            'film': lambda v: v[2], 'kino': lambda v: v[4]}[gruppe]
    breite = max(len(v[4] or '') for v in treffer)
    letzter_kopf = None
    for v in sorted(treffer, key=sortierschluessel(kriterien)):
        datum, zeit, film, version, kino, link = v
        if kopf(v) != letzter_kopf:
            if letzter_kopf is not None:
                print()
            print(kopf(v))
            letzter_kopf = kopf(v)
        teile = []
        if gruppe != 'tag':
            teile.append(tag_text(datum)[:-4])
        if gruppe != 'zeit':
            teile.append(zeit)
        if gruppe != 'kino':
            teile.append(f'{kino:<{breite}}')
        if gruppe != 'film':
            teile.append(f'{film} ({version})' if version else film)
        elif version:
            teile.append(f'({version})')
        if links:
            teile.append(link)
        print(('  ' + '  '.join(teile)).rstrip())


if __name__ == '__main__':
    main()
