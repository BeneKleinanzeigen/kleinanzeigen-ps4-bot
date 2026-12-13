#!/bin/bash
# Automatischer Lauf (Dienstag + Freitag frueh, per cron):
# PS4 und danach Wii, Inserate der letzten 6 Wochen (aelter als 5 Tage),
# nur Leads, die noch nicht gemeldet wurden oder seitdem billiger geworden sind.
cd /root/ps4bot || exit 1
VON=$(date -d "42 days ago" +%d.%m.)
BIS=$(date -d "5 days ago" +%d.%m.)
echo "=== $(date) Lauf $VON bis $BIS ==="
python3 altleads.py --von "$VON" --bis "$BIS" --telegram --nur-neue
python3 wii_altleads.py --von "$VON" --bis "$BIS" --telegram --nur-neue
echo "=== $(date) fertig ==="
