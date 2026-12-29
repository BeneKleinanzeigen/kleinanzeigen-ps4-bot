#!/usr/bin/env python3
"""
Bewertung der PS4- und Wii-Inserate nach PROZENTUALER MARGE (Bene, 23.12.2026).
Ersetzt die alte Regel "mindestens 30 EUR Marge".

  EK = Angebotspreis x 1,05 + 6,99      Gewinn = VK - EK      Marge = Gewinn / VK
  Gemeldet wird nur ab 15 EUR Gewinn, und dann sofort (28.12.: etwas lockerer):
  TOP   ab 45 %  -> mit Ton
  GRUEN ab 35 %  -> mit Ton
  GELB  ab 15 %  -> ohne Ton
  Alle Meldungen gehen auch in die WhatsApp-Gruppe.
  VERHANDELN, etwas schlechter, ab 8 EUR Gewinn: sofort ohne Ton mit Gebot und Verkaeufer-Text, auch ohne VB
  0 bis 8 EUR Gewinn: nicht sofort, sondern 4 Tage spaeter in der Morgenliste (ankauf.py) zum Verhandeln.
  Der Bot schreibt nie selbst an Verkaeufer.
  Alles andere (ROT), defekt, gesperrt, keine PS4 -> keine Meldung, nur Protokoll

Rechenbeispiel zeigen:  python3 bewertung.py test
"""
import json
import os
import re
import sys
import threading
import time
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal

# ---- Einstellungen ----------------------------------------------------------
PREISE = {
    # Bene, 29.12.: Fat 60 und Slim 70, jeweils + 10 fuer die Vermietung. Pro 112 ohne Vermietung.
    "console": {"PS4": 70, "PS4 Slim": 80, "PS4 Pro": 112},
    "controller": {"schwarz": 17, "farbig": 25},
    "game_flat_price": 4,
}
GEBUEHR = Decimal("1.05")
VERSAND = Decimal("6.99")
MIN_GEWINN = Decimal("15")
ZIEL_GEWINN = Decimal("20")                # so viel Gewinn sollen Zielpreis, GRUEN und TOP mindestens bringen
MARGE_TOP, MARGE_GRUEN, MARGE_GELB = Decimal("0.45"), Decimal("0.35"), Decimal("0.15")
MARGE_WARNUNG = Decimal("0.60")
VERHANDELN_AB_GEWINN = Decimal("8")        # etwas schlechter als GELB: sofort mit Verkaeufer-Text, auch ohne VB
MAX_NACHLASS = Decimal("0.30")             # nie mehr als 30 % unter dem Angebot bieten

SYMBOL = {"TOP": "🔥", "GRUEN": "🟢", "GELB": "🟡", "ROT": "🔴"}
NAME = {"PS4": "PS4 Fat", "PS4 Slim": "PS4 Slim", "PS4 Pro": "PS4 Pro"}


# ---- Rechnen ----------------------------------------------------------------
def bewerte(vk, angebot):
    """vk = Verkaufswert aller Teile (> 0), angebot = voller Angebotspreis."""
    vk, angebot = Decimal(str(vk)), Decimal(str(angebot))
    ek = angebot * GEBUEHR + VERSAND
    gewinn = vk - ek
    marge = gewinn / vk
    if gewinn < MIN_GEWINN:
        stufe = "ROT"
    elif marge >= MARGE_TOP and gewinn >= ZIEL_GEWINN:
        stufe = "TOP"
    elif marge >= MARGE_GRUEN and gewinn >= ZIEL_GEWINN:
        stufe = "GRUEN"
    elif marge >= MARGE_GELB:
        stufe = "GELB"
    else:
        stufe = "ROT"
    ziel = min(vk * (1 - MARGE_GRUEN) - VERSAND, vk - ZIEL_GEWINN - VERSAND) / GEBUEHR
    return {"stufe": stufe, "vk": vk, "angebot": angebot, "ek": ek, "gewinn": gewinn, "marge": marge,
            "zielpreis": max(0, int(ziel.to_integral_value(ROUND_FLOOR))),
            "warnung": marge >= MARGE_WARNUNG}


def gelb_schwelle(angebot):
    """Ab welchem Abstand (VK - Angebot) ist ein Inserat mindestens GELB?
    Damit entscheidet foto_check, ob sich die genaue zweite Foto-Pruefung lohnt."""
    angebot = Decimal(str(angebot or 0))
    ek = angebot * GEBUEHR + VERSAND
    return float(max(ek / (1 - MARGE_GELB), ek + MIN_GEWINN) - angebot)


