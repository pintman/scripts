#!/usr/bin/env python3
"""Exportiert die Eventphone-Telefonbücher (CardDAV, guru3.eventphone.de).

Doku: https://eventphone.de/doku/carddav_phonebook
Der Server akzeptiert beliebige Zugangsdaten und liefert pro Event ein Adressbuch.
Die vCards werden wie bei üblichen CardDAV-Clients gebündelt per REPORT
(addressbook-multiget, RFC 6352) geholt. Einzelne GETs je vCard führen zur Sperre.

Aufruf:
    eventphone_phonebook.py [-o ZIELORDNER] [-b BUCH ...] [--csv] [--fresh] [-n ANZAHL]

Ergebnis: <ZIELORDNER>/<BUCH>.vcf (alle vCards in einer Datei), optional <BUCH>.csv

vCards werden samt ETag in <ZIELORDNER>/.cache/<BUCH>.json zwischengespeichert. Ein
erneuter Aufruf (auch nach Abbruch) lädt nur neue und geänderte Einträge.
--fresh verwirft den Cache.
"""
import argparse
import base64
import csv
import errno
import json
import re
import socket
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape

BASE = "https://guru3.eventphone.de/dav"
AUTH = "Basic " + base64.b64encode(b"anon:anon").decode()
DAV = "{DAV:}"
CARD = "{urn:ietf:params:xml:ns:carddav}"
# Rund 60 Requests in gut einer Minute führten zur Sperre, daher wenige große mit Pause
BATCH = 500  # vCards pro Request (Standard für --batch)
PAUSE = 5    # Sekunden zwischen Requests

_getaddrinfo = socket.getaddrinfo


def ipv4_first(*args, **kwargs):
    """IPv6 zum Server hängt teils bis zum Timeout; urllib probiert die Adressen der Reihe nach."""
    return sorted(_getaddrinfo(*args, **kwargs), key=lambda i: i[0] != socket.AF_INET)


socket.getaddrinfo = ipv4_first


def request(url, method="GET", depth=None, body=None, retries=5):
    req = urllib.request.Request(url, method=method, data=body, headers={"Authorization": AUTH})
    if body is not None:
        req.add_header("Content-Type", "application/xml; charset=utf-8")
    if depth is not None:
        req.add_header("Depth", str(depth))
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError) as e:
            if getattr(getattr(e, "reason", None), "errno", None) in (errno.ENETUNREACH, errno.ECONNREFUSED):
                sys.exit(f"\nServer weist Verbindungen ab ({e}), vermutlich gesperrt. "
                         "Später erneut aufrufen, Geladenes bleibt im Cache.")
            if attempt == retries - 1:
                raise
            wait = 5 * 2 ** attempt
            print(f"\n  Fehler bei {url} ({e}), neuer Versuch in {wait}s", file=sys.stderr)
            time.sleep(wait)


def propfind(url):
    """Liefert {href: etag} aller Einträge unterhalb von url."""
    root = ET.fromstring(request(url, "PROPFIND", depth=1))
    entries = {r.findtext(DAV + "href"): r.findtext(f".//{DAV}getetag") or ""
               for r in root.iter(DAV + "response")}
    return {h: etag for h, etag in entries.items() if h.startswith(url + "/")}


def multiget(book, urls):
    """Holt mehrere vCards mit einem Request, liefert {href: [etag, vcard]}."""
    body = ('<?xml version="1.0" encoding="utf-8"?>'
            '<C:addressbook-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:carddav">'
            "<D:prop><D:getetag/><C:address-data/></D:prop>"
            + "".join(f"<D:href>{escape(u)}</D:href>" for u in urls)
            + "</C:addressbook-multiget>")
    root = ET.fromstring(request(f"{BASE}/{book}", "REPORT", depth=1, body=body.encode()))
    cards = {}
    for r in root.iter(DAV + "response"):
        card = (r.findtext(f".//{CARD}address-data") or "").strip()
        if card.startswith("BEGIN:VCARD"):
            card = re.sub(r"\r?\n", "\r\n", card)
            cards[r.findtext(DAV + "href")] = [r.findtext(f".//{DAV}getetag") or "", card]
    return cards


def list_books():
    return [h.rsplit("/", 1)[1] for h in propfind(BASE)]


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)  # atomar: keine halben Dateien bei Abbruch


def fetch_book(book, cache_file, batch=BATCH):
    """Lädt neue und geänderte vCards (laut ETag); der Rest kommt aus dem Cache."""
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file.exists() else {}
    etags = propfind(f"{BASE}/{book}")
    urls = sorted(etags, key=lambda u: u.rsplit("/", 1)[1])
    todo = [u for u in urls if u not in cache or cache[u][0] != etags[u]]
    total = len(todo)
    print(f"{book}: {len(urls)} Einträge, {total} neu/geändert", file=sys.stderr)

    for i in range(0, total, batch):
        time.sleep(PAUSE)
        cache.update(multiget(book, todo[i:i + batch]))
        save(cache_file, cache)
        print(f"\r  {min(i + batch, total)}/{total}", end="", file=sys.stderr, flush=True)
    if total:
        print(file=sys.stderr)
    missing = [u for u in urls if u not in cache]
    if missing:
        print(f"  Warnung: {len(missing)} Einträge nicht geliefert", file=sys.stderr)
    return [cache[u][1] for u in urls if u in cache]


def to_row(card):
    fields = {}
    for line in card.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            fields.setdefault(k.split(";")[0].upper(), v)
    return [fields.get("TEL", ""), fields.get("FN", ""), fields.get("LANG", ""), fields.get("ADR", "")]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-o", "--outdir", default=".", help="Zielordner (Standard: aktueller Ordner)")
    p.add_argument("-b", "--book", nargs="*", help="nur diese Adressbücher (Standard: alle)")
    p.add_argument("--csv", action="store_true", help="zusätzlich CSV (Nummer;Name;Sprache;Ort) schreiben")
    p.add_argument("--fresh", action="store_true",
                   help="Cache verwerfen und alles neu laden")
    p.add_argument("-n", "--batch", type=int, default=BATCH, metavar="ANZAHL",
                   help="vCards pro Request (Standard %(default)s; kleiner = mehr Requests, eher Sperre)")
    a = p.parse_args()
    if a.batch < 1:
        p.error("--batch muss mindestens 1 sein")

    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    books = a.book or list_books()
    print("Adressbücher:", ", ".join(books), file=sys.stderr)
    for book in books:
        cache_file = out / ".cache" / f"{book}.json"
        if a.fresh:
            cache_file.unlink(missing_ok=True)
        try:
            cards = fetch_book(book, cache_file, a.batch)
        except KeyboardInterrupt:
            print("\nAbgebrochen. Erneuter Aufruf lädt nur die fehlenden Einträge.", file=sys.stderr)
            sys.exit(130)
        vcf = out / f"{book}.vcf"
        vcf.write_text("\r\n".join(cards) + "\r\n", encoding="utf-8")
        print(f"  -> {vcf} ({len(cards)} vCards)", file=sys.stderr)
        if a.csv:
            path = out / f"{book}.csv"
            with path.open("w", newline="", encoding="utf-8") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow(["Nummer", "Name", "Sprache", "Ort"])
                w.writerows(to_row(c) for c in cards)
            print(f"  -> {path}", file=sys.stderr)


if __name__ == "__main__":
    main()
