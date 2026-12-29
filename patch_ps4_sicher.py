#!/usr/bin/env python3
"""
Patch fuer foto_check.py (PS4-Fotopruefung, genutzt vom Live-Bot und den Alt-Inseraten):
Ist auf den Fotos klar eine PS4 zu sehen UND steht PS4 im Titel, wird das Inserat nicht mehr
aussortiert, nur weil die KI am Rand eine andere Konsole vermutet oder der Titel z. B.
"PS5-Spiele" nennt. Kostet keine zusaetzliche KI-Abfrage.
Vorher wird eine Sicherung angelegt. Wenn etwas nicht passt, wird NICHTS geaendert.

Aufruf:        python3 patch_ps4_sicher.py && systemctl restart ps4bot-webhook
Rueckgaengig:  cp foto_check.py.vor_ps4_sicher foto_check.py && systemctl restart ps4bot-webhook
"""
import os
import py_compile
import shutil
import sys

DATEI = sys.argv[1] if len(sys.argv) > 1 else "/root/ps4bot/foto_check.py"
MARKE = "ps4_sicher"

src = open(DATEI, encoding="utf-8").read()
if MARKE in src:
    print("Patch ist schon drin. Nichts zu tun.")
    sys.exit(0)

ERSETZEN = [
    ('    grund = None\n    if not ps4 and not unklar:\n',
     '    # PS4 klar auf den Fotos UND im Titel: andere Konsole nur am Rand/vermutet oder "PS5-Spiele"\n'
     '    # im Titel ist kein Grund zum Aussortieren (Bene 29.12.: lieber ein Lead zu viel)\n'
     '    ps4_titel = re.search(r"\\b(ps\\s?4|playstation\\s?4)\\b", (titel or "").lower())\n'
     '    ps4_sicher = bool(ps4) and bool(ps4_titel)\n'
     '    grund = None\n    if not ps4 and not unklar:\n'),
    ('    elif "andere" in konsolen or j.get("andere_konsole"):\n',
     '    elif ("andere" in konsolen or j.get("andere_konsole")) and not ps4_sicher:\n'),
    ('    elif andere_titel:\n',
     '    elif andere_titel and not ps4_sicher:\n'),
]
neu = src
for alt, ersatz in ERSETZEN:
    if neu.count(alt) != 1:
        print("ABBRUCH: Stelle nicht eindeutig gefunden, es wurde NICHTS geaendert:", alt.strip()[:70])
        print("Bitte diese Ausgabe an Claude schicken.")
        sys.exit(1)
    neu = neu.replace(alt, ersatz)

shutil.copy2(DATEI, DATEI + ".vor_ps4_sicher")
tmp = DATEI + ".neu"
with open(tmp, "w", encoding="utf-8") as f:
    f.write(neu)
try:
    py_compile.compile(tmp, doraise=True)
except py_compile.PyCompileError as e:
    os.remove(tmp)
    print("ABBRUCH: neue Datei hat einen Fehler, es wurde NICHTS geaendert:", e)
    sys.exit(1)
shutil.copymode(DATEI, tmp)
os.replace(tmp, DATEI)
print("OK: PS4 mit anderer Konsole am Bildrand wird nicht mehr aussortiert. Sicherung:", DATEI + ".vor_ps4_sicher")
