#!/bin/bash
# Baut ein: PS4 ohne "Direkt kaufen", Preis-Beobachter, sichere Merk-Datei, Einkaufssumme im 22-Uhr-Bericht.
# Aufruf:         bash ankauf_einbauen.sh <Adresse des Commits auf raw.githubusercontent.com>
# Rueckgaengig:   bash ankauf_einbauen.sh zurueck
cd "${PS4BOT_ORDNER:-/root/ps4bot}" || exit 1
ALTE="webhook_server.py bewertung.py wii_live.py ki_kosten.py"
cron_ohne() { crontab -l 2>/dev/null | grep -v "ankauf.py beobachten"; }

if [ "$1" = "zurueck" ]; then
  for f in $ALTE; do [ -f "$f.vor_ankauf" ] || { echo "ABBRUCH: keine Sicherung von $f"; exit 1; }; done
  cron_ohne | crontab -
  for f in $ALTE; do mv "$f.vor_ankauf" "$f"; done
  systemctl restart ps4bot-webhook
  echo "OK: alter Stand ist wieder da. PS4-Bot: $(systemctl is-active ps4bot-webhook)"
  exit 0
fi

abbruch() { echo "ABBRUCH, es wurde NICHTS geaendert: $1"; echo "Bitte diese Ausgabe an Claude schicken."; exit 1; }
for f in $ALTE altleads.py foto_check.py wii_altleads.py; do [ -f "$f" ] || abbruch "$f fehlt"; done
grep -q lead_merken bewertung.py || abbruch "bewertung.py ist nicht der erwartete Stand"

NEU=$(mktemp -d)
trap 'rm -rf "$NEU"' EXIT
for f in ankauf.py bewertung.py wii_live.py ki_kosten.py patch_ankauf.py; do
  curl -sSfL -o "$NEU/$f" "$1/$f" || abbruch "$f konnte nicht geladen werden"
done
cp webhook_server.py "$NEU/webhook_server.py"
python3 "$NEU/patch_ankauf.py" "$NEU/webhook_server.py" || abbruch "der Live-Bot sieht anders aus als erwartet"
# Passen die neuen Dateien zu den uebrigen auf dem Server? (keine KI, keine Nachrichten)
PYTHONDONTWRITEBYTECODE=1 python3 - "$NEU" "$PWD" <<'PY' || abbruch "die Dateien passen nicht zusammen"
import sys
sys.path[:0] = sys.argv[1:3]
import ankauf
import foto_check
import ki_kosten
import wii_live as L
foto_check.webhook_analyse, ki_kosten.bericht, ankauf.B.vormerken
for modul, namen in ((L.W, "pruefe referenz_bloecke"),
                     (L.A, "hole_detail parse_detail WARN_WOERTER text zahl telegram lade_env Geblockt")):
    for n in namen.split():
        getattr(modul, n)
PY

for f in $ALTE; do [ -f "$f.vor_ankauf" ] || cp -p "$f" "$f.vor_ankauf"; done
for f in ankauf.py $ALTE; do cp "$NEU/$f" "$f.neu" && mv "$f.neu" "$f"; done
( cron_ohne
  echo "*/10 * * * * cd $PWD && flock -n /tmp/ankauf.lock python3 ankauf.py beobachten >> ankauf.log 2>&1"
) | crontab -
systemctl restart ps4bot-webhook
sleep 2
STATUS=$(systemctl is-active ps4bot-webhook)
echo "PS4-Bot: $STATUS"
if [ "$STATUS" != "active" ]; then
  echo "ACHTUNG: Der Bot startet nicht, ich hole den alten Stand zurueck."
  bash "$0" zurueck
  exit 1
fi
echo "OK: Alles eingebaut."
echo
python3 ankauf.py zahlen
