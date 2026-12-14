#!/usr/bin/env python3
"""
Patch 5 fuer den Live-Bot (/root/ps4bot/webhook_server.py): Uhrzeiten.
- Jede Zeile in log.txt bekommt vorne die Uhrzeit (deutsche Zeit) und wird sofort
  geschrieben (vorher ohne Uhrzeit und gepuffert).
- Jeder Lead in Telegram bekommt unten eine Zeile mit:
  Inserat erstellt | bei deinem Server angekommen | Lead verschickt | Minuten seit Erstellung
  So sieht man bei jedem Lead sofort, wo Zeit verloren geht.
An der Pruefung selbst (Preise, Fotos, Marge) aendert sich nichts.
Vorher wird eine Sicherung angelegt. Wenn etwas nicht passt, wird NICHTS geaendert.

Aufruf:  python3 patch_zeiten.py && systemctl restart ps4bot-webhook
Rueckgaengig:  cp webhook_server.py.vor_zeiten_patch webhook_server.py && systemctl restart ps4bot-webhook
"""
import os
import py_compile
import shutil
import sys

DATEI = sys.argv[1] if len(sys.argv) > 1 else "/root/ps4bot/webhook_server.py"
SICHERUNG = DATEI + ".vor_zeiten_patch"
MARKE = "# PATCH zeiten"

HILFE = '''# PATCH zeiten
import builtins as _builtins
from zoneinfo import ZoneInfo as _ZoneInfo

_BERLIN = _ZoneInfo("Europe/Berlin")


def print(*args, **kwargs):  # Uhrzeit vor jede Log-Zeile, sofort schreiben
    kwargs.setdefault("flush", True)
    _builtins.print(datetime.now(_BERLIN).strftime("%d.%m. %H:%M:%S"), *args, **kwargs)


def _zeiten_text(ad, t_eingang):
    def hm(t):
        return t.astimezone(_BERLIN).strftime("%H:%M")
    jetzt = datetime.now(timezone.utc)
    teile = []
    erstellt = None
    try:
        if ad.get("created_at"):
            erstellt = datetime.fromisoformat(str(ad["created_at"]).replace("Z", "+00:00"))
            teile.append("Inserat " + hm(erstellt))
    except Exception:
        erstellt = None
    teile.append("Server " + hm(t_eingang))
    teile.append("Lead " + hm(jetzt))
    if erstellt:
        teile.append(f"{int((jetzt - erstellt).total_seconds() // 60)} Min nach Erstellung")
    return "\\nZeiten: " + " | ".join(teile)


'''

ERSETZEN = [
    ("def load_json(path, default):\n", HILFE + "def load_json(path, default):\n"),
    ("def process_ad(ad, pricelist):\n",
     "def process_ad(ad, pricelist):\n    _t_eingang = datetime.now(timezone.utc)  # PATCH zeiten\n"),
    ("            send_telegram(TG_CHAT_FILTERED, msg)\n",
     "            msg += _zeiten_text(ad, _t_eingang)  # PATCH zeiten\n"
     "            print(f\"Lead {ad_id} verschickt. {_zeiten_text(ad, _t_eingang)[1:]}\")\n"
     "            send_telegram(TG_CHAT_FILTERED, msg)\n"),
]

src = open(DATEI, encoding="utf-8").read()
if MARKE in src:
    print("Patch ist schon drin. Nichts zu tun.")
    sys.exit(0)
for alt, _ in ERSETZEN:
    if src.count(alt) != 1:
        print("ABBRUCH: Stelle nicht eindeutig gefunden:", alt.strip()[:60], "- es wurde NICHTS geaendert.")
        sys.exit(1)
if "from datetime import" not in src or "timezone" not in src:
    print("ABBRUCH: datetime/timezone-Import fehlt. Es wurde NICHTS geaendert.")
    sys.exit(1)

neu = src
for alt, ersatz in ERSETZEN:
    neu = neu.replace(alt, ersatz)

shutil.copy2(DATEI, SICHERUNG)
tmp = DATEI + ".neu"
open(tmp, "w", encoding="utf-8").write(neu)
try:
    py_compile.compile(tmp, doraise=True)
except Exception as e:
    os.remove(tmp)
    print("ABBRUCH, Fehler:", e, "- es wurde NICHTS geaendert.")
    sys.exit(1)
os.replace(tmp, DATEI)
print("OK: Patch 5 (Uhrzeiten) eingespielt. Sicherung:", SICHERUNG)
print("Jetzt neu starten:  systemctl restart ps4bot-webhook")
