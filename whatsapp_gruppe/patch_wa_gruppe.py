#!/usr/bin/env python3
"""
Patch fuer den Live-Bot (/root/ps4bot/webhook_server.py):
Jede Lead-Nachricht, die an Telegram geht, geht zusaetzlich in die WhatsApp-Gruppe
(ueber wa_gruppe.py / WAHA). Nur Nachrichten mit Kleinanzeigen-Link, keine Fehlermeldungen.
Telegram laeuft unveraendert weiter. Faellt WhatsApp aus, merkt der Bot davon nichts.

Vorher wird eine Sicherung angelegt. Wenn etwas nicht passt, wird NICHTS geaendert.

Aufruf:        python3 patch_wa_gruppe.py
Rueckgaengig:  cp webhook_server.py.vor_wa_patch webhook_server.py && systemctl restart ps4bot-webhook
"""
import os
import py_compile
import shutil
import sys

DATEI = sys.argv[1] if len(sys.argv) > 1 else "/root/ps4bot/webhook_server.py"
SICHERUNG = DATEI + ".vor_wa_patch"
MARKE = "# PATCH wa_gruppe"

src = open(DATEI, encoding="utf-8").read()
ALTE_ZEILE = 'or next((a for a in args if isinstance(a, str)), ""))'
NEUE_ZEILE = 'or max([a for a in args if isinstance(a, str)] or [""], key=len))'
if MARKE in src and ALTE_ZEILE in src:
    # Fix: send_telegram(chat_id, text) -> nicht die Chat-ID, sondern den laengsten Text nehmen
    shutil.copy2(DATEI, DATEI + ".vor_wa_fix")
    open(DATEI, "w", encoding="utf-8").write(src.replace(ALTE_ZEILE, NEUE_ZEILE))
    py_compile.compile(DATEI, doraise=True)
    print("OK: WhatsApp-Gruppe repariert. Jetzt neu starten:  systemctl restart ps4bot-webhook")
    sys.exit(0)
FILTER_ALT = "    ergebnis = _send_telegram_original(*args, **kwargs)\n    try:\n"
FILTER_NEU = ("    ergebnis = _send_telegram_original(*args, **kwargs)\n"
              "    _chat = args[0] if args else kwargs.get(\"chat_id\")  # nur_gefiltert\n"
              "    if \"TG_CHAT_FILTERED\" in globals() and str(_chat) != str(TG_CHAT_FILTERED):\n"
              "        return ergebnis\n"
              "    try:\n")
if MARKE in src and "# nur_gefiltert" not in src and src.count(FILTER_ALT) == 1:
    # Fix: nur die gefilterten Leads (TG_CHAT_FILTERED) in die WhatsApp-Gruppe, nicht den Roh-Chat
    shutil.copy2(DATEI, DATEI + ".vor_wa_filter")
    open(DATEI, "w", encoding="utf-8").write(src.replace(FILTER_ALT, FILTER_NEU))
    py_compile.compile(DATEI, doraise=True)
    print("OK: Nur noch echte Leads in die WhatsApp-Gruppe. Jetzt neu starten:  systemctl restart ps4bot-webhook")
    sys.exit(0)
if MARKE in src:
    print("Patch ist schon drin. Nichts zu tun.")
    sys.exit(0)
if not os.path.exists(os.path.join(os.path.dirname(os.path.abspath(DATEI)), "wa_gruppe.py")):
    print("ABBRUCH: wa_gruppe.py fehlt neben webhook_server.py. Es wurde NICHTS geaendert.")
    sys.exit(1)

ALT = "\ndef send_telegram("
if src.count(ALT) != 1:
    print(f"ABBRUCH: 'def send_telegram(' wurde {src.count(ALT)}x gefunden statt 1x. Es wurde NICHTS geaendert.")
    print("Bitte diese Ausgabe an Claude schicken:")
    os.system(f"grep -n 'def send_\\|send_telegram' {DATEI} | head -20")
    sys.exit(1)

NEU = '''
def send_telegram(*args, **kwargs):  ''' + MARKE + '''
    ergebnis = _send_telegram_original(*args, **kwargs)
    _chat = args[0] if args else kwargs.get("chat_id")  # nur_gefiltert
    if "TG_CHAT_FILTERED" in globals() and str(_chat) != str(TG_CHAT_FILTERED):
        return ergebnis
    try:
        text = (kwargs.get("text") or kwargs.get("caption") or kwargs.get("message") or kwargs.get("msg")
                or max([a for a in args if isinstance(a, str)] or [""], key=len))
        import threading
        import wa_gruppe
        threading.Thread(target=wa_gruppe.senden, args=(text,), daemon=True).start()
    except Exception as _e:
        print("WhatsApp-Gruppe:", _e, flush=True)
    return ergebnis

'''

neu = src.replace(ALT, NEU + "\ndef _send_telegram_original(")

shutil.copy2(DATEI, SICHERUNG)
tmp = DATEI + ".neu"
with open(tmp, "w", encoding="utf-8") as f:
    f.write(neu)
try:
    py_compile.compile(tmp, doraise=True)
except py_compile.PyCompileError as e:
    os.remove(tmp)
    print("ABBRUCH: neue Datei hat einen Fehler, es wurde NICHTS geaendert:", e)
    sys.exit(1)
os.replace(tmp, DATEI)
print("OK: WhatsApp-Gruppe eingebaut. Sicherung:", SICHERUNG)
print("Jetzt neu starten:  systemctl restart ps4bot-webhook")
