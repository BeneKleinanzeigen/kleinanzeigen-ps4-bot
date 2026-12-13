#!/usr/bin/env python3
"""
Einmal-Suche nach AELTEREN Nintendo-Wii-Inseraten (Wii, Wii mini, Wii U) auf
Kleinanzeigen, die jetzt im Ankaufsbereich liegen. Gleiche Regeln wie die
PS4-Suche (altleads.py), nur mit Benes Wii-Ankaufspreisen.

Braucht altleads.py im selben Ordner (nutzt dessen Such- und Lesefunktionen).

Aufruf auf dem Server:
    cd /root/ps4bot && python3 wii_altleads.py --test
    cd /root/ps4bot && python3 wii_altleads.py --von 30.11. --bis 06.12. --telegram

Optionen wie bei altleads.py: --von --bis --seiten --min-marge --nur-gesenkt --nur-sicher
--plz --umkreis --telegram --test
"""
import argparse
import base64
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime

import altleads as A

# ---- Benes Ankaufspreise Wii (12.12.2026) ----------------------------------
KONSOLE = {"Wii": 25.0, "Wii mini": 15.0,
           "Wii U": 85.0,           # schwarz/Premium, mit Gamepad
           "Wii U weiss": 60.0,     # weiss/Basic, mit Gamepad
           "Wii U ohne Gamepad": 42.5}
GAMEPAD = 42.5                      # Wii U Gamepad (falls extra dabei)
CTRL = {"wiimote": 8.5, "motionplus": 14.0, "noname": 2.0,
        "wiiu_pro": 20.0, "wiiu_noname": 5.0}
NUNCHUK = {"original": 3.5, "noname": 0.5}
# Spiele/Zubehoer: (Suchmuster, Wert). Reihenfolge wichtig: Kombis zuerst.
SPIELE = [
    (r"wii\s*sports?\s*(\+|und|&)\s*(wii\s*sports?\s*)?resorts?", "Wii Sports + Resort", 10),
    (r"(wii\s*)?sports?\s*resorts?", "Wii Sports Resort", 8),
    (r"wii\s*sports?(?!\s*resort)", "Wii Sports", 8),
    (r"wii\s*fit[^.,\n]{0,25}board|balance\s*board", "Wii Fit + Board", 15),
    (r"mario\s*kart", "Mario Kart", 20),
    (r"(new\s*)?super\s*mario\s*bro", "Mario Bros", 10),
    (r"wii\s*party", "Wii Party", 15),
    (r"mario\s*galaxy", "Mario Galaxy", 8),
    (r"all\s*-?\s*stars?", "Mario Allstars", 20),
    (r"smash\s*bro", "Smash Bros", 6),
    (r"mario\s*party\s*8", "Mario Party 8", 12),
    (r"mario\s*party\s*9", "Mario Party 9", 18),
    (r"animal\s*crossing", "Animal Crossing", 7),
    (r"olympische", "Olympische Spiele", 6),
    (r"donkey\s*kong", "Donkey Kong", 7),
    (r"zelda", "Zelda", 8),
    (r"just\s*dance", "Just Dance", 2),
    (r"zumba[^.,\n]{0,20}(g(ü|ue)rtel|belt)", "Zumba + Guertel", 5),
    (r"zumba", "Zumba", 2),
    (r"lenkr(a|ä)d", "Lenkrad", 2),
    (r"mikrofon|mikro\b", "Mikrofon", 1.5),
    (r"tanzmatte|dance\s*mat|\bmatte\b", "Matte", 10),
    (r"skateboard", "Skateboard", 10),
    (r"hdmi[\s-]*adapter|wii\s*(zu|2|to)\s*hdmi", "HDMI Adapter", 2),
    (r"motion\s*plus[\s-]*adapter", "MotionPlus Adapter", 4),
]

SCHLECHTE_WOERTER = [
    "defekt", "bastler", "ersatzteil", "suche", "tausch", "kaufe", "ankauf", "kaputt",
    "reparatur", "gehäuse", "gehaeuse", "switch", "ps4", "ps5", "ps3", "ps2", "playstation",
    "xbox", "gamecube", "3ds", "nintendo ds", "nur controller", "nur spiel", "nur gamepad",
]
# Titel mit diesen Woertern sind meist nur Zubehoer/Spiele ...
ZUBEHOER = ["controller", "fernbedienung", "remote", "wiimote", "nunchu", "spiel", "game",
            "balance board", "board", "lenkrad", "netzteil", "kabel", "sensor", "gamepad",
            "ladestation", "akku", "hülle", "huelle", "tasche", "mikrofon", "matte", "disc"]
# ... ausser es steht eines davon drin
KONSOLE_WORT = ["konsole", "konsolen", "bundle", "set", "komplett", "paket", "spielekonsole",
                "mit ", "inkl", "+", "& ", " und "]
