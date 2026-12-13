#!/usr/bin/env python3
"""
LIVE-Meldungen fuer neue Nintendo-Wii-Inserate (Wii, Wii mini, Wii U).

Schaut bei jedem Aufruf die erste Suchseite "wii" (Konsolen, neueste zuerst) an. Jedes Inserat,
das noch nicht gesehen wurde, wird mit denselben Regeln wie die Wii-Alt-Suche geprueft
(Konto >= 6 Monate, keine Betrugs-/Defekt-Texte, Foto-Pruefung Haiku + Opus mit Wii-Logo,
Benes Preisliste und Margen) und bei einem Lead SOFORT per Telegram in die Gruppe geschickt.

Laeuft per cron alle 3 Minuten (siehe wii_live_einrichten.sh):
    */3 * * * * cd /root/ps4bot && flock -n /tmp/wii_live.lock python3 wii_live.py >> wii_live.log 2>&1

Beim allerersten Lauf werden nur die vorhandenen Inserate gemerkt (keine Flut alter Meldungen).
Test ohne Telegram:  python3 wii_live.py --test
"""
import argparse
import json
import os
import sys
from datetime import datetime

import altleads as A
import wii_altleads as W

GESEHEN = os.path.join(A.HERE, "wii_live_gesehen.json")
SUCHBEGRIFFE = ["wii"]
MAX_NEU_PRO_LAUF = 15      # Sicherheitsgrenze, falls die Suche ploetzlich viele "neue" liefert


def lade_gesehen():
    try:
        with open(GESEHEN, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def speichere_gesehen(daten):
    ids = sorted(daten, key=int)[-5000:]          # nur die letzten 5000 merken
    tmp = GESEHEN + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({i: daten[i] for i in ids}, f)
    os.replace(tmp, GESEHEN)                      # atomar: Datei kann nicht kaputtgehen


def titel_ok(a):
    tl = " " + a["titel"].lower() + " "
    if any(w in tl for w in W.SCHLECHTE_WOERTER):
        return False
    if not W.WII_PFLICHT.search(tl):
        return False
    if any(w in tl for w in W.ZUBEHOER) and not any(w in tl for w in W.KONSOLE_WORT):
        return False
    return bool(a["preis"])


def pruefe_inserat(a, env, jetzt):
    """-> (lead: bool, text fuers Log, a mit Feldern)"""
    html = A.hole_detail(a["url"])
    A.time.sleep(2)
    d = A.parse_detail(html) if html else None
    if not d:
        return False, "Seite nicht geladen", a
    a.update(d)
    bes = (d.get("beschreibung") or "").lower()
    if d.get("art") and not d["art"].lower().startswith("konsole"):
        return False, f"keine Konsole (Art: {d['art']})", a
    if d.get("aktiv_seit") and (jetzt - d["aktiv_seit"]).days < A.MIN_KONTO_TAGE:
        return False, f"Konto neu (seit {d['aktiv_seit']:%d.%m.%Y})", a
    if any(w in bes for w in W.WARN_WII):
        return False, "Betrugs-Text", a
    if any(w in bes for w in ("defekt", "bastler", "geht nicht an", "liest keine", "laufwerk kaputt")):
        return False, "Defekt laut Beschreibung", a
    a["abholung"] = W.nur_abholung(html)
    a["min_marge"] = W.mindest_marge(a["preis"], a["abholung"])
    e, info = W.pruefe(W.bild_urls(html), a["preis"], a["min_marge"], env["ANTHROPIC_API_KEY"])
    if not e:
        return False, "Foto-Pruefung fehlgeschlagen: " + info, a
    a.update(foto=True, variante=e["variante"], wert=e["wert"], marge=round(e["wert"] - a["preis"], 2),
             fspiele=e.get("spiele", []), sonstige=e.get("sonstige", 0), teile=e.get("teile", []),
             kurz=e.get("kurz", ""), vorsichtig=e.get("vorsichtig"), info=f"{info}, {e.get('modell')}")
    if e["grund"]:
        return False, "Fotos: " + e["grund"], a
    if a["marge"] < a["min_marge"]:
        return False, f"zu teuer (Wert {a['wert']:g}, Marge {a['marge']:g}, noetig {a['min_marge']})", a
    return True, f"LEAD (Wert {a['wert']:g}, Marge {a['marge']:g})", a


def nachricht(a):
    extra = []
    if a.get("alter_preis"):
        extra.append(f"vorher {a['alter_preis']} EUR")
    if a.get("abholung"):
        extra.append("NUR ABHOLUNG")
    if not a.get("direkt"):
        extra.append("ohne Sicher bezahlen")
    konto = f"{a['aktiv_seit']:%m.%Y}" if a.get("aktiv_seit") else "?"
    return (f"NEUES WII-INSERAT - LEAD\n"
            f"{a['preis']} EUR{' (' + ', '.join(extra) + ')' if extra else ''} | Wert ~{a['wert']:g} | "
            f"Marge ~{a['marge']:g}\n"
            f"{W.inhalt_text(a)}\n"
            f"{a['titel'][:80]}\n{a.get('ort', '')} | Konto seit {konto}\n"
            f"Fotos geprueft{' (VORSICHTIG)' if a.get('vorsichtig') else ''}: {a.get('kurz', '')[:100]}\n"
            f"{a['url']}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true", help="nichts an Telegram schicken, nur anzeigen")
    args = ap.parse_args()
    env = A.lade_env()
    if not env.get("ANTHROPIC_API_KEY"):
        print("Kein ANTHROPIC_API_KEY in .env")
        sys.exit(1)
    jetzt = datetime.now()
    gesehen = lade_gesehen()
    erster_lauf = gesehen is None
    gesehen = gesehen or {}

    such = argparse.Namespace(plz="", umkreis=100, min_preis=10, max_preis=200)
    ads = []
    for begriff in SUCHBEGRIFFE:
        html = A.hole(A.such_url(1, such, 10, 200, begriff))
        if not html:
            print(f"{jetzt:%d.%m. %H:%M} Suchseite nicht geladen")
            return
        ads += A.parse_suche(html)
    neu = [a for a in ads if a["id"] not in gesehen]
    for a in neu:
        gesehen[a["id"]] = a["preis"] or 0
    if erster_lauf and not args.test:
        speichere_gesehen(gesehen)
        print(f"{jetzt:%d.%m. %H:%M} Erster Lauf: {len(neu)} vorhandene Inserate gemerkt, ab jetzt kommen nur neue.")
        return
    if not neu:
        return
    W.REFERENZ[:] = W.referenz_bloecke()
    for a in neu[:3 if args.test else MAX_NEU_PRO_LAUF]:
        if not titel_ok(a):
            print(f"{jetzt:%d.%m. %H:%M} {a['preis']} EUR {a['titel'][:50]} -> Titel passt nicht")
            continue
        try:
            lead, text_, a = pruefe_inserat(a, env, jetzt)
        except A.Geblockt:
            raise
        except Exception as e:
            lead, text_ = False, f"Fehler: {e}"
        print(f"{jetzt:%d.%m. %H:%M} {a['preis']} EUR {a['titel'][:50]} -> {text_}")
        if lead:
            msg = nachricht(a)
            print(msg)
            if not args.test:
                A.telegram(env, msg)
    if not args.test:
        speichere_gesehen(gesehen)


if __name__ == "__main__":
    try:
        main()
    except A.Geblockt as e:
        print(f"{datetime.now():%d.%m. %H:%M} Kleinanzeigen hat abgelehnt (Code {e}), naechster Versuch beim naechsten Lauf.")
