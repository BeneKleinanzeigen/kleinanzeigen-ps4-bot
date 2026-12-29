#!/usr/bin/env python3
"""Liest nur: Woran erkennt man auf echten Kleinanzeigen-Seiten geloeschte Inserate?
   python3 seiten_test.py [Nummer ...]    ohne Nummern: 40 PS4 der letzten Tage aus log.txt
Zeigt nur technische Merkmale, keine Namen oder Beschreibungen."""
import os
import re
import sys
import time
from collections import defaultdict

import altleads as A
import ankauf as K

WORT = re.compile(r"gel(?:ö|&ouml;|oe)scht|reserviert|verkauft|nicht mehr|deaktiviert|abgelaufen|expired|deleted|inactive|"
                  r"unavailable|soldout|outofstock|instock|noindex|adstatus|ad-status|isactive|pvap", re.I)


def ohne_text(html):
    """Beschreibung und Skript-Bibliotheken weg, damit nur Technik uebrig bleibt."""
    html = re.sub(r'<p[^>]*id="viewad-description-text".*?</p>', "", html, flags=re.S)
    return re.sub(r"\s+", " ", html)


def merkmale(html):
    m = set()
    t = ohne_text(html)
    for x in WORT.finditer(t):
        s = t[max(0, x.start() - 70):x.end() + 40]
        m.add("TEXT " + re.sub(r"\d+", "N", s))
    m |= {"ID " + re.sub(r"\d+", "N", i) for i in re.findall(r'\bid="([^"]{3,60})"', t)}
    h1 = re.search(r"<h1[^>]*>", t)
    m.add("H1 " + (h1.group(0)[:200] if h1 else "fehlt"))
    return m


def main():
    nummern = [re.sub(r"\D", "", a)[-10:] for a in sys.argv[1:]]
    if not nummern:
        alle = {}
        for z in K._ende(os.path.join(K.HERE, "log.txt")):
            x = re.search(r"Anzeige (\d+): Angebot .* Gewinn (-?[\d.]+) EUR.*-> (?:ROT|GELB|GRUEN|TOP)", z)
            if x and float(x.group(2)) >= -10:
                alle[x.group(1)] = 1
        alle = list(alle)
        nummern = alle[-220::6][:40]
    seiten, wo = {}, defaultdict(set)
    for nr in nummern:
        url = f"{A.BASE}/s-anzeige/{nr}"
        try:
            r = A.requests.get(url, timeout=25, headers={"User-Agent": A.UA, "Accept-Language": "de-DE,de;q=0.9"})
        except A.requests.RequestException as e:
            print(nr, "Netzwerkfehler", str(e)[:60])
            continue
        if r.status_code in (403, 429):
            print("Kleinanzeigen hat abgelehnt:", r.status_code)
            break
        ziel = re.sub(r"\d+", "N", re.sub(r"/s-anzeige/[^/]+/", "/s-anzeige/TITEL/", r.url.replace(A.BASE, "")))[:60]
        neu = K.lies_preis(r.text, A)[0] if nr in r.text else None
        art = (r.status_code, ziel, "viewad-description" in r.text, bool(neu), K.reserviert(r.text))
        seiten[nr] = art
        for m in merkmale(r.text):
            wo[m].add(nr)
        time.sleep(1.5)
    print(f"=== {len(seiten)} Seiten: (Code, Ziel, Inseratseite, Preis da, als weg erkannt) ===")
    gruppen = defaultdict(list)
    for nr, art in seiten.items():
        gruppen[art].append(nr)
    for art, nrn in sorted(gruppen.items(), key=lambda x: -len(x[1])):
        print(f"{len(nrn):3}x {art}  z.B. {' '.join(nrn[:4])}")
    print("=== Merkmale, die nur ein Teil der Seiten hat ===")
    echte = {nr for nr, a in seiten.items() if a[2]}
    bund = defaultdict(list)
    for m, nrn in wo.items():
        nrn = frozenset(nrn & echte)
        if 0 < len(nrn) < len(echte):
            bund[nrn].append(m)
    wichtig = sorted(bund.items(), key=lambda x: (not any(m.startswith("TEXT") for m in x[1]), -len(x[0])))
    for nrn, ms in wichtig[:30]:
        print(f"-- {len(nrn)} von {len(echte)}: {' '.join(sorted(nrn)[:3])}")
        for m in sorted(ms, key=lambda m: not m.startswith("TEXT"))[:4]:
            print("     ", m[:230])
    print("=== Auf allen Seiten ===")
    for m in sorted(m for m, nrn in wo.items() if echte <= nrn and m.startswith(("TEXT", "H1")))[:14]:
        print("     ", m[:230])


if __name__ == "__main__":
    main()
