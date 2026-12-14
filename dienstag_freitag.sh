#!/bin/bash
# Automatischer Lauf Dienstag + Freitag (cron startet nachts um 01:05 Uhr deutscher Zeit).
# 1. Sucht PS4 und danach Wii: Inserate der letzten 6 Wochen (aelter als 5 Tage).
#    Nur Leads, die noch nie geschickt wurden oder seitdem billiger geworden sind (--nur-neue).
# 2. Wartet bis 8:00 Uhr deutscher Zeit und schickt dann beide Listen
#    (Telegram und, wenn eingerichtet, WhatsApp-Gruppe ueber altleads.telegram()).
cd /root/ps4bot || exit 1
VON=$(date -d "42 days ago" +%d.%m.)
BIS=$(date -d "5 days ago" +%d.%m.)
# Wii: bis gestern (Wii-Live traegt seine Leads in gemeldet_wii.json ein, also keine Doppelten)
BIS_WII=$(date -d "1 day ago" +%d.%m.)
echo "=== $(date) Lauf $VON bis $BIS ==="
rm -f altleads.txt wii_altleads.txt
python3 altleads.py --von "$VON" --bis "$BIS" --nur-neue
python3 wii_altleads.py --von "$VON" --bis "$BIS_WII" --nur-neue

ZIEL=$(TZ=Europe/Berlin date -d "today 08:00" +%s)
JETZT=$(date +%s)
if [ "$JETZT" -lt "$ZIEL" ]; then
    echo "Fertig um $(date), warte bis 8:00 Uhr ..."
    sleep $((ZIEL - JETZT))
fi
python3 - <<'PY'
import os
import altleads as A
env = A.lade_env()
for datei in ("altleads.txt", "wii_altleads.txt"):
    if os.path.exists(datei):
        text = open(datei, encoding="utf-8").read()
        if "kleinanzeigen.de/s-anzeige" in text:
            A.telegram(env, text)
            print("Geschickt:", datei)
        else:
            print("Keine neuen Leads:", datei)
PY
echo "=== $(date) fertig ==="