# ---- Texte ------------------------------------------------------------------
def euro(x):
    x = Decimal(str(x)).quantize(Decimal("0.01"), ROUND_HALF_UP)
    s = f"{x:.0f}" if x == x.to_integral_value() else f"{x:.2f}"
    return s.replace(".", ",") + " €"


def ganz(x):
    return str(int(Decimal(str(x)).quantize(Decimal("1"), ROUND_HALF_UP)))


def inhalt(variante, controller, spiele):
    teile = [NAME.get(variante, variante), f"{controller} Controller" if controller else "ohne Controller"]
    if spiele:
        teile.append(f"{spiele} {'Spiel' if spiele == 1 else 'Spiele'}")
    return ", ".join(teile)


def nachricht(b, was, url, hinweis=""):
    """was = erkannter Inhalt als Text, hinweis = optionale Zusatzzeile."""
    zeilen = [
        f"{SYMBOL[b['stufe']]} {ganz(b['marge'] * 100)} % | {ganz(b['gewinn'])} € Gewinn",
        was,
        f"Angebot {euro(b['angebot'])} | EK {euro(b['ek'])} | VK {euro(b['vk'])} | "
        f"Zielpreis bis {b['zielpreis']} €",
    ]
    if b["warnung"]:
        zeilen.append("⚠️ Betrug/Defekt prüfen")
    if hinweis:
        zeilen.append(hinweis)
    zeilen.append(url)
    return "\n".join(zeilen)


# ---- Verhandeln -------------------------------------------------------------
def ist_vb(ad):
    preis = ad.get("price") or {}
    return preis.get("negotiable") is True or str(preis.get("price_type")).upper() in (
        "NEGOTIABLE", "PLEASE_CONTACT")   # so nennt der Agent "VB", negotiable ist dort immer false


def vorschlag(b):
    """Bewertung zum Preis, den man dem Verkaeufer bietet: Zielpreis, hoechstens 30 % unter dem Angebot."""
    tief = (b["angebot"] * (1 - MAX_NACHLASS)).to_integral_value(ROUND_CEILING)
    return bewerte(b["vk"], max(b["zielpreis"], tief))


def biete_zeile(z):
    return f"🤝 BIETE {euro(z['angebot'])} | {ganz(z['marge'] * 100)} % Marge | {ganz(z['gewinn'])} € Gewinn"


def ek_zeile(z):
    return f"EK bei {euro(z['angebot'])}: {euro(z['ek'])} (inkl. 5 % + 6,99 € Versand)"


def verhandeln_nachricht(b, z, was, url, vb, genau_geprueft=False, hinweis=""):
    zeilen = [
        biete_zeile(z),
        was,
        f"Angebot {euro(b['angebot'])} {'VB' if vb else 'Festpreis'} ({ganz(b['gewinn'])} € Gewinn) | "
        f"{ek_zeile(z)} | VK {euro(b['vk'])}"]
    if not genau_geprueft:
        zeilen.append("Fotos nur schnell geprüft, bitte selbst kurz ansehen")
    if hinweis:
        zeilen.append(hinweis)
    return "\n".join(zeilen + [url])


def sicher_text(preis, geraet="PS4"):
    """Fuer Inserate ohne "Direkt kaufen", Wortlaut von Bene freigegeben (29.12.).
    Ablauf laut https://themen.kleinanzeigen.de/sicher-bezahlen/"""
    return (f"Hallo, ich habe großes Interesse an deiner {geraet} und würde sie sofort nehmen. Ich zahle dir {preis} € "
            "plus Versand, auch die Gebühren übernehme ich. Wäre „Sicher bezahlen“ über Kleinanzeigen für dich okay? "
            "Das ist ganz einfach: Ich schicke dir hier im Chat ein Angebot, du nimmst es an und ich bezahle direkt. "
            "Danach verschickst du das Paket, und sobald ich den Empfang bestätige, bekommst du dein Geld. So sind wir "
            "beide abgesichert. Wenn das für dich passt, schicke ich dir das Angebot gleich. Viele Grüße, Bene")


def verkaeufer_text(z, geraet="PS4", ohne_direkt=False):
    if ohne_direkt:
        return sicher_text(ganz(z["angebot"]), geraet)
    return (f"Hallo, ich interessiere mich für deine {geraet}. Würdest du sie mir für {ganz(z['angebot'])} € "
            "plus Versand verkaufen? Ich könnte direkt bezahlen. Viele Grüße")


# ---- Melden (gemeinsam fuer PS4 und Wii) --------------------------------------
_GRUPPE_SPERRE = threading.Lock()  # Lead und Verkaeufer-Text bleiben zusammen


