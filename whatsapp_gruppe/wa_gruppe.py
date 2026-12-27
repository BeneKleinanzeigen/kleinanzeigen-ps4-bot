#!/usr/bin/env python3
"""
Hilfsprogramm fuer die WhatsApp-Gruppe (ueber WAHA auf dem Server).

  python3 wa_gruppe.py status            -> ist die Zweitnummer verbunden?
  python3 wa_gruppe.py gruppen           -> zeigt alle Gruppen der Zweitnummer
  python3 wa_gruppe.py waehlen 2         -> nimmt Gruppe Nr. 2 aus der Liste als Lead-Gruppe
  python3 wa_gruppe.py test              -> schickt eine Testnachricht in die Lead-Gruppe
  python3 wa_gruppe.py check             -> prueft Verbindung, Patches und letzte Sendungen

Der Bot (webhook_server.py) nutzt die Funktion senden() aus dieser Datei.
"""
import html
import json
import os
import re
import sys
import urllib.request

KONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wa_gruppe.json")


def konfig():
    with open(KONFIG, encoding="utf-8") as f:
        return json.load(f)


def _api(k, methode, pfad, daten=None, timeout=15):
    body = json.dumps(daten).encode() if daten is not None else None
    req = urllib.request.Request(k["url"] + pfad, data=body, method=methode,
                                 headers={"X-Api-Key": k["api_key"], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        roh = r.read().decode() or "null"
    return json.loads(roh)


def telegram_zu_whatsapp(text):
    """Telegram-Formatierung (HTML oder Markdown) grob in WhatsApp-Formatierung umwandeln."""
    t = str(text)
    t = re.sub(r'<a\s+[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
               lambda m: m.group(1) if m.group(2).strip() in ("", m.group(1)) else f"{m.group(2)}: {m.group(1)}",
               t, flags=re.S | re.I)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1: \2", t)  # Markdown-Links
    t = re.sub(r"</?(b|strong)>", "*", t, flags=re.I)
    t = re.sub(r"</?(i|em)>", "_", t, flags=re.I)
    t = re.sub(r"</?(s|strike|del)>", "~", t, flags=re.I)
    t = re.sub(r"<br\s*/?>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    t = t.replace("**", "*")
    return html.unescape(t).strip()


LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wa_gruppe.log")


def _log(zeile):
    try:
        import time as _t
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(_t.strftime("%d.%m. %H:%M:%S ") + zeile + "\n")
    except Exception:
        pass


def senden(text, nur_leads=True, versuche=4):
    """Schickt text in die Lead-Gruppe. Gibt True/False zurueck, wirft nie eine Ausnahme.
    Bei Fehlern bis zu 4 Versuche (nach 3, 10, 30 Sekunden). Jeder Versand steht in wa_gruppe.log."""
    import time as _t
    if nur_leads and "kleinanzeigen.de" not in str(text):
        return False  # nur echte Leads (mit Link) in die Gruppe, keine Fehler-/Statusmeldungen
    link = (re.search(r"https?://\S*kleinanzeigen\.de\S*", str(text)) or [""])[0][:120]
    fehler = ""
    for nr in range(versuche):
        try:
            k = konfig()
            if not k.get("gruppe_id"):
                _log("NICHT GESENDET (keine Gruppe gewaehlt) " + link)
                return False
            _api(k, "POST", "/api/sendText",
                 {"session": k.get("session", "default"), "chatId": k["gruppe_id"],
                  "text": telegram_zu_whatsapp(text), "linkPreview": True}, timeout=30)
            _log(f"OK{' (Versuch ' + str(nr + 1) + ')' if nr else ''} {link}")
            return True
        except Exception as e:  # der Bot darf wegen WhatsApp nie abstuerzen
            fehler = str(e)[:200]
            if nr < versuche - 1:
                _t.sleep((3, 10, 30)[min(nr, 2)])
    _log(f"FEHLER nach {versuche} Versuchen: {fehler} {link}")
    try:
        print("WhatsApp-Gruppe: Senden fehlgeschlagen:", fehler, file=sys.stderr, flush=True)
    except Exception:
        pass
    return False


def _gruppen(k):
    daten = _api(k, "GET", f"/api/{k.get('session', 'default')}/groups")
    if isinstance(daten, dict):
        daten = list(daten.values())
    liste = []
    for g in daten or []:
        gid = g.get("JID") or g.get("id") or g.get("ID")
        if isinstance(gid, dict):
            gid = gid.get("_serialized") or gid.get("user")
        name = g.get("Name") or g.get("subject") or g.get("name") or "(ohne Namen)"
        if gid:
            liste.append((str(gid), str(name)))
    return sorted(liste, key=lambda x: x[1].lower())


def main():
    befehl = sys.argv[1] if len(sys.argv) > 1 else "status"
    k = konfig()
    if befehl == "status":
        s = _api(k, "GET", f"/api/sessions/{k.get('session', 'default')}")
        me = (s.get("me") or {}).get("id", "")
        print("Status:", s.get("status"), ("(verbunden als " + me + ")") if me else "")
        print("Lead-Gruppe:", k.get("gruppe_name") or "noch keine gewaehlt")
    elif befehl == "gruppen":
        liste = _gruppen(k)
        if not liste:
            print("Keine Gruppe gefunden. Ist die Zweitnummer schon in der Gruppe? Kurz warten und nochmal probieren.")
            return
        for i, (gid, name) in enumerate(liste, 1):
            print(f"  {i}. {name}")
        print("\nJetzt die richtige Nummer waehlen, z. B.:  python3 /root/ps4bot/wa_gruppe.py waehlen 1")
    elif befehl == "waehlen":
        liste = _gruppen(k)
        nr = int(sys.argv[2])
        gid, name = liste[nr - 1]
        k["gruppe_id"], k["gruppe_name"] = gid, name
        with open(KONFIG, "w", encoding="utf-8") as f:
            json.dump(k, f, indent=2)
        print(f"OK: Leads gehen ab jetzt in die Gruppe \"{name}\".")
        print("Test:  python3 /root/ps4bot/wa_gruppe.py test")
    elif befehl == "check":
        ordner = os.path.dirname(os.path.abspath(__file__))
        try:
            s = _api(k, "GET", f"/api/sessions/{k.get('session', 'default')}")
            print("WhatsApp-Verbindung:", s.get("status"))
        except Exception as e:
            print("WhatsApp-Verbindung: NICHT ERREICHBAR", e)
        print("Lead-Gruppe:", k.get("gruppe_name") or "KEINE")
        for datei, was in (("webhook_server.py", "PS4-Live"), ("altleads.py", "Wii-Live + alte Inserate")):
            try:
                drin = "# PATCH wa_gruppe" in open(os.path.join(ordner, datei), encoding="utf-8").read()
            except OSError:
                drin = False
            print(f"{was} -> WhatsApp:", "JA" if drin else "NEIN (Patch fehlt)")
        try:
            zeilen = open(LOG, encoding="utf-8").read().splitlines()
            print(f"Versand-Protokoll: {sum('OK' in z for z in zeilen)} OK, {sum('FEHLER' in z for z in zeilen)} Fehler")
            for z in zeilen[-5:]:
                print("  ", z)
        except OSError:
            print("Versand-Protokoll: noch leer")
    elif befehl == "test":
        ok = senden("<b>Test</b> vom Lead-Bot. Wenn du das siehst, klappt alles. 👍\n"
                    "https://www.kleinanzeigen.de", nur_leads=False)
        print("OK: Testnachricht ist raus." if ok else "PROBLEM: Senden ging nicht (siehe Meldung oben).")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