WII_PFLICHT = re.compile(r"\bwii\b|\bwiiu\b")
SUCHBEGRIFFE = ["wii", "nintendo-wii"]

NACHBAU = re.compile(r"nicht\s+original|nachbau|kompatibel|drittanbieter|third\s*party|no\s*name|noname")
ZAHL = r"(\d|ein|einem|einen|eins|zwei|drei|vier)"
ZW = {"ein": 1, "einem": 1, "einen": 1, "eins": 1, "zwei": 2, "drei": 3, "vier": 4}


def _n(s):
    return int(s) if s.isdigit() else ZW[s]


def variante(titel, beschr):
    tl, bl = titel.lower(), beschr.lower()
    if re.search(r"\bwii\s*-?\s*u\b|\bwiiu\b", tl):
        v = "Wii U"
        alles = tl + " " + bl
        if re.search(r"wei(ß|ss)|white|\b8\s?gb\b|basic", alles) and not re.search(r"schwarz|black|32\s?gb|premium", alles):
            v = "Wii U weiss"
        if re.search(r"(ohne|kein\w*)\s+(\w+\s+){0,2}gamepad|gamepad\s+(\w+\s+){0,2}(fehlt|nicht\s+dabei)|nur\s+(die\s+)?konsole", alles):
            v = "Wii U ohne Gamepad"
        return v
    if re.search(r"wii\s*-?\s*mini\b", tl) or (re.search(r"\bmini\b", tl) and "wii" in tl):
        return "Wii mini"
    return "Wii"


def zaehle(t, wort):
    """Anzahl vor einem Wort, z.B. '2 original wiimotes' -> 2. Kein Treffer -> None."""
    m = re.search(rf"(?<![a-z\d]){ZAHL}\s*(x\s*)?((original\w*|nintendo|wii|weiße?|schwarze?|motion\s*plus|"
                  rf"remote|plus)\s+)*({wort})", t)
    return _n(m.group(1)) if m else None


def controller_wii(t, var):
    """Original-Controller (nur wenn klar genannt). Nachbau zaehlt 0 (Bene: nur Original)."""
    if re.search(r"(ohne|kein\w*)\W+((original\w*|wii|nintendo)\W+){0,2}(controller|fernbedienung|wiimote|remote)"
                 r"|nur\s+(die\s+)?konsole", t):
        return 0, 0.0, "", 0
    if var.startswith("Wii U"):
        n = zaehle(t, r"pro\s*controller") or (1 if re.search(r"pro\s*controller", t) else 0)
        if NACHBAU.search(t):
            n = 0
        return n, n * CTRL["wiiu_pro"], "Wii U Pro" if n else "", 0
    wort = r"controller|fernbedienung\w*|wiimotes?|remotes?|kontroller"
    n = zaehle(t, wort)
    if n is None:
        n = 1 if re.search(rf"(mit|inkl\w*\.?|plus|\+|und|&)\s*((original\w*|wii|nintendo)\s+)*({wort})", t) else 0
    n = max(0, min(n, 4))
    nun = zaehle(t, r"nun\s*chu\w*") or (1 if re.search(r"nun\s*chu", t) else 0)
    nun = max(0, min(nun, 4))
    if NACHBAU.search(t):
        return 0, 0.0, "", 0
    mp = re.search(r"motion\s*-?\s*plus|remote\s*plus|wiimote\s*plus", t)
    pro_stk = CTRL["motionplus"] if mp else CTRL["wiimote"]
    wert = n * pro_stk + nun * NUNCHUK["original"]
    return n, wert, ("MotionPlus" if mp and n else ""), nun


def spiele_wii(t):
    gef, wert, rest = [], 0.0, t
    for muster, name, w in SPIELE:
        if re.search(muster, rest):
            gef.append(name)
            wert += w
            rest = re.sub(muster, " ", rest)
    if "Wii Sports" in gef and "Wii Sports Resort" in gef:  # beide einzeln genannt -> Kombipreis
        gef = [g for g in gef if g not in ("Wii Sports", "Wii Sports Resort")] + ["Wii Sports + Resort"]
        wert += 10 - 16
    return gef, wert


def schaetze_wert(titel, beschr):
    t = (titel + " " + beschr).lower()
    var = variante(titel, beschr)
    wert = KONSOLE[var]
    ctrl, ctrl_wert, ctrl_art, nun = controller_wii(t, var)
    wert += ctrl_wert
    spiele, sp_wert = spiele_wii(t)
    wert += sp_wert
    return var, ctrl, ctrl_art, nun, spiele, round(wert, 2)