def in_gruppe(texte):
    """Texte nacheinander in die WhatsApp-Gruppe (dort gibt es kein "ohne Ton"). Laeuft nebenher, weil
    wa_gruppe bei Fehlern mehrmals wartet. Kein Daemon: wii_live endet erst, wenn alles verschickt ist."""
    def los():
        try:
            import wa_gruppe
            time.sleep(2)  # ein lauter Lead geht eigene Wege, sein Verkaeufer-Text soll danach kommen
            with _GRUPPE_SPERRE:
                for t in texte:
                    wa_gruppe.senden(t, nur_leads=False)  # der Verkaeufer-Text hat keinen Link
        except Exception as e:
            print("WhatsApp-Gruppe:", e)
    threading.Thread(target=los).start()


def melden(b, was, url, vb, genau_geprueft, laut, leise, geraet="PS4", hinweis="", gruppe=None,
           ohne_direkt=False):
    """Schickt die passende Nachricht zur Bewertung b. Gibt die Stufe zurueck (ROT = keine Meldung).
    laut:   Telegram mit Ton, schickt selbst schon in die WhatsApp-Gruppe
    leise:  nur Telegram ohne Ton, darum gehen dieselben Texte hier zusaetzlich an gruppe(texte)"""
    stufe, leise_texte = b["stufe"], []
    if b["stufe"] in ("TOP", "GRUEN"):
        laut(nachricht(b, was, url, hinweis))
        if ohne_direkt:
            leise_texte = [verkaeufer_text(b, geraet, True)]
    elif b["stufe"] == "GELB":
        text = nachricht(b, was, url, hinweis)
        z = vorschlag(b)
        if b["angebot"] - z["angebot"] >= 3:
            # Verkaeufer-Text als eigene Nachricht, damit man ihn am Handy leicht kopieren kann
            leise_texte = [f"{text}\n\n{biete_zeile(z)}\n{ek_zeile(z)}", verkaeufer_text(z, geraet, ohne_direkt)]
        else:
            leise_texte = [text] + ([verkaeufer_text(b, geraet, True)] if ohne_direkt else [])
    elif b["gewinn"] >= VERHANDELN_AB_GEWINN:
        stufe, z = "VERHANDELN", vorschlag(b)
        leise_texte = [verhandeln_nachricht(b, z, was, url, vb, genau_geprueft, hinweis),
                       verkaeufer_text(z, geraet, ohne_direkt)]
    for t in leise_texte:
        leise(t)
    if gruppe and leise_texte:
        gruppe(leise_texte)
    if stufe in ("TOP", "GRUEN") or leise_texte:
        lead_merken(stufe, geraet, url, b)
    return stufe


LEADS_DATEI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "leads_gemeldet.jsonl")


def lead_merken(stufe, geraet, url, b):
    """Gemeldeten Lead fuer den Abendbericht (ki_kosten.py) notieren. Wirft nie einen Fehler."""
    try:
        zeile = {"t": int(time.time()), "stufe": stufe, "geraet": "Wii" if "wii" in str(geraet).lower() else "PS4",
                 "url": url, "angebot": float(b["angebot"]), "gewinn": float(b["gewinn"])}
        with open(LEADS_DATEI, "a", encoding="utf-8") as f:
            f.write(json.dumps(zeile) + "\n")
    except Exception:
        pass


def nachholen(*args):
    """Foto-Pruefung ausgefallen (z.B. KI-Guthaben leer): spaeter nochmal. Wirft nie einen Fehler."""
    try:
        import ankauf
        ankauf.nachholen_merken(*args)
    except Exception as e:
        print("Nachholen:", e)


def vormerken(*args):
    """Inserat ohne klaren Lead fuer die Morgenliste (ankauf.py) speichern. Wirft nie einen Fehler."""
    try:
        import ankauf
        ankauf.merken(*args)
    except Exception as e:
        print("Morgenliste:", e)


# ---- Defekt / gesperrt im Text ----------------------------------------------
_PROBLEM = re.compile(
    r"defekt\w*|kaputt\w*|bastler\w*|ersatzteil\w*|"
    r"(?:ps[n4]|konto|account|konsole|playstation)\w*[\s-]*sperre|\w*gesperrt\w*|gebannt\w*|banned|\bbann?\b|"
    r"blinkt (?:nur )?blau|blue light|"
    r"(?:geht|startet|schaltet)(?: sich)? (?:leider )?(?:nicht(?: mehr)?|nimmer) (?:an|ein)\b|"
    r"startet (?:leider )?nicht|bootet (?:leider )?nicht|"
    r"(?:funktioniert|funktionieren|funktionert) (?:leider )?nicht|(?:ohne|keine) funktion\b|"
    r"(?:liest|erkennt|nimmt) (?:leider )?keine (?:\w+ )?(?:discs?|cds?|dvds?|spiele|blu)|"
    r"laufwerk (?:geht|liest|zieht) (?:leider )?nicht|kein bild\b|nicht funktions\w+")
