#!/usr/bin/env python3
"""
Einmal-Suche nach AELTEREN Nintendo-Wii-Inseraten (Wii, Wii mini, Wii U) auf
Kleinanzeigen, die jetzt im Ankaufsbereich liegen. Gleiche Regeln wie die
PS4-Suche (altleads.py), nur mit Benes Wii-Ankaufspreisen.

Braucht altleads.py im selben Ordner (nutzt dessen Such- und Lesefunktionen).

Aufruf auf dem Server:
    cd /root/ps4bot && python3 wii_altleads.py --test
    cd /root/ps4bot && python3 wii_altleads.py --von 30.11. --bis 06.12. --telegram

Foto-Pruefung (Pflicht): Die KI bekommt NUR die Fotos (kein Text) und Referenzbilder der
Spiele. Erst Claude Haiku fuer jedes Inserat, bei moeglichem Lead zusaetzlich Claude Opus.
Ein Inserat testen: python3 wii_foto_check.py <Nummer>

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
    (r"balance\s*-?\s*board|wii\s*fit[^.,\n]{0,25}board", "Balance Board", 15),  # Wii-Fit-Spiel selbst = sonstiges
    (r"mario\s*kart", "Mario Kart", 20),
    (r"(new\s*)?super\s*mario\s*bro", "Mario Bros", 10),
    (r"wii\s*party", "Wii Party", 15),
    (r"mario\s*galaxy", "Mario Galaxy", 8),
    (r"all\s*-?\s*stars?", "Mario Allstars", 20),
    (r"smash\s*bro", "Smash Bros", 6),
    (r"mario\s*party\s*8", "Mario Party 8", 12),
    (r"mario\s*party\s*9", "Mario Party 9", 18),
    (r"animal\s*crossing", "Animal Crossing", 7),
    (r"olympische", "Olympische Spiele", 8),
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

# "gamecube" steht hier bewusst NICHT: viele normale Wii-Inserate schreiben "mit GameCube-Ports"
# oder "GameCube-kompatibel". Eine reine GameCube ohne "wii" im Titel faellt eh durch WII_PFLICHT,
# und die Foto-Pruefung verlangt eine Wii-Konsole auf den Fotos.
SCHLECHTE_WOERTER = [
    "defekt", "bastler", "ersatzteil", "suche", "tausch", "kaufe", "ankauf", "kaputt",
    "reparatur", "gehäuse", "gehaeuse", "switch", "ps4", "ps5", "ps3", "ps2", "playstation",
    "xbox", "3ds", "nintendo ds", "nur controller", "nur spiel", "nur gamepad",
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


# ---- Bildanalyse mit Claude: NUR Fotos, kein Text -------------------------
# Lehren aus der PS4-Pruefung (13.12.): Die KI bekommt keinen Titel/keine Beschreibung
# (sonst uebernimmt sie falsche Angaben), beschreibt jedes Foto einzeln, und gezaehlt wird
# pro Gegenstand das MAXIMUM auf EINEM Foto (nichts doppelt).
MODELL_SCHNELL = "claude-haiku-5-5"   # Vorpruefung fuer jedes Inserat
MODELL_GENAU = "claude-opus-5-5"      # genaue Pruefung, nur wenn ein Lead moeglich ist
ERSATZ = {"claude-haiku-5-5": "claude-haiku-4-5-20251001", "claude-opus-5-5": "claude-sonnet-5-5"}
PUFFER_VORPRUEFUNG = 30   # Haiku uebersieht eher Spiele -> grosszuegig an die genaue Pruefung geben
MAX_BILDER = 15
CTRL_PREIS = {  # Feld pro Foto -> Benes Preis
    "wiimote_original": 8.5, "wiimote_motionplus": 14.0, "wiimote_special": 25.0,
    "wiimote_ohne_logo": 2.0, "classic_klein": 8.0, "classic_gross": 12.0,
    "wiiu_pro": 20.0, "wiiu_pro_nachbau": 5.0, "nunchuk_original": 3.5, "nunchuk_nachbau": 0.5,
}
SPIEL_PREIS = {name: w for _, name, w in SPIELE}
AUSSEHEN = {  # Hilfe fuer die KI: so sehen Cover/Discs aus
    "Mario Kart": "Mario Kart Wii: Mario im Kart, oft mit weissem Wii-Wheel-Lenkrad im Paket; Disc mit Mario-Kart-Logo",
    "Mario Bros": "New Super Mario Bros. Wii: Mario, Luigi und zwei Toads springen, blauer Himmel",
    "Wii Sports": "Wii Sports: weisses/hellblaues Cover mit Tennis-/Bowling-Szene, oft nur Papierhuelle (lag der Wii bei)",
    "Wii Sports Resort": "Wii Sports Resort: Insel/Meer, Jetski/Schwertkampf, oft mit MotionPlus-Adapter",
    "Wii Sports + Resort": "Wii Sports + Wii Sports Resort auf EINER Disc (Bundle-Version)",
    "Balance Board": "das weisse flache Board zum Draufstellen (wie eine Waage), je Board 1x. Die Spiele Wii Fit / Wii Fit Plus sind NICHT das Board",
    "Wii Party": "Wii Party: bunte Mii-Figuren, viele kleine Spielfiguren",
    "Mario Galaxy": "Super Mario Galaxy 1 oder 2: Mario fliegt im Weltall, Sterne, Planeten",
    "Mario Allstars": "Super Mario All-Stars 25-Jahre-Edition: rote Box mit Mario, Booklet + Soundtrack-CD",
    "Smash Bros": "Super Smash Bros. Brawl: viele Nintendo-Figuren, Smash-Logo (Kreis mit Kreuz)",
    "Mario Party 8": "Mario Party 8: Mario und Freunde, Zirkus/Kirmes-Motiv, grosse 8",
    "Mario Party 9": "Mario Party 9: Figuren in einem Auto/Boot, grosse 9",
    "Animal Crossing": "Animal Crossing: Let's go to the City: Stadt, Tierfiguren, Bus",
    "Olympische Spiele": "Mario & Sonic bei den Olympischen (Winter-)Spielen: Mario und Sonic zusammen, Olympia-Ringe",
    "Donkey Kong": "Donkey Kong Country Returns oder Jungle Beat: Donkey Kong (Affe mit roter Krawatte)",
    "Zelda": "The Legend of Zelda (Twilight Princess / Skyward Sword): Link mit Schwert",
    "Just Dance": "Just Dance (jede Version): tanzende Silhouette, knallbunt",
    "Zumba": "Zumba Fitness: tanzende Personen; mit Guertel = Zumba + Guertel",
}

PROMPT = """Du pruefst die FOTOS eines Kleinanzeigen-Inserats fuer einen Ankaeufer von Nintendo-Wii-Sachen.
Du bekommst absichtlich KEINEN Titel und KEINE Beschreibung. Es zaehlt nur, was auf den Fotos
wirklich zu sehen ist. Rate nicht. Vorher kamen evtl. REFERENZBILDER: die gehoeren NICHT zum Inserat,
sie zeigen nur, wie die Spiele aussehen.

