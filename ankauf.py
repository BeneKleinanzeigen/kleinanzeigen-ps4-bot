#!/usr/bin/env python3
"""
Mehr Ankauf ohne mehr KI-Kosten (Bene, 28.12.2026: 1000 EUR Ware am Tag, Januar bis Februar).

1) Inserate ohne "Direkt kaufen" (PS4): bisher ungeprueft uebersprungen. Jetzt werden sie geprueft, wenn
   das Verkaeuferkonto mind. 6 Monate alt ist und kein Betrugs-Text drinsteht (kostenlose Vorpruefung).
2) Preis-Beobachter: Inserate, die nur zu teuer waren, werden gemerkt und in den naechsten 4 Wochen
   8x nachgeschaut (ohne KI). Erst wenn der Preis weit genug gesunken ist, laeuft die normale Pruefung.
   Nach 3 Tagen noch online: Vorschlag zum Verhandeln, 20 bis 30 % unter dem Preis (gespeicherte Auswertung).
3) Merk-Datei des Live-Bots (state.json) sicher speichern, damit sie nicht wieder kaputtgeht.

   python3 ankauf.py beobachten   faellige Inserate nachschauen (cron, alle 10 Minuten)
   python3 ankauf.py zahlen       wie viele Inserate kamen, wo gehen sie verloren, was wurde gemeldet
"""
import fcntl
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
BEOBACHTET = os.path.join(HERE, "beobachtet.json")
PAUSE_DATEI = os.path.join(HERE, "ankauf_pause")   # nach einer Ablehnung durch Kleinanzeigen
PAUSE_SEK = 2 * 3600

KONTO_TAGE = 180            # ohne "Direkt kaufen" (gleiche Grenze wie bei der Wii)
MIN_PREIS = 20
MAX_SENKUNG = 0.40          # nur merken, wenn hoechstens 40 % Nachlass bis zum Lead fehlen
TAGE = (1, 3, 5, 7, 10, 14, 21, 28)   # so viele Tage nach dem ersten Sehen wird nachgeschaut
MAX_PRO_LAUF = 8
VERHANDELN_TAG = 3          # so lange online: dann einmal 20 bis 30 % weniger bieten
NACHLASS_MIN, NACHLASS_MAX = 0.20, 0.30
VERHANDELN_STUNDEN = range(8, 22)     # deutsche Zeit, nachts keine Vorschlaege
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


# ---- 2) Preis-Beobachter -------------------------------------------------------------
@contextmanager
def _liste():
    """Liste laden, aendern lassen, speichern. Sperre, weil Live-Bot, Wii-Live und cron schreiben."""
    with _SPERRE, open(BEOBACHTET + ".lock", "w") as sperre:
        fcntl.flock(sperre, fcntl.LOCK_EX)
        daten = load_json(BEOBACHTET, {})
        yield daten
        _schreibe(BEOBACHTET, daten)


def grenzpreis(vk):
    """Hoechster Preis, bei dem ein Inserat mit diesem Verkaufswert noch gemeldet wird (GELB)."""
    ek = min(float(vk) * (1 - float(B.MARGE_GELB)), float(vk) - float(B.MIN_GEWINN))
    return (ek - float(B.VERSAND)) / float(B.GEBUEHR)


def merken(nr, url, titel, geraet, b, ohne_direkt=False, was="", genau=False, gemeldet=False):
    """Zu teures Inserat vormerken. Wirft nie einen Fehler."""
    try:
        preis, grenze = float(b["angebot"]), grenzpreis(b["vk"])
        if not url or preis <= 0 or grenze < preis * (1 - MAX_SENKUNG):
            return False
        with _liste() as d:
            alt = d.get(str(nr), {})
            d[str(nr)] = {"url": url, "titel": titel, "geraet": geraet, "preis": preis, "grenze": round(grenze, 2),
                          "seit": alt.get("seit", time.time()), "stufe": alt.get("stufe", 0),
                          "ohne_direkt": bool(ohne_direkt), "vk": float(b["vk"]), "was": was or alt.get("was", ""),
                          "genau": bool(genau), "gemeldet": bool(gemeldet or alt.get("gemeldet")),
                          "verhandelt": alt.get("verhandelt", False)}
            for k in sorted(d, key=lambda k: d[k]["seit"])[:max(0, len(d) - MAX_GEMERKT)]:
                del d[k]
        return True
    except Exception as e:
        print("Preis-Beobachter:", e)
        return False


