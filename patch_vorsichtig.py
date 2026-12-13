#!/usr/bin/env python3
"""
Patch 3 fuer den Live-Bot (/root/ps4bot/webhook_server.py), baut auf Patch 1 und 2 auf:
Vorsichtig rechnen, wenn die Fotos unsicher sind.
- Nur Gehaeuse/Abdeckung/Teile statt Konsole -> kein Lead.
- Stockbilder oder mehrere Konsolen auf den Fotos -> guenstigste Variante, hoechstens 1 Controller, keine Spiele.
- Variante nicht eindeutig erkennbar -> FAT (guenstigste).
Vorher wird eine Sicherung angelegt. Wenn etwas nicht passt, wird NICHTS geaendert.

Aufruf:  python3 patch_vorsichtig.py
Rueckgaengig:  cp webhook_server.py.vor_vorsichtig_patch webhook_server.py && systemctl restart ps4bot-webhook
"""
import os
import py_compile
import shutil
import sys

DATEI = sys.argv[1] if len(sys.argv) > 1 else "/root/ps4bot/webhook_server.py"
SICHERUNG = DATEI + ".vor_vorsichtig_patch"
MARKE = "# PATCH vorsichtig"

src = open(DATEI, encoding="utf-8").read()
if MARKE in src:
    print("Patch ist schon drin. Nichts zu tun.")
    sys.exit(0)
if "# PATCH nur_ps4" not in src:
    print("ABBRUCH: Zuerst patch_controller_fotos.py und patch_nur_ps4.py einspielen. Es wurde NICHTS geaendert.")
    sys.exit(1)

ERSETZEN = [
    (
        "\nAntworte IMMER mit einem gueltigen JSON-Objekt",
        "6. nur_teile: true, wenn nur Gehaeuse, Abdeckung, Ersatzteile oder Zubehoer statt einer\n"
        "   kompletten Konsole angeboten werden.\n"
        "   stockbild: true, wenn Fotos wie Werbe-/Katalog-/Internetbilder aussehen.\n"
        "   mehrere_konsolen: true, wenn auf den Fotos verschiedene Konsolen zu sehen sind.\n"
        "   variante_sicher: true NUR wenn die Variante eindeutig erkennbar ist (sonst false).\n"
        "   Controller nur zaehlen, wenn sie auf ECHTEN Fotos des Verkaeufers eindeutig zum Angebot\n"
        "   gehoeren, jeden nur einmal. Im Zweifel weniger zaehlen.\n"
        "\nAntworte IMMER mit einem gueltigen JSON-Objekt",
    ),
    (
        '  "ist_ps4": true,\n  "andere_konsole": "",',
        '  "ist_ps4": true,\n  "nur_teile": false,\n  "stockbild": false,\n  "mehrere_konsolen": false,\n'
        '  "variante_sicher": false,\n  "andere_konsole": "",',
    ),
    (
        "    v = str(a.get(\"variante\") or \"FAT\").lower()\n",
        "    v = str(a.get(\"variante\") or \"FAT\").lower()  " + MARKE + "\n"
        "    _ja = lambda k: a.get(k) is True or str(a.get(k)).lower() == \"true\"\n"
        "    _unsicher = _ja(\"stockbild\") or _ja(\"mehrere_konsolen\")\n"
        "    if _unsicher or not _ja(\"variante_sicher\"):\n"
        "        v = \"fat\"\n",
    ),
    (
        "    spiele = zahl(\"spiele_anzahl\", 30)\n",
        "    spiele = zahl(\"spiele_anzahl\", 30)\n"
        "    if _unsicher:\n"
        "        schwarz, farbig, spiele = min(schwarz + farbig, 1), 0, 0\n",
    ),
    (
        "    if ist_ps4 is False or str(ist_ps4).lower() == \"false\" or andere:\n",
        "    if ist_ps4 is False or str(ist_ps4).lower() == \"false\" or andere or _ja(\"nur_teile\"):\n",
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
print("OK: Vorsichtig-Rechnen eingebaut. Sicherung:", SICHERUNG)
print("Jetzt neu starten:  systemctl restart ps4bot-webhook")
