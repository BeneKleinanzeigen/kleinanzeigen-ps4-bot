#!/bin/bash
# Richtet die Live-Meldungen fuer neue Wii-Inserate ein (alle 3 Minuten per cron).
# Aufruf:  bash wii_live_einrichten.sh        Ausschalten:  bash wii_live_einrichten.sh aus
cd /root/ps4bot || exit 1
ZEILE='*/3 * * * * cd /root/ps4bot && flock -n /tmp/wii_live.lock python3 wii_live.py >> wii_live.log 2>&1'
if [ "$1" = "aus" ]; then
  crontab -l 2>/dev/null | grep -v 'wii_live.py' | crontab -
  echo "Wii-Live-Meldungen sind AUS."
  exit 0
fi
python3 wii_live.py || exit 1          # erster Lauf: vorhandene Inserate merken
( crontab -l 2>/dev/null | grep -v 'wii_live.py'; echo "$ZEILE" ) | crontab -
echo "Wii-Live-Meldungen sind AN (alle 3 Minuten). Protokoll: tail -20 /root/ps4bot/wii_live.log"
