#!/usr/bin/env python3
"""
KI-Kosten mitschreiben und jeden Abend um 22 Uhr (deutsche Zeit) per Telegram melden.

1) Mitschreiben: Wird dieses Modul importiert (foto_check.py macht das), merkt es sich
   bei JEDER Anfrage an Claude, wie viele Tokens verbraucht wurden und was das kostet.
   Eine Zeile pro Anfrage landet in ki_kosten.jsonl (im selben Ordner).
   Da PS4-Live-Bot, Wii-Live, PS4-/Wii-Alt-Suche alle foto_check laden, wird alles erfasst.

2) Bericht:
   python3 ki_kosten.py bericht              -> letzte 24 Stunden + letzte 7 Tage anzeigen
   python3 ki_kosten.py bericht --telegram   -> dasselbe zusaetzlich per Telegram schicken
   --whatsapp   -> zusaetzlich in die WhatsApp-Gruppe (aus wa_gruppe.json, z. B. "Einkauf")
   --nur-um-22  -> macht nur etwas, wenn es in Deutschland gerade 22 Uhr ist
                   (fuer cron, damit Sommer-/Winterzeit egal ist)
"""
import fcntl
import json
import os
import sys
import time
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
DATEI = os.path.join(HERE, "ki_kosten.jsonl")
LEADS = os.path.join(HERE, "leads_gemeldet.jsonl")   # schreibt bewertung.py bei jeder Meldung
MORGENLISTE = os.path.join(HERE, "morgenliste.json")    # schreibt ankauf.py

# US-Dollar pro 1 Million Tokens (Eingabe, Ausgabe), Anthropic-Listenpreise Stand Nov 2026
PREISE = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.00, 5.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-opus-4-7": (5.00, 25.00),
}
UNBEKANNT = (5.00, 25.00)   # vorsichtig hoch schaetzen
EUR_PRO_USD = 0.86          # ungefaehrer Kurs, nur fuer die Anzeige

SKRIPT_NAMEN = {
    "webhook_server.py": "PS4 live",
    "wii_live.py": "Wii live",
    "altleads.py": "PS4 Alt-Suche",
    "wii_altleads.py": "Wii Alt-Suche",
    "foto_check.py": "Einzeltest PS4",
    "wii_foto_check.py": "Einzeltest Wii",
}


def preis_usd(modell, u):
    rein, raus = UNBEKANNT
    for name, p in PREISE.items():
        if (modell or "").startswith(name):
            rein, raus = p
            break
    eingabe = (u.get("input_tokens") or 0) \
        + 1.25 * (u.get("cache_creation_input_tokens") or 0) \
        + 0.10 * (u.get("cache_read_input_tokens") or 0)
    return (eingabe * rein + (u.get("output_tokens") or 0) * raus) / 1_000_000


def merke(antwort_json):
    """Eine Claude-Antwort ins Kostenbuch schreiben. Darf NIE einen Fehler werfen."""
    try:
        u = antwort_json.get("usage") or {}
        modell = antwort_json.get("model") or ""
        zeile = {
            "t": int(time.time()),
            "skript": os.path.basename(sys.argv[0] or "?"),
            "modell": modell,
            "ein": u.get("input_tokens") or 0,
            "aus": u.get("output_tokens") or 0,
            "cache_w": u.get("cache_creation_input_tokens") or 0,
            "cache_r": u.get("cache_read_input_tokens") or 0,
            "usd": round(preis_usd(modell, u), 6),
        }
        with open(DATEI, "a", encoding="utf-8") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.write(json.dumps(zeile) + "\n")
            fcntl.flock(f, fcntl.LOCK_UN)
    except Exception:
        pass


def _einhaken():
    """requests.post so umwickeln, dass jede Claude-Antwort mitgeschrieben wird."""
    try:
        import requests
    except Exception:
        return
    if getattr(requests.post, "_ki_kosten", False):
        return
    original = requests.post

    def post(url, *args, **kwargs):
        r = original(url, *args, **kwargs)
        try:
            if "api.anthropic.com" in str(url) and "/v1/messages" in str(url) and r.status_code == 200:
                merke(r.json())
        except Exception:
            pass
        return r

    post._ki_kosten = True
    requests.post = post


