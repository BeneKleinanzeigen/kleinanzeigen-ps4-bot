#!/bin/bash
# Richtet WAHA (WhatsApp-Verbindung fuer die Zweitnummer) auf dem Server ein.
# Laeuft nur lokal auf dem Server (127.0.0.1:3000), ist von aussen NICHT erreichbar.
#
# Aufruf:  bash einrichten.sh 4915112345678
#          (Zweitnummer mit 49 vorne, ohne + und ohne 0)
# Mehrfach ausfuehren ist kein Problem.
set -e

NUMMER="$(echo "${1:-}" | tr -cd '0-9')"
ORDNER=/root/ps4bot
KONFIG=$ORDNER/wa_gruppe.json
BILD=devlikeapro/waha:gows-2026.11.1

if [ -z "$NUMMER" ]; then
  echo "Bitte die Zweitnummer mitgeben, z. B.:  bash einrichten.sh 4915112345678"
  exit 1
fi
case "$NUMMER" in
  0*) echo "Bitte die Nummer mit 49 vorne schreiben, ohne die 0 (z. B. 4915112345678)."; exit 1;;
esac

echo "== 1/4 Docker pruefen"
if ! command -v docker >/dev/null 2>&1; then
  echo "Docker wird installiert (dauert 1-2 Minuten) ..."
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq docker.io >/dev/null
  systemctl enable --now docker
fi

echo "== 2/4 Schluessel anlegen"
if [ -f "$KONFIG" ]; then
  SCHLUESSEL="$(python3 -c "import json;print(json.load(open('$KONFIG'))['api_key'])")"
else
  SCHLUESSEL="$(python3 -c 'import secrets;print(secrets.token_hex(24))')"
  python3 - "$KONFIG" "$SCHLUESSEL" <<'PY'
import json, sys
json.dump({"url": "http://127.0.0.1:3000", "api_key": sys.argv[2], "session": "default",
           "gruppe_id": "", "gruppe_name": ""}, open(sys.argv[1], "w"), indent=2)
PY
  chmod 600 "$KONFIG"
fi

echo "== 3/4 WAHA starten (Download beim ersten Mal ca. 1 Minute)"
docker pull -q "$BILD" >/dev/null
docker rm -f waha >/dev/null 2>&1 || true
mkdir -p /root/waha-daten
docker run -d --name waha --restart unless-stopped \
  -p 127.0.0.1:3000:3000 \
  -v /root/waha-daten:/app/.sessions \
  -e WAHA_API_KEY="$SCHLUESSEL" \
  -e WHATSAPP_DEFAULT_ENGINE=GOWS \
  -e WHATSAPP_START_SESSION=default \
  -e WHATSAPP_RESTART_ALL_SESSIONS=True \
  -e WAHA_DASHBOARD_ENABLED=false \
  -e WHATSAPP_SWAGGER_ENABLED=false \
  -e WAHA_LOG_LEVEL=warn \
  --log-opt max-size=10m --log-opt max-file=2 \
  "$BILD" >/dev/null

API="http://127.0.0.1:3000"
H="X-Api-Key: $SCHLUESSEL"
for i in $(seq 1 40); do
  STATUS="$(curl -s -H "$H" "$API/api/sessions/default" | python3 -c 'import sys,json
try: print(json.load(sys.stdin).get("status",""))
except Exception: print("")' 2>/dev/null)"
  [ "$STATUS" = "SCAN_QR_CODE" ] || [ "$STATUS" = "WORKING" ] && break
  sleep 3
done

if [ "$STATUS" = "WORKING" ]; then
  echo
  echo "FERTIG: Die Zweitnummer ist schon verbunden. Weiter mit:  python3 $ORDNER/wa_gruppe.py gruppen"
  exit 0
fi
if [ "$STATUS" != "SCAN_QR_CODE" ]; then
  echo "PROBLEM: WAHA startet nicht richtig (Status: '$STATUS'). Bitte diese Ausgabe an Claude schicken:"
  docker logs --tail 30 waha
  exit 1
fi

echo "== 4/4 Code fuer die Verbindung holen"
ANTWORT="$(curl -s -X POST -H "$H" -H 'Content-Type: application/json' \
  -d "{\"phoneNumber\": \"$NUMMER\"}" "$API/api/default/auth/request-code")"
CODE="$(echo "$ANTWORT" | python3 -c 'import sys,json
try: print(json.load(sys.stdin).get("code",""))
except Exception: print("")')"

if [ -z "$CODE" ]; then
  echo "PROBLEM: kein Code bekommen. Bitte diese Ausgabe an Claude schicken:"
  echo "$ANTWORT"
  exit 1
fi

echo
echo "=============================================="
echo "   DEIN CODE:   $CODE"
echo "=============================================="
echo
echo "Jetzt auf dem Handy mit der ZWEITNUMMER (innerhalb von 1-2 Minuten):"
echo "  WhatsApp > Einstellungen > Verknuepfte Geraete > Geraet hinzufuegen"
echo "  > unten 'Stattdessen mit Telefonnummer verknuepfen' > Code eintippen"
echo
echo "Danach hier eingeben:   python3 $ORDNER/wa_gruppe.py gruppen"
