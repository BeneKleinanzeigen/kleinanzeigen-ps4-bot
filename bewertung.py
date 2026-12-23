#!/usr/bin/env python3
"""
Bewertung der PS4-Inserate nach PROZENTUALER MARGE (Bene, 23.12.2026).
Ersetzt die alte Regel "mindestens 30 EUR Marge".

  EK = Angebotspreis x 1,05 + 6,99      Gewinn = VK - EK      Marge = Gewinn / VK
  TOP  ab 45 % und 15 EUR Gewinn  -> sofort mit Ton
  GRUEN ab 35 % und 15 EUR Gewinn -> sofort mit Ton
  GELB ab 25 %                    -> sofort ohne Ton
  ROT  alles andere               -> gesammelt einmal abends
  Defekt / gesperrt / keine PS4   -> gar keine Meldung

Aufruf:
  python3 bewertung.py test                      Rechenbeispiel zeigen
  python3 bewertung.py abend                     ROT-Sammlung jetzt schicken
  python3 bewertung.py abend --nur-um-uhrzeit    nur, wenn es in Deutschland ABEND_STUNDE Uhr ist (cron)
"""
import fcntl
import json
import os
import re
import sys
from datetime import datetime
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

HERE = os.path.dirname(os.path.abspath(__file__))

# ---- Einstellungen ----------------------------------------------------------
PREISE = {
    "console": {"PS4": 60, "PS4 Slim": 70, "PS4 Pro": 90},
    "controller": {"schwarz": 17, "farbig": 25},
    "game_flat_price": 3,
}
GEBUEHR = Decimal("1.05")
VERSAND = Decimal("6.99")
MIN_GEWINN = Decimal("15")
MARGE_TOP, MARGE_GRUEN, MARGE_GELB = Decimal("0.45"), Decimal("0.35"), Decimal("0.25")
MARGE_WARNUNG = Decimal("0.60")
ABEND_STUNDE = 20  # deutsche Zeit

SYMBOL = {"TOP": "🔥", "GRUEN": "🟢", "GELB": "🟡", "ROT": "🔴"}
NAME = {"PS4": "PS4 Fat", "PS4 Slim": "PS4 Slim", "PS4 Pro": "PS4 Pro"}
SAMMLUNG = os.path.join(HERE, "rot_sammlung.jsonl")


# ---- Rechnen ----------------------------------------------------------------
def bewerte(vk, angebot):
    """vk = Verkaufswert aller Teile (> 0), angebot = voller Angebotspreis."""
    vk, angebot = Decimal(str(vk)), Decimal(str(angebot))
    ek = angebot * GEBUEHR + VERSAND
    gewinn = vk - ek
    marge = gewinn / vk
    if marge >= MARGE_TOP and gewinn >= MIN_GEWINN:
        stufe = "TOP"
    elif marge >= MARGE_GRUEN and gewinn >= MIN_GEWINN:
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
    return float((angebot * GEBUEHR + VERSAND) / (1 - MARGE_GELB) - angebot)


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
    """Bewertet ein Inserat und meldet es. Gibt die Stufe zurueck (None = keine Meldung)."""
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
    if b["stufe"] == "ROT":
        rot_merken({"marge": float(b["marge"]), "text": text})
    elif b["stufe"] == "GELB":
        leise(text)
    else:
        laut(text)
    return b["stufe"]


# ---- ROT-Sammlung -----------------------------------------------------------
def _sperre():
    f = open(SAMMLUNG + ".lock", "w")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def _lies(pfad):
    try:
        with open(pfad, encoding="utf-8") as f:
            return [json.loads(z) for z in f if z.strip()]
    except FileNotFoundError:
        return []


def _schreibe(pfad, eintraege):
    with open(pfad + ".tmp", "w", encoding="utf-8") as f:
        f.writelines(json.dumps(e, ensure_ascii=False) + "\n" for e in eintraege)
    os.replace(pfad + ".tmp", pfad)


def rot_merken(eintrag):
    with _sperre():
        with open(SAMMLUNG, "a", encoding="utf-8") as f:
            f.write(json.dumps(eintrag, ensure_ascii=False) + "\n")


def abend(sende):
    """Schickt alle gesammelten roten Inserate, die besten zuerst. sende(text) -> True bei Erfolg.
    Was nicht verschickt werden konnte, bleibt fuer den naechsten Abend liegen."""
    with _sperre():
        alle = _lies(SAMMLUNG)
    if not alle:
        return 0
    offen = sorted(alle, key=lambda e: -e["marge"])
    kopf = f"🔴 ROT heute: {len(offen)} {'Inserat' if len(offen) == 1 else 'Inserate'}"
    geschickt = []
    while offen:
        text, paket = kopf, []
        while offen and (not paket or len(text) + len(offen[0]["text"]) < 3800):
            text += "\n\n" + offen[0]["text"]
            paket.append(offen.pop(0))
        if not sende(text):
            break
        geschickt += paket
        kopf = "🔴 ROT heute (weiter)"
    with _sperre():
        rest = _lies(SAMMLUNG)  # inzwischen koennen neue dazugekommen sein
        for e in geschickt:
            rest.remove(e)
        _schreibe(SAMMLUNG, rest)
    return len(geschickt)


def _sende_telegram(text):
    import requests
    env = dict(os.environ)
    pfad = os.path.join(HERE, ".env")
    if os.path.exists(pfad):
        for z in open(pfad, encoding="utf-8"):
            if "=" in z and not z.strip().startswith("#"):
                k, v = z.strip().split("=", 1)
                env.setdefault(k.replace("export ", "").strip(), v.strip().strip('"').strip("'"))
    token = env.get("TELEGRAM_BOT_TOKEN") or env.get("TG_TOKEN")
    chat = env.get("TELEGRAM_CHAT_ID_FILTERED")
    if not token or not chat:
        print("Telegram-Zugang nicht in .env gefunden")
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=20,
                          data={"chat_id": chat, "text": text, "disable_web_page_preview": True,
                                "disable_notification": True})
    except requests.RequestException as e:
        print("Telegram nicht erreichbar:", type(e).__name__)
        return False
    if not r.ok:
        print("Telegram Fehler:", r.status_code, r.text[:200])
    return r.ok


def _test():
    vk = PREISE["console"]["PS4 Slim"] + 2 * PREISE["controller"]["schwarz"] + 10 * PREISE["game_flat_price"]
    b = bewerte(vk, 70)
    print(nachricht(b, "PS4 Slim", 2, 10, "[Link]"))
    print(f"\nVK {euro(b['vk'])}, EK {euro(b['ek'])}, Gewinn {euro(b['gewinn'])}, "
          f"Marge {b['marge'] * 100:.1f} %, {b['stufe']}, Zielpreis {b['zielpreis']} €")


if __name__ == "__main__":
    befehl = sys.argv[1] if len(sys.argv) > 1 else ""
    if befehl == "test":
        _test()
    elif befehl == "abend":
        from zoneinfo import ZoneInfo
        jetzt = datetime.now(ZoneInfo("Europe/Berlin"))
        if "--nur-um-uhrzeit" not in sys.argv or jetzt.hour == ABEND_STUNDE:
            print(f"{jetzt:%d.%m. %H:%M} ROT-Sammlung: {abend(_sende_telegram)} Inserate geschickt")
    else:
        print(__doc__)
