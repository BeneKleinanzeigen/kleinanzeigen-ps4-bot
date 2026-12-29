#!/usr/bin/env python3
"""
Mehr Ankauf ohne mehr KI-Kosten (Bene, 28.12.2026: 1000 EUR Ware am Tag, Januar bis Februar).

1) PS4 ohne "Direkt kaufen": ausgeschaltet, siehe PS4_OHNE_DIREKTKAUF.
2) Morgenliste: jedes ausgewertete Inserat, bei dem Bene zum Angebotspreis mindestens bei 0 EUR rauskommt
   und das kein klarer Lead war, wird gespeichert. 4 Tage spaeter um 8 Uhr kommt es in einer Liste mit
   Gebot und Verkaeufer-Text, wenn es noch online ist. Keine KI: die Auswertung ist gespeichert.
3) Merk-Datei des Live-Bots (state.json) sicher speichern, damit sie nicht wieder kaputtgeht.

   python3 ankauf.py morgenliste  heutige Liste pruefen und um 8 Uhr schicken (cron)
   python3 ankauf.py nachholen    ausgefallene Foto-Pruefungen wiederholen (cron, alle 10 Minuten)
   python3 ankauf.py probe        heutige Liste nur anzeigen
   python3 ankauf.py zahlen       wie viele Inserate kamen, wo gehen sie verloren, was wurde gemeldet
"""
import fcntl
import html as html_
import json
import math
import os
import re
import sys
import tempfile
import threading
import time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import bewertung as B

HERE = os.path.dirname(os.path.abspath(__file__))
NACHHOLEN = os.path.join(HERE, "nachholen.json")
WARNUNG_DATEI = os.path.join(HERE, "guthaben_warnung")
AUS_LOG_FERTIG = os.path.join(HERE, "aus_log_fertig")
NACHHOLEN_STUNDEN = 48
GEMERKT = os.path.join(HERE, "morgenliste.json")
PAUSE_DATEI = os.path.join(HERE, "ankauf_pause")   # nach einer Ablehnung durch Kleinanzeigen
PAUSE_SEK = 2 * 3600

KONTO_TAGE = 180            # ohne "Direkt kaufen" (gleiche Grenze wie bei der Wii)
MIN_PREIS = 20
# Bene, 29.12.: PS4 ohne "Direkt kaufen" vorerst nicht (keine Ueberweisung, PayPal-Zugriff fehlt noch).
# Auf True setzen und den Bot neu starten, wenn es so weit ist.
PS4_OHNE_DIREKTKAUF = False
LISTE_MIN_GEWINN = 0        # EUR Gewinn zum vollen Angebotspreis
LISTE_TAGE = 4
LISTE_UHR = 8               # deutsche Zeit, geprueft wird ab 7:30
MAX_LISTE = 200
NACHLASS_MIN, NACHLASS_MAX = 0.20, 0.30
VORLAGE = ("Hallo, ich interessiere mich für deine Konsole. Würdest du sie mir für ___ € plus Versand verkaufen? "
           "Ich könnte direkt bezahlen. Viele Grüße")
MAX_GEMERKT = 4000
# "Sicher bezahlen" geht auch ohne "Direkt kaufen": https://themen.kleinanzeigen.de/sicher-bezahlen/
HINWEIS_OHNE = "ℹ️ Ohne Direkt kaufen: im Chat „Angebot machen“ (Sicher bezahlen)"


# ---- Dateien sicher lesen und schreiben ----------------------------------------
_SPERRE = threading.RLock()


