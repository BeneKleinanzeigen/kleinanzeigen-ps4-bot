#!/usr/bin/env python3
"""
LIVE-Meldungen fuer neue Nintendo-Wii-Inserate (Wii, Wii mini, Wii U).

Schaut bei jedem Aufruf die erste Suchseite "wii" (Konsolen, neueste zuerst) an. Jedes Inserat,
das noch nicht gesehen wurde, wird mit denselben Regeln wie die Wii-Alt-Suche geprueft
(Konto >= 5 Tage mit "Sicher bezahlen", sonst >= 6 Monate, keine Betrugs-/Defekt-Texte, Foto-Pruefung Haiku + Opus mit Wii-Logo,
Benes Preisliste als VK) und nach Marge in Prozent bewertet, genau wie die PS4 (bewertung.py):
TOP/GRUEN sofort mit Ton, GELB und Verhandlungs-Leads ohne Ton, alle auch in die WhatsApp-Gruppe.

Laeuft per cron jede Minute (siehe wii_live_einrichten.sh):
    * * * * * cd /root/ps4bot && flock -n /tmp/wii_live.lock python3 wii_live.py >> wii_live.log 2>&1

Beim allerersten Lauf werden nur die vorhandenen Inserate gemerkt (keine Flut alter Meldungen).
Test ohne Telegram:  python3 wii_live.py --test
"""
import argparse
import json
import os
import re
import sys
import time
from datetime import datetime

import altleads as A
import bewertung as B
import wii_altleads as W

GESEHEN = os.path.join(A.HERE, "wii_live_gesehen.json")
SUCHBEGRIFFE = ["wii"]
W.KONTO_TAGE_SICHER = 5     # Bene, 29.12.: mit "Sicher bezahlen" reicht ein 5 Tage altes Konto (vorher 30)
MAX_NEU_PRO_LAUF = 15      # Sicherheitsgrenze, falls die Suche ploetzlich viele "neue" liefert


FINGER_TAGE = 14           # gleicher Titel + gleicher Preis innerhalb von 14 Tagen = schon geprueft


def lade_gesehen():
    """-> {"ids": {id: preis}, "finger": {titel|preis: zeitstempel}} oder None beim allerersten Lauf"""
    try:
        with open(GESEHEN, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return None
    if "ids" not in d:                            # altes Format: nur {id: preis}
        d = {"ids": d, "finger": {}}
    d["ids"] = {str(k): v for k, v in d["ids"].items()}
    return d


def speichere_gesehen(daten):
    ids = sorted(daten["ids"], key=int)[-5000:]   # nur die letzten 5000 merken
    grenze = time.time() - FINGER_TAGE * 86400
    finger = {k: t for k, t in daten["finger"].items() if t > grenze}
    tmp = GESEHEN + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"ids": {i: daten["ids"][i] for i in ids}, "finger": finger}, f)
    os.replace(tmp, GESEHEN)                      # atomar: Datei kann nicht kaputtgehen


def als_gemeldet_merken(a):
    """Live-Lead in gemeldet_wii.json eintragen, damit der Di/Fr-Sammellauf (--nur-neue) ihn
    nicht nochmal schickt - ausser der Preis sinkt spaeter."""
    datei = os.path.join(A.HERE, "gemeldet_wii.json")
    try:
        alt = json.load(open(datei, encoding="utf-8"))
    except Exception:
        alt = {}
    if a["id"] not in alt or a["preis"] < alt[a["id"]]:
        alt[a["id"]] = a["preis"]
    tmp = datei + ".live.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(alt, f)
    os.replace(tmp, datei)


def fingerabdruck(a):
    """Erkennt dasselbe Inserat, wenn der Verkaeufer es neu einstellt (neue Nummer, gleicher Titel,
    Preis und Ort). Mit Ort, damit zwei verschiedene Verkaeufer mit "Nintendo Wii 50 EUR" nicht verwechselt werden."""
    t = re.sub(r"[^a-z0-9äöüß]+", " ", a["titel"].lower()).strip()
    o = re.sub(r"[^a-z0-9äöüß]+", " ", (a.get("ort") or "").lower()).strip()
    return f"{t}|{a['preis'] or 0}|{o}"