KONSOLE (pro Foto): "wii" (normale Wii, weiss oder schwarz, hochkant/liegend, Disc-Schlitz vorne),
"wii_mini" (kleine rote Wii mini mit Klappe oben), "wii_u_schwarz" / "wii_u_weiss" (Wii U: flach,
glaenzend, abgerundet; gehoert ein Wii-U-Gamepad dazu = Tablet mit Bildschirm), "keine", "andere"
(z.B. GameCube, Switch, PlayStation), "unklar".

CONTROLLER - ganz genau hinschauen, das ist das Wichtigste:
- wiimote_original: Original Wii Remote. Erkennbar am "Wii"-Logo unten auf der Vorderseite
  (kleiner grauer/schwarzer Schriftzug "Wii" unter den Tasten 1 und 2). NUR wenn das Wii-Logo
  auf dem Foto wirklich zu erkennen ist!
- wiimote_motionplus: NUR die Original Wii Remote Plus (MotionPlus eingebaut): unter dem "Wii"-Logo ein
  kleiner BOGEN bzw. die Aufschrift "MotionPlus", Remote normal lang.
  Eine normale Remote mit AUFGESTECKTEM MotionPlus-Adapter (sichtbare Verlaengerung unten am Ende)
  ist KEINE Remote Plus: zaehle sie als wiimote_original und zaehle den Adapter im Feld
  motionplus_adapter_gesteckt. Schau bei JEDER Remote nach, ob unten ein Adapter steckt
  (Remote wirkt deutlich laenger, Absatz/Naht kurz vor dem Ende, oft mit eigener Huelle).
  Farbe allein sagt nichts (Nintendo hat auch schwarze, rote, blaue, pinke Remotes gebaut).
  ACHTUNG Nachbauten: Viele Noname-Remotes haben einen grossen Aufdruck "Motion Plus" / "MotionPlus"
  (oft vorne oder an der Seite, eigene Schrift, manchmal bunt), aber KEIN echtes kleines Wii-Logo
  unten. Ein Aufdruck "Motion Plus" allein beweist NICHTS. Original nur mit dem echten Wii-Logo
  (Nintendo-Schrift "Wii", beim Remote Plus mit kleinem Bogen darunter).
- wiimote_special: Original-Sondermodell mit Wii-Logo (Mario-rot mit Muster, Zelda-gold, Luigi, Pikachu ...).
- wiimote_ohne_logo: jede Wii-Fernbedienung, bei der das Wii-Logo NICHT zu sehen ist (Nachbau,
  verdeckt, zu unscharf, zu weit weg). Im Zweifel IMMER hierhin.
- nunchuk_original: Nunchuk in normaler Nintendo-Form (rundlich, weiss oder schwarz, C- und Z-Taste).
  nunchuk_nachbau nur, wenn er KLAR anders aussieht (andere Form, kabellos mit Empfaenger, bunt/billig).
- classic_klein: Original Classic Controller ohne Griffe. classic_gross: Classic Controller Pro mit Griffen.
- wiiu_pro: Original Wii U Pro Controller. wiiu_pro_nachbau: Nachbau davon.
- gamepad: Wii-U-Gamepad (Tablet mit Bildschirm), Anzahl.

SPIELE - jede Huelle und jede lose Disc einzeln anschauen (Cover, Ruecken, Disc-Aufdruck lesen):
Diese Spiele erkennen und mit GENAU diesem Namen in spiele_liste eintragen:
{spiele}
Alle anderen Wii/Wii-U-Spiele (oder unlesbare Spiele) nur ZAEHLEN in spiele_sonstige.
Leere Huellen ohne Disc, Anleitungen, Spiele anderer Konsolen: nicht zaehlen.