# Verneinung direkt davor: "nicht defekt", "keine Defekte", "keine Haftung fuer Defekte"
_VERNEINT = re.compile(
    r"\b(?:nicht|nix|nichts|kein\w*|ohne|nie|niemals|weder|noch)\s+"
    r"(?:(?:irgendwelche\w*|bekannte\w*|sichtbare\w*|technische\w*|haftung|gewährleistung|gewaehrleistung|"
    r"garantie|für|fuer|auf|bei|etwaige\w*|eventuelle\w*|spätere\w*|ist|war|sind|wurde|online|im|psn|oder)\s+){0,4}$")


def defekt_oder_gesperrt(titel, beschreibung):
    """Grund als Text, wenn Titel/Beschreibung auf Defekt oder Sperre hinweisen, sonst None."""
    t = re.sub(r"<[^>]+>", " ", f"{titel or ''} . {beschreibung or ''}").lower()
    for satz in re.split(r"[.,;:!?\n\r()|•]+", t):
        satz = re.sub(r"\s+", " ", satz)
        for m in _PROBLEM.finditer(satz):
            if not _VERNEINT.search(satz[:m.start()]):
                return f"Defekt/gesperrt laut Text ({m.group(0).strip()})"
    return None


# ---- Ablauf fuer ein neues Inserat (wird von webhook_server.py aufgerufen) ----
def verarbeite(ad, pricelist, analyse, laut, leise, log=print):
    """Bewertet ein Inserat und meldet es. Gibt die Stufe zurueck (ROT/None = keine Meldung)."""
    nr = ad.get("ad_id")
    titel, url = ad.get("title") or "", ad.get("ad_url") or ""
    grund = defekt_oder_gesperrt(titel, ad.get("description"))
    if grund:
        log(f"Anzeige {nr}: kein Lead, {grund}")
        return None
    preis = (ad.get("price") or {}).get("amount")
    if not isinstance(preis, (int, float)) or isinstance(preis, bool):
        preis = 0
    a = analyse(ad, dict(pricelist, margin_threshold=gelb_schwelle(preis)))
    if not a.get("gesamtwert") and str(a.get("begruendung")).startswith("Foto-Pruefung fehlgeschlagen"):
        nachholen(nr, url, titel, "PS4", a["begruendung"], not ad.get("_ohne_direkt"))
    if a.get("verdacht_defekt") or not a.get("gesamtwert"):
        log(f"Anzeige {nr}: kein Lead, {a.get('begruendung') or 'Wert 0'}")
        return None
    b = bewerte(a["gesamtwert"], preis)
    log(f"Anzeige {nr}: Angebot {preis} EUR, VK {b['vk']} EUR, EK {b['ek']:.2f} EUR, "
        f"Gewinn {b['gewinn']:.2f} EUR, Marge {b['marge'] * 100:.1f} % -> {b['stufe']} | {a.get('begruendung')}")
    genau = "+ claude-" in str(a.get("begruendung"))  # foto_check nennt dann beide Modelle
    stufe = melden(b, inhalt(a["variante"], a["controller_anzahl"], a["spiele_anzahl"]), url,
                   ist_vb(ad), genau, laut, leise, hinweis=ad.get("_hinweis") or "", gruppe=in_gruppe,
                   ohne_direkt=bool(ad.get("_ohne_direkt")))
    if stufe in ("ROT", "VERHANDELN", "GELB"):  # in 4 Tagen verhandeln (ohne KI)
        vormerken(nr, url, titel, "PS4", b, bool(ad.get("_ohne_direkt")),
                  inhalt(a["variante"], a["controller_anzahl"], a["spiele_anzahl"]), genau, stufe != "ROT")
    if stufe == "VERHANDELN":
        log(f"Anzeige {nr}: als Verhandlungs-Lead verschickt, Gebot {vorschlag(b)['angebot']} EUR")
    return stufe


def _test():
    vk = PREISE["console"]["PS4 Slim"] + 2 * PREISE["controller"]["schwarz"] + 10 * PREISE["game_flat_price"]
    b = bewerte(vk, 70)
    print(nachricht(b, inhalt("PS4 Slim", 2, 10), "[Link]"))
    print(f"\nVK {euro(b['vk'])}, EK {euro(b['ek'])}, Gewinn {euro(b['gewinn'])}, "
          f"Marge {b['marge'] * 100:.1f} %, {b['stufe']}, Zielpreis {b['zielpreis']} €")


if __name__ == "__main__":
    if sys.argv[1:] == ["test"]:
        _test()
    else:
        print(__doc__)
