#!/usr/bin/env python3
"""
Gemeinsame Foto-Pruefung fuer PS4-Inserate (Alt-Suche UND Live-Bot).

Ablauf (2 Stufen, damit es guenstig bleibt):
  1. Schneller Check mit Claude Haiku 5.5 fuer jedes Inserat.
  2. Nur wenn danach die Marge reicht: genaue Pruefung mit Claude Sonnet 5.5.
     Das Ergebnis von Sonnet zaehlt.

Regeln (Bene, 13.12.2026):
  - Es zaehlt NUR, was auf den Fotos zu sehen ist. Text und Felder zaehlen nicht.
  - Die KI beschreibt jedes Foto einzeln. Controller = hoechste Anzahl auf EINEM Foto
    (so wird nichts doppelt gezaehlt).
  - Slim/Pro nur, wenn alle Fotos mit Konsole dieselbe Variante zeigen. Sonst FAT.
  - Keine PS4 auf den Fotos, nur Teile/Gehaeuse, PS3/PS5 ... -> Wert 0.
  - Stockbilder oder mehrere Konsolen -> FAT, hoechstens 1 Controller, keine Spiele.

Test von Hand:  python3 foto_check.py <Inserat-Link oder Nummer>
"""
import base64
import json
import os
import re
import sys
import time

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
API = "https://api.anthropic.com/v1/messages"
MODELL_SCHNELL = "claude-haiku-5-5"
MODELL_GENAU = "claude-sonnet-5-5"
ERSATZ = {"claude-haiku-5-5": "claude-haiku-4-5-20251001", "claude-sonnet-5-5": "claude-sonnet-5"}
MAX_FOTOS = 8
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

PROMPT = """Du pruefst die FOTOS eines Kleinanzeigen-Inserats fuer einen Ankaeufer von PS4-Konsolen.
Du bekommst absichtlich KEINEN Titel und KEINE Beschreibung. Beurteile nur, was auf den Fotos
wirklich zu sehen ist. Rate nicht.

So erkennst du die PS4-Varianten (genau hinschauen!):
- FAT (Original, CUH-10xx/11xx/12xx): flacher Quader mit schraeg angeschnittenen Seiten
  (Parallelogramm-Form). Oberseite ZWEIGETEILT: ein Teil matt, ein Teil glaenzend (Hochglanz).
  Leuchtstreifen (Lightbar) entlang der Oberseite zwischen den beiden Teilen. Disc-Schlitz vorne
  im Spalt. Zwei sehr flache Beruehrungstasten vorne im Spalt.
- Slim (CUH-2xxx): kleiner und duenner als FAT, durchgehend MATT, Ecken deutlich ABGERUNDET,
  keine glaenzende Haelfte, zwei kleine runde PHYSISCHE Tasten vorne, KEIN Leuchtstreifen oben.
  Oft ein PlayStation-Logo mittig auf der Oberseite.
- Pro (CUH-7xxx): deutlich GROESSER und hoeher, DREI gestapelte Schichten (wie ein Sandwich mit
  drei Lagen), durchgehend matt, Disc-Schlitz vorne. Nur "Pro", wenn die drei Schichten klar zu
  sehen sind.
Wenn eine PS4 zu sehen ist, du die Variante aber nicht sicher erkennst: "unklar". "keine" nur, wenn auf dem Foto gar keine Konsole ist.

Original Sony DualShock 4 Controller: runde PS-Logo-Taste in der Mitte unten, grosses Touchpad oben
in der Mitte, Lightbar an der Oberkante, "SONY"-Schriftzug. Zaehle in controller_schwarz /
controller_farbig NUR solche Original-Controller.
- controller_farbig = Original-Controller in jeder Farbe ausser schwarz, auch Special/Limited
  Editions (Camo, Gold, Weiss, Rot, Motiv-Editionen usw.).
- controller_nachbau = alle anderen Controller: No-Name, Nachbauten, Scuff, Nacon, Pro-Controller
  mit Paddles hinten, umgebaute/lackierte Controller, alles ohne Sony-Logo oder Touchpad.
  Im Zweifel ist es ein Nachbau.
Zaehle Controller nur, wenn du sie wirklich siehst. Kein Controller sichtbar = 0.

Spiele: PS4- UND PS5-Spiele zaehlen beide mit. Zaehle jede Spielhuelle bzw. Disc einzeln, auch wenn sie gestapelt oder nebeneinander
liegen (jeder Huellenruecken = 1 Spiel). Zaehle genau, nicht schaetzen.

Beschreibe JEDES Foto einzeln (Foto 1, Foto 2, ...): Was ist zu sehen? Welche Konsole (FAT, Slim,
Pro, keine, unklar, andere)? Wie viele Original-Controller sind AUF DIESEM Foto zu sehen?
echtes_foto = false, wenn es wie ein Werbe-/Katalog-/Internetbild aussieht.

Antworte NUR mit diesem JSON, ohne Text davor oder danach:
{{"fotos": [{{"nr": 1, "zeigt": "kurz, deutsch", "echtes_foto": true, "konsole": "FAT|Slim|Pro|keine|unklar|andere",
   "merkmale": "woran erkannt", "controller_schwarz": 0, "controller_farbig": 0, "controller_nachbau": 0, "spiele": 0}}],
 "andere_konsole": "", "nur_teile": false, "defekt_verdacht": false,
 "kurz": "Gesamteindruck, max 15 Woerter, deutsch"}}"""


