#!/bin/bash
# Stellt WAHA auf die Browser-Variante um (WEBJS = echtes Chrome mit WhatsApp Web).
# Nutzen, wenn WhatsApp beim Verknuepfen "derzeit nicht moeglich" meldet, WhatsApp Web am Mac aber geht.
# Zeigt danach 2 Minuten lang den QR-Code zum Scannen.
#
# Aufruf:  bash wechsel_browser.sh
set -e
ORDNER=/root/ps4bot
KONFIG=$ORDNER/wa_gruppe.json
BILD=devlikeapro/waha:chrome-2026.11.1

[ -f "$KONFIG" ] || { echo "ABBRUCH: Zuerst einrichten.sh ausfuehren."; exit 1; }
K="$(python3 -c "import json;print(json.load(open('$KONFIG'))['api_key'])")"
command -v qrencode >/dev/null || { apt-get install -y -qq qrencode >/dev/null; }

echo "== 1/3 Browser-Variante laden (beim ersten Mal 2-4 Minuten, ca. 1,5 GB)"
docker pull -q "$BILD" >/dev/null

echo "== 2/3 Umstellen"
docker rm -f waha >/dev/null 2>&1 || true
mkdir -p /root/waha-daten-browser
docker run -d --name waha --restart unless-stopped \
  -p 127.0.0.1:3000:3000 \
  -v /root/waha-daten-browser:/app/.sessions \
  -e WAHA_API_KEY="$K" \
  -e WHATSAPP_DEFAULT_ENGINE=WEBJS \
  -e WHATSAPP_START_SESSION=default \
  -e WHATSAPP_RESTART_ALL_SESSIONS=True \
  -e WAHA_CLIENT_DEVICE_NAME=MacOS \
  -e WAHA_CLIENT_BROWSER_NAME=Chrome \
  -e WAHA_DASHBOARD_ENABLED=false \
  -e WHATSAPP_SWAGGER_ENABLED=false \
  -e WAHA_LOG_LEVEL=warn \
  --log-opt max-size=10m --log-opt max-file=2 \
  "$BILD" >/dev/null

API=http://127.0.0.1:3000
for i in $(seq 1 40); do
  S="$(curl -s -H "X-Api-Key: $K" $API/api/sessions/default | python3 -c 'import sys,json
try: print(json.load(sys.stdin).get("status",""))
except Exception: print("")' 2>/dev/null)"
  [ "$S" = "SCAN_QR_CODE" ] || [ "$S" = "WORKING" ] && break
  sleep 3
done
if [ "$S" = "WORKING" ]; then echo "FERTIG: schon verbunden."; exit 0; fi
if [ "$S" != "SCAN_QR_CODE" ]; then
  echo "PROBLEM (Status '$S'). Bitte diese Ausgabe an Claude schicken:"; docker logs --tail 20 waha 2>&1 | grep -v -i "password\|username"; exit 1
fi

echo "== 3/3 QR-Code scannen: WhatsApp Business > Verknuepfte Geraete > Geraet hinzufuegen"
sleep 2
for i in 1 2 3 4 5 6 7 8; do
  S="$(curl -s -H "X-Api-Key: $K" $API/api/sessions/default | python3 -c 'import sys,json;print(json.load(sys.stdin).get("status",""))' 2>/dev/null || true)"
  [ "$S" = "WORKING" ] && break
  clear
  curl -s -H "X-Api-Key: $K" "$API/api/default/auth/qr?format=raw" \
    | python3 -c "import sys,json;print(json.load(sys.stdin).get('value',''))" 2>/dev/null | qrencode -t ANSIUTF8 || true
  echo "QR-Code scannen ($i/8) - er erneuert sich alle 15 Sekunden"
  sleep 15
done
sleep 5
python3 $ORDNER/wa_gruppe.py status