def gebot(e, preis):
    """Bewertung zum Gebot 20 bis 30 % unter dem Preis, None wenn auch das kein Lead waere."""
    if not e.get("vk"):
        return None
    tief, hoch = math.ceil(preis * (1 - NACHLASS_MAX)), math.floor(preis * (1 - NACHLASS_MIN))
    z = B.bewerte(e["vk"], max(tief, min(hoch, B.bewerte(e["vk"], preis)["zielpreis"])))
    return None if z["stufe"] == "ROT" else z


def will_verhandeln(e, jetzt):
    return not e.get("verhandelt") and jetzt - e["seit"] >= VERHANDELN_TAG * 86400 and bool(gebot(e, e["preis"]))


def reserviert(html):
    """Kleinanzeigen versteckt die Marken "Reserviert"/"Geloescht" mit is-hidden, solange sie nicht gelten."""
    return any("is-hidden" not in k for k in re.findall(r'class="([^"]*pvap-reserved-title[^"]*)"', html))


def verhandeln(nr, e, preis, vb, env, L):
    """Vorschlag nach 3 Tagen, ohne KI: die Auswertung vom ersten Tag ist gespeichert."""
    z = gebot(e, preis)
    if not z:
        return None
    tage = int((time.time() - e["seit"]) / 86400)
    zeilen = [f"⏳ Seit {tage} Tagen online, jetzt verhandeln", B.biete_zeile(z), e.get("was") or e["titel"],
              f"Angebot {_euro(preis)} {'VB' if vb else 'Festpreis'} | {B.ek_zeile(z)} | VK {B.euro(z['vk'])}"]
    if e.get("gemeldet"):
        zeilen.append("ℹ️ Kam am ersten Tag schon als Lead, evtl. schon angeschrieben")
    if not e.get("genau"):
        zeilen.append("Fotos nur schnell geprüft, bitte selbst kurz ansehen")
    if e["ohne_direkt"]:
        zeilen.append(HINWEIS_OHNE if e["geraet"] == "PS4" else "ℹ️ ohne Sicher bezahlen")
    geraet = "Wii U" if e.get("was", "").startswith("Wii U") else e["geraet"]
    texte = ["\n".join(zeilen + [e["url"]]),
             B.verkaeufer_text({"zielpreis": int(z["angebot"])}, geraet, e["ohne_direkt"])]
    for t in texte:
        L.leise_senden(env, t)
    B.in_gruppe(texte)
    B.lead_merken("VERHANDELN", e["geraet"], e["url"], z)
    return int(z["angebot"])


def faellig(daten, jetzt):
    """Nummern, die jetzt nachgeschaut werden, die am laengsten ueberfaelligen zuerst."""
    nacht = datetime.fromtimestamp(jetzt, ZoneInfo("Europe/Berlin")).hour not in VERHANDELN_STUNDEN
    offen = [(e["seit"] + TAGE[e["stufe"]] * 86400, nr) for nr, e in daten.items()
             if e["stufe"] < len(TAGE) and not (nacht and will_verhandeln(e, jetzt))]
    return [nr for t, nr in sorted(offen) if t <= jetzt][:MAX_PRO_LAUF]


def lies_preis(html, A):
    m = re.search(r'id="viewad-price"[^>]*>(.*?)</', html, re.S)
    roh = A.text(m.group(1)) if m else ""
    return A.zahl(roh), bool(re.search(r"\bVB\b", roh))


def _euro(x):
    return f"{x:g} €".replace(".", ",")