_einhaken()


# ---------------------------------------------------------------- Bericht

def berlin_jetzt():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Europe/Berlin"))
    except Exception:
        return datetime.now()


def lade(datei=None):
    out = []
    try:
        for z in open(datei or DATEI, encoding="utf-8"):
            try:
                out.append(json.loads(z))
            except Exception:
                pass
    except FileNotFoundError:
        pass
    return out


WOCHENTAG = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def eur(usd):
    return f"{usd * EUR_PRO_USD:.2f} €".replace(".", ",")


def kurz(modell):
    for n in ("haiku", "sonnet", "opus"):
        if n in (modell or ""):
            return n.capitalize()
    return modell or "?"


ZIEL_EUR = 1000   # Bene, 28.12.2026: Januar bis Februar jeden Tag
LEAD_SYMBOL = [("TOP", "🔥"), ("GRUEN", "🟢"), ("GELB", "🟡"), ("VERHANDELN", "🤝")]


def lead_zeilen(ab, kosten_usd):
    """Gemeldete Leads seit ab (Zeitstempel), je Geraet und Stufe; jedes Inserat nur einmal."""
    je_url = {}
    for z in lade(LEADS):
        if z.get("t", 0) >= ab:
            je_url[z.get("url") or id(z)] = z   # spaetere Meldung (z. B. billiger) zaehlt
    leads = list(je_url.values())
    if not leads:
        return ["Gemeldete Leads: keine"]
    aus = [f"Gemeldete Leads: {len(leads)}"]
    summe = sum(z.get("angebot") or 0 for z in leads)
    aus.append(f"Zusammen {summe:.0f} € Angebotspreis (Ziel: {ZIEL_EUR} € Einkauf am Tag)")
    for geraet in ("PS4", "Wii"):
        eigene = [z for z in leads if z.get("geraet") == geraet]
        if eigene:
            teile = [f"{sym} {sum(1 for z in eigene if z.get('stufe') == st)}" for st, sym in LEAD_SYMBOL
                     if any(z.get("stufe") == st for z in eigene)]
            aus.append(f"• {geraet}: {len(eigene)} ({'  '.join(teile)})")
    gut = sum(1 for z in leads if z.get("stufe") in ("TOP", "GRUEN"))
    if gut:
        aus.append(f"Davon richtig gut (🔥/🟢): {gut}, KI-Kosten pro gutem Lead ca. {eur(kosten_usd / gut)}")
    return aus


def morgenliste_zeilen(ab, jetzt):
    """Seit ab fuer die 4-Tage-Liste gespeicherte Inserate, dazu wie viele morgen um 8 Uhr dran sind."""
    try:
        with open(MORGENLISTE, encoding="utf-8") as f:
            alle = list(json.load(f).values())
    except (OSError, ValueError):
        alle = []
    neu = [e for e in alle if e.get("seit", 0) >= ab]
    aus = [f"Neu für die 4-Tage-Liste: {len(neu)}"]
    if neu:
        aus[0] += " (" + ", ".join(f"{g} {sum(e.get('geraet') == g for e in neu)}" for g in ("PS4", "Wii")) + ")"
    schon = sum(bool(e.get("gemeldet")) for e in neu)
    if schon:
        aus.append(f"Davon kamen {schon} auch schon als Lead (🟡/🤝)")
    grenze = jetzt.date() + timedelta(days=1 - 4)
    dran = sum(datetime.fromtimestamp(e.get("seit", 0), jetzt.tzinfo).date() <= grenze for e in alle)
    aus.append(f"Morgen um 8 Uhr sind {dran} dran, verkaufte lasse ich vorher weg")
    return aus


