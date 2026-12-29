#!/usr/bin/env python3
"""
Mehr Ankauf ohne mehr KI-Kosten (Bene, 28.12.2026: 1000 EUR Ware am Tag, Januar bis Februar).

1) PS4 ohne "Direkt kaufen": kostenlose Vorpruefung (Konto ab 6 Monaten, kein Betrugs-Text), dann wie alle anderen.
   Der Verkaeufer-Text fragt nach "Sicher bezahlen". Schalter: PS4_OHNE_DIREKTKAUF.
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
NEUE_PREISE_FERTIG = os.path.join(HERE, "neue_preise_fertig")
GESEHEN_FERTIG = os.path.join(HERE, "liste_gesehen_fertig")
NEUE_LEADS = os.path.join(HERE, "neue_leads.json")
AUS_LOG_FERTIG = os.path.join(HERE, "aus_log_fertig")
JUNGE_KONTEN_FERTIG = os.path.join(HERE, "junge_konten_fertig")
NACHHOLEN_STUNDEN = 48
GEMERKT = os.path.join(HERE, "morgenliste.json")
PAUSE_DATEI = os.path.join(HERE, "ankauf_pause")   # nach einer Ablehnung durch Kleinanzeigen
PAUSE_SEK = 2 * 3600

KONTO_TAGE = 180            # ohne "Direkt kaufen" (gleiche Grenze wie bei der Wii)
MIN_PREIS = 20
# Bene, 29.12.: PS4 ohne "Direkt kaufen" pruefen, wenn das Konto 6 Monate alt ist, und nach "Sicher bezahlen" fragen.
PS4_OHNE_DIREKTKAUF = True
LISTE_MIN_GEWINN = 0        # EUR Gewinn zum vollen Angebotspreis
LISTE_TAGE = 4
LISTE_UHR = 8               # deutsche Zeit, geprueft wird ab 7:30
MAX_LISTE = 200
NACHLASS_MIN, NACHLASS_MAX = 0.20, 0.30
VORLAGE = ("Hallo, ich interessiere mich für deine Konsole. Würdest du sie mir für ___ € plus Versand verkaufen? "
           "Ich könnte direkt bezahlen. Viele Grüße")
MAX_GEMERKT = 4000
VORLAGE_OHNE = "⚠️ = PS4 ohne „Direkt kaufen“: nicht überweisen, erst nach „Sicher bezahlen“ fragen:"
# "Sicher bezahlen" geht auch ohne "Direkt kaufen": https://themen.kleinanzeigen.de/sicher-bezahlen/
HINWEIS_NACHGEHOLT = "🔄 Nachgeholt: kein neues Inserat, aber eben geprüft und noch frei"
HINWEIS_OHNE = "⚠️ OHNE „Direkt kaufen“: erst nach „Sicher bezahlen“ fragen, nicht überweisen"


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
        ohne_direkt_kennzeichnen(ad, A.text(html))
        return True
    except Exception as e:
        log(f"Vorpruefung fehlgeschlagen: {e}")
        return False


def ohne_direkt_kennzeichnen(ad, text):
    ad["_ohne_direkt"] = True
    ad["_hinweis"] = HINWEIS_OHNE + ("\nNur Abholung: der Verkäufer muss erst Versand anbieten" if nur_abholung(text) else "")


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


def aktiv(html):
    """True: sicher noch frei. False: geloescht, reserviert oder pausiert. None: die Seite verraet es nicht.
    Die Texte "Geloescht"/"Reserviert" blendet erst der Browser ein, im Quelltext stehen nur diese Schalter
    (am 29.12. an 35 echten Seiten nachgesehen: 18 geloescht, 7 reserviert, 10 frei)."""
    stand = [set(re.findall(rf"\b{k}[\"']?\s*:\s*(true|false)", html))
             for k in ("showDeletedVeil", "showPausedVeil", "adExpired")]
    if any("true" in x for x in stand) or any(
            "is-hidden" not in k for k in re.findall(r'class="([^"]*pvap-reserved-title[^"]*)"', html)):
        return False
    return True if stand[0] and stand[1] else None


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
        zeilen.append(HINWEIS_OHNE if e["geraet"] == "PS4" else "ℹ️ ohne Sicher bezahlen")
    geraet = "Wii U" if e["was"].startswith("Wii U") else e["geraet"]
    return ("\n".join(zeilen + [e["url"]]),
            B.verkaeufer_text(z, geraet, e["ohne_direkt"] and geraet == "PS4"))


def kurz_text(i, e, preis, vb, link=False):
    """Zwei Zeilen je Inserat, damit viele in eine Nachricht passen. link=True: der Titel ist der Link (Telegram)."""
    z = gebot(e["vk"], preis)
    was = html_.escape(e["was"] or e["titel"]) if link else e["was"] or e["titel"]
    zusatz = (" ⚠️" if e["geraet"] == "PS4" else " (ohne Sicher bezahlen)") if e["ohne_direkt"] else ""
    zusatz += " (kam schon als Lead)" if e["gemeldet"] else ""
    return (f"{i}. " + (f'<a href="{html_.escape(e["url"])}">{was}</a>' if link else was) + zusatz
            + f"\n{'📉 ' if preis < e['preis'] else ''}{_euro(preis)}{' VB' if vb else ''}, 🤝 biete {z['angebot']} € "
              f"= {B.ganz(z['gewinn'])} € Gewinn" + ("" if link else "\n" + e["url"]))


def sichtbar(t):
    """Laenge, wie Telegram sie zaehlt (Grenze 4096): ohne Formatierung und Link-Adressen, Emojis doppelt."""
    return len(html_.unescape(re.sub(r"<[^>]+>", "", t)).encode("utf-16-le")) // 2


def telegram_liste(kopf, zeilen, daten, vorlagen):
    """Moeglichst alles in EINER Nachricht: mit fertigem Text je Inserat, wenn das passt, sonst kurz mit einer
    Vorlage am Ende. Erst wenn auch das nicht reicht (etwa ab 40 Inseraten), werden es mehrere."""
    lang = [html_.escape(kopf)]
    for i, (nr, preis, vb) in enumerate(zeilen, 1):
        block, text_ = eintrag_text(i, daten[nr], preis, vb)
        lang.append(f"{html_.escape(block)}\n<code>{html_.escape(text_)}</code>")
    lang = pakete(lang, 4000)
    if len(lang) == 1:
        return lang
    return pakete([html_.escape(kopf)] + [kurz_text(i, daten[nr], preis, vb, link=True)
                                          for i, (nr, preis, vb) in enumerate(zeilen, 1)]
                  + [f"{html_.escape(t)}\n<code>{html_.escape(v)}</code>" for t, v in vorlagen], 4000)


def pakete(bloecke, laenge=3500):
    """Bloecke zu moeglichst wenigen Nachrichten zusammenfassen, ohne einen Block zu zerschneiden."""
    out = []
    for b in bloecke:
        if out and sichtbar(out[-1]) + sichtbar(b) + 2 <= laenge:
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


def seite_laden(A, nr, e):
    """Laedt das Inserat. Ist aus dem Protokoll nur die Nummer bekannt, wird der richtige Link nachgetragen."""
    html = A.hole_detail(e["url"])
    if e["url"].endswith(f"/{nr}"):
        if not html:
            html = A.hole_detail(f"{A.BASE}/s-anzeige/{e['geraet'].lower()}/{nr}-279-1")
        m = re.search(r'<link[^>]*rel="canonical"[^>]*href="(https://www\.kleinanzeigen\.de/s-anzeige/[^"]+)"', html or "")
        if m and nr in m[1]:
            e["url"] = m[1]
    return html


def pruefe_online(daten, nummern, A):
    """-> (online: [(nr, preis, vb)], weg: [nr], offen: [nr]). Laedt nur die Seiten, keine KI."""
    online, weg, unklar = [], [], []
    for i, nr in enumerate(nummern):
        try:
            html = seite_laden(A, nr, daten[nr])
        except A.Geblockt as f:
            pause_setzen(f)
            print(f"Kleinanzeigen hat abgelehnt (Code {f}), {len(nummern) - i} Inserate bleiben fuer morgen")
            return online, weg, unklar + list(nummern[i:])
        time.sleep(3)
        preis, vb = lies_preis(html, A) if html and nr in html else (None, False)
        frei = aktiv(html) if preis else False
        if frei:
            online.append((nr, preis, vb))
        elif frei is None:
            unklar.append(nr)
        else:
            weg.append(nr)
    if len(weg) >= 5 and not online:   # dass alle weg sind, ist unwahrscheinlich: eher ein Ladefehler
        return [], [], list(nummern)
    return online, weg, unklar


def morgenliste(probe=False):
    """probe=True: nur anzeigen, nichts verschicken und nichts loeschen."""
    import altleads as A
    heute = berlin().date()
    daten = load_json(GEMERKT, {})
    nummern = dran(daten, heute)
    # Was sich mehrere Tage nicht pruefen liess, faellt weg, sonst verstopft es die Liste.
    alt = [nr for nr in nummern if daten[nr]["seit"] < time.time() - (LISTE_TAGE + 4) * 86400]
    if alt and not probe:
        with _liste() as d:
            for nr in alt:
                d.pop(nr, None)
    nummern = [nr for nr in nummern if nr not in alt][:MAX_LISTE]
    if not nummern:
        print(f"{berlin():%d.%m. %H:%M} Morgenliste: nichts zu pruefen")
        return
    liste_schicken(daten, nummern, A, f"☀️ Morgenliste: {{}} Inserate von vor {LISTE_TAGE} Tagen, noch online",
                   "die kommen morgen", LISTE_UHR, probe)


def liste_schicken(daten, nummern, A, titel, offen_text, uhr=None, probe=False):
    online, weg, offen = pruefe_online(daten, nummern, A)
    if uhr and not probe:   # die zweite Runde soll genau zur vollen Stunde fertig sein
        ziel = berlin().replace(hour=uhr, minute=0, second=0, microsecond=0) - timedelta(seconds=4 * len(online))
        time.sleep(max(0, (ziel - berlin()).total_seconds()))
    # Direkt vor dem Verschicken nochmal: in der Zwischenzeit kann etwas verkauft worden sein.
    online, weg2, offen2 = pruefe_online(daten, [nr for nr, _, _ in online], A)
    weg, offen = weg + weg2, offen + offen2
    print(f"{berlin():%d.%m. %H:%M} Liste: {len(online)} online, {len(weg)} weg, {len(offen)} nicht geprueft")
    zeilen = [(nr, preis, vb) for nr, preis, vb in online
              if B.bewerte(daten[nr]["vk"], preis)["gewinn"] >= LISTE_MIN_GEWINN]   # Preis kann gestiegen sein
    zeilen.sort(key=lambda x: -gebot(daten[x[0]]["vk"], x[1])["gewinn"])
    kopf = titel.format(len(zeilen))
    if weg:
        kopf += f"\n{len(weg)} sind inzwischen verkauft, reserviert oder gelöscht"
    if offen:
        kopf += f"\n⚠️ {len(offen)} konnte ich nicht prüfen, {offen_text}"
    vorlagen = [("✍️ Text zum Kopieren, Preis einsetzen:", VORLAGE)] if zeilen else []
    if any(daten[nr]["ohne_direkt"] and daten[nr]["geraet"] == "PS4" for nr, _, _ in zeilen):
        vorlagen.append((VORLAGE_OHNE, B.sicher_text("___")))
    tele = telegram_liste(kopf, zeilen, daten, vorlagen)
    gruppe = "\n\n".join([kopf] + [kurz_text(i, daten[nr], preis, vb) for i, (nr, preis, vb) in enumerate(zeilen, 1)])
    if probe:
        print("\n\n".join(tele))
        return
    env = A.lade_env()
    for t in tele:
        telegram_html(env, t)
    with _liste() as d:   # erst nach dem Senden loeschen: bei einem Fehler kommt alles morgen
        for nr in set(nummern) - set(offen):
            d.pop(nr, None)
    # WhatsApp erlaubt 65.000 Zeichen, also immer eine Liste. Die Texte einzeln, dort laesst sich nur Ganzes kopieren.
    B.in_gruppe([gruppe] + [VORLAGE] * bool(zeilen) + [f"{t}\n{v}" for t, v in vorlagen[1:]])


# Neue Preise vom 29.12.: Fat und Slim zaehlen je 10 EUR mehr (Vermietung), Pro 22. Welche Konsole es war, steht
# nicht im Protokoll, darum ueberall vorsichtig + 10. Spiele (4 statt 3 EUR) sind nicht eingerechnet.
def _ps4_mit_neuen_preisen(tage, plus, bis):
    """Vor dem Zeitpunkt `bis` aussortierte PS4 -> ({nr: (Bewertung, Zeit, was)}, {schon gemeldete nr})"""
    funde, gemeldet = {}, set()
    for zeile in _ende(os.path.join(HERE, "log.txt")):
        m = re.search(r"Anzeige (\d+): Angebot ([\d.]+) EUR, VK ([\d.]+) EUR,.*-> ROT\b[ |]*([^\[]*)", zeile)
        if not m:
            m = re.search(r"Anzeige (\d+): als Verhandlungs-Lead", zeile)
            if m:
                gemeldet.add(m[1])
            continue
        try:
            t = datetime.strptime(f"{bis.year} {zeile[:15]}", "%Y %d.%m. %H:%M:%S").replace(tzinfo=bis.tzinfo)
        except ValueError:
            continue
        if t > bis + timedelta(days=30):   # Jahreswechsel
            t = t.replace(year=t.year - 1)
        b = B.bewerte(float(m[3]) + plus, float(m[2]))
        if timedelta(0) <= bis - t <= timedelta(days=tage) and b["angebot"] > 0 and b["gewinn"] >= LISTE_MIN_GEWINN:
            funde[m[1]] = (b, t.timestamp(), m[4].strip()[:90])
    return funde, gemeldet


def _eintrag_aus_log(nr, fund, alt, gemeldet, A):
    b, t, was = fund
    return {"url": alt.get("url") or f"{A.BASE}/s-anzeige/{nr}", "titel": alt.get("titel") or "PS4",
            "geraet": "PS4", "preis": float(b["angebot"]), "vk": float(b["vk"]), "was": alt.get("was") or was,
            "seit": t, "ohne_direkt": False, "genau": False, "gemeldet": nr in gemeldet}


def neue_preise(tage=5, plus=10):
    """Einmalig beim Einbau: PS4 der letzten Tage neu durchrechnen, ohne KI. Alles ab 0 EUR kommt in die Morgenliste."""
    if os.path.exists(NEUE_PREISE_FERTIG):
        return
    import altleads as A
    funde, gemeldet = _ps4_mit_neuen_preisen(tage, plus, berlin())
    leads = []
    with _liste() as d:
        for nr, e in d.items():
            if e["geraet"] == "PS4" and nr not in funde:   # seit dem Einbau heute gespeichert, noch alte Preise
                e["vk"] += plus
        for nr, fund in funde.items():
            d[nr] = _eintrag_aus_log(nr, fund, d.get(nr, {}), gemeldet, A)
            if fund[0]["stufe"] != "ROT" and nr not in gemeldet:
                leads.append(nr)
    _schreibe(NEUE_LEADS, leads)
    with open(NEUE_PREISE_FERTIG, "w") as f:
        f.write(str(len(funde)))
    print(f"Neue Preise: {len(funde)} PS4 der letzten {tage} Tage liegen jetzt bei 0 EUR Gewinn oder besser und kommen "
          f"4 Tage nach dem Einstellen in die Morgenliste.\n{len(leads)} davon waeren jetzt ein Lead. Ich pruefe, ob sie "
          "noch online sind, und schicke sie in etwa 10 bis 20 Minuten als Liste.")


def liste_gesehen(tage=5, plus=10):
    """Einmalig beim Einbau: Die PS4 aus der Liste vom 29.12. mittags hat Bene schon alle angesehen, sie sollen in
    keiner Morgenliste mehr auftauchen."""
    if os.path.exists(GESEHEN_FERTIG) or not os.path.exists(NEUE_PREISE_FERTIG):
        return
    funde, gemeldet = _ps4_mit_neuen_preisen(tage, plus, berlin(os.path.getmtime(NEUE_PREISE_FERTIG)))
    gesehen = {nr for nr, f in funde.items() if f[0]["stufe"] != "ROT" and nr not in gemeldet}
    with _liste() as d:
        for nr in gesehen:
            d.pop(nr, None)
        rest = len(d)
    _schreibe(NEUE_LEADS, [])
    with open(GESEHEN_FERTIG, "w") as f:
        f.write(str(len(gesehen)))
    print(f"Die {len(gesehen)} PS4 aus der Liste von heute Mittag kommen nicht noch einmal. "
          f"{rest} andere Inserate warten auf die Morgenliste.")


def neue_leads():
    """Die Leads aus neue_preise() sofort als eigene Liste schicken. Danach stehen sie nicht mehr in der Morgenliste."""
    import altleads as A
    daten = load_json(GEMERKT, {})
    nummern = [nr for nr in load_json(NEUE_LEADS, []) if nr in daten]
    if not nummern:
        return
    _schreibe(NEUE_LEADS, [])
    liste_schicken(daten, nummern, A, "🆕 {} PS4 der letzten Tage sind mit den neuen Preisen ein Lead, gerade geprüft und noch frei",
                   "die kommen in der Morgenliste")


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
    html = seite_laden(A, nr, e)
    time.sleep(2)
    preis, vb = lies_preis(html, A) if html and nr in html else (None, False)
    if not preis or not aktiv(html):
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
            a["zusatz"] = HINWEIS_NACHGEHOLT
            L.als_gemeldet_merken(a)
            L.melde(a, laut, leise, B.in_gruppe)
        return text
    d = A.parse_detail(html)
    titel = e["titel"] or A.text((re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S) or [None, ""])[1])
    ad = {"ad_id": nr, "title": titel, "ad_url": e["url"], "description": d.get("beschreibung") or "",
          "price": {"amount": preis, "negotiable": vb}, "images": d.get("bilder") or []}
    if not e["direkt"]:
        grund = vorpruefung(ad, d, A.WARN_WOERTER)
        if grund:
            return grund
        ohne_direkt_kennzeichnen(ad, A.text(html))
    ad["_hinweis"] = "\n".join(filter(None, [HINWEIS_NACHGEHOLT, ad.get("_hinweis")]))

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


def junge_konten_aus_log(tage=5):
    """Einmalig beim Einbau: Wii mit "Sicher bezahlen", die am Kontoalter scheiterten und jetzt alt genug sind."""
    if os.path.exists(JUNGE_KONTEN_FERTIG):
        return
    import altleads as A
    import wii_live as L
    heute, n = datetime.now(), 0
    daten = {f"{heute - timedelta(days=i):%d.%m.}" for i in range(tage)}
    for zeile in _ende(os.path.join(HERE, "wii_live.log")):
        m = re.match(r"\d\d\.\d\d\. \d\d:\d\d \S+ EUR (.*) \(Nr\. (\d+)\) -> Konto neu "
                     r"\(seit (\d\d\.\d\d\.\d{4}), mit Sicher bezahlen", zeile)
        if m and zeile[:6] in daten and not L.W.konto_zu_neu(datetime.strptime(m[3], "%d.%m.%Y"), True, heute):
            nachholen_merken(m[2], f"{A.BASE}/s-anzeige/{m[2]}", m[1], "Wii", "aus dem Protokoll", True)
            n += 1
    with open(JUNGE_KONTEN_FERTIG, "w") as f:
        f.write(str(n))
    print(f"Wii: Konten mit Sicher bezahlen gelten jetzt ab {L.W.KONTO_TAGE_SICHER} Tagen. "
          f"{n} Inserate der letzten {tage} Tage werden darum nachgeprueft.")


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
    elif sys.argv[1:] == ["junge_konten_aus_log"]:
        junge_konten_aus_log()
    elif sys.argv[1:] == ["neue_preise"]:
        neue_preise()
    elif sys.argv[1:] == ["neue_leads"]:
        neue_leads()
    elif sys.argv[1:] == ["liste_gesehen"]:
        liste_gesehen()
    elif sys.argv[1:] == ["probe"]:
        morgenliste(probe=True)
    elif sys.argv[1:] == ["zahlen"]:
        zahlen()
    else:
        print(__doc__)
