#!/usr/bin/env python3
"""
Patch fuer den Live-Bot (/root/ps4bot/webhook_server.py):
- Controller zaehlen nur, wenn sie AUF DEN FOTOS zu sehen sind (Angaben im Text zaehlen nicht).
- Den Wert rechnet das Skript selbst nach der Preisliste (nicht mehr die KI).
- Modell: claude-haiku-5-5 (besser bei Bildern, guenstiger). Faellt bei Fehlern automatisch
  auf das alte Modell zurueck.
Vorher wird eine Sicherung angelegt. Wenn etwas nicht passt, wird NICHTS geaendert.

Aufruf:  python3 patch_controller_fotos.py
Rueckgaengig:  cp webhook_server.py.vor_controller_patch webhook_server.py && systemctl restart ps4bot-webhook
"""
import os
import py_compile
import shutil
import sys

DATEI = sys.argv[1] if len(sys.argv) > 1 else "/root/ps4bot/webhook_server.py"
SICHERUNG = DATEI + ".vor_controller_patch"
MARKE = "# PATCH controller_fotos"

src = open(DATEI, encoding="utf-8").read()
if MARKE in src:
    print("Patch ist schon drin. Nichts zu tun.")
    sys.exit(0)

ERSETZEN = [
    # 1) Prompt: Controller nur von Fotos
    (
        "2. Anzahl und Farbe der Controller, und eine Einschaetzung ob sie original sind.",
        "2. Controller: Zaehle NUR Controller, die auf den FOTOS tatsaechlich zu sehen sind.\n"
        "   Angaben im Titel, in der Beschreibung oder im Feld 'Anzahl Controller' zaehlen NICHT.\n"
        "   Ist auf keinem Foto ein Controller zu sehen, ist die Anzahl 0. Nur ORIGINAL Sony-Controller\n"
        "   zaehlen (PS-Logo), getrennt nach schwarz und farbig.",
    ),
    # 2) JSON-Format: neue Felder
    (
        '  "controller_anzahl": 0,\n  "controller_wert": 0,',
        '  "controller_schwarz_auf_fotos": 0,\n  "controller_farbig_auf_fotos": 0,\n'
        '  "controller_anzahl": 0,\n  "controller_wert": 0,',
    ),
    # 3) Modell
    (
        '"model": "claude-haiku-4-5-20251001",',
        '"model": NEUES_MODELL,',
    ),
    # 4) Fallback aufs alte Modell + Nachrechnen
    (
        "    resp = requests.post(CLAUDE_API, headers=headers, json=body, timeout=60)\n"
        "    resp.raise_for_status()\n"
        "    resp_json = resp.json()\n",
        "    resp = requests.post(CLAUDE_API, headers=headers, json=body, timeout=60)\n"
        "    if resp.status_code in (400, 404) and body[\"model\"] != ALTES_MODELL:  " + MARKE + "\n"
        "        print(\"Neues Modell abgelehnt, nehme altes:\", resp.text[:200])\n"
        "        body[\"model\"] = ALTES_MODELL\n"
        "        resp = requests.post(CLAUDE_API, headers=headers, json=body, timeout=60)\n"
        "    resp.raise_for_status()\n"
        "    resp_json = resp.json()\n",
    ),
    (
        "    return json.loads(text[start:end])\n",
        "    return nachrechnen(json.loads(text[start:end]), pricelist)\n",
    ),
    # 5) Hilfsfunktion vor analyze_ad einfuegen
    (
        "def analyze_ad(ad, pricelist):\n",
        MARKE + "\n"
        "NEUES_MODELL = \"claude-haiku-5-5\"\n"
        "ALTES_MODELL = \"claude-haiku-4-5-20251001\"\n"
        "\n"
        "\n"
        "def nachrechnen(a, pricelist):\n"
        "    \"\"\"Wert nach Preisliste selbst rechnen. Controller nur, wenn auf Fotos gesehen.\"\"\"\n"
        "    def zahl(k, maximum):\n"
        "        try:\n"
        "            return max(0, min(int(a.get(k) or 0), maximum))\n"
        "        except (TypeError, ValueError):\n"
        "            return 0\n"
        "    v = str(a.get(\"variante\") or \"FAT\").lower()\n"
        "    key = \"PS4 Pro\" if \"pro\" in v else (\"PS4 Slim\" if \"slim\" in v else \"PS4\")\n"
        "    schwarz = zahl(\"controller_schwarz_auf_fotos\", 4)\n"
        "    farbig = zahl(\"controller_farbig_auf_fotos\", 4)\n"
        "    spiele = zahl(\"spiele_anzahl\", 30)\n"
        "    a[\"variante\"] = key\n"
        "    a[\"konsolen_wert\"] = pricelist[\"console\"][key]\n"
        "    a[\"controller_anzahl\"] = schwarz + farbig\n"
        "    a[\"controller_wert\"] = schwarz * pricelist[\"controller\"][\"schwarz\"] + farbig * pricelist[\"controller\"][\"farbig\"]\n"
        "    a[\"spiele_anzahl\"] = spiele\n"
        "    a[\"spiele_wert\"] = spiele * pricelist.get(\"game_flat_price\", 3)\n"
        "    a[\"gesamtwert\"] = a[\"konsolen_wert\"] + a[\"controller_wert\"] + a[\"spiele_wert\"]\n"
        "    return a\n"
        "\n"
        "\n"
        "def analyze_ad(ad, pricelist):\n",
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
print("OK: Patch eingebaut. Sicherung:", SICHERUNG)
print("Jetzt neu starten:  systemctl restart ps4bot-webhook")