def bericht():
    jetzt = berlin_jetzt()
    ts = time.time()
    alle = lade()
    if not alle:
        return "💶 KI-Kosten: noch keine Daten (Mitschreiben laeuft erst ab der Einrichtung)."

    start_24h = ts - 24 * 3600
    tag = [z for z in alle if z.get("t", 0) >= start_24h]
    summe = sum(z.get("usd", 0) for z in tag)
    erste = min(z.get("t", ts) for z in alle)

    zeilen = [f"💶 KI-Kosten letzte 24 Std. (bis {jetzt:%d.%m. %H:%M}): ca. {eur(summe)}"]
    if erste > start_24h:
        seit = datetime.fromtimestamp(erste, jetzt.tzinfo) if jetzt.tzinfo else datetime.fromtimestamp(erste)
        zeilen.append(f"(erfasst erst seit {seit:%d.%m. %H:%M})")
    zeilen.append(f"{len(tag)} Anfragen an Claude")

    je_skript = {}
    for z in tag:
        name = SKRIPT_NAMEN.get(z.get("skript"), z.get("skript") or "?")
        d = je_skript.setdefault(name, {"usd": 0, "n": 0, "modelle": {}})
        d["usd"] += z.get("usd", 0)
        d["n"] += 1
        m = kurz(z.get("modell"))
        d["modelle"][m] = d["modelle"].get(m, 0) + z.get("usd", 0)
    if je_skript:
        zeilen.append("")
        zeilen.append("Wofuer:")
        for name, d in sorted(je_skript.items(), key=lambda x: -x[1]["usd"]):
            mod = ", ".join(f"{m} {eur(v)}" for m, v in sorted(d["modelle"].items(), key=lambda x: -x[1]))
            zeilen.append(f"• {name}: {eur(d['usd'])} ({d['n']} Anfragen; {mod})")

    zeilen += ["", *lead_zeilen(start_24h, summe)]
    zeilen += ["", *morgenliste_zeilen(start_24h, jetzt)]

    # letzte 7 Tage (Abend 22 Uhr bis Abend 22 Uhr)
    zeilen.append("")
    zeilen.append("Letzte 7 Tage:")
    leads_alle = lade(LEADS)
    for i in range(7):
        ende = ts - i * 24 * 3600
        anfang = ende - 24 * 3600
        if ende < erste:
            break
        s = sum(z.get("usd", 0) for z in alle if anfang <= z.get("t", 0) < ende)
        n = len({z.get("url") for z in leads_alle if anfang <= z.get("t", 0) < ende})
        d = datetime.fromtimestamp(ende, jetzt.tzinfo) if jetzt.tzinfo else datetime.fromtimestamp(ende)
        zeilen.append(f"• bis {WOCHENTAG[d.weekday()]} {d:%d.%m.} 22 Uhr: {eur(s)}, {n} Leads")
    zeilen.append("")
    zeilen.append("(geschaetzt aus den Token-Zahlen; die Abrechnung bei Anthropic kann leicht abweichen)")
    return "\n".join(zeilen)


def telegram(text_):
    import requests
    env = dict(os.environ)
    p = os.path.join(HERE, ".env")
    if os.path.exists(p):
        for zeile in open(p, encoding="utf-8"):
            zeile = zeile.strip()
            if zeile and not zeile.startswith("#") and "=" in zeile:
                k, v = zeile.split("=", 1)
                env.setdefault(k.strip().removeprefix("export ").strip(), v.strip().strip('"').strip("'"))
    tok = env.get("TELEGRAM_BOT_TOKEN") or env.get("TG_TOKEN")
    chat = env.get("TELEGRAM_CHAT_ID_FILTERED") or env.get("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        print("(Telegram nicht gesendet: Token/Chat in .env nicht gefunden)")
        return
    r = requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                      data={"chat_id": chat, "text": text_[:3900], "disable_web_page_preview": True}, timeout=20)
    print("Telegram:", "gesendet" if r.ok else f"Fehler {r.status_code}")


def whatsapp(text_):
    try:
        sys.path.insert(0, HERE)
        import wa_gruppe
        ok = wa_gruppe.senden(text_, nur_leads=False)
    except Exception as e:
        print("WhatsApp: Fehler", e)
        return
    print("WhatsApp:", "gesendet" if ok else "nicht gesendet (Gruppe nicht eingerichtet?)")


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args or args[0] != "bericht":
        print(__doc__)
        sys.exit(0)
    if "--nur-um-22" in args and berlin_jetzt().hour != 22:
        sys.exit(0)
    text = bericht()
    print(text)
    if "--telegram" in args:
        telegram(text)
    if "--whatsapp" in args:
        whatsapp(text)
