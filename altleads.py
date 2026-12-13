#!/usr/bin/env python3
"""
Einmal-Suche nach AELTEREN PS4-Inseraten auf Kleinanzeigen, die (meist nach
Preissenkung) jetzt im Ankaufsbereich liegen. Filtert typische Fake-Inserate.

Aufruf auf dem Server:
    cd /root/ps4bot && python3 altleads.py

Optionen (alle optional):
    --seiten 50        max. Seiten je Preisstufe (je ~25 Inserate)
    --min-alter 7      Inserat muss mind. so viele Tage online sein
    --nur-gesenkt      nur Inserate mit sichtbarer Preissenkung (durchgestrichener Preis)
    --plz 10115 --umkreis 100   nur im Umkreis um eine PLZ (km)
    --telegram         Ergebnis zusaetzlich an den gefilterten Telegram-Chat schicken
"""
import argparse
import base64
import fcntl
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta

import requests

BASE = "https://www.kleinanzeigen.de"
HERE = os.path.dirname(os.path.abspath(__file__))

# ---- Fake-Filter -----------------------------------------------------------
MIN_KONTO_TAGE = 180       # Verkaeufer muss mind. so lange (Tage) bei Kleinanzeigen sein
MAX_GEMERKT = 10          # mehr als 10x gemerkt (Herz) -> Fake-Verdacht, raus
MAX_BESUCHER = None        # z.B. 1500 -> Inserate mit mehr Aufrufen raus (None = aus)
SCHLECHTE_WOERTER = [
    "defekt", "bastler", "ersatzteil", "suche", "tausch", "kaufe", "ankauf",
    "nur controller", "nur spiel", "gehäuse", "gehaeuse", "kaputt", "reparatur",
    "ps5", "playstation 5", "xbox", "switch", "ps3", "vr brille", "vr set", "vr-set",
    "playstation vr", "psvr", "ps vr", "kamera", "lenkrad", "headset", "ladestation",
]
ZUBEHOER = ["steuerpult", "gehäuse", "gehaeuse", "abdeckung", "faceplate", "cover", "controller", "dualshock", "festplatte", "hdd", "ssd", "spiel", "game", "netzteil",
            "kabel", "fernbedienung", "stand", "lüfter"]
KONSOLE = ["konsole", "slim", "ps4 pro", "playstation 4 pro", "bundle"]
KONSOLE_PFLICHT = re.compile(r"ps\s?4|playstation\s?4|playstation|konsole")
WARN_WOERTER = [  # typische Betrugs-Texte -> Inserat raus
    "nur versand", "nur paypal freunde", "whatsapp", "nur überweisung",
    "nur ueberweisung", "bin im ausland", "kein abholen",
]

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Language": "de-DE,de;q=0.9"})


# Konsolenwerte laut Bene (13.12.2026): Fat 60 + 10 Miete, Slim 70 + 10 Miete, Pro 110 ohne Miete
KONSOLENWERT = {"PS4": 70, "PS4 Slim": 80, "PS4 Pro": 110}


def lade_preisliste():
    pfade = [os.path.join(HERE, "pricelist.json"), "/root/ps4bot/pricelist.json"]
    for p in pfade:
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
    return {"console": {"PS4": 60, "PS4 Slim": 70, "PS4 Pro": 90},
            "controller": {"schwarz": 19, "farbig": 25},
            "game_flat_price": 3, "margin_threshold": 30}


def lade_env():
    env = dict(os.environ)
    p = os.path.join(HERE, ".env")
    if os.path.exists(p):
        for zeile in open(p, encoding="utf-8"):
            zeile = zeile.strip()
            if zeile and not zeile.startswith("#") and "=" in zeile:
                k, v = zeile.split("=", 1)
                env.setdefault(k.strip().removeprefix("export ").strip(),
                               v.strip().strip('"').strip("'"))
    return env


SPERRE = None


def andere_suche_laeuft():
    """Laeuft schon ein anderes Such-Skript (altleads.py / wii_altleads.py)?"""
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or int(pid) in (os.getpid(), os.getppid()):
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                teile = f.read().decode(errors="ignore").split("\0")
        except OSError:
            continue
        if teile and "python" in os.path.basename(teile[0]) and any(
                os.path.basename(t) in ("altleads.py", "wii_altleads.py") for t in teile[1:3]):
            return True
    return False


