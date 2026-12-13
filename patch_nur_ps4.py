#!/usr/bin/env python3
"""
Patch 2 fuer den Live-Bot (/root/ps4bot/webhook_server.py), baut auf patch_controller_fotos.py auf:
- Die KI muss bestaetigen, dass auf den Fotos wirklich eine PS4 zu sehen ist (nicht PS3/PS5/Xbox ...).
- Zusaetzlich prueft das Skript den Titel auf andere Konsolen.
- Keine PS4 -> Wert 0 -> kein Lead.
Vorher wird eine Sicherung angelegt. Wenn etwas nicht passt, wird NICHTS geaendert.

Aufruf:  python3 patch_nur_ps4.py
Rueckgaengig:  cp webhook_server.py.vor_ps4_patch webhook_server.py && systemctl restart ps4bot-webhook
"""
import os
import py_compile
import shutil
import sys

DATEI = sys.argv[1] if len(sys.argv) > 1 else "/root/ps4bot/webhook_server.py"
SICHERUNG = DATEI + ".vor_ps4_patch"
MARKE = "# PATCH nur_ps4"

src = open(DATEI, encoding="utf-8").read()
if MARKE in src:
    print("Patch ist schon drin. Nichts zu tun.")
    sys.exit(0)
if "# PATCH controller_fotos" not in src:
    print("ABBRUCH: Zuerst patch_controller_fotos.py einspielen. Es wurde NICHTS geaendert.")
    sys.exit(1)

ERSETZEN = [
    (
        "Antworte IMMER mit einem gueltigen JSON-Objekt",
        "5. Ist auf den FOTOS eindeutig eine PlayStation 4 Konsole (FAT, Slim oder Pro) zu sehen?\n"
        "   PS3, PS5, PS2, PS1, PS Vita, Xbox, Nintendo usw. sind KEINE PS4 -> ist_ps4 = false.\n"
        "   Nur Spiele, nur Controller oder nur Zubehoer OHNE Konsole auf den Fotos -> ist_ps4 = false.\n"
        "\n"
        "Antworte IMMER mit einem gueltigen JSON-Objekt",
    ),
    (
        '  "variante": "FAT|Slim|Pro",',
        '  "ist_ps4": true,\n  "andere_konsole": "",\n  "variante": "FAT|Slim|Pro",',
    ),
    (
        "    return nachrechnen(json.loads(text[start:end]), pricelist)\n",
        "    return nachrechnen(json.loads(text[start:end]), pricelist, title)\n",
    ),
    (
        "def nachrechnen(a, pricelist):\n",
        "def nachrechnen(a, pricelist, titel=\"\"):  " + MARKE + "\n",
    ),
    (
        "    a[\"gesamtwert\"] = a[\"konsolen_wert\"] + a[\"controller_wert\"] + a[\"spiele_wert\"]\n"
        "    return a\n",
        "    a[\"gesamtwert\"] = a[\"konsolen_wert\"] + a[\"controller_wert\"] + a[\"spiele_wert\"]\n"
        "    import re as _re\n"
        "    andere = _re.search(r\"\\b(ps\\s?[1235]|playstation\\s?[1235]|ps\\s?vita|xbox|switch|wii|nintendo)\\b\",\n"
        "                        (titel or \"\").lower())\n"
        "    ist_ps4 = a.get(\"ist_ps4\")\n"
        "    if ist_ps4 is False or str(ist_ps4).lower() == \"false\" or andere:\n"
        "        grund = a.get(\"andere_konsole\") or (andere.group(0) if andere else \"keine PS4 auf den Fotos\")\n"
        "        a[\"begruendung\"] = f\"KEINE PS4 ({grund}). \" + str(a.get(\"begruendung\", \"\"))\n"
        "        a[\"gesamtwert\"] = 0\n"
        "    return a\n",
    ),
]

neu = src
for alt, ersatz in ERSETZEN:
    if neu.count(alt) != 1:
        print("ABBRUCH: Stelle nicht eindeutig gefunden, es wurde NICHTS geaendert:")
        print("   ", alt.strip().splitlines()[0][:90])
        sys.exit(1)
    neu = neu.replace(alt, ersatz)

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
print("OK: PS4-Pruefung eingebaut. Sicherung:", SICHERUNG)
print("Jetzt neu starten:  systemctl restart ps4bot-webhook")
