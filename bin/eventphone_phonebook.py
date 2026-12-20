#!/usr/bin/env python3
"""Exportiert die Eventphone-Telefonbücher (CardDAV, guru3.eventphone.de).

Doku: https://eventphone.de/doku/carddav_phonebook
Der Server akzeptiert beliebige Zugangsdaten und liefert pro Event ein Adressbuch.
REPORT/Collection-GET werden nicht unterstützt, daher wird jede vCard einzeln geholt.

Aufruf:
    eventphone_phonebook.py [-o ZIELORDNER] [-b BUCH ...] [--csv] [-j THREADS]

Ergebnis: <ZIELORDNER>/<BUCH>.vcf (alle vCards in einer Datei), optional <BUCH>.csv

Einzelne vCards werden in <ZIELORDNER>/.cache/<BUCH>/ zwischengespeichert. Nach einem
Abbruch (Ctrl-C, Netzfehler) lädt ein erneuter Aufruf nur die fehlenden nach.
--fresh verwirft den Cache.
"""
import argparse
import base64
import csv
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = "https://guru3.eventphone.de/dav"
AUTH = "Basic " + base64.b64encode(b"anon:anon").decode()


def request(url, method="GET", depth=None, retries=5):
    req = urllib.request.Request(url, method=method, headers={"Authorization": AUTH})
    if depth is not None:
        req.add_header("Depth", str(depth))
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == retries - 1:
                raise
            wait = 5 * 2 ** attempt
            print(f"\n  Fehler bei {url} ({e}), neuer Versuch in {wait}s", file=sys.stderr)
            time.sleep(wait)


def hrefs(url):
    xml = request(url, "PROPFIND", depth=1)
    return re.findall(r"<D:href>(https?://[^<]+)</D:href>", xml)


def list_books():
    return [h.rsplit("/", 1)[1] for h in hrefs(BASE) if h.rstrip("/") != BASE]


def fetch_book(book, threads, cache):
    """Lädt fehlende vCards nach cache/<id>.vcf; bereits vorhandene werden übersprungen,
    so dass ein abgebrochener Lauf beim erneuten Start dort weitermacht."""
    cache.mkdir(parents=True, exist_ok=True)
    prefix = f"{BASE}/{book}/"
    urls = sorted({h for h in hrefs(BASE + "/" + book) if h.startswith(prefix)},
                  key=lambda u: u.rsplit("/", 1)[1])
    files = [cache / (u.rsplit("/", 1)[1] + ".vcf") for u in urls]
    todo = [(u, f) for u, f in zip(urls, files) if not (f.exists() and f.stat().st_size)]
    print(f"{book}: {len(urls)} Einträge, davon {len(urls) - len(todo)} schon vorhanden, "
          f"{len(todo)} zu laden", file=sys.stderr)

    def fetch(item):
        url, path = item
        card = request(url).strip()
        if card.startswith("BEGIN:VCARD"):
            tmp = path.with_suffix(".tmp")
            tmp.write_text(card + "\r\n", encoding="utf-8")
            tmp.replace(path)  # atomar: keine halben Dateien bei Abbruch

    total = len(todo)
    start = time.monotonic()
    if total:
        ex = ThreadPoolExecutor(threads)
        try:
            for i, _ in enumerate(ex.map(fetch, todo), 1):
                if i % 10 == 0 or i == total:
                    elapsed = time.monotonic() - start
                    eta = elapsed / i * (total - i)
                    bar = "#" * (30 * i // total)
                    print(f"\r  [{bar:<30}] {i}/{total} ({100 * i // total} %), "
                          f"noch ca. {int(eta // 60)}:{int(eta % 60):02d} min",
                          end="", file=sys.stderr, flush=True)
        except BaseException:
            # bei Ctrl-C/Fehler ausstehende Downloads verwerfen statt sie abzuwarten
            ex.shutdown(wait=False, cancel_futures=True)
            print(f"\nAbgebrochen. Erneuter Aufruf lädt nur die fehlenden Einträge.",
                  file=sys.stderr)
            raise
        ex.shutdown()
        print(file=sys.stderr)
    return [f.read_text(encoding="utf-8").strip() for f in files if f.exists()]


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
    p.add_argument("-j", "--threads", type=int, default=2,
                   help="parallele Verbindungen (Standard 2; mehr führt ggf. zur Sperre)")
    p.add_argument("--fresh", action="store_true",
                   help="Cache verwerfen und alles neu laden (z. B. für aktualisierte Einträge)")
    a = p.parse_args()

    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    books = a.book or list_books()
    print("Adressbücher:", ", ".join(books), file=sys.stderr)
    for book in books:
        cache = out / ".cache" / book
        if a.fresh and cache.exists():
            shutil.rmtree(cache)
        try:
            cards = fetch_book(book, a.threads, cache)
        except KeyboardInterrupt:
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
