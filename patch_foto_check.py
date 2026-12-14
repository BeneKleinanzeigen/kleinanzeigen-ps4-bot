#!/usr/bin/env python3
"""
Patch 4 fuer den Live-Bot (/root/ps4bot/webhook_server.py):
Die Foto-Pruefung kommt ab jetzt aus foto_check.py (gleich wie bei der Alt-Suche).
- Die KI sieht nur die Fotos, nicht Titel/Beschreibung (damit sie kein "Pro" oder "2 Controller"
  aus dem Text uebernimmt).
- Jedes Foto einzeln, Controller nur wenn auf einem Foto zu sehen, Nachbauten zaehlen 0,
  farbige/Special Original-Controller 25 EUR.
- Pro nur, wenn Fotos UND Titel Pro sagen. Unklar -> FAT.
- Erst Haiku 5.5; nur wenn sich ein Lead ergibt, zusaetzlich Sonnet 5.5. Der kleinere Wert zaehlt.
- Wenn die Pruefung fehlschlaegt: Wert 0 (lieber kein Lead als ein falscher).
foto_check.py muss im selben Ordner liegen. Vorher wird eine Sicherung angelegt.

Aufruf:  python3 patch_foto_check.py
Rueckgaengig:  cp webhook_server.py.vor_foto_check_patch webhook_server.py && systemctl restart ps4bot-webhook
"""
import os
import py_compile
import shutil
import sys

DATEI = sys.argv[1] if len(sys.argv) > 1 else "/root/ps4bot/webhook_server.py"
SICHERUNG = DATEI + ".vor_foto_check_patch"
MARKE = "# PATCH foto_check"
ALT = "def analyze_ad(ad, pricelist):\n"
NEU = ALT + '''    ''' + MARKE + '''
    try:
        import foto_check
        _preis = (ad.get("price") or {}).get("amount", 0) or 0
        return foto_check.webhook_analyse(ad.get("images") or [], ad.get("title", "") or "",
                                          ad.get("description", "") or "", _preis, pricelist)
    except Exception as _e:
        print("Foto-Pruefung fehlgeschlagen:", _e)
        return {"variante": "-", "konsolen_wert": 0, "controller_anzahl": 0, "controller_wert": 0,
                "spiele_anzahl": 0, "spiele_wert": 0, "gesamtwert": 0, "verdacht_defekt": False,
                "ist_ps4": False, "begruendung": f"Foto-Pruefung fehlgeschlagen: {_e}"}
'''

ordner = os.path.dirname(os.path.abspath(DATEI))
if not os.path.exists(os.path.join(ordner, "foto_check.py")):
    print("ABBRUCH: foto_check.py fehlt im Ordner", ordner, "- es wurde NICHTS geaendert.")
    sys.exit(1)
src = open(DATEI, encoding="utf-8").read()
if MARKE in src:
    print("Patch ist schon drin. Nichts zu tun.")
    sys.exit(0)
if src.count(ALT) != 1:
    print("ABBRUCH: analyze_ad nicht eindeutig gefunden. Es wurde NICHTS geaendert.")
    sys.exit(1)

shutil.copy2(DATEI, SICHERUNG)
neu = src.replace(ALT, NEU)
tmp = DATEI + ".neu"
open(tmp, "w", encoding="utf-8").write(neu)
try:
    py_compile.compile(tmp, doraise=True)
    sys.path.insert(0, ordner)
    import foto_check  # noqa: F401  (pruefen, dass es laedt)
except Exception as e:
    os.remove(tmp)
    print("ABBRUCH, Fehler:", e, "- es wurde NICHTS geaendert.")
    sys.exit(1)
os.replace(tmp, DATEI)
print("OK: Patch 4 eingespielt. Sicherung:", SICHERUNG)
print("Jetzt neu starten:  systemctl restart ps4bot-webhook")