# ---- Bildanalyse mit Claude (Fotos sind wichtiger als der Text) ------------
MODELL = "claude-opus-5-5"   # genauestes Modell; mit --modell aenderbar
MAX_BILDER = 15
CTRL_PREIS = {  # Schluessel, die Claude zurueckgibt -> Benes Preis
    "wiimote": 8.5, "wiimote_motionplus": 14.0, "wiimote_special_edition": 25.0,
    "wiimote_noname": 2.0, "classic_klein": 8.0, "classic_gross": 12.0,
    "wiiu_pro": 20.0, "wiiu_pro_noname": 5.0, "wiiu_gamepad_extra": 42.5,
    "nunchuk": 3.5, "nunchuk_noname": 0.5,
}
SPIEL_PREIS = {name: w for _, name, w in SPIELE}


def bild_urls(html):
    """Nur Bilder der Galerie (nicht 'aehnliche Anzeigen' weiter unten auf der Seite)."""
    html = html or ""
    start = html.find("galleryimage")
    ende = html.find("viewad-description")
    if 0 <= start < ende:
        html = html[start:ende]
    elif ende > 0:
        html = html[:ende]
    urls, gesehen = [], set()
    for m in re.finditer(r'(https://img\.kleinanzeigen\.de/api/v1/prod-ads/images/[0-9a-f/\-]+)(\?rule=[^"\s&]+)?',
                         html or ""):
        basis = m.group(1)
        if basis not in gesehen:
            gesehen.add(basis)
            urls.append(basis + "?rule=$_59.JPG")
    return urls[:MAX_BILDER]


def bild_b64(url):
    try:
        r = A.S.get(url, timeout=20)
        if r.status_code != 200 or len(r.content) < 2000:
            return None
        typ = r.headers.get("Content-Type", "image/jpeg").split(";")[0]
        if typ not in ("image/jpeg", "image/png", "image/webp", "image/gif"):
            typ = "image/jpeg"
        return {"type": "base64", "media_type": typ, "data": base64.b64encode(r.content).decode()}
    except Exception:
        return None


PROMPT = """Du pruefst ein Kleinanzeigen-Inserat fuer einen Ankaeufer von Nintendo-Wii-Konsolen.
Die FOTOS sind die wichtigste Quelle: Beschreibungen nennen oft nicht alle Spiele und Controller.
Schau dir JEDES Foto genau an und zaehle alles, was wirklich zu sehen ist (oder klar im Text steht).
Zaehle nichts doppelt, wenn derselbe Gegenstand auf mehreren Fotos zu sehen ist.

Titel: {titel}
Beschreibung: {beschreibung}
Preis: {preis} EUR

1. Konsole: "wii" (normale Wii, weiss oder schwarz, mit GameCube-Klappen oder ohne), "wii_mini"
   (kleine rote/schwarze Wii mini ohne Internet), "wii_u_schwarz" (Wii U Premium/32GB, schwarz),
   "wii_u_weiss" (Wii U Basic/8GB, weiss), "keine" (keine Konsole im Angebot).
   Bei Wii U: ist das Wii-U-Gamepad (Tablet mit Bildschirm) dabei? (gamepad_dabei true/false)
2. Controller, jeden einzeln, mit genau einem dieser Typen:
   - "wiimote": Original Wii Remote. Original erkennt man am "Wii"-Schriftzug unten auf der
     Vorderseite und am Nintendo-Schriftzug, glatte saubere Verarbeitung.
   - "wiimote_motionplus": Original Wii Remote Plus (Aufschrift "Wii MotionPlus" unten auf der Fernbedienung)
     oder Original Wii Remote mit aufgestecktem MotionPlus-Adapter.
   - "wiimote_special_edition": Original Sondermodell (z.B. Mario-rot mit Muster, Zelda-gold, Luigi, Pikachu).
   - "wiimote_noname": Nachbau. Kein "Wii"-Logo unten, anderer Schriftzug, billige Optik, oft
     glaenzend bunt, andere Tastenform. Wenn das Wii-Logo nicht erkennbar ist und die Remote nicht
     eindeutig original aussieht: "wiimote_noname".
   - "classic_klein": Original Classic Controller (kleiner, an Wiimote angeschlossen, ohne Griffe).
   - "classic_gross": Original Classic Controller Pro (mit Griffen).
   - "wiiu_pro": Original Wii U Pro Controller. "wiiu_pro_noname": Nachbau davon.
   - "wiiu_gamepad_extra": ein ZUSAETZLICHES Wii-U-Gamepad (das erste gehoert zur Konsole).
   - "nunchuk": Original Nunchuk (Nintendo-Logo). "nunchuk_noname": Nachbau-Nunchuk.
3. Spiele: jedes Spiel einzeln (Huellen und lose Discs auf den Fotos lesen, Ruecken lesen).
   Nimm, wenn passend, genau einen dieser Namen: {spiele}.
   "Wii Fit + Board" nur, wenn ein Balance Board dabei ist (Board ohne Spiel auch so nennen).
   Sonst den echten Spieltitel. Wenn ein Titel nicht lesbar ist: "unlesbar".
4. Weiteres Zubehoer: Lenkrad, Mikrofon, Matte, Skateboard, HDMI Adapter, MotionPlus Adapter
   (nur einzelne, nicht an einer Remote steckende), Zumba + Guertel.
5. Hinweise auf Defekt (Laufwerk liest nicht, Bastler, Konsole fehlt, nur Huelle, Leerhuellen).

Antworte NUR mit diesem JSON, ohne Text davor oder danach:
{{"konsole": "wii", "gamepad_dabei": false, "konsole_original": true,
  "controller": [{{"typ": "wiimote", "beleg": "Foto 2, Wii-Logo sichtbar"}}],
  "spiele": [{{"name": "Mario Kart", "beleg": "Foto 3"}}],
  "zubehoer": ["Lenkrad"],
  "defekt_verdacht": false, "leerhuellen_verdacht": false,
  "sicherheit": "hoch|mittel|niedrig",
  "unklar": "was du nicht sicher erkennen konntest (kurz, deutsch)"}}"""