def warte_auf_sperre():
    """Immer nur EINE Suche gleichzeitig (PS4 und Wii). Die zweite wartet, bis die erste fertig ist."""
    global SPERRE
    SPERRE = open(os.path.join(HERE, "suche.lock"), "w")
    gewartet = False
    while True:
        try:
            fcntl.flock(SPERRE, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if not andere_suche_laeuft():  # auch alte Versionen ohne Sperre beachten
                break
            fcntl.flock(SPERRE, fcntl.LOCK_UN)
        except BlockingIOError:
            pass
        if not gewartet:
            print(f"Es laeuft schon eine andere Suche. Warte, bis sie fertig ist ... ({datetime.now():%H:%M})")
            gewartet = True
        time.sleep(30)
    if gewartet:
        print(f"Andere Suche fertig, es geht los. ({datetime.now():%H:%M})")


class Geblockt(Exception):
    pass


def hole(url, versuche=2):
    for i in range(versuche):
        try:
            r = S.get(url, timeout=25)
            if r.status_code == 200:
                return r.text
            if r.status_code in (403, 429):
                # Sicherheitsbremse: sofort komplett aufhoeren, nichts erzwingen
                raise Geblockt(r.status_code)
            return None
        except requests.RequestException as e:
            print("  ! Netzwerkfehler:", e)
            time.sleep(5)
    return None


def text(html):
    html = re.sub(r"<[^>]+>", " ", html or "")
    return re.sub(r"\s+", " ", html).replace("&nbsp;", " ").replace("&amp;", "&").strip()


def zahl(s):
    m = re.search(r"(\d[\d.]*)", s or "")
    return int(m.group(1).replace(".", "")) if m else None


def datum(s):
    """'Heute, 12:00' / 'Gestern, 09:12' / '05.11.2026' -> datetime"""
    s = s or ""
    if "Heute" in s:
        return datetime.now()
    if "Gestern" in s:
        return datetime.now() - timedelta(days=1)
    m = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", s)
    if m:
        return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    return None


SUCHBEGRIFFE = ["ps4", "playstation-4"]


def preisbaender(lo, hi, schritt=10):
    b, x = [], lo
    while x <= hi:
        b.append((x, min(x + schritt - 1, hi)))
        x += schritt
    return b


def tag(s, ende=False):
    """'30.11.' oder '30.11.2026' -> datetime; Jahr automatisch (nie in der Zukunft)"""
    m = re.match(r"\s*(\d{1,2})\.(\d{1,2})\.?(\d{4})?", s or "")
    if not m:
        return None
    heute = datetime.now()
    jahr = int(m.group(3)) if m.group(3) else heute.year
    d = datetime(jahr, int(m.group(2)), int(m.group(1)))
    if not m.group(3) and d > heute:
        d = d.replace(year=jahr - 1)
    return d + timedelta(hours=23, minutes=59) if ende else d


def such_url(seite, args, lo=None, hi=None, begriff="ps4"):
    preis = f"preis:{lo if lo is not None else args.min_preis}:{hi if hi is not None else args.max_preis}"
    teile = ["s-konsolen"]
    if args.plz:
        teile.append(args.plz)
    if seite > 1:
        teile.append(f"seite:{seite}")
    teile.append(preis)
    kat = "k0c279" + (f"r{args.umkreis}" if args.plz else "")
    return f"{BASE}/{'/'.join(teile)}/{begriff}/{kat}"


def parse_suche(html):
    ads = []
    for block in re.split(r'<article\s', html)[1:]:
        block = block.split("</article>")[0]
        m_id = re.search(r'data-adid="(\d+)"', block)
        m_href = re.search(r'data-href="([^"]+)"', block) or re.search(r'href="(/s-anzeige/[^"]+)"', block)
        if not m_id or not m_href:
            continue
        m_titel = re.search(r"<h3[^>]*>\s*<a[^>]*>(.*?)</a>", block, re.S) \
            or re.search(r'<a[^>]*class="ellipsis"[^>]*>(.*?)</a>', block, re.S) \
            or re.search(r"<h2[^>]*>(.*?)</h2>", block, re.S)
        m_preis = re.search(r'<p class="[^"]*font-strong[^"]*text-secondary[^"]*">(.*?)</p>', block, re.S) \
            or re.search(r'price-shipping--price">(.*?)</p>', block, re.S)
        m_alt = re.search(r'<p class="[^"]*line-through[^"]*">(.*?)</p>', block, re.S) \
            or re.search(r'price-shipping--old-price">(.*?)</p>', block, re.S)
        m_dat = re.search(r'aditem-main--top--right">(.*?)</div>', block, re.S) \
            or re.search(r">\s*((?:Heute|Gestern)[^<]{0,10}|\d{2}\.\d{2}\.\d{4})\s*<", block)
        m_ort = re.search(r'aditem-main--top--left">(.*?)</div>', block, re.S) \
            or re.search(r"<span>\s*(\d{5}\s[^<]{2,60})</span>", block)
        ads.append({
            "id": m_id.group(1),
            "url": BASE + m_href.group(1),
            "titel": (text(m_titel.group(1)) if m_titel else "")
            or m_href.group(1).split("/")[2].replace("-", " "),
            "preis_text": text(m_preis.group(1)) if m_preis else "",
            "preis": zahl(text(m_preis.group(1))) if m_preis else None,
            "alter_preis": zahl(text(m_alt.group(1))) if m_alt else None,
            "datum": datum(text(m_dat.group(1))) if m_dat else None,
            "datum_roh": text(m_dat.group(1))[:30] if m_dat else "(kein Datum gefunden)",
            "ort": text(m_ort.group(1)) if m_ort else "",
            "gewerblich": "Gewerblich" in block,
            "direkt": "Direkt kaufen" in block,
        })
    return ads


DETAIL_CACHE = {}

# ---- Foto-Pruefung (gleiche Regeln wie der Live-Bot) -------------------------
FOTO_MODELL = "claude-haiku-5-5"
FOTO_MODELL_ALT = "claude-haiku-4-5-20251001"
MAX_FOTOS = 6


def bild_urls(html):
    """Nur Bilder der Galerie (nicht 'aehnliche Anzeigen' weiter unten)."""
    html = html or ""
    start, ende = html.find("galleryimage"), html.find("viewad-description")
    if 0 <= start < ende:
        html = html[start:ende]
    elif ende > 0:
        html = html[:ende]
    urls, gesehen = [], set()
    for m in re.finditer(r"(https://img\.kleinanzeigen\.de/api/v1/prod-ads/images/[0-9a-f/\-]+)", html):
        if m.group(1) not in gesehen:
            gesehen.add(m.group(1))
            urls.append(m.group(1) + "?rule=$_59.JPG")
    return urls[:MAX_FOTOS]


def bild_b64(url):
    try:
        r = S.get(url, timeout=20)
        if r.status_code != 200 or len(r.content) < 2000:
            return None
        typ = r.headers.get("Content-Type", "image/jpeg").split(";")[0]
        if typ not in ("image/jpeg", "image/png", "image/webp", "image/gif"):
            typ = "image/jpeg"
        return {"type": "base64", "media_type": typ, "data": base64.b64encode(r.content).decode()}
    except Exception:
        return None


FOTO_PROMPT = """Du pruefst ein Kleinanzeigen-Inserat fuer einen Ankaeufer von PS4-Konsolen.
Die FOTOS sind entscheidend. Zaehle nur, was auf den Fotos wirklich zu sehen ist.
Angaben in Titel/Beschreibung oder im Feld "Anzahl Controller" zaehlen NICHT, wenn es auf den Fotos nicht zu sehen ist.
Zaehle nichts doppelt, wenn derselbe Gegenstand auf mehreren Fotos ist.

Titel: {titel}
Beschreibung: {beschreibung}

1. ist_ps4: Ist auf den Fotos eindeutig eine komplette PlayStation 4 KONSOLE (FAT, Slim oder Pro) zu sehen,
   die zum Angebot gehoert? PS3, PS5, PS2, Xbox, Nintendo usw. sind KEINE PS4. Nur Spiele, nur Controller,
   nur Gehaeuse/Abdeckung/Ersatzteile oder nur Zubehoer -> false (nur_teile = true).
2. stockbild: true, wenn Fotos wie Werbe-/Katalog-/Internetbilder aussehen (weisser Hintergrund, Produktfoto).
   mehrere_konsolen: true, wenn auf den Fotos verschiedene Konsolen zu sehen sind.
3. variante: "FAT", "Slim" oder "Pro". variante_sicher: true NUR wenn eindeutig erkennbar
   (Pro: 3 Schichten, Slim: abgerundet, flach, keine glaenzende Haelfte). Sonst false.
4. Controller: nur ORIGINAL Sony DualShock 4 (PS-Logo in der Mitte, Lightbar oben), die auf ECHTEN
   Fotos des Verkaeufers (keine Stockbilder) eindeutig zum Angebot gehoeren. Jeden Controller nur
   einmal zaehlen, auch wenn er auf mehreren Fotos ist. Im Zweifel weniger zaehlen.
   controller_schwarz, controller_farbig (farbig = alles nicht schwarze, z.B. weiss, rot, camo).
5. spiele_auf_fotos: Anzahl PS4-Spiele (Huellen/Discs) auf echten Fotos.
6. defekt_verdacht: true, wenn Fotos oder Text auf Defekt hindeuten.

Antworte NUR mit diesem JSON:
{{"ist_ps4": true, "nur_teile": false, "andere_konsole": "", "stockbild": false, "mehrere_konsolen": false,
  "variante": "FAT", "variante_sicher": false, "controller_schwarz": 0, "controller_farbig": 0,
  "spiele_auf_fotos": 0, "defekt_verdacht": false,
  "kurz": "was du siehst, max 15 Woerter, deutsch"}}"""


def foto_pruefung(env, a, d):
    key = env.get("ANTHROPIC_API_KEY") or env.get("ANTHROPIC_KEY")
    if not key:
        return None, "kein ANTHROPIC_API_KEY in .env"
    inhalt = []
    for i, u in enumerate(d.get("bilder") or [], 1):
        b = bild_b64(u)
        if b:
            inhalt += [{"type": "text", "text": f"Foto {i}:"}, {"type": "image", "source": b}]
    if not inhalt:
        return None, "keine Fotos"
    prompt = FOTO_PROMPT.format(titel=a["titel"], beschreibung=(d.get("beschreibung") or "")[:2000])
    body = {"model": FOTO_MODELL, "max_tokens": 4000,
            "messages": [{"role": "user", "content": inhalt + [{"type": "text", "text": prompt}]}]}
    for versuch in range(3):
        try:
            r = requests.post("https://api.anthropic.com/v1/messages", json=body, timeout=120, headers={
                "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
            if r.status_code in (400, 404) and body["model"] != FOTO_MODELL_ALT:
                body["model"] = FOTO_MODELL_ALT
                continue
            if r.status_code in (429, 500, 529):
                time.sleep(15 * (versuch + 1))
                continue
            if r.status_code != 200:
                return None, f"Claude-Fehler {r.status_code}"
            txt = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
            return json.loads(txt[txt.find("{"):txt.rfind("}") + 1]), "ok"
        except Exception as e:
            fehler = str(e)[:80]
            time.sleep(5)
    return None, "Claude nicht erreichbar " + (locals().get("fehler") or "")


def wert_aus_fotos(j, titel, pl):
    def n(k, mx):
        try:
            return max(0, min(int(j.get(k) or 0), mx))
        except (TypeError, ValueError):
            return 0
    ja = lambda k: j.get(k) is True or str(j.get(k)).lower() == "true"
    unsicher = ja("stockbild") or ja("mehrere_konsolen")
    v = str(j.get("variante") or "FAT").lower()
    if unsicher or not ja("variante_sicher"):
        v = "fat"  # im Zweifel guenstigste Variante
    var = "PS4 Pro" if "pro" in v else ("PS4 Slim" if "slim" in v else "PS4")
    schwarz, farbig, spiele = n("controller_schwarz", 4), n("controller_farbig", 4), n("spiele_auf_fotos", 15)
    if unsicher:  # Stock-/Fremdbilder: hoechstens 1 Controller, keine Spiele
        schwarz, farbig, spiele = min(schwarz + farbig, 1), 0, 0
    wert = (pl["console"][var] + schwarz * pl["controller"]["schwarz"] + farbig * pl["controller"]["farbig"]
            + spiele * pl.get("game_flat_price", 3))
    return var, schwarz + farbig, spiele, wert


def detail(a):
    """Anzeige oeffnen (mit Zwischenspeicher, damit nichts doppelt geladen wird)"""
    if a["id"] not in DETAIL_CACHE:
        html = hole(a["url"])
        time.sleep(2)
        DETAIL_CACHE[a["id"]] = parse_detail(html) if html else None
    return DETAIL_CACHE[a["id"]]


def parse_detail(html):
    t = text(html)
    m_aktiv = re.search(r"Aktiv seit (\d{2}\.\d{2}\.\d{4})", t)
    m_anz = re.search(r"Anzahl\s+(?:der\s+)?Controller\s*:?\s*(\d+)", t)
    m_art = re.search(r"\bArt\s*:?\s*(Konsolen?|Zubeh\w+|Controller|Spiele|Sonstige\w*)", t)
    m_extra = re.search(r'id="viewad-extra-info"(.*?)</div>\s*</div>', html, re.S)
    m_beschr = re.search(r'id="viewad-description-text"[^>]*>(.*?)</p>', html, re.S)
    return {
        "aktiv_seit": datum(m_aktiv.group(1)) if m_aktiv else None,
        "online_seit": (datum(text(m_extra.group(1))) if m_extra else None)
        or datum((re.search(r"icon-calendar[^>]*>\s*</i>\s*<span>([^<]+)</span>", html) or [None, ""])[1]),
        "beschreibung": text(m_beschr.group(1)) if m_beschr else "",
        "anzahl_controller": int(m_anz.group(1)) if m_anz else None,
        "bilder": bild_urls(html),
        "art": m_art.group(1) if m_art else "",
        "gemerkt": gemerkt(html),
        "sicher": sicher_bezahlen(html),
        "zufriedenheit": ("TOP Zufriedenheit" in t) or ("Sehr freundlich" in t),
        "verkauft": ("Reserviert" in t[:3000]) or ("Gelöscht" in t[:3000]),
    }


MERK_MUSTER = [
    r'"(?:watchlistCount|watchListCount|numWatchers|watchersCount|watchCount|favoriteCount|favouriteCount|numFavorites|savedCount|bookmarkCount|merkCount)"\s*:\s*"?(\d+)',
    r'data-(?:watchlist-count|watchers|favorite-count|count)="(\d+)"',
    r'(\d+)\s*(?:x|mal|Mal)?\s*gemerkt',
]


SICHER_MUSTER = [
    r'>\s*Sicher bezahlen\s*<',
    r'>\s*Direkt kaufen\s*<',
    r'"(?:buyNowEnabled|isBuyNowEnabled|buyNow|securePayment|paymentEnabled|isPaymentEnabled|secureCheckout)"\s*:\s*true',
    r'id="viewad-(?:buy-now|payment|secure-payment)',
]


def sicher_bezahlen(html):
    return any(re.search(m, html) for m in SICHER_MUSTER)


def gemerkt(html):
    for m in MERK_MUSTER:
        r = re.search(m, html)
        if r:
            return int(r.group(1))
    return None


def debug_anzeige(url):
    html = hole(url) or ""
    print("Seite geladen:", len(html), "Zeichen. Gefundene Merk-Zahl:", gemerkt(html),
          "| Sicher bezahlen erkannt:", sicher_bezahlen(html))
    for w in ("sicher bezahlen", "direkt kaufen", "buyNow", "payment", "watch", "merk", "favor", "heart", "herz", "bookmark", "numVisits"):
        for m in list(re.finditer(w, html, re.I))[:4]:
            print(f"[{w}]", html[max(0, m.start() - 120):m.end() + 120].replace("\n", " "))


def kompakt(h):
    h = re.sub(r"<svg.*?</svg>", "", h, flags=re.S)
    h = re.sub(r"<script.*?</script>", "", h, flags=re.S)
    h = re.sub(r'\s(?:srcset|src|style|alt|loading|aria-[a-z-]+|tabindex|rel|target)="[^"]*"', "", h)
    return re.sub(r"\s+", " ", h)


def html_check(args):
    html = hole(such_url(1, args, 60, 90, "ps4")) or ""
    print("=== SUCHSEITE ===", len(html), "Zeichen")
    print("Marker:", {k: (k in html) for k in ("__NEXT_DATA__", "ld+json", "<article", "data-adid", "aditem")})
    teile = re.split(r"<article\s", html)
    if len(teile) > 1:
        print("ERSTES INSERAT (Ende):", kompakt("<article " + teile[1].split("</article>")[0])[2300:5000])
    m = re.search(r'data-href="(/s-anzeige/[^"]+)"', html) or re.search(r'href="(/s-anzeige/[^"]+)"', html)
    if not m:
        return
    time.sleep(2)
    d = hole(BASE + m.group(1)) or ""
    print("\n=== ANZEIGE ===", BASE + m.group(1), len(d), "Zeichen")
    t = kompakt(d)
    for w in ("bezahl", "kaufen", "payment", "buyNow", "merk", "watch", "favorit", "viewad-cntr", "counter"):
        treffer = [m.start() for m in re.finditer(w, t, re.I)
                   if "mainnav" not in t[max(0, m.start() - 200):m.start()]][:3]
        for i in treffer:
            print(f"[{w}]", t[max(0, i - 120):i + 150])
        if not treffer:
            print(f"[{w}] -- nicht gefunden --")


def besucher(ad_id):
    try:
        r = S.get(f"{BASE}/s-vac-inc-get.json", params={"adId": ad_id}, timeout=15)
        return r.json().get("numVisits")
    except Exception:
        return None


ZAHLWORT = {"ein": 1, "einem": 1, "einen": 1, "eins": 1, "zwei": 2, "drei": 3, "vier": 4}
KEIN_CTRL = re.compile(r"(ohne|kein|keine|keinen)\W+((original\w*|ps4|sony|dualshock|passende\w*|zugeh\w+)\W+){0,2}"
                       r"(controller|gamepad|dualshock)|controller\W+(\w+\W+){0,2}"
                       r"(fehlt|fehlen|nicht\s+(dabei|enthalten|inklusive|inkl))|nur\s+(die\s+)?konsole")
NACHBAU = re.compile(r"nicht\s+original|nachbau|kompatibel|drittanbieter|third\s*party|no\s*name")


def controller_anzahl(t, anzahl_feld):
    """Wie viele ORIGINAL-Controller sind dabei? Im Zweifel 0 (lieber vorsichtig rechnen)."""
    if KEIN_CTRL.search(t):
        return 0
    if anzahl_feld is not None:
        n = anzahl_feld
    else:
        m = re.search(r"(?<![a-z\d])(\d|ein|einem|einen|eins|zwei|drei|vier)\s*(x\s*)?(original\w*\s+|sony\s+|ps4\s+|"
                      r"dualshock\s*4?\s+|wireless\s+)*(controller|dualshock|gamepad|kontroller)", t)
        if m:
            n = int(m.group(1)) if m.group(1).isdigit() else ZAHLWORT[m.group(1)]
        elif re.search(r"(mit|inkl\w*\.?|plus|\+|und|&)\s*(original\w*\s+|sony\s+|ps4\s+)*(controller|dualshock|gamepad)", t):
            n = 1
        else:
            n = 0
    if n and NACHBAU.search(t):
        return 0
    return max(0, min(n, 4))


def schaetze_wert(titel, beschr, pl, anzahl_feld=None):
    t = (titel + " " + beschr).lower()
    tl, bl = titel.lower(), beschr.lower()
    pro_re = r"(ps4|playstation\s*4)\s*pro\b"
    # Pro nur, wenn es im Titel steht (Beschreibungen erwaehnen oft 'auch fuer PS4 Pro')
    if re.search(pro_re, tl):
        var = "PS4 Pro"
    elif "slim" in tl:
        var = "PS4 Slim"
    elif re.search(r"\b(normal|fat|phat|original|cuh-1[01]\d\d)\b", tl):
        var = "PS4"
    elif "slim" in bl and not re.search(r"(kein|nicht)\w*\s+(eine\s+)?(ps4\s+)?slim", bl):
        var = "PS4 Slim"
    else:
        var = "PS4"
    wert = pl["console"][var]
    ctrl = controller_anzahl(t, anzahl_feld)
    wert += ctrl * pl["controller"]["schwarz"]
    m = re.search(r"(\d{1,2})\s*spiele", t)
    spiele = int(m.group(1)) if m else 0
    wert += min(spiele, 15) * pl.get("game_flat_price", 3)
    return var, ctrl, spiele, wert


def telegram(env, text_):
    tok = env.get("TELEGRAM_BOT_TOKEN") or env.get("TG_TOKEN")
    chat = env.get("TELEGRAM_CHAT_ID_FILTERED") or env.get("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        print("(Telegram nicht gesendet: Token/Chat in .env nicht gefunden)")
        return
    for i in range(0, len(text_), 3800):
        requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                      data={"chat_id": chat, "text": text_[i:i + 3800],
                            "disable_web_page_preview": True}, timeout=20)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seiten", type=int, default=50)
    ap.add_argument("--min-alter", type=int, default=7)
    ap.add_argument("--min-preis", type=int, default=25)
    ap.add_argument("--max-preis", type=int, default=170)
    ap.add_argument("--min-marge", type=int, default=None,
                    help="Standard: margin_threshold aus pricelist.json (meist 30)")
    ap.add_argument("--nur-gesenkt", action="store_true")
    ap.add_argument("--plz", default="")
    ap.add_argument("--umkreis", type=int, default=100)
    ap.add_argument("--telegram", action="store_true")
    ap.add_argument("--ohne-sicher", action="store_true", help="auch Inserate ohne Sicher bezahlen")
    ap.add_argument("--von", default="", help="Inseratdatum ab, z.B. 30.11.")
    ap.add_argument("--bis", default="", help="Inseratdatum bis, z.B. 06.12.")
    ap.add_argument("--ohne-fotos", action="store_true", help="Foto-Pruefung auslassen (nicht empfohlen)")
    ap.add_argument("--test", action="store_true",
                    help="kleiner Probelauf: 1 Suchbegriff, wenige Seiten, max. 15 Inserate im Detail")
    ap.add_argument("--html-check", action="store_true", help="zeigt Seitenaufbau fuer Claude")
    ap.add_argument("--debug", default="", help="Link einer Anzeige: zeigt, wo die Merk-Zahl steht")
    args = ap.parse_args()
    if args.html_check:
        html_check(args)
        return
    if args.debug:
        debug_anzeige(args.debug)
        return
    warte_auf_sperre()

    if args.test:
        SUCHBEGRIFFE[:] = ["ps4"]
        args.min_preis, args.max_preis = 60, 89
        print("PROBELAUF: nur ein kleiner Ausschnitt.")
    von, bis = tag(args.von), tag(args.bis, ende=True)
    if (args.von and not von) or (args.bis and not bis):
        print("Datum bitte so angeben: --von 30.11. --bis 06.12.")
        sys.exit(1)
    if von or bis:
        print(f"Zeitraum Inseratdatum: {von:%d.%m.%Y} bis {bis:%d.%m.%Y}" if von and bis
              else f"Zeitraum: von {args.von or '-'} bis {args.bis or '-'}")

    def im_zeitraum(d):
        if d is None:
            return True
        if von and d < von:
            return False
        if bis and d > bis:
            return False
        return True

    pl = lade_preisliste()
    pl["console"] = dict(KONSOLENWERT)
    print(f"Rechne mit: Fat {pl['console']['PS4']} EUR, Slim {pl['console']['PS4 Slim']} EUR, "
          f"Pro {pl['console']['PS4 Pro']} EUR, Controller {pl['controller']['schwarz']} EUR, "
          f"Spiel {pl.get('game_flat_price', 3)} EUR")
    # Mindestmarge wie beim Live-Bot (margin_threshold aus pricelist.json, Standard 30)
    min_marge = args.min_marge if args.min_marge is not None else int(pl.get("margin_threshold", 30))
    print(f"Mindestmarge: {min_marge} EUR")
    jetzt = datetime.now()

    print(f"Suche PS4-Inserate {args.min_preis}-{args.max_preis} EUR "
          f"(in Preisstufen, je bis {args.seiten} Seiten) ...")
    kandidaten, gesehen = [], set()
    # Anzeigen-Nummern steigen mit der Zeit. Merken: ab welcher Nummer ist es zu alt / zu neu
    grenze = {"alt": 0, "neu": 10 ** 12}

    def lerne(a, d):
        if d and d.get("online_seit"):
            if von and d["online_seit"] < von:
                grenze["alt"] = max(grenze["alt"], int(a["id"]))
            if bis and d["online_seit"] > bis:
                grenze["neu"] = min(grenze["neu"], int(a["id"]))

    for begriff in SUCHBEGRIFFE:
        for lo, hi in preisbaender(args.min_preis, args.max_preis):
            gefunden = 0
            for seite in range(1, args.seiten + 1):
                html = hole(such_url(seite, args, lo, hi, begriff))
                if not html:
                    break
                ads = parse_suche(html)
                neu = [a for a in ads if a["id"] not in gesehen]
                for a in neu:
                    gesehen.add(a["id"])
                    kandidaten.append(a)
                gefunden += len(neu)
                time.sleep(2)
                if len(ads) < 20 or not neu:
                    break
                if von:
                    # aelteste Anzeige der Seite pruefen: schon vor dem Zeitraum? -> naechste Preisstufe
                    aelteste = min(ads, key=lambda a: int(a["id"]))
                    if int(aelteste["id"]) <= grenze["alt"]:
                        break
                    if aelteste["datum"] is None:
                        lerne(aelteste, detail(aelteste))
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
    raus = {"zu neu/ausserhalb Zeitraum": 0, "Titel passt nicht": 0, "kein Preis": 0, "nicht gesenkt": 0,
            "kein Sicher bezahlen": 0}
    for a in kandidaten:
        tl = a["titel"].lower()
        if any(w in tl for w in SCHLECHTE_WOERTER):
            raus["Titel passt nicht"] += 1
            continue
        if not KONSOLE_PFLICHT.search(tl) or (
                any(w in tl for w in ZUBEHOER) and not any(w in tl for w in KONSOLE)
                and not re.search(r"(ps4|playstation\s?4)\s*(\+|mit|inkl|&|und)", tl)
                and not ("ohne controller" in tl or (re.search(r"\d+\s?(gb|tb)\b", tl)
                         and not re.search(r"festplatte|hdd|ssd", tl)))):
            raus["Titel passt nicht"] += 1
            continue
        if not a["preis"]:
            raus["kein Preis"] += 1
            continue
        if von or bis:
            if int(a["id"]) <= grenze["alt"] or int(a["id"]) >= grenze["neu"] or not im_zeitraum(a["datum"]):
                raus["zu neu/ausserhalb Zeitraum"] += 1
                continue
        elif a["datum"] and (jetzt - a["datum"]).days < args.min_alter:
            raus["zu neu/ausserhalb Zeitraum"] += 1
            continue
        if not args.ohne_sicher and not a["direkt"]:
            raus["kein Sicher bezahlen"] += 1
            continue
        if args.nur_gesenkt and not a["alter_preis"]:
            raus["nicht gesenkt"] += 1
            continue
        vorab.append(a)
    print(f"\n{len(kandidaten)} Inserate gelesen, {len(vorab)} kommen in die Detailpruefung "
          f"(aussortiert: {raus})")

    if args.test:
        vorab = vorab[:15]
    env = lade_env()
    if not args.ohne_fotos and not (env.get("ANTHROPIC_API_KEY") or env.get("ANTHROPIC_KEY")):
        print("ACHTUNG: kein ANTHROPIC_API_KEY in .env -> Foto-Pruefung nicht moeglich, es gibt keine Leads.")
    leads, fakes = [], []
    for i, a in enumerate(vorab, 1):
        d = detail(a)
        if not d:
            continue
        if not d.get("online_seit"):
            d["online_seit"] = a["datum"]
        lerne(a, d)
        a.update(d)
        a["besucher"] = besucher(a["id"])
        var, ctrl, spiele, wert = schaetze_wert(a["titel"], d["beschreibung"], pl, d.get("anzahl_controller"))
        a.update(variante=var, controller=ctrl, spiele=spiele, wert=wert,
                 marge=wert - a["preis"])
        bes = d["beschreibung"].lower()

        grund = None
        alles = (a["titel"] + " " + d["beschreibung"]).lower()
        konsole_beleg = re.search(r"konsole|\d+\s?(gb|tb)\b|slim|ps4\s*pro|cuh-|festplatte|hdmi|netz\s?kabel|"
                                  r"strom\s?kabel|netzteil", alles)
        if d.get("art") and not d["art"].lower().startswith("konsole"):
            grund = f"keine Konsole (Art: {d['art']})"
        elif d["aktiv_seit"] and (jetzt - d["aktiv_seit"]).days < MIN_KONTO_TAGE:
            grund = f"Konto neu (aktiv seit {d['aktiv_seit']:%d.%m.%Y})"
        elif d["gemerkt"] is not None and d["gemerkt"] > MAX_GEMERKT:
            grund = f"{d['gemerkt']}x gemerkt"
        elif any(w in bes for w in WARN_WOERTER):
            grund = "Betrugs-Text in Beschreibung"
        elif any(w in bes for w in ("defekt", "bastler", "geht nicht an", "blinkt blau")):
            grund = "Defekt laut Beschreibung"
        elif MAX_BESUCHER and a["besucher"] and a["besucher"] > MAX_BESUCHER:
            grund = f"sehr viele Aufrufe ({a['besucher']})"
        elif (von or bis) and not im_zeitraum(a["online_seit"]):
            grund = "ausserhalb Zeitraum"
        elif not (von or bis) and a["online_seit"] and (jetzt - a["online_seit"]).days < args.min_alter:
            grund = "zu neu"
        andere = re.search(r"\b(ps\s?[1235]|playstation\s?[1235]|ps\s?vita|xbox|switch|wii|nintendo)\b",
                           a["titel"].lower())
        if not grund and andere:
            grund = f"keine PS4 ({andere.group(0)})"
        if not grund and not args.ohne_fotos:
            j, info = foto_pruefung(env, a, d)
            if j is None:
                grund = f"Fotopruefung nicht moeglich ({info})"
            elif (j.get("ist_ps4") is False or str(j.get("ist_ps4")).lower() == "false"
                  or j.get("nur_teile") is True):
                grund = f"keine PS4 auf Fotos ({j.get('andere_konsole') or j.get('kurz') or ''})"[:80]
            elif j.get("defekt_verdacht") is True:
                grund = f"Defekt-Verdacht laut Fotos/Text ({j.get('kurz', '')})"[:80]
            else:
                var, ctrl, spiele, wert = wert_aus_fotos(j, a["titel"], pl)
                a.update(variante=var, controller=ctrl, spiele=spiele, wert=wert, marge=wert - a["preis"],
                         foto_info=j.get("kurz", ""))
        if grund:
            fakes.append((a, grund))
        elif a["marge"] >= min_marge:
            leads.append(a)
        print(f"  [{i}/{len(vorab)}] {a['preis']} EUR  {a['titel'][:50]}  -> "
              f"{grund or ('LEAD' if a['marge'] >= min_marge else 'zu teuer')}")

    # Sicher bezahlen: nur filtern, wenn die Erkennung ueberhaupt irgendwo greift
    leads.sort(key=lambda a: (-(a["alter_preis"] is not None), -a["marge"]))
    zeilen = [f"ALTE PS4-INSERATE ({jetzt:%d.%m.%Y}) - {len(leads)} Leads\n"]
    for a in leads:
        gesenkt = f" (vorher {a['alter_preis']} EUR)" if a["alter_preis"] else ""
        seit = f"{a['online_seit']:%d.%m.}" if a.get("online_seit") else "?"
        konto = f"{a['aktiv_seit']:%m.%Y}" if a.get("aktiv_seit") else "?"
        zeilen.append(
            f"{a['preis']} EUR{gesenkt} | {a['variante']}, {a['controller']} Contr."
            f"{', ' + str(a['spiele']) + ' Spiele' if a['spiele'] else ''} | Wert ~{a['wert']} | "
            f"Marge ~{a['marge']}\n{a['titel'][:70]}\n{a['ort']} | online seit {seit} | "
            f"Fotos: {a.get('foto_info', '-')}\n"
            f"Konto seit {konto} | {a.get('gemerkt') if a.get('gemerkt') is not None else '?'}x gemerkt | {a.get('besucher') or '?'} Aufrufe\n{a['url']}\n")
    ausgabe = "\n".join(zeilen)
    print("\n" + "=" * 60 + "\n" + ausgabe)
    from collections import Counter
    print(f"Aussortiert: {len(fakes)}  ->  {dict(Counter(g if not g.startswith('Konto') else 'Konto neu' for _, g in fakes))}")
    for a, g in fakes:
        if g in ("kein Sicher bezahlen", "ausserhalb Zeitraum", "ohne (Original-)Controller",
                 "wohl nur Controller/Zubehoer") or g.startswith("keine Konsole"):
            continue
        print(f"  - {a['preis']} EUR {a['titel'][:45]} -> {g}")

    with open(os.path.join(HERE, "altleads.txt"), "w", encoding="utf-8") as f:
        f.write(ausgabe)
    if args.telegram and leads:
        telegram(lade_env(), ausgabe)
        print("\nAn Telegram geschickt.")


if __name__ == "__main__":
    try:
        main()
    except Geblockt as e:
        print(f"\nKleinanzeigen hat abgelehnt (Code {e}). Suche wurde sicherheitshalber SOFORT "
              "beendet. Bitte Ausgabe an Claude schicken und nicht gleich nochmal starten.")
        sys.exit(2)
