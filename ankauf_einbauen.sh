#!/bin/bash
# Baut ein: Morgenliste, sichere Merk-Datei, PS4-Spiele 4 EUR, Einkaufssumme im 22-Uhr-Bericht.
# Aufruf:         bash ankauf_einbauen.sh <Adresse des Commits auf raw.githubusercontent.com>
# Rueckgaengig:   bash ankauf_einbauen.sh zurueck
cd "${PS4BOT_ORDNER:-/root/ps4bot}" || exit 1
ALTE="webhook_server.py bewertung.py wii_live.py ki_kosten.py pricelist.json altleads.py"
cron_ohne() { crontab -l 2>/dev/null | grep -vE "ankauf.py (beobachten|morgenliste|nachholen)"; }

if [ "$1" = "zurueck" ]; then
  for f in $ALTE; do [ -f "$f.vor_ankauf" ] || { echo "ABBRUCH: keine Sicherung von $f"; exit 1; }; done
  cron_ohne | crontab -
  for f in $ALTE; do mv "$f.vor_ankauf" "$f"; done
  systemctl restart ps4bot-webhook
  echo "OK: alter Stand ist wieder da. PS4-Bot: $(systemctl is-active ps4bot-webhook)"
  exit 0
fi

abbruch() { echo "ABBRUCH, es wurde NICHTS geaendert: $1"; echo "Bitte diese Ausgabe an Claude schicken."; exit 1; }
for f in $ALTE foto_check.py wii_altleads.py; do [ -f "$f" ] || abbruch "$f fehlt"; done
grep -q lead_merken bewertung.py || abbruch "bewertung.py ist nicht der erwartete Stand"

NEU=$(mktemp -d)
trap 'rm -rf "$NEU"' EXIT
for f in ankauf.py bewertung.py wii_live.py ki_kosten.py patch_ankauf.py; do
  curl -sSfL -o "$NEU/$f" "$1/$f" || abbruch "$f konnte nicht geladen werden"
done
cp webhook_server.py "$NEU/webhook_server.py"
python3 "$NEU/patch_ankauf.py" "$NEU/webhook_server.py" || abbruch "der Live-Bot sieht anders aus als erwartet"
python3 - pricelist.json "$NEU" <<'PY' || abbruch "die Preisliste konnte nicht gelesen werden"
import json
import sys
preise = json.load(open(sys.argv[1], encoding="utf-8"))
sys.path.insert(0, sys.argv[2])
import bewertung
preise.update(bewertung.PREISE)   # Bene, 29.12.2026
with open(sys.argv[2] + "/pricelist.json", "w", encoding="utf-8") as f:
    f.write(json.dumps(preise, ensure_ascii=False, indent=2) + "\n")
PY
sed '/^KONSOLENWERT = /s/"PS4 Pro": 110/"PS4 Pro": 112/; s/"game_flat_price": 3,/"game_flat_price": 4,/; s/"game_flat_price", 3)/"game_flat_price", 4)/' altleads.py > "$NEU/altleads.py"   # Fat 70 und Slim 80 stehen dort schon
# Passen die neuen Dateien zu den uebrigen auf dem Server? (keine KI, keine Nachrichten)
PYTHONDONTWRITEBYTECODE=1 python3 - "$NEU" "$PWD" <<'PY' || abbruch "die Dateien passen nicht zusammen"
import sys
sys.path[:0] = sys.argv[1:3]
import ankauf
import foto_check
import ki_kosten
import wii_live as L
foto_check.webhook_analyse, ki_kosten.bericht, ankauf.B.vormerken
ankauf.berlin()
for modul, namen in ((L.W, "pruefe referenz_bloecke"),
                     (L.A, "hole_detail parse_detail WARN_WOERTER text zahl telegram lade_env Geblockt")):
    for n in namen.split():
        getattr(modul, n)
PY

for f in $ALTE; do [ -f "$f.vor_ankauf" ] || cp -p "$f" "$f.vor_ankauf"; done
for f in ankauf.py $ALTE; do cp "$NEU/$f" "$f.neu" && mv "$f.neu" "$f"; done
( cron_ohne
  echo "30 * * * * cd $PWD && flock -n /tmp/ankauf.lock python3 ankauf.py morgenliste >> ankauf.log 2>&1"
  echo "*/10 * * * * cd $PWD && flock -n /tmp/nachholen.lock python3 ankauf.py nachholen >> ankauf.log 2>&1"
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
echo "OK: Alles eingebaut. $(python3 -c 'import json; p = json.load(open("pricelist.json")); print("Preise:", *(f"{k} {v}," for k, v in p["console"].items()), "Controller", *p["controller"].values(), "Spiel", p["game_flat_price"])')"
python3 ankauf.py nachholen_aus_log
python3 ankauf.py junge_konten_aus_log
pkill -f "ankauf.py neue_leads" && echo "Der erneute Versand der Liste von heute Mittag ist gestoppt."
python3 ankauf.py liste_gesehen   # vor neue_preise: betrifft nur Server, auf denen diese Liste schon rausging
python3 ankauf.py neue_preise
nohup python3 ankauf.py neue_leads >> ankauf.log 2>&1 &
echo
echo "Spiele: $(grep -ho '"game_flat_price"[^0-9]*[0-9]*' pricelist.json bewertung.py altleads.py | grep -o '[0-9]*$' | sort -u | tr '\n' ' ')EUR je Stueck"
echo "Morgenlisten bisher:"
grep -a " Liste: " ankauf.log 2>/dev/null | tail -6
python3 ankauf.py zahlen