# In W.SCHLECHTE_WOERTER steckt "kaufe" auch in "verkaufe" und "zu verkaufen": diese Woerter nur als ganzes Wort
GANZE_WOERTER = {"kaufe": r"\b(kaufe|kaufen)\b", "suche": r"\bsuche\b", "tausch": r"^\s*tausch|\btausche\b"}


def schlechter_titel(tl):
    return any(re.search(GANZE_WOERTER[w], tl) if w in GANZE_WOERTER else w in tl for w in W.SCHLECHTE_WOERTER)


def titel_ok(a):
    tl = " " + a["titel"].lower() + " "
    if schlechter_titel(tl):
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
    if W.konto_zu_neu(d.get("aktiv_seit"), a.get("direkt"), jetzt):
        return False, f"Konto neu (seit {d['aktiv_seit']:%d.%m.%Y}, {'mit' if a.get('direkt') else 'ohne'} Sicher bezahlen)", a
    if any(w in bes for w in W.WARN_WII):
        return False, "Betrugs-Text", a
    if any(w in bes for w in ("defekt", "bastler", "geht nicht an", "liest keine", "laufwerk kaputt")):
        return False, "Defekt laut Beschreibung", a
    problem = B.defekt_oder_gesperrt(a["titel"], d.get("beschreibung"))
    if problem:
        return False, problem, a
    a["abholung"] = W.nur_abholung(html)
    a["vb"] = ist_vb(a, html)
    # Opus prueft nur, wenn nach der Vorpruefung mindestens GELB moeglich ist
    e, info = W.pruefe(W.bild_urls(html), a["preis"], B.gelb_schwelle(a["preis"]), env["ANTHROPIC_API_KEY"])
    if not e:
        B.nachholen(a["id"], a["url"], a["titel"], "Wii", info, bool(a.get("direkt")))
        return False, "Foto-Pruefung fehlgeschlagen: " + info, a
    a.update(foto=True, variante=e["variante"], wert=e["wert"],
             fspiele=e.get("spiele", []), sonstige=e.get("sonstige", 0), teile=e.get("teile", []),
             kurz=e.get("kurz", ""), vorsichtig=e.get("vorsichtig"), info=f"{info}, {e.get('modell')}")
    if e["grund"]:
        return False, "Fotos: " + e["grund"], a
    b = a["bew"] = B.bewerte(a["wert"], a["preis"])
    a["genau"] = " + " in str(e.get("modell"))     # Haiku UND Opus haben geprueft
    text_ = (f"{b['stufe']} (VK {a['wert']:g}, EK {b['ek']:.2f}, Gewinn {b['gewinn']:.2f}, "
             f"Marge {b['marge'] * 100:.1f} %{', VB' if a['vb'] else ''})")
    if b["stufe"] in ("ROT", "GELB"):              # in 4 Tagen verhandeln (ohne KI)
        B.vormerken(a["id"], a["url"], a["titel"], "Wii", b, not a.get("direkt"),
                    W.inhalt_text(a).replace(" | ", ", "), a["genau"],
                    b["gewinn"] >= B.VERHANDELN_AB_GEWINN)
    return b["stufe"] != "ROT" or b["gewinn"] >= B.VERHANDELN_AB_GEWINN, text_, a


def ist_vb(a, html):
    """Steht hinter dem Preis "VB"? (Suchseite oder Inseratseite)"""
    m = re.search(r'id="viewad-price"[^>]*>(.*?)</', html or "", re.S)
    return bool(re.search(r"\bVB\b", f"{a.get('preis_text') or ''} {A.text(m.group(1)) if m else ''}"))


def geraet(a):
    return a["variante"].replace(" weiss", "").replace(" ohne Gamepad", "")


def hinweis(a):
    teile = []
    if a.get("abholung"):
        teile.append("Nur Abholung")
    if not a.get("direkt"):
        teile.append("ohne Sicher bezahlen")
    if a.get("vorsichtig"):
        teile.append("Fotos unsicher, vorsichtig gerechnet")
    return "ℹ️ " + " | ".join(teile) if teile else ""


