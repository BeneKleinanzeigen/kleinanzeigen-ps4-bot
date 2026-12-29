#!/usr/bin/env python3
"""
Patch 7 fuer webhook_server.py (Live-Bot), braucht ankauf.py im selben Ordner:
  - PS4-Inserate ohne "Direkt kaufen" kommen nach einer Vorpruefung auch dran (in ankauf.py ausgeschaltet)
  - state.json wird sicher gelesen und gespeichert
Passt eine Stelle nicht, wird NICHTS geaendert.  Aufruf: python3 patch_ankauf.py <webhook_server.py>
"""
import sys

MARKE = "# PATCH ankauf"
ERSETZEN = [
    ('    if not (ad.get("buy_now_available") or ad.get("shipping_available")):\n',
     '    if not (ad.get("buy_now_available") or ad.get("shipping_available")) and not ankauf.ohne_direktkauf_ok(ad, print):\n'),
    ("def process_ad(ad, pricelist):\n",
     f"import ankauf  {MARKE}\nfrom ankauf import load_json, save_json  {MARKE}: state.json kann nicht mehr kaputtgehen\n\n\n"
     "def process_ad(ad, pricelist):\n"),
]


def patch(src):
    if MARKE in src:
        return src
    if "# PATCH bewertung" not in src:
        raise ValueError("die neue Bewertung ist nicht eingebaut")
    for alt, neu in ERSETZEN:
        if src.count(alt) != 1:
            raise ValueError(f"Stelle {src.count(alt)}x gefunden statt 1x: {alt.strip()[:70]}")
        src = src.replace(alt, neu)
    compile(src, "webhook_server.py", "exec")
    return src


if __name__ == "__main__":
    datei = sys.argv[1]
    try:
        with open(datei, encoding="utf-8") as f:
            neu = patch(f.read())
    except (OSError, ValueError, SyntaxError) as e:
        sys.exit(f"webhook_server.py passt nicht: {e}")
    with open(datei, "w", encoding="utf-8") as f:
        f.write(neu)