ZUBEHOER (zubehoer_liste, genaue Namen): Lenkrad (je Stueck), Mikrofon, Matte, Skateboard,
HDMI Adapter, MotionPlus Adapter (nur LOSE Adapter hier, je Stueck; aufgesteckte zaehlen im Feld
motionplus_adapter_gesteckt).
Balance Board (das weisse Board selbst): je Board 1x "Balance Board" in zubehoer_liste.
Die Spiele "Wii Fit" und "Wii Fit Plus" sind normale sonstige Spiele (spiele_sonstige), nicht das Board.

Beschreibe JEDES Foto einzeln (Foto 1, Foto 2, ...). Zahlen = was auf DIESEM Foto zu sehen ist.
echtes_foto = false bei Werbe-/Katalog-/Internetbildern.

Antworte NUR mit diesem JSON, ohne Text davor oder danach:
{{"fotos": [{{"nr": 1, "zeigt": "kurz, deutsch", "echtes_foto": true, "konsole": "wii",
   "wiimote_original": 0, "wiimote_motionplus": 0, "wiimote_special": 0, "wiimote_ohne_logo": 0,
   "nunchuk_original": 0, "nunchuk_nachbau": 0, "classic_klein": 0, "classic_gross": 0,
   "wiiu_pro": 0, "wiiu_pro_nachbau": 0, "gamepad": 0, "motionplus_adapter_gesteckt": 0,
   "spiele_liste": ["Mario Kart"], "spiele_sonstige": 0, "zubehoer_liste": [],
   "logo_beleg": "wo das Wii-Logo zu sehen ist"}}],
 "defekt_verdacht": false, "nur_teile": false, "kurz": "Gesamteindruck, max 15 Woerter, deutsch"}}"""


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
    for m in re.finditer(r"(https://img\.kleinanzeigen\.de/api/v1/prod-ads/images/[0-9a-f/\-]+)", html):
        if m.group(1) not in gesehen:
            gesehen.add(m.group(1))
            urls.append(m.group(1) + "?rule=$_59.JPG")
    return urls[:MAX_BILDER]


def bildtyp(daten):
    """Echtes Bildformat an den ersten Bytes erkennen (Dateiendung/Header luegen manchmal)."""
    if daten[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if daten[:4] == b"RIFF" and daten[8:12] == b"WEBP":
        return "image/webp"
    if daten[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if daten[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    return None


def jpeg_groesse(d):
    """Breite x Hoehe aus einem JPEG lesen (nur zur Info)."""
    i = 2
    while i < len(d) - 9:
        if d[i] != 0xFF:
            return None
        m, laenge = d[i + 1], int.from_bytes(d[i + 2:i + 4], "big")
        if m in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(d[i + 7:i + 9], "big"), int.from_bytes(d[i + 5:i + 7], "big")
        i += 2 + laenge
    return None


GROESSEN = []


def bild_b64(url):
    """Moeglichst grosses Bild laden ($_57 = gross), sonst die normale Groesse."""
    for u in ([url.replace("$_59", "$_57")] if "$_59" in url else []) + [url]:
        try:
            r = A.S.get(u, timeout=20)
            if r.status_code != 200 or len(r.content) < 2000 or len(r.content) > 4_800_000:
                continue
            typ = bildtyp(r.content)
            if not typ:
                continue
            g = jpeg_groesse(r.content) if typ == "image/jpeg" else None
            GROESSEN.append(f"{g[0]}x{g[1]}" if g else "?")
            return {"type": "base64", "media_type": typ, "data": base64.b64encode(r.content).decode()}
        except Exception:
            continue
    return None


def zoom_bilder(b, n=2):
    """Foto in 2x2 vergroesserte Ausschnitte teilen (fuer Wii-Logos auf den Remotes).
    Braucht Pillow (python3-pil). Ohne Pillow: keine Ausschnitte."""
    try:
        import io
        from PIL import Image
        img = Image.open(io.BytesIO(base64.b64decode(b["data"]))).convert("RGB")
    except Exception:
        return []
    w, h = img.size
    if max(w, h) < 900:
        return []
    teile, namen = [], ["oben links", "oben rechts", "unten links", "unten rechts"]
    ue = 0.12  # Ueberlappung, damit nichts genau an der Schnittkante liegt
    for zeile in range(n):
        for spalte in range(n):
            box = (int(max(0, (spalte / n - ue) * w)), int(max(0, (zeile / n - ue) * h)),
                   int(min(w, ((spalte + 1) / n + ue) * w)), int(min(h, ((zeile + 1) / n + ue) * h)))
            stueck = img.crop(box)
            stueck.thumbnail((1568, 1568))
            puffer = io.BytesIO()
            stueck.save(puffer, "JPEG", quality=90)
            teile.append((namen[zeile * n + spalte], {"type": "base64", "media_type": "image/jpeg",
                                                      "data": base64.b64encode(puffer.getvalue()).decode()}))
    return teile


def pillow_da():
    import importlib.util
    return importlib.util.find_spec("PIL") is not None


def controller_fotos(j, max_fotos=4):
    """Nummern der Fotos mit den meisten Controllern (dort lohnt sich die Vergroesserung)."""
    felder = list(CTRL_PREIS)
    wertung = []
    for f in (j or {}).get("fotos") or []:
        if isinstance(f, dict):
            n = sum(_z(f.get(k)) for k in felder)
            if n:
                wertung.append((n, _z(f.get("nr"), 99)))
    return [nr for _, nr in sorted(wertung, reverse=True)[:max_fotos]]


ZOOM_HINWEIS = ("Zu manchen Fotos folgen VERGROESSERTE AUSSCHNITTE desselben Fotos. Sie dienen nur dazu, "
                "Wii-Logos und Aufschriften besser zu erkennen. Zaehle nichts zusaetzlich: alles, was du in "
                "einem Ausschnitt siehst, gehoert zum Eintrag des Fotos, aus dem er stammt.")


def frage(modell, bilder, key, zoom_nr=()):
    inhalt = list(REFERENZ)
    gezoomt = False
    for i, b in enumerate(bilder, 1):
        inhalt += [{"type": "text", "text": f"Foto {i} (Inserat):"}, {"type": "image", "source": b}]
        if i in zoom_nr:
            for name, z in zoom_bilder(b):
                inhalt += [{"type": "text", "text": f"Vergroesserung von Foto {i}, {name}:"},
                           {"type": "image", "source": z}]
                gezoomt = True
    spiele = "\n".join(f"- \"{n}\": {AUSSEHEN.get(n, '')}" for n in SPIEL_PREIS
                       if n not in ("Balance Board", "Lenkrad", "Mikrofon", "Matte", "Skateboard", "HDMI Adapter",
                                    "MotionPlus Adapter", "Zumba + Guertel"))
    prompt = PROMPT.format(spiele=spiele + "\n- \"Zumba + Guertel\": Zumba-Spiel mit Fitness-Guertel")
    if gezoomt:
        prompt = ZOOM_HINWEIS + "\n\n" + prompt
    body = {"model": modell, "max_tokens": 8000,
            "messages": [{"role": "user", "content": inhalt + [{"type": "text", "text": prompt}]}]}
    fehler = ""
    for versuch in range(4):
        try:
            r = A.requests.post("https://api.anthropic.com/v1/messages", json=body, timeout=240, headers={
                "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
            if r.status_code in (400, 404) and body["model"] in ERSATZ and "model" in r.text:
                fehler = f"{body['model']} abgelehnt"
                body["model"] = ERSATZ[body["model"]]
                continue
            if r.status_code in (429, 500, 529):
                A.time.sleep(15 * (versuch + 1))
                continue
            if r.status_code != 200:
                return None, f"Claude-Fehler {r.status_code}: {r.text[:200]}"
            j = r.json()
            txt = "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")
            return json.loads(txt[txt.find("{"):txt.rfind("}") + 1]), body["model"]
        except Exception as e:
            fehler = str(e)[:120]
            A.time.sleep(5)
    return None, "Claude nicht erreichbar " + fehler


def _z(x, mx=6):
    try:
        return max(0, min(int(x or 0), mx))
    except (TypeError, ValueError):
        return 0


def bewerte(j):
    """Foto-Beschreibung -> Inhalt und Wert nach Benes Liste (vorsichtig, nichts doppelt)."""
    fotos = [f for f in (j.get("fotos") or []) if isinstance(f, dict)]
    echte = [f for f in fotos if f.get("echtes_foto") is not False] or fotos
    stock = len(echte) < len(fotos)
    konsolen = {str(f.get("konsole", "")).lower() for f in echte} - {"keine", "unklar", ""}
    erg = {"fotos": fotos, "kurz": j.get("kurz", ""), "grund": None}
    wii = konsolen & {"wii", "wii_mini", "wii_u_schwarz", "wii_u_weiss"}
    if not wii:
        erg.update(variante="keine Konsole", wert=0.0, grund="keine Wii-Konsole auf den Fotos", teile=[])
        return erg
    if "andere" in konsolen:
        erg["grund"] = "andere Konsole auf den Fotos"
    elif j.get("nur_teile") is True:
        erg["grund"] = "nur Teile"
    elif j.get("defekt_verdacht") is True:
        erg["grund"] = "Defekt-Verdacht (Fotos)"
    # mehrere Varianten auf den Fotos -> die guenstigste nehmen
    rang = ["wii_mini", "wii", "wii_u_weiss", "wii_u_schwarz"]
    k = min(wii, key=rang.index)
    gamepad = max(_z(f.get("gamepad"), 3) for f in echte)
    if k.startswith("wii_u"):
        var = "Wii U" if k == "wii_u_schwarz" else "Wii U weiss"
        if not gamepad:
            var = "Wii U ohne Gamepad"
        extra_pads = max(0, gamepad - 1)
    else:
        var = "Wii mini" if k == "wii_mini" else "Wii"
        extra_pads = 0
    wert = KONSOLE[var] + extra_pads * GAMEPAD
    teile = []
    if extra_pads:
        teile.append(f"{extra_pads}x extra Gamepad")
    anzahl = zaehle_gruppen(echte)
    if stock:
        anzahl = {"wiimote_ohne_logo": 1} if anzahl else {}
    for feld, n in anzahl.items():
        wert += n * CTRL_PREIS[feld]
        teile.append(f"{n}x {KURZ.get(feld, feld)}")
    spiele = []   # Name je Foto zaehlen, Maximum ueber die Fotos (2 Lenkraeder = 2)
    for name in SPIEL_PREIS:
        def stueck(f):
            n = ((f.get("spiele_liste") or []) + (f.get("zubehoer_liste") or [])).count(name)
            if name == "MotionPlus Adapter":   # lose + auf Remotes gesteckt
                n += _z(f.get("motionplus_adapter_gesteckt"))
            return n
        spiele += [name] * min(max(stueck(f) for f in echte), 6)
    if "Wii Sports + Resort" in spiele:   # Kombi-Disc: Einzeltitel sind dieselbe Disc
        spiele = [s for s in spiele if s not in ("Wii Sports", "Wii Sports Resort")]
    if "Zumba + Guertel" in spiele and "Zumba" in spiele:
        spiele.remove("Zumba")
    sonstige = max(_z(f.get("spiele_sonstige"), 30) for f in echte)
    if stock:
        spiele, sonstige = [], 0
    wert += sum(SPIEL_PREIS[s] for s in spiele) + sonstige * SONSTIGES_SPIEL
    erg.update(variante=var, anzahl=anzahl, spiele=spiele, sonstige=sonstige, teile=teile,
               wert=round(wert, 2), vorsichtig=stock or len(wii) > 1)
    return erg


GRUPPEN = [  # (Original-Sorten billigste zuerst, Nachbau-Sorte)
    (["wiimote_original", "wiimote_motionplus", "wiimote_special"], "wiimote_ohne_logo"),
    (["nunchuk_original"], "nunchuk_nachbau"),
    (["wiiu_pro"], "wiiu_pro_nachbau"),
    (["classic_klein", "classic_gross"], None),
]


def zaehle_gruppen(fotos):
    """Dieselbe Remote ist oft auf mehreren Fotos, mal mit sichtbarem Logo, mal ohne.
    Gesamtzahl je Gruppe = hoechste Stueckzahl auf EINEM Foto (alle Sorten zusammen).
    Original nur so viele, wie auf irgendeinem Foto als Original belegt (bester Beweis).
    Der Rest der Gesamtzahl ist Noname."""
    anzahl = {}
    for originale, nachbau in GRUPPEN:
        felder = originale + ([nachbau] if nachbau else [])
        gesamt = max([sum(_z(f.get(k)) for k in felder) for f in fotos] or [0])
        orig = {k: max([_z(f.get(k)) for f in fotos] or [0]) for k in originale}
        # mehr Originale als Gesamt? -> billigste Sorte zuerst streichen
        for k in originale:
            zuviel = sum(orig.values()) - gesamt
            if zuviel <= 0:
                break
            orig[k] -= min(orig[k], zuviel)
        for k, n in orig.items():
            if n:
                anzahl[k] = n
        rest = gesamt - sum(orig.values())
        if nachbau and rest > 0:
            anzahl[nachbau] = rest
    return anzahl


def kombiniere(schnell, genau):
    """Haiku + Opus vorsichtig zusammen: Original-Controller nur so viele, wie BEIDE erkannt haben
    (Wii-Logo!), der Rest zaehlt als Noname. Spiele zaehlt die genaue Pruefung (liest Cover und
    Discs besser). Konsole: die guenstigere der beiden."""
    erg = dict(genau)
    var = genau["variante"]
    if KONSOLE.get(schnell.get("variante"), 999) < KONSOLE[var]:
        var = schnell["variante"]
    g_a, s_a = genau.get("anzahl", {}), schnell.get("anzahl", {})
    anzahl = {}
    for originale, nachbau in GRUPPEN:
        g_n = sum(g_a.get(f, 0) for f in originale)
        erlaubt = min(g_n, sum(s_a.get(f, 0) for f in originale))
        for f in originale:                      # billigste Sorte zuerst auffuellen
            n = min(g_a.get(f, 0), erlaubt)
            erlaubt -= n
            if n:
                anzahl[f] = n
        rest = g_n - sum(anzahl.get(f, 0) for f in originale)
        if nachbau:
            n = g_a.get(nachbau, 0) + rest
            if n:
                anzahl[nachbau] = n
    wert = KONSOLE[var] + sum(n * CTRL_PREIS[f] for f, n in anzahl.items())
    extra = [t for t in genau.get("teile", []) if "Gamepad" in t]
    if extra and var.startswith("Wii U") and genau["variante"].startswith("Wii U"):
        wert += int(extra[0].split("x")[0]) * GAMEPAD
    else:
        extra = []
    wert += sum(SPIEL_PREIS[s] for s in genau.get("spiele", [])) + genau.get("sonstige", 0) * SONSTIGES_SPIEL
    erg.update(variante=var, anzahl=anzahl, wert=round(wert, 2),
               teile=extra + [f"{n}x {KURZ.get(f, f)}" for f, n in anzahl.items()])
    return erg


def pruefe(urls, preis, min_marge, key):
    """2 Stufen: Haiku fuer alle, Opus nur wenn ein Lead moeglich ist. -> (ergebnis, info)"""
    bilder = [b for b in (bild_b64(u) for u in urls[:MAX_BILDER]) if b]
    if not bilder:
        return None, "keine Fotos geladen"
    j, m1 = frage(MODELL_SCHNELL, bilder, key)
    if j is None:
        return None, m1
    schnell = bewerte(j)
    schnell["modell"] = m1
    if schnell["grund"] or schnell["wert"] + PUFFER_VORPRUEFUNG - (preis or 0) < min_marge:
        return schnell, f"{len(bilder)} Fotos, nur Vorpruefung"
    j2, m2 = frage(MODELL_GENAU, bilder, key, controller_fotos(j))
    if j2 is None:
        return None, "genaue Pruefung fehlgeschlagen: " + m2
    genau = bewerte(j2)
    # Opus sieht die vergroesserten Ausschnitte und erkennt die Logos deutlich besser als Haiku
    # (Tests 13.12.): Opus-Ergebnis zaehlt, Haiku ist nur die Vorauswahl.
    erg = genau
    erg["modell"] = f"{m1} + {m2}"
    return erg, f"{len(bilder)} Fotos"


# ---- Referenzbilder der Spiele (Cover) -------------------------------------
# Ordner wii_referenz/: Dateiname = Spielname aus Benes Liste, z.B. "Mario Kart.jpg",
# "Mario Kart__disc.jpg". Eigene Fotos (Huelle/Disc) koennen einfach dazugelegt werden.
REF_ORDNER = os.path.join(A.HERE, "wii_referenz")
WIKI_TITEL = {
    "Mario Kart": ["Mario Kart Wii"],
    "Mario Bros": ["New Super Mario Bros. Wii", "de:New Super Mario Bros. Wii"],
    "Wii Sports": ["Wii Sports"],
    "Wii Sports Resort": ["Wii Sports Resort"],
    "Balance Board": ["Wii Balance Board"],
    "Wii Party": ["Wii Party"],
    "Mario Galaxy": ["Super Mario Galaxy", "Super Mario Galaxy 2"],
    "Mario Allstars": ["Super Mario All-Stars"],
    "Smash Bros": ["Super Smash Bros. Brawl"],
    "Mario Party 8": ["Mario Party 8"],
    "Mario Party 9": ["Mario Party 9"],
    "Animal Crossing": ["Animal Crossing: City Folk"],
    "Olympische Spiele": ["Mario & Sonic at the Olympic Games", "Mario & Sonic at the Olympic Winter Games",
                          "Mario & Sonic bei den Olympischen Spielen: London 2012"],
    "Donkey Kong": ["Donkey Kong Country Returns"],
    "Zelda": ["The Legend of Zelda: Twilight Princess", "The Legend of Zelda: Skyward Sword"],
    "Just Dance": ["Just Dance 3", "Just Dance 2"],
    "Zumba": ["Zumba Fitness", "Zumba Fitness 2", "de:Zumba Fitness"],
}


def referenz_laden():
    """Laedt Cover-Bilder von Wikipedia in den Ordner wii_referenz/ (einmalig, vorhandene bleiben)."""
    os.makedirs(REF_ORDNER, exist_ok=True)
    ua = {"User-Agent": "WiiReferenzLader/1.1 (private Nutzung; einmaliger Download weniger Cover)"}
    fehlt = 0
    for name, titel_liste in WIKI_TITEL.items():
        for nr, titel in enumerate(titel_liste, 1):
            ziel = os.path.join(REF_ORDNER, f"{name}__cover{nr}.jpg")
            if os.path.exists(ziel):
                continue
            bild = None
            for versuch in range(4):
                try:
                    # pilicense=any: Spiel-Cover sind "nicht frei" und fehlen sonst
                    sprache, t = ("de", titel[3:]) if titel.startswith("de:") else ("en", titel)
                    if titel == "Mario & Sonic bei den Olympischen Spielen: London 2012":
                        sprache = "de"
                    r = A.requests.get(f"https://{sprache}.wikipedia.org/w/api.php", headers=ua, timeout=20, params={
                        "action": "query", "titles": t, "prop": "pageimages", "piprop": "thumbnail",
                        "pithumbsize": 400, "pilicense": "any", "format": "json", "redirects": 1})
                    if r.status_code != 200 or not r.text.lstrip().startswith("{"):
                        A.time.sleep(20 * (versuch + 1))   # Wikipedia bremst -> warten
                        continue
                    seiten = r.json()["query"]["pages"].values()
                    bild = next((p["thumbnail"]["source"] for p in seiten if "thumbnail" in p), "")
                    break
                except Exception:
                    A.time.sleep(10)
            if bild:
                A.time.sleep(2)
                b = A.requests.get(bild, headers=ua, timeout=20)
                if b.status_code == 200 and len(b.content) > 2000 and bildtyp(b.content):
                    with open(ziel, "wb") as f:
                        f.write(b.content)
                    print(f"  + {name}: {titel}")
                else:
                    bild = None
            if not bild:
                fehlt += 1
                print(f"  - kein Bild fuer {titel}")
            A.time.sleep(3)
    da = len([d for d in os.listdir(REF_ORDNER) if not d.startswith(".")])
    print(f"Fertig: {da} Bilder in {REF_ORDNER}" + (f", {fehlt} fehlen (einfach nochmal starten)" if fehlt else ""))


def referenz_bloecke():
    if not os.path.isdir(REF_ORDNER):
        return []
    bloecke = [{"type": "text", "text": "REFERENZBILDER (Original-Cover/Discs der Spiele aus der Preisliste, "
                                        "deutsche Huellen koennen leicht anders aussehen):"}]
    for datei in sorted(os.listdir(REF_ORDNER)):
        if not datei.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            continue
        with open(os.path.join(REF_ORDNER, datei), "rb") as f:
            daten = f.read()
        typ = bildtyp(daten)
        if not typ or len(daten) > 3_500_000:
            continue
        name = datei.rsplit(".", 1)[0].split("__")[0]
        if name == "Wii Fit + Board":   # alte Dateien: Wii-Fit-Cover sind jetzt "sonstige Spiele"
            continue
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
    """Bene 13.12. abends: 18 EUR fuer alle Preise (Spielraum zum Handeln); Nur Abholung 25 (Bene 13.12. 18:47)."""
    if nur_abholung:
        return 25
    return 18


KONTO_TAGE_SICHER = 30     # mit "Sicher bezahlen" reicht ein Konto ab ca. 1 Monat
KONTO_TAGE_OHNE = 180      # ohne "Sicher bezahlen" mindestens 6 Monate


def konto_zu_neu(aktiv_seit, direkt, jetzt):
    if not aktiv_seit:
        return False
    return (jetzt - aktiv_seit).days < (KONTO_TAGE_SICHER if direkt else KONTO_TAGE_OHNE)


# Bei der Wii zahlt Bene auch per Ueberweisung -> das ist kein Warnzeichen
WARN_WII = [w for w in A.WARN_WOERTER if "berweisung" not in w and w != "kein abholen"]


def nur_abholung(html):
    t = A.text(html)
    return bool(re.search(r"Nur Abholung", t)) and not re.search(r"Versand (ab|möglich|moeglich)|\+ Versand", t)


SONSTIGES_SPIEL = 1.0   # Spiele, die nicht auf Benes Liste stehen (Bene, 13.12.)
KURZ = {"wiimote_original": "Wiimote (Wii-Logo)", "wiimote_motionplus": "Wiimote MotionPlus",
        "wiimote_special": "Wiimote Special Edition", "wiimote_ohne_logo": "Wiimote ohne Logo/Noname",
        "classic_klein": "Classic klein", "classic_gross": "Classic gross", "wiiu_pro": "Wii U Pro",
        "wiiu_pro_nachbau": "Wii U Pro Noname", "nunchuk_original": "Nunchuk", "nunchuk_nachbau": "Nunchuk Noname"}


def inhalt_text(a):
    teile = [a["variante"]] + list(a.get("teile", []))
    if a.get("fspiele"):
        teile.append(", ".join(a["fspiele"]))
    if a.get("sonstige"):
        teile.append(f"+ {a['sonstige']} andere Spiele")
    return " | ".join(teile)


def einzel_test(ziel, env, min_marge=None):
    """Ein Inserat: beide Pruefungen einzeln zeigen, Foto fuer Foto (zum Kontrollieren)."""
    key = env.get("ANTHROPIC_API_KEY")
    if not key:
        print("Kein ANTHROPIC_API_KEY in .env gefunden.")
        sys.exit(1)
    nr = re.sub(r"\D", "", ziel)
    versuche = [ziel] if ziel.startswith("http") else [
        f"{A.BASE}/s-anzeige/{nr}", f"{A.BASE}/s-anzeige/wii/{nr}-279-1", f"{A.BASE}/s-{nr}/k0"]
    html = ""
    for url in versuche:
        html = A.hole_detail(url) or ""
        if "viewad-description" in html:
            break
    if "viewad-description" not in html:
        print("Inserat nicht gefunden. Bitte den kompletten Link aus dem Browser nehmen.")
        sys.exit(1)
    titel = A.text((re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S) or [None, ""])[1])
    preis = A.zahl(A.text((re.search(r'id="viewad-price"[^>]*>(.*?)</h2>', html, re.S) or [None, ""])[1])) \
        or A.zahl((re.search(r'itemprop="price"\s+content="([\d.]+)', html) or [None, ""])[1]) or 0
    abholung = nur_abholung(html)
    mm = min_marge if min_marge is not None else mindest_marge(preis, abholung)
    urls = bild_urls(html)
    alle = set(re.findall(r"https://img\.kleinanzeigen\.de/api/v1/prod-ads/images/[0-9a-f/\-]+", html))
    print(f"(Bild-Links auf der ganzen Seite: {len(alle)}, davon in der Galerie: {len(urls)})")
    print(f"Titel: {titel} | Preis: {preis} EUR | {'Nur Abholung | ' if abholung else ''}Mindestmarge {mm} EUR")
    print(f"(Titel und Text gehen NICHT an die KI, nur die Fotos.) {len(urls)} Fotos")
    for u in urls:
        print("  ", u)
    REFERENZ[:] = referenz_bloecke()
    print(f"{(len(REFERENZ) - 2) // 2 if REFERENZ else 0} Referenzbilder")
    GROESSEN.clear()
    bilder = [b for b in (bild_b64(u) for u in urls) if b]
    print(f"Fotos geladen: {len(bilder)} (Groesse: {', '.join(GROESSEN)})")
    erg, zoom = [], ()
    for modell in (MODELL_SCHNELL, MODELL_GENAU):
        j, info = frage(modell, bilder, key, zoom)
        if modell == MODELL_SCHNELL:
            zoom = controller_fotos(j)
            pil = "" if pillow_da() else \
                " -- ACHTUNG: Pillow fehlt, keine Vergroesserung moeglich"
            print(f"(Vergroesserte Ausschnitte fuer die genaue Pruefung: Foto {', '.join(map(str, zoom)) or '-'}{pil})")
        print(f"\n=== {info} ===")
        if j is None:
            continue
        for f in j.get("fotos", []):
            ctrl = ", ".join(f"{_z(f.get(k))}x {KURZ[k]}" for k in CTRL_PREIS if _z(f.get(k)))
            sp = ", ".join(f.get("spiele_liste") or [])
            print(f"  Foto {f.get('nr')}: {f.get('konsole')} | {ctrl or 'keine Controller'}"
                  f"{' | Gamepad ' + str(f.get('gamepad')) if _z(f.get('gamepad')) else ''}"
                  f" | Spiele: {sp or '-'}{' + ' + str(f.get('spiele_sonstige')) + ' andere' if _z(f.get('spiele_sonstige'), 30) else ''}"
                  f"{' | Zubehoer: ' + ', '.join(f.get('zubehoer_liste')) if f.get('zubehoer_liste') else ''}"
                  f"{' | STOCKBILD' if f.get('echtes_foto') is False else ''}\n           {f.get('zeigt')}"
                  f"{' | Logo: ' + str(f.get('logo_beleg')) if f.get('logo_beleg') else ''}")
        e = bewerte(j)
        erg.append(e)
        a = dict(variante=e["variante"], teile=e.get("teile", []), fspiele=e.get("spiele", []),
                 sonstige=e.get("sonstige", 0))
        print(f"  -> {e['grund'] or ''} {inhalt_text(a)} | Wert {e['wert']:g} EUR | Marge {e['wert'] - preis:g} EUR")
    if len(erg) == 2:
        e = erg[1]
        a = dict(variante=e["variante"], teile=e.get("teile", []), fspiele=e.get("spiele", []),
                 sonstige=e.get("sonstige", 0))
        urteil = "kein Preis erkannt (z.B. 'zu verschenken'/'VB ohne Zahl') -> kein Lead" if not preis else \
            (f"kein Lead ({e['grund']})" if e.get("grund") else "LEAD" if e["wert"] - preis >= mm else "kein Lead")
        print(f"\nENDERGEBNIS: {inhalt_text(a)}\nWert {e['wert']:g} EUR | Marge {e['wert'] - preis:g} EUR -> {urteil}")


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
    ap.add_argument("--nur-neue", action="store_true", help="schon gemeldete Leads nicht nochmal melden")
    ap.add_argument("--ohne-sicher", action="store_true", help="(alt, ohne Wirkung: Wii braucht kein Sicher bezahlen)")
    ap.add_argument("--von", default="")
    ap.add_argument("--bis", default="")
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--pruefe", default="", help="EIN Inserat (Nummer oder Link) genau pruefen und alles anzeigen")
    ap.add_argument("--ohne-fotos", action="store_true", help="nur Text auswerten (ungenau)")
    ap.add_argument("--max-analysen", type=int, default=300, help="max. Inserate mit Foto-Analyse")
    ap.add_argument("--referenz-laden", action="store_true", help="Cover-Bilder einmalig herunterladen")
    args = ap.parse_args()
    if args.referenz_laden:
        referenz_laden()
        return
    env = A.lade_env()
    if args.pruefe:
        einzel_test(args.pruefe, env, args.min_marge)
        return
    A.warte_auf_sperre()
    fotos = not args.ohne_fotos
    if fotos and not env.get("ANTHROPIC_API_KEY"):
        print("ACHTUNG: kein ANTHROPIC_API_KEY in .env gefunden -> keine Foto-Analyse moeglich.")
        sys.exit(1)
    if fotos:
        REFERENZ[:] = referenz_bloecke()
        print(f"Foto-Analyse: {MODELL_SCHNELL}, bei moeglichem Lead zusaetzlich {MODELL_GENAU}; "
              f"{(len(REFERENZ) - 2) // 2 if REFERENZ else 0} Referenzbilder")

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
        html = A.hole_detail(a["url"])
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
        elif konto_zu_neu(d["aktiv_seit"], a.get("direkt"), jetzt):
            grund = f"Konto neu (aktiv seit {d['aktiv_seit']:%d.%m.%Y}, {'mit' if a.get('direkt') else 'ohne'} Sicher bezahlen)"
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
            e, info = pruefe(bild_urls(html), a["preis"], a["min_marge"], env["ANTHROPIC_API_KEY"])
            if e:
                a.update(foto=True, variante=e["variante"], wert=e["wert"], marge=round(e["wert"] - a["preis"], 2),
                         fspiele=e.get("spiele", []), sonstige=e.get("sonstige", 0), teile=e.get("teile", []),
                         kurz=e.get("kurz", ""), info=f"{info}, {e.get('modell')}",
                         vorsichtig=e.get("vorsichtig"))
                if e["grund"]:
                    grund = "Fotos: " + e["grund"]
            else:
                grund = "Foto-Pruefung fehlgeschlagen: " + info
        elif not grund and fotos:
            grund = "max. Anzahl Foto-Pruefungen erreicht"
        if grund:
            fakes.append((a, grund))
        elif a["marge"] >= a["min_marge"]:
            leads.append(a)
        print(f"  [{i}/{len(vorab)}] {a['preis']} EUR  {a['titel'][:50]}  -> "
              f"{grund or ('LEAD' if a['marge'] >= a['min_marge'] else 'zu teuer (Wert ~%s)' % a['wert'])}")
        if a.get("foto"):
            print(f"      Fotos ({a['info']}): {inhalt_text(a)} | Wert ~{a['wert']:g}")

    if args.nur_neue:
        leads = A.nur_neue(leads, "gemeldet_wii.json")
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
            inhalt = [inhalt_text(a)]
        elif a["controller"]:
            inhalt.append(f"{a['controller']} Contr.{' ' + a['ctrl_art'] if a['ctrl_art'] else ''}")
        if not a.get("foto") and a["nunchuk"]:
            inhalt.append(f"{a['nunchuk']} Nunchuk")
        if not a.get("foto") and a["spiele"]:
            inhalt.append(", ".join(a["spiele"]))
        pruef = ("Fotos geprueft" + (" (VORSICHTIG: Stockbild/mehrere Konsolen)" if a.get("vorsichtig") else "")
                 + (": " + a["kurz"][:100] if a.get("kurz") else "")) if a.get("foto") \
            else "NUR TEXT, Fotos nicht geprueft"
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