def leise_senden(env, text_):
    """Telegram ohne Ton. A.telegram kann das nicht."""
    tok = env.get("TELEGRAM_BOT_TOKEN") or env.get("TG_TOKEN")
    chat = env.get("TELEGRAM_CHAT_ID_FILTERED") or env.get("TELEGRAM_CHAT_ID")
    r = A.requests.post(f"https://api.telegram.org/bot{tok}/sendMessage", timeout=20,
                        data={"chat_id": chat, "text": text_, "disable_web_page_preview": True,
                              "disable_notification": True})
    if not r.ok:
        print("Telegram Fehler:", r.status_code, r.text[:200])


def melde(a, laut, leise, gruppe=None):
    return B.melden(a["bew"], W.inhalt_text(a).replace(" | ", ", "), a["url"], a["vb"], a["genau"],
                    laut, leise, geraet(a), "\n".join(filter(None, [a.get("zusatz"), hinweis(a)])), gruppe)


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
    gesehen = gesehen or {"ids": {}, "finger": {}}

    such = argparse.Namespace(plz="", umkreis=100, min_preis=10, max_preis=200)
    ads = []
    for begriff in SUCHBEGRIFFE:
        html = A.hole(A.such_url(1, such, 10, 200, begriff))
        if not html:
            print(f"{jetzt:%d.%m. %H:%M} Suchseite nicht geladen")
            return
        ads += A.parse_suche(html)
    neu, doppelt = [], set()
    for a in ads:
        a["id"] = str(a["id"])
        if a["id"] in gesehen["ids"] or a["id"] in doppelt:
            continue
        doppelt.add(a["id"])
        neu.append(a)
    if erster_lauf and not args.test:
        for a in neu:
            gesehen["ids"][a["id"]] = a["preis"] or 0
            gesehen["finger"][fingerabdruck(a)] = time.time()
        speichere_gesehen(gesehen)
        print(f"{jetzt:%d.%m. %H:%M} Erster Lauf: {len(neu)} vorhandene Inserate gemerkt, ab jetzt kommen nur neue.")
        return
    if not neu:
        return
    W.REFERENZ[:] = W.referenz_bloecke()
    # Nur so viele wie pro Lauf geprueft werden als "gesehen" markieren; der Rest kommt im naechsten Lauf dran.
    for a in neu[:3 if args.test else MAX_NEU_PRO_LAUF]:
        fp = fingerabdruck(a)
        schon = fp in gesehen["finger"]
        if not args.test:
            # VOR der Pruefung merken und sofort speichern: bricht der Lauf ab (Sperre, Fehler),
            # wird dasselbe Inserat beim naechsten Lauf nicht noch einmal geprueft.
            gesehen["ids"][a["id"]] = a["preis"] or 0
            gesehen["finger"][fp] = time.time()
            speichere_gesehen(gesehen)
        if schon:
            print(f"{jetzt:%d.%m. %H:%M} {a['preis']} EUR {a['titel'][:50]} (Nr. {a['id']}) -> schon geprueft (neu eingestellt)")
            continue
        if not titel_ok(a):
            print(f"{jetzt:%d.%m. %H:%M} {a['preis']} EUR {a['titel'][:50]} (Nr. {a['id']}) -> Titel passt nicht")
            continue
        try:
            lead, text_, a = pruefe_inserat(a, env, jetzt)
        except A.Geblockt:
            raise
        except Exception as e:
            lead, text_ = False, f"Fehler: {e}"
        print(f"{jetzt:%d.%m. %H:%M} {a['preis']} EUR {a['titel'][:50]} (Nr. {a['id']}) -> {text_}")
        if lead:
            if args.test:
                melde(a, print, print)
            else:
                stufe = melde(a, lambda t: A.telegram(env, t), lambda t: leise_senden(env, t), B.in_gruppe)
                print(f"     gemeldet als {stufe}")
                als_gemeldet_merken(a)


if __name__ == "__main__":
    try:
        main()
    except A.Geblockt as e:
        print(f"{datetime.now():%d.%m. %H:%M} Kleinanzeigen hat abgelehnt (Code {e}), naechster Versuch beim naechsten Lauf.")