def load_json(pfad, default):
    """Liest JSON. Ist hinten Muell dran (Ausfall vom 9.12.), zaehlt der heile Anfang."""
    try:
        with open(pfad, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        return default
    try:
        return json.loads(text)
    except ValueError:
        try:
            return json.JSONDecoder().raw_decode(text.lstrip())[0]
        except ValueError:
            print(f"ACHTUNG: {os.path.basename(pfad)} ist unlesbar, starte leer")
            return default


def _schreibe(pfad, daten):
    """Erst komplett in eine zweite Datei, dann austauschen: die Datei ist nie halb geschrieben."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(pfad)), prefix=".tmp_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(daten, f, ensure_ascii=False)
        os.chmod(tmp, 0o644)
        os.replace(tmp, pfad)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def save_json(pfad, daten):
    """Fuer webhook_server.py. Mehrere Lieferungen laufen gleichzeitig: was eine andere in der
    letzten Stunde als gesehen eingetragen hat, bleibt erhalten."""
    with _SPERRE:
        if isinstance(daten, dict) and isinstance(daten.get("seen"), dict):
            alt = load_json(pfad, {})
            grenze = datetime.now().astimezone() - timedelta(hours=1)
            for k, v in (alt.get("seen") or {}).items():
                try:
                    if k not in daten["seen"] and datetime.fromisoformat(v) > grenze:
                        daten["seen"][k] = v
                except (TypeError, ValueError):
                    pass
        _schreibe(pfad, daten)


# ---- Pause, wenn Kleinanzeigen ablehnt -------------------------------------------
def pausiert():
    try:
        return time.time() - os.path.getmtime(PAUSE_DATEI) < PAUSE_SEK
    except OSError:
        return False


def pause_setzen(grund):
    with open(PAUSE_DATEI, "w", encoding="utf-8") as f:
        f.write(str(grund))


# ---- 1) PS4 ohne "Direkt kaufen" -----------------------------------------------------
ANDERE = re.compile(r"\b(ps\s?[1235]|playstation\s?[1235]|ps\s?vita|xbox|switch|wii|nintendo)\b")


def vorpruefung(ad, detail, warnwoerter, jetzt=None):
    """Grund, warum ein Inserat ohne "Direkt kaufen" nicht geprueft wird, sonst None."""
    if not detail:
        return "Seite nicht geladen"
    if not detail.get("aktiv_seit"):
        return "Kontoalter unbekannt"
    if ((jetzt or datetime.now()) - detail["aktiv_seit"]).days < KONTO_TAGE:
        return f"Konto neu (seit {detail['aktiv_seit']:%d.%m.%Y})"
    if detail.get("art") and not detail["art"].lower().startswith("konsole"):
        return f"keine Konsole (Art: {detail['art']})"
    text = f"{detail.get('beschreibung') or ''} {ad.get('description') or ''}".lower()
    wort = next((w for w in warnwoerter if w in text), None)
    return f"Betrugs-Text ({wort})" if wort else None


def ohne_direktkauf_ok(ad, log=print):
    """True = trotzdem pruefen. Vermerkt den Hinweis fuer die Nachricht im Inserat. Wirft nie."""
    if not PS4_OHNE_DIREKTKAUF:
        return False
    try:
        preis = (ad.get("price") or {}).get("amount")
        titel = (ad.get("title") or "").lower()
        if not isinstance(preis, (int, float)) or preis < MIN_PREIS or ANDERE.search(titel):
            return False
        if B.defekt_oder_gesperrt(titel, ad.get("description")) or pausiert():
            return False
        import altleads as A
        try:
            html = A.hole_detail(ad.get("ad_url") or "")
        except A.Geblockt as e:
            pause_setzen(e)
            log(f"Kleinanzeigen hat abgelehnt (Code {e}), 2 Stunden Pause fuer Inserate ohne Direkt kaufen")
            return False
        grund = vorpruefung(ad, A.parse_detail(html) if html else None, A.WARN_WOERTER)
        if grund:
            log(f"Anzeige {ad.get('ad_id')}: ohne Direkt kaufen, {grund}")
            return False
        ad["_ohne_direkt"] = True
        ad["_hinweis"] = HINWEIS_OHNE + (" | Nur Abholung" if nur_abholung(A.text(html)) else "")
        return True
    except Exception as e:
        log(f"Vorpruefung fehlgeschlagen: {e}")
        return False


def nur_abholung(text):   # wie wii_altleads.nur_abholung
    return bool(re.search(r"Nur Abholung", text)) and not re.search(
        r"Versand (ab|möglich|moeglich)|\+ Versand", text)


# ---- 2) Morgenliste ------------------------------------------------------------------
@contextmanager
def _liste():
    """Liste laden, aendern lassen, speichern. Sperre, weil Live-Bot, Wii-Live und cron schreiben."""
    with _SPERRE, open(GEMERKT + ".lock", "w") as sperre:
        fcntl.flock(sperre, fcntl.LOCK_EX)
        daten = load_json(GEMERKT, {})
        yield daten
        _schreibe(GEMERKT, daten)


def merken(nr, url, titel, geraet, b, ohne_direkt=False, was="", genau=False, gemeldet=False):
    """Ausgewertetes Inserat fuer die Morgenliste speichern. Wirft nie einen Fehler."""
    try:
        if not url or b["angebot"] <= 0 or b["gewinn"] < LISTE_MIN_GEWINN:
            return False
        with _liste() as d:
            d[str(nr)] = {"url": url, "titel": titel, "geraet": geraet, "preis": float(b["angebot"]),
                          "vk": float(b["vk"]), "was": was, "seit": time.time(), "ohne_direkt": bool(ohne_direkt),
                          "genau": bool(genau), "gemeldet": bool(gemeldet)}
            for k in sorted(d, key=lambda k: d[k]["seit"])[:max(0, len(d) - MAX_GEMERKT)]:
                del d[k]
        return True
    except Exception as e:
        print("Morgenliste:", e)
        return False


def berlin(t=None):
    return datetime.fromtimestamp(time.time() if t is None else t, ZoneInfo("Europe/Berlin"))


def dran(daten, heute):
    """Alles, was vor 4 Tagen ausgewertet wurde (oder frueher, falls eine Liste ausgefallen ist)."""
    grenze = heute - timedelta(days=LISTE_TAGE)
    return sorted((nr for nr, e in daten.items() if berlin(e["seit"]).date() <= grenze),
                  key=lambda nr: daten[nr]["seit"])


def gebot(vk, preis):
    """Vorschlag 20 bis 30 % unter dem Preis, moeglichst so, dass 35 % Marge uebrig bleiben."""
    tief, hoch = math.ceil(preis * (1 - NACHLASS_MAX)), math.floor(preis * (1 - NACHLASS_MIN))
    return B.bewerte(vk, max(tief, min(hoch, B.bewerte(vk, preis)["zielpreis"])))


def reserviert(html):
    """Kleinanzeigen versteckt die Marken "Reserviert"/"Geloescht" mit is-hidden, solange sie nicht gelten."""
    return any("is-hidden" not in k for k in re.findall(r'class="([^"]*pvap-reserved-title[^"]*)"', html))


def lies_preis(html, A):
    m = re.search(r'id="viewad-price"[^>]*>(.*?)</', html, re.S)
    roh = A.text(m.group(1)) if m else ""
    return A.zahl(roh), bool(re.search(r"\bVB\b", roh))


def _euro(x):
    return f"{x:g} €".replace(".", ",")


def eintrag_text(i, e, preis, vb):
    """-> (Text fuer die Liste, Text an den Verkaeufer)"""
    jetzt, z = B.bewerte(e["vk"], preis), gebot(e["vk"], preis)
    alt = f"{_euro(e['preis'])} → " if preis != e["preis"] else ""
    zeilen = [f"{i}. {e['was'] or e['titel']}",
              f"{'📉 ' if preis < e['preis'] else ''}{alt}{_euro(preis)}{' VB' if vb else ''}"
              f" ({B.ganz(jetzt['gewinn'])} € Gewinn)",
              f"🤝 Biete {z['angebot']} € = {B.ganz(z['gewinn'])} € Gewinn"]
    if e["gemeldet"]:
        zeilen.append("ℹ️ kam schon als Lead")
    if e["ohne_direkt"]:
        zeilen.append("ℹ️ ohne Direkt kaufen")
    geraet = "Wii U" if e["was"].startswith("Wii U") else e["geraet"]
    return ("\n".join(zeilen + [e["url"]]),
            B.verkaeufer_text(z, geraet, e["ohne_direkt"] and geraet == "PS4"))


def pakete(bloecke, laenge=3500):
    """Bloecke zu moeglichst wenigen Nachrichten zusammenfassen, ohne einen Block zu zerschneiden."""
    out = []
    for b in bloecke:
        if out and len(out[-1]) + len(b) + 2 <= laenge:
            out[-1] += "\n\n" + b
        else:
            out.append(b)
    return out


def telegram_html(env, text_):
    """Mit Formatierung: Text in <code> laesst sich am Handy durch Antippen kopieren."""
    import altleads as A
    r = A.requests.post(
        f"https://api.telegram.org/bot{env.get('TELEGRAM_BOT_TOKEN') or env.get('TG_TOKEN')}/sendMessage", timeout=20,
        data={"chat_id": env.get("TELEGRAM_CHAT_ID_FILTERED") or env.get("TELEGRAM_CHAT_ID"), "text": text_,
              "parse_mode": "HTML", "disable_web_page_preview": True})
    if not r.ok:
        raise RuntimeError(f"Telegram {r.status_code}: {r.text[:200]}")


def pruefe_online(daten, nummern, A):
    """-> (online: [(nr, preis, vb)], weg: [nr], offen: [nr]). Laedt nur die Seiten, keine KI."""
    online, weg = [], []
    for i, nr in enumerate(nummern):
        try:
            html = A.hole_detail(daten[nr]["url"])
        except A.Geblockt as f:
            pause_setzen(f)
            print(f"Kleinanzeigen hat abgelehnt (Code {f}), {len(nummern) - i} Inserate bleiben fuer morgen")
            return online, weg, nummern[i:]
        time.sleep(3)
        preis, vb = lies_preis(html, A) if html and nr in html else (None, False)
        if preis and not reserviert(html):
            online.append((nr, preis, vb))
        else:
            weg.append(nr)
    if len(weg) >= 5 and not online:   # dass alle weg sind, ist unwahrscheinlich: eher ein Ladefehler
        return [], [], nummern
    return online, weg, []


def morgenliste(probe=False):
    """probe=True: nur anzeigen, nichts verschicken und nichts loeschen."""
    import altleads as A
    heute = berlin().date()
    daten = load_json(GEMERKT, {})
    nummern = dran(daten, heute)[:MAX_LISTE]
    if not nummern:
        print(f"{berlin():%d.%m. %H:%M} Morgenliste: nichts zu pruefen")
        return
    online, weg, offen = pruefe_online(daten, nummern, A)
    print(f"{berlin():%d.%m. %H:%M} Morgenliste: {len(online)} online, {len(weg)} weg, {len(offen)} nicht geprueft")
    zeilen = [(nr, preis, vb) for nr, preis, vb in online
              if B.bewerte(daten[nr]["vk"], preis)["gewinn"] >= LISTE_MIN_GEWINN]   # Preis kann gestiegen sein
    zeilen.sort(key=lambda x: -gebot(daten[x[0]]["vk"], x[1])["gewinn"])
    kopf = f"☀️ Morgenliste: {len(zeilen)} Inserate von vor {LISTE_TAGE} Tagen, noch online"
    if weg:
        kopf += f"\n{len(weg)} sind inzwischen verkauft, reserviert oder gelöscht"
    if offen:
        kopf += f"\n⚠️ {len(offen)} konnte ich nicht prüfen, die kommen morgen"
    tele, gruppe = [html_.escape(kopf)], [kopf]
    for i, (nr, preis, vb) in enumerate(zeilen, 1):
        block, text_ = eintrag_text(i, daten[nr], preis, vb)
        tele.append(f"{html_.escape(block)}\n<code>{html_.escape(text_)}</code>")
        gruppe.append(block)
    if probe:
        print("\n\n".join(pakete(tele)))
        return
    warten = (berlin().replace(hour=LISTE_UHR, minute=0, second=0, microsecond=0) - berlin()).total_seconds()
    if warten > 0:
        time.sleep(warten)
    env = A.lade_env()
    for t in pakete(tele):
        telegram_html(env, t)
    with _liste() as d:   # erst nach dem Senden loeschen: bei einem Fehler kommt alles morgen
        for nr in set(nummern) - set(offen):
            d.pop(nr, None)
    B.in_gruppe(pakete(gruppe) + ([VORLAGE] if zeilen else []))


# ---- 3) Ausgefallene Foto-Pruefungen nachholen -----------------------------------------
@contextmanager
def _warteschlange():
    with _SPERRE, open(NACHHOLEN + ".lock", "w") as sperre:
        fcntl.flock(sperre, fcntl.LOCK_EX)
        daten = load_json(NACHHOLEN, {})
        yield daten
        _schreibe(NACHHOLEN, daten)


def nachholen_merken(nr, url, titel, geraet, grund, direkt=True):
    with _warteschlange() as d:
        alt = d.get(str(nr), {})
        d[str(nr)] = {"url": url, "titel": titel, "geraet": geraet, "grund": str(grund)[:300], "direkt": direkt,
                      "seit": alt.get("seit", time.time()), "versuche": alt.get("versuche", 0) + 1}


def guthaben_warnung(daten, env, A):
    n = sum("credit balance" in e["grund"] for e in daten.values())
    try:
        frisch = time.time() - os.path.getmtime(WARNUNG_DATEI) < 6 * 3600
    except OSError:
        frisch = False
    if n and not frisch:
        with open(WARNUNG_DATEI, "w") as f:
            f.write(str(n))
        A.telegram(env, f"⚠️ KI-Guthaben ist leer: {n} Inserate warten auf die Foto-Prüfung. Bitte aufladen: "
                        "https://console.anthropic.com/settings/billing\nDanach hole ich sie automatisch nach.")


def nachholen():
    """Alle 10 Minuten: wartende Inserate nochmal pruefen, wenn sie noch online sind."""
    grenze = time.time() - NACHHOLEN_STUNDEN * 3600
    if not load_json(NACHHOLEN, {}) or pausiert():
        return
    import altleads as A
    import foto_check
    import wii_live as L
    env = A.lade_env()
    with _warteschlange() as d:
        for nr in [k for k, e in d.items() if e["seit"] < grenze or e["versuche"] > 60]:
            del d[nr]
        warten = dict(d)
    for nr, e in list(warten.items())[:20]:
        vorher = e["versuche"]
        try:
            ergebnis = _einmal_nachholen(nr, e, env, A, L, foto_check)
        except A.Geblockt as f:
            pause_setzen(f)
            break
        except Exception as f:
            ergebnis = f"Fehler: {f}"
        with _warteschlange() as d:
            neu = d.get(nr, {})
            fehlt_noch = neu.get("versuche", 0) > vorher   # die Foto-Pruefung ist wieder ausgefallen
            if not fehlt_noch:
                d.pop(nr, None)
        print(f"{berlin():%d.%m. %H:%M} nachgeholt {e['geraet']} {nr} -> "
              f"{'wieder ausgefallen, spaeter nochmal' if fehlt_noch else ergebnis}")
        if fehlt_noch:   # Guthaben noch leer: die anderen gar nicht erst versuchen
            break
    guthaben_warnung(load_json(NACHHOLEN, {}), env, A)


def _einmal_nachholen(nr, e, env, A, L, foto_check):
    html = A.hole_detail(e["url"])
    if not html and e["url"].endswith(f"/{nr}"):   # aus dem Protokoll: nur die Nummer ist bekannt
        html = A.hole_detail(f"{A.BASE}/s-anzeige/{e['geraet'].lower()}/{nr}-279-1")
    time.sleep(2)
    preis, vb = lies_preis(html, A) if html and nr in html else (None, False)
    if not preis or reserviert(html):
        return "nicht mehr online"

    def laut(t):
        A.telegram(env, t)

    def leise(t):
        L.leise_senden(env, t)
    if e["geraet"] == "Wii":
        L.W.REFERENZ[:] = L.W.referenz_bloecke()
        a = {"id": nr, "titel": e["titel"], "url": e["url"], "preis": preis,
             "preis_text": f"{preis} €" + (" VB" if vb else ""),
             "direkt": bool(A.parse_detail(html).get("sicher")) if e["direkt"] is None else e["direkt"]}
        if not L.titel_ok(a):
            return "Titel passt nicht"
        lead, text, a = L.pruefe_inserat(a, env, datetime.now())
        if lead:
            L.als_gemeldet_merken(a)
            L.melde(a, laut, leise, B.in_gruppe)
        return text
    d = A.parse_detail(html)
    titel = e["titel"] or A.text((re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S) or [None, ""])[1])
    ad = {"ad_id": nr, "title": titel, "ad_url": e["url"], "description": d.get("beschreibung") or "",
          "price": {"amount": preis, "negotiable": vb}, "images": d.get("bilder") or []}

    def analyse(ad, pl):
        try:
            return foto_check.webhook_analyse(ad["images"], ad["title"], ad["description"], preis, pl)
        except Exception as f:   # wie im Live-Bot
            return {"gesamtwert": 0, "begruendung": f"Foto-Pruefung fehlgeschlagen: {f}"}
    return B.verarbeite(ad, B.PREISE, analyse, laut, leise) or "kein Lead"


def nachholen_aus_log(tage=5):
    """Einmalig beim Einbau, aus den Protokollen der letzten Tage: Inserate, deren Foto-Pruefung ausfiel (Guthaben
    leer), und Wii mit "verkaufe" im Titel, die bis zum 29.12. faelschlich aussortiert wurden."""
    if os.path.exists(AUS_LOG_FERTIG):
        return
    import altleads as A
    heute = datetime.now()
    daten = {f"{heute - timedelta(days=i):%d.%m.}" for i in range(tage)}
    fertig = set(re.findall(r"nachgeholt \w+ (\d+) -> (?!wieder)", "\n".join(_ende(os.path.join(HERE, "ankauf.log")))))
    funde = {}
    for zeile in _ende(os.path.join(HERE, "log.txt")):
        m = re.search(r"Anzeige (\d+).*credit balance", zeile)
        if m and zeile[:6] in daten:
            funde[m[1]] = ("", "PS4", True)
    for zeile in _ende(os.path.join(HERE, "wii_live.log")):
        m = re.match(r"\d\d\.\d\d\. \d\d:\d\d \S+ EUR (.*) \(Nr\. (\d+)\) -> (.*)", zeile)
        if m and zeile[:6] in daten and (m[3].startswith("Foto-Pruefung fehlgeschlagen") or (
                m[3].startswith("Titel passt nicht") and "verkauf" in m[1].lower())):
            funde[m[2]] = (m[1], "Wii", None)
    for nr in fertig:
        funde.pop(nr, None)
    for nr, (titel, geraet, direkt) in funde.items():
        nachholen_merken(nr, f"{A.BASE}/s-anzeige/{nr}", titel, geraet, "aus dem Protokoll", direkt)
    with open(AUS_LOG_FERTIG, "w") as f:
        f.write(str(len(funde)))
    c = Counter(g for _, g, _ in funde.values())
    print(f"Aus den letzten {tage} Tagen werden jetzt nachgeholt: {c['PS4']} PS4, {c['Wii']} Wii (dauert bis zu einer Stunde).")


# ---- 4) Zahlen ---------------------------------------------------------------------
def _ende(pfad, mb=30):
    try:
        with open(pfad, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - mb * 1024 * 1024))
            return f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []


def ps4_zahlen(zeilen, tage):
    """tage = Menge von "28.12." -> Zaehler je Weg aus log.txt"""
    z, gruende, gesehen = Counter(), Counter(), set()
    for zeile in zeilen:
        if zeile[:6] not in tage:
            continue
        m = re.search(r"Anzeige (\d+)(.*)", zeile)
        if not m or "als Verhandlungs-Lead" in zeile or "ohne Direkt kaufen" in zeile:
            if m and "als Verhandlungs-Lead" in zeile:
                z["VERHANDELN"] += 1
                z["ROT"] -= 1
            continue
        nr, rest = m.groups()
        if nr in gesehen:
            continue
        gesehen.add(nr)
        stufe = re.search(r"-> (TOP|GRUEN|GELB|ROT)\b", rest)
        if "uebersprungen" in rest:
            z["ohne Direkt kaufen"] += 1
        elif stufe:
            z[stufe.group(1)] += 1
        elif "kein Lead" in rest:
            z["aussortiert"] += 1
            gruende[re.sub(r"[\[(].*", "", rest.split("kein Lead,")[-1]).strip()[:45]] += 1
    return z, gruende


def zahlen(n=5):
    heute = datetime.now()
    tage = {f"{heute - timedelta(days=i):%d.%m.}" for i in range(n)}
    z, gruende = ps4_zahlen(_ende(os.path.join(HERE, "log.txt")), tage)
    print(f"=== PS4, letzte {n} Tage (heute angefangen) ===")
    print(f"Neue Inserate: {sum(z.values())}")
    for name, text in (("ohne Direkt kaufen", "nicht geprueft, weil ohne Direkt kaufen"),
                       ("aussortiert", "aussortiert (keine PS4, defekt, Fotos)"), ("ROT", "zu teuer"),
                       ("TOP", "Lead TOP"), ("GRUEN", "Lead GRUEN"), ("GELB", "Lead GELB"),
                       ("VERHANDELN", "Lead VERHANDELN")):
        print(f"  {z[name]:5}  {text}")
    for grund, anzahl in gruende.most_common(6):
        print(f"         {anzahl}x {grund}")
    w = Counter()
    for zeile in _ende(os.path.join(HERE, "wii_live.log")):
        if zeile[:6] in tage and " -> " in zeile:
            erg = zeile.rsplit(" -> ", 1)[1]
            w[next((s for s in ("TOP", "GRUEN", "GELB", "ROT", "Konto neu", "Titel passt nicht", "Fotos:")
                    if erg.startswith(s)), "sonstiges")] += 1
    print(f"=== Wii, letzte {n} Tage ===\n" + (", ".join(f"{k} {v}" for k, v in w.most_common()) or "keine Daten"))
    print("=== Gemeldete Leads je Tag ===")
    je_tag = {}
    for zeile in _ende(B.LEADS_DATEI):
        try:
            e = json.loads(zeile)
            je_tag.setdefault(f"{datetime.fromtimestamp(e['t']):%d.%m.}", {})[e.get("url")] = e["angebot"]
        except (ValueError, KeyError):
            pass
    for tag, leads in list(je_tag.items())[-n:]:
        print(f"  {tag} {len(leads)} Leads, zusammen {sum(leads.values()):.0f} EUR Angebotspreis")
    print(f"=== Morgenliste: {len(load_json(GEMERKT, {}))} Inserate gespeichert ===")


if __name__ == "__main__":
    if sys.argv[1:] == ["morgenliste"]:
        if berlin().hour == LISTE_UHR - 1:   # cron laeuft stuendlich um halb, so passt es Sommer wie Winter
            morgenliste()
    elif sys.argv[1:] == ["nachholen"]:
        nachholen()
    elif sys.argv[1:] == ["nachholen_aus_log"]:
        nachholen_aus_log()
    elif sys.argv[1:] == ["probe"]:
        morgenliste(probe=True)
    elif sys.argv[1:] == ["zahlen"]:
        zahlen()
    else:
        print(__doc__)
