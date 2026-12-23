#!/usr/bin/env python3
"""
Bewertung der PS4-Inserate nach PROZENTUALER MARGE (Bene, 23.12.2026).
Ersetzt die alte Regel "mindestens 30 EUR Marge".

  EK = Angebotspreis x 1,05 + 6,99      Gewinn = VK - EK      Marge = Gewinn / VK
  Gemeldet wird nur ab 20 EUR Gewinn, und dann sofort:
  TOP   ab 45 %  -> mit Ton
  GRUEN ab 35 %  -> mit Ton
  GELB  ab 20 %  -> ohne Ton
  Verhandeln: VB-Inserat verfehlt die Grenzen knapp, lohnt sich aber zum Zielpreis -> ohne Ton,
  mit fertigem Text fuer den Verkaeufer. Der Bot schreibt nie selbst an Verkaeufer.
  Alles andere (ROT), defekt, gesperrt, keine PS4 -> keine Meldung, nur Protokoll

Rechenbeispiel zeigen:  python3 bewertung.py test
"""
import re
import sys
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

# ---- Einstellungen ----------------------------------------------------------
PREISE = {
    "console": {"PS4": 60, "PS4 Slim": 70, "PS4 Pro": 90},
    "controller": {"schwarz": 17, "farbig": 25},
    "game_flat_price": 3,
}
GEBUEHR = Decimal("1.05")
VERSAND = Decimal("6.99")
MIN_GEWINN = Decimal("20")
MARGE_TOP, MARGE_GRUEN, MARGE_GELB = Decimal("0.45"), Decimal("0.35"), Decimal("0.20")
MARGE_WARNUNG = Decimal("0.60")
VERHANDELN_MAX_NACHLASS = Decimal("0.25")  # Zielpreis hoechstens 25 % unter dem Angebot
VERHANDELN_MIN_GEWINN = Decimal("30")      # Gewinn, wenn der Zielpreis klappt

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
    elif marge >= MARGE_TOP:
        stufe = "TOP"
    elif marge >= MARGE_GRUEN:
        stufe = "GRUEN"
    elif marge >= MARGE_GELB:
        stufe = "GELB"
    else:
        stufe = "ROT"
    ziel = min(vk * (1 - MARGE_GRUEN) - VERSAND, vk - MIN_GEWINN - VERSAND) / GEBUEHR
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


def nachricht(b, variante, controller, spiele, url):
    zeilen = [
        f"{SYMBOL[b['stufe']]} {ganz(b['marge'] * 100)} % | {ganz(b['gewinn'])} € Gewinn",
        inhalt(variante, controller, spiele),
        f"Angebot {euro(b['angebot'])} | EK {euro(b['ek'])} | VK {euro(b['vk'])} | "
        f"Zielpreis bis {b['zielpreis']} €",
    ]
    if b["warnung"]:
        zeilen.append("⚠️ Betrug/Defekt prüfen")
    zeilen.append(url)
    return "\n".join(zeilen)


# ---- Verhandeln -------------------------------------------------------------
def ist_vb(ad):
    preis = ad.get("price") or {}
    return preis.get("negotiable") is True or str(preis.get("price_type")).upper() == "NEGOTIABLE"


def lohnt_verhandeln(b):
    """Fuer Inserate, die zum Angebotspreis kein Lead sind."""
    return (b["zielpreis"] >= b["angebot"] * (1 - VERHANDELN_MAX_NACHLASS)
            and bewerte(b["vk"], b["zielpreis"])["gewinn"] >= VERHANDELN_MIN_GEWINN)


def biete_zeile(z):
    return f"🤝 BIETE {euro(z['angebot'])} | {ganz(z['marge'] * 100)} % Marge | {ganz(z['gewinn'])} € Gewinn"


def ek_zeile(z):
    return f"EK bei {euro(z['angebot'])}: {euro(z['ek'])} (inkl. 5 % + 6,99 € Versand)"


def verhandeln_nachricht(b, variante, controller, spiele, url, genau_geprueft=False):
    z = bewerte(b["vk"], b["zielpreis"])
    zeilen = [
        biete_zeile(z),
        inhalt(variante, controller, spiele),
        f"Angebot {euro(b['angebot'])} VB | {ek_zeile(z)} | VK {euro(b['vk'])}"]
    if not genau_geprueft:
        zeilen.append("Fotos nur schnell geprüft, bitte selbst kurz ansehen")
    return "\n".join(zeilen + [url])


def verkaeufer_text(b):
    return (f"Hallo, ich interessiere mich für deine PS4. Würdest du sie mir für {b['zielpreis']} € "
            "plus Versand verkaufen? Ich könnte direkt bezahlen. Viele Grüße")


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
    if a.get("verdacht_defekt") or not a.get("gesamtwert"):
        log(f"Anzeige {nr}: kein Lead, {a.get('begruendung') or 'Wert 0'}")
        return None
    b = bewerte(a["gesamtwert"], preis)
    text = nachricht(b, a["variante"], a["controller_anzahl"], a["spiele_anzahl"], url)
    log(f"Anzeige {nr}: Angebot {preis} EUR, VK {b['vk']} EUR, EK {b['ek']:.2f} EUR, "
        f"Gewinn {b['gewinn']:.2f} EUR, Marge {b['marge'] * 100:.1f} % -> {b['stufe']} | {a.get('begruendung')}")
    if b["stufe"] == "GELB":
        z = bewerte(b["vk"], b["zielpreis"])
        if ist_vb(ad) and b["angebot"] - b["zielpreis"] >= 3:
            leise(f"{text}\n\n{biete_zeile(z)}\n{ek_zeile(z)}")
            leise(verkaeufer_text(b))  # eigene Nachricht, damit man sie am Handy leicht kopieren kann
        else:
            leise(text)
    elif b["stufe"] == "ROT" and ist_vb(ad) and lohnt_verhandeln(b):
        genau = "+ claude-" in str(a.get("begruendung"))  # foto_check nennt dann beide Modelle
        leise(verhandeln_nachricht(b, a["variante"], a["controller_anzahl"], a["spiele_anzahl"], url, genau))
        leise(verkaeufer_text(b))
        log(f"Anzeige {nr}: als Verhandlungs-Lead verschickt, Zielpreis {b['zielpreis']} EUR")
        return "VERHANDELN"
    elif b["stufe"] != "ROT":
        laut(text)
    return b["stufe"]


def _test():
    vk = PREISE["console"]["PS4 Slim"] + 2 * PREISE["controller"]["schwarz"] + 10 * PREISE["game_flat_price"]
    b = bewerte(vk, 70)
    print(nachricht(b, "PS4 Slim", 2, 10, "[Link]"))
    print(f"\nVK {euro(b['vk'])}, EK {euro(b['ek'])}, Gewinn {euro(b['gewinn'])}, "
          f"Marge {b['marge'] * 100:.1f} %, {b['stufe']}, Zielpreis {b['zielpreis']} €")


if __name__ == "__main__":
    if sys.argv[1:] == ["test"]:
        _test()
    else:
        print(__doc__)