def claude_analyse(env, a, html, modell):
    key = env.get("ANTHROPIC_API_KEY")
    if not key:
        return None, "kein ANTHROPIC_API_KEY in .env"
    urls = bild_urls(html)
    inhalt = []
    for i, u in enumerate(urls, 1):
        b = bild_b64(u)
        if b:
            inhalt += [{"type": "text", "text": f"Foto {i}:"}, {"type": "image", "source": b}]
    if not inhalt:
        return None, "keine Fotos geladen"
    prompt = PROMPT.format(titel=a["titel"], beschreibung=a.get("beschreibung", "")[:3000],
                           preis=a["preis"], spiele=", ".join(SPIEL_PREIS))
    body = {"model": modell, "max_tokens": 2000,
            "messages": [{"role": "user", "content": REFERENZ + inhalt + [{"type": "text", "text": prompt}]}]}
    for versuch in range(3):
        try:
            r = A.requests.post("https://api.anthropic.com/v1/messages", json=body, timeout=180, headers={
                "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
            if r.status_code in (429, 500, 529):
                A.time.sleep(20 * (versuch + 1))
                continue
            if r.status_code != 200:
                return None, f"Claude-Fehler {r.status_code}: {r.text[:200]}"
            txt = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
            return json.loads(txt[txt.find("{"):txt.rfind("}") + 1]), f"{len(inhalt) // 2} Fotos"
        except Exception as e:
            fehler = str(e)
            A.time.sleep(5)
    return None, "Claude nicht erreichbar " + (locals().get("fehler") or "")


def wert_aus_analyse(j):
    k = j.get("konsole", "keine")
    if k == "wii_u_schwarz":
        var, wert = "Wii U", KONSOLE["Wii U"] if j.get("gamepad_dabei") else KONSOLE["Wii U ohne Gamepad"]
    elif k == "wii_u_weiss":
        var, wert = "Wii U weiss", KONSOLE["Wii U weiss"] if j.get("gamepad_dabei") else KONSOLE["Wii U ohne Gamepad"]
    elif k == "wii_mini":
        var, wert = "Wii mini", KONSOLE["Wii mini"]
    elif k == "wii":
        var, wert = "Wii", KONSOLE["Wii"]
    else:
        var, wert = "keine Konsole", 0.0
    if k.startswith("wii_u") and not j.get("gamepad_dabei"):
        var += " ohne Gamepad"
    ctrl = Counter(c.get("typ", "") for c in j.get("controller", []) if isinstance(c, dict))
    for typ, n in ctrl.items():
        wert += CTRL_PREIS.get(typ, 0) * n
    spiele, unbekannt = [], []
    for s in j.get("spiele", []):
        name = s.get("name", "") if isinstance(s, dict) else str(s)
        if name in SPIEL_PREIS:
            spiele.append(name)
            wert += SPIEL_PREIS[name]
        else:
            unbekannt.append(name)
    for z in j.get("zubehoer", []):
        if z in SPIEL_PREIS:
            spiele.append(z)
            wert += SPIEL_PREIS[z]
    wert += len(unbekannt) * SONSTIGES_SPIEL
    return var, ctrl, spiele, unbekannt, round(wert, 2)


# ---- Referenzbilder der Spiele (Cover) -------------------------------------
# Ordner wii_referenz/: Dateiname = Spielname aus Benes Liste, z.B. "Mario Kart.jpg",
# "Mario Kart__disc.jpg". Eigene Fotos (Huelle/Disc) koennen einfach dazugelegt werden.
REF_ORDNER = os.path.join(A.HERE, "wii_referenz")
WIKI_TITEL = {
    "Mario Kart": ["Mario Kart Wii"],
    "Mario Bros": ["New Super Mario Bros. Wii"],
    "Wii Sports": ["Wii Sports"],
    "Wii Sports Resort": ["Wii Sports Resort"],
    "Wii Fit + Board": ["Wii Fit", "Wii Fit Plus", "Wii Balance Board"],
    "Wii Party": ["Wii Party"],
    "Mario Galaxy": ["Super Mario Galaxy", "Super Mario Galaxy 2"],
    "Mario Allstars": ["Super Mario All-Stars"],
    "Smash Bros": ["Super Smash Bros. Brawl"],
    "Mario Party 8": ["Mario Party 8"],
    "Mario Party 9": ["Mario Party 9"],
    "Animal Crossing": ["Animal Crossing: City Folk"],
    "Olympische Spiele": ["Mario & Sonic at the Olympic Games", "Mario & Sonic at the Olympic Winter Games",
                          "Mario & Sonic at the London 2012 Olympic Games"],
    "Donkey Kong": ["Donkey Kong Country Returns"],
    "Zelda": ["The Legend of Zelda: Twilight Princess", "The Legend of Zelda: Skyward Sword"],
    "Just Dance": ["Just Dance (video game)", "Just Dance 2"],
    "Zumba": ["Zumba Fitness"],
}


def referenz_laden():
    """Laedt Cover-Bilder von Wikipedia in den Ordner wii_referenz/ (einmalig)."""
    os.makedirs(REF_ORDNER, exist_ok=True)
    ua = {"User-Agent": "WiiReferenzLader/1.0 (private use)"}
    for name, titel_liste in WIKI_TITEL.items():
        for nr, titel in enumerate(titel_liste, 1):
            ziel = os.path.join(REF_ORDNER, f"{name}__cover{nr}.jpg")
            if os.path.exists(ziel):
                continue
            try:
                r = A.requests.get("https://en.wikipedia.org/w/api.php", headers=ua, timeout=20, params={
                    "action": "query", "titles": titel, "prop": "pageimages", "piprop": "thumbnail",
                    "pithumbsize": 400, "format": "json", "redirects": 1})
                seiten = r.json()["query"]["pages"].values()
                bild = next((p["thumbnail"]["source"] for p in seiten if "thumbnail" in p), None)
                if not bild:
                    print(f"  - kein Bild fuer {titel}")
                    continue
                b = A.requests.get(bild, headers=ua, timeout=20)
                with open(ziel, "wb") as f:
                    f.write(b.content)
                print(f"  + {name}: {titel}")
            except Exception as e:
                print(f"  ! {titel}: {e}")
            A.time.sleep(1)
    print(f"Fertig. Bilder liegen in {REF_ORDNER}")


def referenz_bloecke():
    if not os.path.isdir(REF_ORDNER):
        return []
    bloecke = [{"type": "text", "text": "REFERENZBILDER (Original-Cover/Discs der Spiele aus der Preisliste, "
                                        "deutsche Huellen koennen leicht anders aussehen):"}]
    for datei in sorted(os.listdir(REF_ORDNER)):
        if not datei.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            continue
        typ = "image/png" if datei.lower().endswith(".png") else \
            "image/webp" if datei.lower().endswith(".webp") else "image/jpeg"
        with open(os.path.join(REF_ORDNER, datei), "rb") as f:
            daten = f.read()
        if len(daten) > 3_500_000:
            continue
        name = datei.rsplit(".", 1)[0].split("__")[0]
        bloecke += [{"type": "text", "text": f"Referenz: {name}"},
                    {"type": "image", "source": {"type": "base64", "media_type": typ,
                                                 "data": base64.b64encode(daten).decode()}}]
    if len(bloecke) == 1:
        return []
    bloecke.append({"type": "text", "text": "ENDE REFERENZBILDER. Jetzt folgen die Fotos des Inserats.",
                    "cache_control": {"type": "ephemeral"}})
    return bloecke


REFERENZ = []


# Mindestmarge laut Bene (13.12.): unter 60 EUR -> 20, ab 60 -> 25, ab 100 -> 30, "Nur Abholung" -> 35
def mindest_marge(preis, nur_abholung):
    if nur_abholung:
        return 35
    if preis >= 100:
        return 30
    return 25 if preis >= 60 else 20


# Bei der Wii zahlt Bene auch per Ueberweisung -> das ist kein Warnzeichen
WARN_WII = [w for w in A.WARN_WOERTER if "berweisung" not in w and w != "kein abholen"]


def nur_abholung(html):
    t = A.text(html)
    return bool(re.search(r"Nur Abholung", t)) and not re.search(r"Versand (ab|möglich|moeglich)|\+ Versand", t)


SONSTIGES_SPIEL = 1.0   # Spiele, die nicht auf Benes Liste stehen (Bene, 13.12.)
KURZ = {"wiimote": "Wiimote", "wiimote_motionplus": "Wiimote MotionPlus", "wiimote_special_edition":
        "Wiimote Special", "wiimote_noname": "Wiimote Noname", "classic_klein": "Classic klein",
        "classic_gross": "Classic gross", "wiiu_pro": "Wii U Pro", "wiiu_pro_noname": "Wii U Pro Noname",
        "wiiu_gamepad_extra": "extra Gamepad", "nunchuk": "Nunchuk", "nunchuk_noname": "Nunchuk Noname"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seiten", type=int, default=50)
    ap.add_argument("--min-alter", type=int, default=7)
    ap.add_argument("--min-preis", type=int, default=10)
    ap.add_argument("--max-preis", type=int, default=200)
    ap.add_argument("--min-marge", type=float, default=None,
                    help="feste Mindestmarge; Standard: 20 (unter 60 EUR) / 25 (ab 60) / 30 (ab 100) / 35 (Nur Abholung)")
    ap.add_argument("--nur-gesenkt", action="store_true")
    ap.add_argument("--plz", default="")
    ap.add_argument("--umkreis", type=int, default=100)
    ap.add_argument("--telegram", action="store_true")
    ap.add_argument("--nur-sicher", action="store_true", help="nur Inserate mit Sicher bezahlen")
    ap.add_argument("--von", default="")
    ap.add_argument("--bis", default="")
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--modell", default=MODELL, help="Claude-Modell fuer die Fotos")
    ap.add_argument("--ohne-fotos", action="store_true", help="nur Text auswerten (ungenau)")
    ap.add_argument("--max-analysen", type=int, default=300, help="max. Inserate mit Foto-Analyse")
    ap.add_argument("--referenz-laden", action="store_true", help="Cover-Bilder einmalig herunterladen")
    args = ap.parse_args()
    if args.referenz_laden:
        referenz_laden()
        return
    A.warte_auf_sperre()
    env = A.lade_env()
    fotos = not args.ohne_fotos
    if fotos and not env.get("ANTHROPIC_API_KEY"):
        print("ACHTUNG: kein ANTHROPIC_API_KEY in .env gefunden -> keine Foto-Analyse moeglich.")
        sys.exit(1)
    if fotos:
        REFERENZ[:] = referenz_bloecke()
        print(f"Foto-Analyse mit {args.modell}, {(len(REFERENZ) - 2) // 2 if REFERENZ else 0} Referenzbilder")

    begriffe = list(SUCHBEGRIFFE)
    if args.test:
        begriffe = ["wii"]
        args.min_preis, args.max_preis = 20, 39
        print("PROBELAUF: nur ein kleiner Ausschnitt.")
    von, bis = A.tag(args.von), A.tag(args.bis, ende=True)
    if (args.von and not von) or (args.bis and not bis):
        print("Datum bitte so angeben: --von 30.11. --bis 06.12.")
        sys.exit(1)
    if von and bis:
        print(f"Zeitraum Inseratdatum: {von:%d.%m.%Y} bis {bis:%d.%m.%Y}")

    def im_zeitraum(d):
        if d is None:
            return True
        return not ((von and d < von) or (bis and d > bis))

    print(f"Rechne mit: Wii {KONSOLE['Wii']}, Wii mini {KONSOLE['Wii mini']}, Wii U {KONSOLE['Wii U']} "
          f"(weiss {KONSOLE['Wii U weiss']}), Controller {CTRL['wiimote']} (MotionPlus {CTRL['motionplus']}), "
          f"Nunchuk {NUNCHUK['original']}, Spiele nach Liste")
    jetzt = datetime.now()
    print(f"Suche Wii-Inserate {args.min_preis}-{args.max_preis} EUR ...")
    kandidaten, gesehen = [], set()
    grenze = {"alt": 0, "neu": 10 ** 12}

    def lerne(a, d):
        if d and d.get("online_seit"):
            if von and d["online_seit"] < von:
                grenze["alt"] = max(grenze["alt"], int(a["id"]))
            if bis and d["online_seit"] > bis:
                grenze["neu"] = min(grenze["neu"], int(a["id"]))

    for begriff in begriffe:
        for lo, hi in A.preisbaender(args.min_preis, args.max_preis):
            gefunden = 0
            for seite in range(1, args.seiten + 1):
                html = A.hole(A.such_url(seite, args, lo, hi, begriff))
                if not html:
                    break
                ads = A.parse_suche(html)
                neu = [a for a in ads if a["id"] not in gesehen]
                for a in neu:
                    gesehen.add(a["id"])
                    kandidaten.append(a)
                gefunden += len(neu)
                A.time.sleep(2)
                if len(ads) < 20 or not neu:
                    break
                if von:
                    aelteste = min(ads, key=lambda a: int(a["id"]))
                    if int(aelteste["id"]) <= grenze["alt"]:
                        break
                    if aelteste["datum"] is None:
                        lerne(aelteste, A.detail(aelteste))
                        if int(aelteste["id"]) <= grenze["alt"]:
                            break
                    elif aelteste["datum"] < von:
                        break
            print(f"  '{begriff}' {lo}-{hi} EUR: {gefunden} neue Inserate (gesamt {len(kandidaten)})")

    if args.test:
        print("\nBeispiele (zur Kontrolle):")
        for a in kandidaten[:5]:
            print(f"  {a['preis_text']!r} | Datum: {a['datum_roh']!r} | {a['titel'][:40]}")
    if not kandidaten:
        print("\nKeine Inserate gelesen. Bitte die Ausgabe oben an Claude schicken.")
        sys.exit(1)

    vorab = []
    raus = Counter()
    for a in kandidaten:
        tl = " " + a["titel"].lower() + " "
        if any(w in tl for w in SCHLECHTE_WOERTER):
            raus["Titel passt nicht"] += 1
            continue
        if not WII_PFLICHT.search(tl) or (
                any(w in tl for w in ZUBEHOER) and not any(w in tl for w in KONSOLE_WORT)):
            raus["Titel: nur Zubehoer/Spiel"] += 1
            continue
        if not a["preis"]:
            raus["kein Preis"] += 1
            continue
        if von or bis:
            if int(a["id"]) <= grenze["alt"] or int(a["id"]) >= grenze["neu"] or not im_zeitraum(a["datum"]):
                raus["ausserhalb Zeitraum"] += 1
                continue
        elif a["datum"] and (jetzt - a["datum"]).days < args.min_alter:
            raus["zu neu"] += 1
            continue
        if args.nur_sicher and not a["direkt"]:
            raus["kein Sicher bezahlen"] += 1
            continue
        if args.nur_gesenkt and not a["alter_preis"]:
            raus["nicht gesenkt"] += 1
            continue
        vorab.append(a)
    print(f"\n{len(kandidaten)} Inserate gelesen, {len(vorab)} kommen in die Detailpruefung "
          f"(aussortiert: {dict(raus)})")

    if args.test:
        vorab = vorab[:15]
    leads, fakes = [], []
    analysen = 0
    for i, a in enumerate(vorab, 1):
        html = A.hole(a["url"])
        A.time.sleep(2)
        d = A.parse_detail(html) if html else None
        if not d:
            continue
        if not d.get("online_seit"):
            d["online_seit"] = a["datum"]
        lerne(a, d)
        a.update(d)
        a["besucher"] = A.besucher(a["id"])
        var, ctrl, ctrl_art, nun, spiele, wert = schaetze_wert(a["titel"], d["beschreibung"])
        a.update(variante=var, controller=ctrl, ctrl_art=ctrl_art, nunchuk=nun, spiele=spiele,
                 wert=wert, marge=round(wert - a["preis"], 2))
        bes = d["beschreibung"].lower()
        alles = (a["titel"] + " " + d["beschreibung"]).lower()
        konsole_beleg = re.search(r"konsole|sensor\s*-?\s*(leiste|bar)|netz\s*(teil|kabel)|av[\s-]*kabel|"
                                  r"hdmi|gamepad|wii\s*-?\s*mini|wii\s*-?\s*u\b|\d+\s?gb\b", alles)
        grund = None
        if d.get("art") and not d["art"].lower().startswith("konsole"):
            grund = f"keine Konsole (Art: {d['art']})"
        elif not konsole_beleg and not fotos:  # mit Fotos entscheidet die Bildanalyse
            grund = "wohl nur Controller/Zubehoer"
        elif d["aktiv_seit"] and (jetzt - d["aktiv_seit"]).days < A.MIN_KONTO_TAGE:
            grund = f"Konto neu (aktiv seit {d['aktiv_seit']:%d.%m.%Y})"
        elif d["gemerkt"] is not None and d["gemerkt"] > A.MAX_GEMERKT:
            grund = f"{d['gemerkt']}x gemerkt"
        elif any(w in bes for w in WARN_WII):
            grund = "Betrugs-Text in Beschreibung"
        elif any(w in bes for w in ("defekt", "bastler", "geht nicht an", "liest keine", "laufwerk kaputt")):
            grund = "Defekt laut Beschreibung"
        elif (von or bis) and not im_zeitraum(a["online_seit"]):
            grund = "ausserhalb Zeitraum"
        elif not (von or bis) and a["online_seit"] and (jetzt - a["online_seit"]).days < args.min_alter:
            grund = "zu neu"
        a["foto"] = False
        a["abholung"] = nur_abholung(html)
        a["min_marge"] = args.min_marge if args.min_marge is not None else mindest_marge(a["preis"], a["abholung"])
        if not grund and fotos and analysen < args.max_analysen:
            analysen += 1
            j, info = claude_analyse(env, a, html, args.modell)
            if j:
                var, ctrl_z, spiele, unbekannt, wert = wert_aus_analyse(j)
                a.update(foto=True, variante=var, wert=wert, marge=round(wert - a["preis"], 2), spiele=spiele,
                         ctrl_z=ctrl_z, unbekannt=unbekannt, sicherheit=j.get("sicherheit", "?"),
                         unklar=j.get("unklar", ""), info=info)
                if var == "keine Konsole":
                    grund = "Fotos: keine Konsole"
                elif j.get("defekt_verdacht") or j.get("leerhuellen_verdacht"):
                    grund = "Fotos: Defekt/Leerhuellen-Verdacht"
            else:
                a["unklar"] = "Foto-Analyse fehlgeschlagen: " + info
                print("    ! " + info)
        if grund:
            fakes.append((a, grund))
        elif a["marge"] >= a["min_marge"]:
            leads.append(a)
        print(f"  [{i}/{len(vorab)}] {a['preis']} EUR  {a['titel'][:50]}  -> "
              f"{grund or ('LEAD' if a['marge'] >= a['min_marge'] else 'zu teuer (Wert ~%s)' % a['wert'])}")
        if a.get("foto"):
            print(f"      Fotos ({a['info']}): {a['variante']}, "
                  f"{', '.join(f'{n}x {KURZ.get(t, t)}' for t, n in a['ctrl_z'].items()) or 'keine Controller'}, "
                  f"Spiele: {', '.join(a['spiele'] + a['unbekannt']) or '-'} | Wert ~{a['wert']:g} | "
                  f"Sicherheit {a['sicherheit']}")

    leads.sort(key=lambda a: (-(a["alter_preis"] is not None), -a["marge"]))
    zeilen = [f"ALTE WII-INSERATE ({jetzt:%d.%m.%Y}) - {len(leads)} Leads\n"]
    for a in leads:
        gesenkt = f" (vorher {a['alter_preis']} EUR)" if a["alter_preis"] else ""
        gesenkt += " | NUR ABHOLUNG" if a.get("abholung") else ""
        gesenkt += "" if a.get("direkt") else " | ohne Sicher bezahlen"
        seit = f"{a['online_seit']:%d.%m.}" if a.get("online_seit") else "?"
        konto = f"{a['aktiv_seit']:%m.%Y}" if a.get("aktiv_seit") else "?"
        inhalt = [a["variante"]]
        if a.get("foto"):
            inhalt += [f"{n}x {KURZ.get(t, t)}" for t, n in a["ctrl_z"].items()]
            if a["spiele"]:
                inhalt.append(", ".join(a["spiele"]))
            if a["unbekannt"]:
                inhalt.append("+ " + ", ".join(a["unbekannt"]) + " (nicht auf Liste)")
        elif a["controller"]:
            inhalt.append(f"{a['controller']} Contr.{' ' + a['ctrl_art'] if a['ctrl_art'] else ''}")
        if not a.get("foto") and a["nunchuk"]:
            inhalt.append(f"{a['nunchuk']} Nunchuk")
        if not a.get("foto") and a["spiele"]:
            inhalt.append(", ".join(a["spiele"]))
        pruef = ("Fotos geprueft, Sicherheit " + a.get("sicherheit", "?")) if a.get("foto") \
            else "NUR TEXT, Fotos nicht geprueft"
        if a.get("unklar"):
            pruef += " | unklar: " + a["unklar"][:120]
        zeilen.append(
            f"{a['preis']} EUR{gesenkt} | {' | '.join(inhalt)} | Wert ~{a['wert']:g} | Marge ~{a['marge']:g}\n"
            f"{a['titel'][:70]}\n{a['ort']} | online seit {seit} | Konto seit {konto} | "
            f"{a.get('besucher') or '?'} Aufrufe\n{pruef}\n{a['url']}\n")
    ausgabe = "\n".join(zeilen)
    print("\n" + "=" * 60 + "\n" + ausgabe)
    print(f"Aussortiert: {len(fakes)}  ->  "
          f"{dict(Counter(g if not g.startswith('Konto') else 'Konto neu' for _, g in fakes))}")
    for a, g in fakes:
        if g in ("ausserhalb Zeitraum", "wohl nur Controller/Zubehoer") or g.startswith("keine Konsole"):
            continue
        print(f"  - {a['preis']} EUR {a['titel'][:45]} -> {g}")

    with open(os.path.join(A.HERE, "wii_altleads.txt"), "w", encoding="utf-8") as f:
        f.write(ausgabe)
    if args.telegram and leads:
        A.telegram(env, ausgabe)
        print("\nAn Telegram geschickt.")


if __name__ == "__main__":
    try:
        main()
    except A.Geblockt as e:
        print(f"\nKleinanzeigen hat abgelehnt (Code {e}). Suche wurde sicherheitshalber SOFORT "
              "beendet. Bitte Ausgabe an Claude schicken und nicht gleich nochmal starten.")
        sys.exit(2)
