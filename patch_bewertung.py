#!/usr/bin/env python3
"""
Patch 6: Bewertung nach prozentualer Marge (bewertung.py) statt der alten 30-EUR-Regel.
  webhook_server.py  Live-Bot: neue Stufen, neue Nachricht, GELB ohne Ton
  pricelist.json     neue Verkaufspreise, margin_threshold entfaellt
Wii und die Suche nach alten Inseraten bleiben unveraendert. Von jeder Datei wird eine Sicherung angelegt (.vor_bewertung).
Passt eine Stelle nicht, wird GAR NICHTS geaendert.

  python3 patch_bewertung.py --probe     nur pruefen, nichts aendern
  python3 patch_bewertung.py             einbauen
  python3 patch_bewertung.py --zurueck   alten Stand wiederherstellen
Laeuft auch, wenn die erste Fassung (mit ROT-Sammlung um 20 Uhr) schon eingebaut ist:
dann wird nur die Abend-Sammlung wieder entfernt.
Danach jeweils:  systemctl restart ps4bot-webhook
"""
import json
import os
import re
import shutil
import subprocess
import sys

ORDNER = os.environ.get("PS4BOT_ORDNER", "/root/ps4bot")
MARKE = "# PATCH bewertung"
ENDUNG = ".vor_bewertung"
DATEIEN = ("webhook_server.py", "pricelist.json")


class Passt_nicht(Exception):
    pass


def ersetze(src, alt, neu, was):
    if src.count(alt) != 1:
        raise Passt_nicht(f"{was}: Stelle {src.count(alt)}x gefunden statt 1x")
    return src.replace(alt, neu)


def patch_webhook(src):
    # 1) Telegram: Nachricht ohne Ton moeglich machen
    m = re.findall(r"^def (?:_send_telegram_original|send_telegram)\(chat_id, text\):$", src, re.M)
    if len(m) != 1:
        raise Passt_nicht("webhook_server.py: send_telegram nicht eindeutig gefunden")
    src = src.replace(m[0], m[0].replace("text)", "text, still=False)"))
    src = ersetze(src, '"disable_web_page_preview": False}',
                  '"disable_web_page_preview": False, "disable_notification": still}',
                  "webhook_server.py (Telegram-Daten)")
    # 2) Bewertung und Nachricht austauschen
    anfang, ende = "        analysis = analyze_ad(ad, pricelist)\n", "            send_whatsapp(msg)\n"
    if src.count(anfang) != 1 or src.count(ende) != 1 or src.index(anfang) > src.index(ende):
        raise Passt_nicht("webhook_server.py: Bewertungs-Block nicht eindeutig gefunden")
    i, j = src.index(anfang), src.index(ende) + len(ende)
    block = src[i:j]
    if "margin_threshold" not in block or "\ndef " in block:
        raise Passt_nicht("webhook_server.py: Bewertungs-Block sieht anders aus als erwartet")
    neu = f'''        import bewertung  {MARKE}
        _ohne_gruppe = globals().get("_send_telegram_original", send_telegram)

        def _laut(msg):
            send_telegram(TG_CHAT_FILTERED, msg)
            send_whatsapp(msg)

        def _leise(msg):  # nur Telegram: WhatsApp kann nicht "ohne Ton"
            _ohne_gruppe(TG_CHAT_FILTERED, msg, still=True)

        _stufe = bewertung.verarbeite(ad, pricelist, analyze_ad, _laut, _leise, print)
'''
    if "_zeiten_text(ad, _t_eingang)" in block:
        neu += '''        if _stufe in ("TOP", "GRUEN", "GELB"):
            print(f"Lead {ad_id} verschickt. {_zeiten_text(ad, _t_eingang)[1:]}")
'''
    return src[:i] + neu + src[j:]


def abend_entfernen():
    """Cron-Zeile und Sammeldatei der ersten Fassung wegraeumen. Alle anderen Cron-Zeilen bleiben."""
    alt = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
    if "bewertung.py abend" in alt:
        zeilen = [z for z in alt.splitlines() if "bewertung.py abend" not in z]
        subprocess.run(["crontab", "-"], input="".join(z + "\n" for z in zeilen), text=True, check=True)
    for name in ("rot_sammlung.jsonl", "rot_sammlung.jsonl.lock"):
        if os.path.exists(os.path.join(ORDNER, name)):
            os.remove(os.path.join(ORDNER, name))


def main():
    pfad = {d: os.path.join(ORDNER, d) for d in DATEIEN}
    if "--zurueck" in sys.argv:
        fehlt = [d for d in DATEIEN if not os.path.exists(pfad[d] + ENDUNG)]
        if fehlt:
            sys.exit("ABBRUCH: keine Sicherung von " + ", ".join(fehlt) + ". Es wurde NICHTS geaendert.")
        for d in DATEIEN:
            os.replace(pfad[d] + ENDUNG, pfad[d])
        abend_entfernen()
        print("OK: alter Stand ist wieder da.")
        return
    try:
        if not os.path.exists(os.path.join(ORDNER, "bewertung.py")):
            raise Passt_nicht("bewertung.py fehlt im Ordner")
        src = {d: open(pfad[d], encoding="utf-8").read() for d in DATEIEN}
        if MARKE in src["webhook_server.py"]:
            if "--probe" not in sys.argv:
                abend_entfernen()
            print("OK: Patch war schon drin, die neuen Grenzen gelten nach dem Neustart.")
            return
        sys.path.insert(0, ORDNER)
        import bewertung
        preise = json.loads(src["pricelist.json"])
        preise.update(bewertung.PREISE)
        preise.pop("margin_threshold", None)
        neu = {"webhook_server.py": patch_webhook(src["webhook_server.py"]),
               "pricelist.json": json.dumps(preise, ensure_ascii=False, indent=2) + "\n"}
        compile(neu["webhook_server.py"], "webhook_server.py", "exec")
    except (Passt_nicht, OSError, SyntaxError, ValueError) as e:
        print("ABBRUCH, es wurde NICHTS geaendert:", e)
        print("Bitte diese Ausgabe an Claude schicken.")
        sys.exit(1)
    if "--probe" in sys.argv:
        print("PROBE OK: Alles passt. Es wurde noch NICHTS geaendert.")
        return
    for d in DATEIEN:
        shutil.copy2(pfad[d], pfad[d] + ENDUNG)
    for d in DATEIEN:
        with open(pfad[d] + ".neu", "w", encoding="utf-8") as f:
            f.write(neu[d])
        shutil.copymode(pfad[d], pfad[d] + ".neu")
        os.replace(pfad[d] + ".neu", pfad[d])
    abend_entfernen()
    print("OK: Neue Bewertung eingebaut.")
    print("Jetzt neu starten:  systemctl restart ps4bot-webhook")


if __name__ == "__main__":
    main()
