#!/usr/bin/env python3
"""Liest nur (keine KI, keine Nachrichten, aendert nichts): Warum werden Inserate aussortiert?
   python3 verluste.py"""
import os
import re
import time
from collections import Counter
from datetime import datetime, timedelta

import altleads as A
import ankauf as K

TAGE = 5
STUFEN = ((15, "ab 15 (jetzt sofort, wenn Marge reicht)"), (8, "8 bis 15 (jetzt sofort mit Text)"),
          (0, "0 bis 8 (Morgenliste)"), (-10, "-10 bis 0"), (-30, "-30 bis -10"), (-10**6, "schlechter"))


def ps4(zeilen):
    """-> (Gewinn je zu teurem Inserat, Fehlertexte, Nummern "keine PS4-Konsole")"""
    gewinn, fehler, keine = {}, Counter(), {}
    for z in zeilen:
        m = re.search(r"Anzeige (\d+)(.*)", z)
        if not m:
            continue
        nr, rest = m.groups()
        g = re.search(r"Gewinn (-?[\d.]+) EUR.*-> ROT\b", rest)
        if g:
            gewinn[nr] = float(g.group(1))
        elif "Foto-Pruefung" in rest:
            fehler[re.sub(r"\d{6,}", "N", rest.split("Foto-Pruefung:")[-1]).strip()[:110]] += 1
        elif "keine PS4-Konsole" in rest:
            keine[nr] = rest.split("kein Lead,")[-1].strip()[:70]
    return gewinn, fehler, keine


def wii(zeilen):
    c = Counter()
    for z in zeilen:
        if " -> " in z:
            c[re.sub(r"[(\d].*", "", z.rsplit(" -> ", 1)[1]).strip()[:60]] += 1
    return c


def preisfelder(zeilen, n=3000):
    """Wie liefert der Agent Preis und VB? Nur das Preisfeld, sonst nichts."""
    c = Counter()
    for z in zeilen[-n:]:
        for m in re.finditer(r"['\"]price['\"]\s*:\s*(\{[^{}]*\})", z):
            c[re.sub(r"\d[\d.]*", "N", m.group(1))[:160]] += 1
    return c


def stichprobe(nummern):
    for nr in nummern:
        try:
            html = (A.hole_detail(f"{A.BASE}/s-anzeige/{nr}")
                    or A.hole_detail(f"{A.BASE}/s-anzeige/ps4/{nr}-279-1"))
        except A.Geblockt as e:
            print(f"  Kleinanzeigen hat abgelehnt ({e}), Stichprobe endet hier")
            return
        time.sleep(1.5)
        if html:
            titel = A.text((re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S) or [None, "?"])[1])
            print(f"  {nr} {K.lies_preis(html, A)[0]} EUR {titel[:75]}", flush=True)
        else:
            print(f"  {nr} nicht mehr online", flush=True)


def main():
    tage = {f"{datetime.now() - timedelta(days=i):%d.%m.}" for i in range(TAGE)}
    zeilen = [z for z in K._ende(os.path.join(K.HERE, "log.txt")) if z[:6] in tage]
    gewinn, fehler, keine = ps4(zeilen)
    print(f"=== PS4 zu teuer: {len(gewinn)}, Gewinn in EUR zum Angebotspreis ===")
    c = Counter(next(t for g, t in STUFEN if x >= g) for x in gewinn.values())
    for _, t in STUFEN:
        print(f"  {c[t]:5}  {t}")
    print("=== PS4 Foto-Pruefung fehlgeschlagen ===")
    for t, n in fehler.most_common(8):
        print(f"  {n}x {t}")
    print("=== Wii, alle Gruende ===")
    for t, n in wii([z for z in K._ende(os.path.join(K.HERE, "wii_live.log")) if z[:6] in tage]).most_common(15):
        print(f"  {n}x {t}")
    print("=== Preisfeld vom Agenten (VB erkennbar?) ===")
    for t, n in preisfelder(K._ende(os.path.join(K.HERE, "webhook_debug.log"))).most_common(5):
        print(f"  {n}x {t}")
    print(f"=== PS4 'keine Konsole auf den Fotos': {len(keine)}, die neuesten 30 ===")
    stichprobe(list(keine)[-30:][::-1])


if __name__ == "__main__":
    main()