def pruefe_gesenkt(nr, e, html, preis, vb, env, A, L):
    """Preis ist jetzt im Rahmen: normale Pruefung mit Fotos und Meldung wie im Live-Betrieb."""
    gesenkt = f"📉 Preis gesenkt: {_euro(e['preis'])} → {_euro(preis)}"

    def laut(t):
        A.telegram(env, t)

    def leise(t):
        L.leise_senden(env, t)
    if e["geraet"] == "Wii":
        L.W.REFERENZ[:] = L.W.referenz_bloecke()
        a = {"id": nr, "titel": e["titel"], "url": e["url"], "preis": preis,
             "preis_text": f"{preis} €" + (" VB" if vb else ""), "direkt": not e["ohne_direkt"], "gesenkt": gesenkt}
        lead, text, a = L.pruefe_inserat(a, env, datetime.now())
        print(f"     Wii {nr}: {text}")
        if lead:
            L.als_gemeldet_merken(a)
            return L.melde(a, laut, leise, B.in_gruppe)
        return None
    import foto_check
    d = A.parse_detail(html)
    if e["ohne_direkt"] and vorpruefung({}, d, A.WARN_WOERTER):
        return None
    ad = {"ad_id": nr, "title": e["titel"], "ad_url": e["url"], "description": d.get("beschreibung") or "",
          "price": {"amount": preis, "negotiable": vb}, "images": d.get("bilder") or [],
          "_ohne_direkt": e["ohne_direkt"],
          "_hinweis": gesenkt + ("\n" + HINWEIS_OHNE if e["ohne_direkt"] else "")}

    def analyse(ad, pl):
        return foto_check.webhook_analyse(ad["images"], ad["title"], ad["description"], preis, pl)
    return B.verarbeite(ad, B.PREISE, analyse, laut, leise)


def beobachten():
    if pausiert():
        return
    import altleads as A
    import wii_live as L
    jetzt = time.time()
    with _liste() as d:
        for nr in [k for k, e in d.items() if e["stufe"] >= len(TAGE)]:
            del d[nr]
        dran = {nr: dict(d[nr]) for nr in faellig(d, jetzt)}
        for nr in dran:   # vorher weiterzaehlen: ein Fehler fuehrt nie zur Dauerschleife
            alter = (jetzt - d[nr]["seit"]) / 86400
            d[nr]["stufe"] = max(d[nr]["stufe"] + 1, sum(t <= alter for t in TAGE))
    env = A.lade_env()
    for nr, e in dran.items():
        try:
            html = A.hole_detail(e["url"])
            time.sleep(3)
            preis, vb = lies_preis(html, A) if html and nr in html else (None, False)
            if not preis:
                ergebnis, weg = "weg oder ohne Preis", True
            elif preis > e["grenze"]:
                ergebnis, weg = f"{_euro(preis)}, noch zu teuer (Lead bis {_euro(int(e['grenze']))})", False
                if will_verhandeln(e, jetzt) and not reserviert(html):
                    with _liste() as d:   # vor dem Senden merken: nie zweimal vorschlagen
                        if nr in d:
                            d[nr]["verhandelt"] = True
                    ziel = verhandeln(nr, e, preis, vb, env, L)
                    ergebnis += f", Vorschlag {ziel} € verschickt" if ziel else ""
            else:
                stufe = pruefe_gesenkt(nr, e, html, preis, vb, env, A, L)
                ergebnis = f"Preis {_euro(e['preis'])} -> {_euro(preis)}: {stufe or 'kein Lead'}"
                neu = load_json(BEOBACHTET, {}).get(nr, {})
                weg = neu.get("preis") == e["preis"]   # sonst frisch vorgemerkt: weiter beobachten
        except A.Geblockt as f:
            pause_setzen(f)
            print(f"{datetime.now():%d.%m. %H:%M} Kleinanzeigen hat abgelehnt (Code {f}), 2 Stunden Pause")
            return
        except Exception as f:
            ergebnis, weg = f"Fehler: {f}", False
        print(f"{datetime.now():%d.%m. %H:%M} {e['geraet']} {nr} {e['titel'][:40]} -> {ergebnis}")
        if weg:
            with _liste() as d:
                d.pop(nr, None)


# ---- 3) Zahlen ---------------------------------------------------------------------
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
    print(f"=== Preis-Beobachter: {len(load_json(BEOBACHTET, {}))} Inserate vorgemerkt ===")


if __name__ == "__main__":
    if sys.argv[1:] == ["beobachten"]:
        beobachten()
    elif sys.argv[1:] == ["zahlen"]:
        zahlen()
    else:
        print(__doc__)
