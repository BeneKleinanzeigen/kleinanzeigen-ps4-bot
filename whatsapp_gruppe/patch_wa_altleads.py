#!/usr/bin/env python3
"""
Patch fuer altleads.py: Jede Telegram-Nachricht mit Kleinanzeigen-Link geht zusaetzlich
in die WhatsApp-Gruppe. Betrifft alles, was altleads.telegram() nutzt:
wii_live.py (Wii-Live), wii_altleads.py und altleads.py (alte Inserate).

Wichtig: Wenn altleads.py spaeter neu heruntergeladen wird, diesen Patch einfach nochmal ausfuehren.

Aufruf:        python3 patch_wa_altleads.py
Rueckgaengig:  cp altleads.py.vor_wa_patch altleads.py
"""
import os
import py_compile
import shutil
import sys

DATEI = sys.argv[1] if len(sys.argv) > 1 else "/root/ps4bot/altleads.py"
SICHERUNG = DATEI + ".vor_wa_patch"
MARKE = "# PATCH wa_gruppe"

src = open(DATEI, encoding="utf-8").read()
if MARKE in src:
    print("Patch ist schon drin. Nichts zu tun.")
    sys.exit(0)

ALT = "\ndef telegram(env, text_):\n"
if src.count(ALT) != 1:
    print(f"ABBRUCH: 'def telegram(env, text_):' {src.count(ALT)}x gefunden statt 1x. Es wurde NICHTS geaendert.")
    sys.exit(1)

NEU = ALT + (
    "    try:  " + MARKE + "\n"
    "        import wa_gruppe\n"
    "        wa_gruppe.senden(text_)\n"
    "    except Exception as _e:\n"
    "        print(\"WhatsApp-Gruppe:\", _e)\n"
)
neu = src.replace(ALT, NEU)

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
print("OK: Wii-Live und alte Inserate gehen jetzt auch in die WhatsApp-Gruppe. Sicherung:", SICHERUNG)