def api_key():
    k = os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_KEY")
    if k:
        return k
    p = os.path.join(HERE, ".env")
    if os.path.exists(p):
        for z in open(p, encoding="utf-8"):
            z = z.strip()
            if "=" in z and not z.startswith("#"):
                name, wert = z.split("=", 1)
                if name.replace("export ", "").strip() in ("ANTHROPIC_API_KEY", "ANTHROPIC_KEY"):
                    return wert.strip().strip('"').strip("'")
    return None


def bild_b64(url):
    try:
        r = requests.get(url, timeout=20, headers={"User-Agent": UA})
        if r.status_code != 200 or len(r.content) < 2000:
            return None
        typ = r.headers.get("Content-Type", "image/jpeg").split(";")[0]
        if typ not in ("image/jpeg", "image/png", "image/webp", "image/gif"):
            typ = "image/jpeg"
        return {"type": "base64", "media_type": typ, "data": base64.b64encode(r.content).decode()}
    except Exception:
        return None


def lade_bilder(urls):
    bilder = []
    for u in (urls or [])[:MAX_FOTOS]:
        if isinstance(u, dict):
            u = u.get("url") or u.get("src") or ""
        b = bild_b64(u) if u else None
        if b:
            bilder.append(b)
    return bilder


def frage(modell, bilder, titel, beschreibung, key):
    inhalt = []
    for i, b in enumerate(bilder, 1):
        inhalt += [{"type": "text", "text": f"Foto {i}:"}, {"type": "image", "source": b}]
    # Titel/Beschreibung gehen bewusst NICHT an die KI (sonst uebernimmt sie "Pro" oder
    # "2 Controller" aus dem Text, obwohl es auf den Fotos nicht zu sehen ist).
    prompt = PROMPT.replace("{{", "{").replace("}}", "}")
    body = {"model": modell, "max_tokens": 8000,
            "messages": [{"role": "user", "content": inhalt + [{"type": "text", "text": prompt}]}]}
    fehler = ""
    for versuch in range(4):
        try:
            r = requests.post(API, json=body, timeout=180, headers={
                "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
            if r.status_code in (400, 404) and body["model"] in ERSATZ:
                fehler = f"{body['model']} abgelehnt: {r.text[:150]}"
                body["model"] = ERSATZ[body["model"]]
                continue
            if r.status_code in (429, 500, 529):
                time.sleep(15 * (versuch + 1))
                continue
            if r.status_code != 200:
                return None, f"Claude-Fehler {r.status_code}: {r.text[:150]}"
            j = r.json()
            if j.get("stop_reason") == "refusal":
                return None, "Claude hat abgelehnt"
            txt = "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")
            return json.loads(txt[txt.find("{"):txt.rfind("}") + 1]), body["model"]
        except Exception as e:
            fehler = str(e)[:100]
            time.sleep(5)
    return None, "Claude nicht erreichbar " + fehler


def _n(x, mx):
    try:
        return max(0, min(int(x or 0), mx))
    except (TypeError, ValueError):
        return 0


# Nur der TITEL zaehlt hier (Beschreibungen enthalten oft "kompatibel" o.ae. fuer Zubehoer)
NACHBAU_TEXT = re.compile(r"scuf+|no[\s-]?name|nachbau|drittanbieter|nicht original|\bnacon\b")


def bewerte(j, titel, pl, beschreibung=""):
    """Aus der Foto-Beschreibung den Wert nach Preisliste rechnen (vorsichtig)."""
    fotos = [f for f in (j.get("fotos") or []) if isinstance(f, dict)]
    echte = [f for f in fotos if f.get("echtes_foto") is not False]
    stock = len(echte) < len(fotos)
    konsolen = [str(f.get("konsole", "")).strip().lower() for f in echte]
    ps4 = [k for k in konsolen if k in ("fat", "slim", "pro")]
    unklar = "unklar" in konsolen  # PS4 zu sehen, Variante aber nicht erkennbar -> FAT rechnen
    andere_titel = re.search(r"\b(ps\s?[1235]|playstation\s?[1235]|ps\s?vita|xbox|switch|wii|nintendo)\b",
                             (titel or "").lower())
    erg = {"fotos_anzahl": len(fotos), "kurz": j.get("kurz", ""), "fotos": fotos}

    grund = None
    if not ps4 and not unklar:
        grund = "keine PS4-Konsole auf den Fotos"
    elif "andere" in konsolen or j.get("andere_konsole"):
        grund = f"andere Konsole ({j.get('andere_konsole') or 'auf Fotos'})"
    elif andere_titel:
        grund = f"andere Konsole im Titel ({andere_titel.group(0)})"
    elif j.get("nur_teile") is True:
        grund = "nur Teile/Gehaeuse"
    elif j.get("defekt_verdacht") is True:
        grund = "Defekt-Verdacht"
    if grund:
        erg.update(ist_ps4=False, grund=grund, variante="-", controller=0, spiele=0, wert=0,
                   konsolen_wert=0, controller_wert=0, spiele_wert=0)
        return erg

    mehrere = len(set(ps4)) > 1
    var = ps4[0] if len(set(ps4)) == 1 and not stock else "fat"
    if not ps4:
        mehrere = True  # nur "unklar": vorsichtig als FAT
    # Pro nur, wenn Fotos UND Titel "Pro" sagen (eine Pro ist teuer, Fehler kosten viel)
    if var == "pro" and not re.search(r"\bpro\b", (titel or "").lower()):
        var = "fat"
    variante = {"fat": "PS4", "slim": "PS4 Slim", "pro": "PS4 Pro"}[var]
    # Controller: hoechste Anzahl auf EINEM echten Foto (nichts doppelt)
    best = max(echte, key=lambda f: _n(f.get("controller_schwarz"), 4) + _n(f.get("controller_farbig"), 4))
    schwarz, farbig = _n(best.get("controller_schwarz"), 4), _n(best.get("controller_farbig"), 4)
    spiele = max(_n(f.get("spiele"), 20) for f in echte)
    if stock or len(set(ps4)) > 1:
        schwarz, farbig, spiele = min(schwarz + farbig, 1), 0, 0
    # Steht im Titel, dass ein Controller kein Original ist, einen Controller abziehen
    if NACHBAU_TEXT.search((titel or "").lower()):
        if farbig:
            farbig -= 1
        elif schwarz:
            schwarz -= 1
    kw = pl["console"][variante]
    cw = schwarz * pl["controller"]["schwarz"] + farbig * pl["controller"]["farbig"]
    sw = spiele * pl.get("game_flat_price", 3)
    erg.update(ist_ps4=True, grund=None, variante=variante, controller=schwarz + farbig,
               controller_schwarz=schwarz, controller_farbig=farbig, spiele=spiele,
               konsolen_wert=kw, controller_wert=cw, spiele_wert=sw, wert=kw + cw + sw,
               vorsichtig=bool(stock or mehrere))
    return erg


RANG = {"PS4": 0, "PS4 Slim": 1, "PS4 Pro": 2}


def kombiniere(schnell, genau, pl):
    """Beide Pruefungen vorsichtig zusammenfuehren: jeweils der KLEINERE Wert zaehlt."""
    if not genau["ist_ps4"]:
        return genau
    erg = dict(genau)
    if RANG[schnell["variante"]] < RANG[genau["variante"]]:
        erg["variante"] = schnell["variante"]
    erg["controller_schwarz"] = min(schnell.get("controller_schwarz", 0), genau.get("controller_schwarz", 0))
    erg["controller_farbig"] = min(schnell.get("controller_farbig", 0), genau.get("controller_farbig", 0))
    erg["controller"] = erg["controller_schwarz"] + erg["controller_farbig"]
    erg["spiele"] = min(schnell["spiele"], genau["spiele"])
    erg["konsolen_wert"] = pl["console"][erg["variante"]]
    erg["controller_wert"] = (erg["controller_schwarz"] * pl["controller"]["schwarz"]
                              + erg["controller_farbig"] * pl["controller"]["farbig"])
    erg["spiele_wert"] = erg["spiele"] * pl.get("game_flat_price", 3)
    erg["wert"] = erg["konsolen_wert"] + erg["controller_wert"] + erg["spiele_wert"]
    return erg


def pruefe(bild_urls, titel, beschreibung, preis, pl, schwelle, key=None):
    """2-stufige Pruefung. Gibt (ergebnis_dict, info) zurueck; ergebnis None bei Fehler."""
    key = key or api_key()
    if not key:
        return None, "kein ANTHROPIC_API_KEY"
    bilder = lade_bilder(bild_urls)
    if not bilder:
        return None, "keine Fotos geladen"
    j, modell = frage(MODELL_SCHNELL, bilder, titel, beschreibung, key)
    if j is None:
        return None, modell
    erg = bewerte(j, titel, pl, beschreibung)
    erg["modell"] = modell
    if erg["ist_ps4"] and erg["wert"] - (preis or 0) >= schwelle:
        j2, modell2 = frage(MODELL_GENAU, bilder, titel, beschreibung, key)
        if j2 is None:
            return None, "genaue Pruefung fehlgeschlagen: " + modell2
        erg = kombiniere(erg, bewerte(j2, titel, pl, beschreibung), pl)
        erg["modell"] = f"{modell} + {modell2}"
    return erg, f"{len(bilder)} Fotos"


def webhook_analyse(bild_urls, titel, beschreibung, preis, pl):
    """Fuer den Live-Bot: liefert die Felder, die webhook_server.py erwartet."""
    erg, info = pruefe(bild_urls, titel, beschreibung, preis, pl, pl.get("margin_threshold", 30))
    if erg is None:
        raise ValueError("Foto-Pruefung: " + info)
    return {
        "variante": erg["variante"], "konsolen_wert": erg["konsolen_wert"],
        "controller_anzahl": erg["controller"], "controller_wert": erg["controller_wert"],
        "spiele_anzahl": erg["spiele"], "spiele_wert": erg["spiele_wert"],
        "gesamtwert": erg["wert"], "verdacht_defekt": False,
        "begruendung": (erg.get("grund") or erg.get("kurz") or "") + f" [{erg.get('modell')}, {info}]",
    }


if __name__ == "__main__":
    # Test: python3 foto_check.py <Link oder Inserat-Nummer>
    import altleads as A
    ziel = sys.argv[1] if len(sys.argv) > 1 else ""
    if not ziel:
        print("Aufruf: python3 foto_check.py <Inserat-Link oder Nummer>")
        sys.exit(1)
    nr = re.sub(r"\D", "", ziel)
    versuche = [ziel] if ziel.startswith("http") else [
        f"{A.BASE}/s-anzeige/{nr}", f"{A.BASE}/s-anzeige/ps4/{nr}-279-1", f"{A.BASE}/s-{nr}/k0"]
    html = ""
    for url in versuche:
        html = A.hole(url) or ""
        if "viewad-description" in html:
            break
    if "viewad-description" not in html:
        print("Inserat nicht gefunden. Bitte den kompletten Link aus dem Browser nehmen.")
        sys.exit(1)
    titel = (re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S) or [None, ""])[1]
    titel = A.text(titel)
    d = A.parse_detail(html)
    preis = A.zahl(A.text((re.search(r'id="viewad-price"[^>]*>(.*?)<', html, re.S) or [None, ""])[1])) or 0
    pl = A.lade_preisliste()
    print(f"Titel: {titel} | Preis: {preis} | {len(d['bilder'])} Foto-Links gefunden")
    for u in d["bilder"]:
        print("  ", u)
    key = api_key()
    bilder = lade_bilder(d["bilder"])
    print(f"{len(bilder)} Fotos geladen")
    ergebnisse = []
    for modell in (MODELL_SCHNELL, MODELL_GENAU):
        j, info = frage(modell, bilder, titel, d["beschreibung"], key)
        print(f"\n=== {info} ===")
        if j is None:
            continue
        for f in j.get("fotos", []):
            print(f"  Foto {f.get('nr')}: {f.get('konsole')} | Controller {f.get('controller_schwarz')}+"
                  f"{f.get('controller_farbig')} (Nachbau {f.get('controller_nachbau', 0)}) | echt={f.get('echtes_foto')} | {f.get('zeigt')} | {f.get('merkmale')}")
        e = bewerte(j, titel, pl, d['beschreibung'])
        ergebnisse.append(e)
        print(f"  -> {e.get('grund') or ''} {e['variante']}, {e['controller']} Controller, {e['spiele']} Spiele, "
              f"Wert {e['wert']} EUR, Marge {e['wert'] - preis} EUR")
    if len(ergebnisse) == 2 and ergebnisse[0]["ist_ps4"]:
        e = kombiniere(ergebnisse[0], ergebnisse[1], pl)
        print(f"\nENDERGEBNIS (vorsichtig, beide Pruefungen): {e.get('grund') or ''} {e['variante']}, "
              f"{e['controller']} Controller, {e['spiele']} Spiele, Wert {e['wert']} EUR, Marge {e['wert'] - preis} EUR")
