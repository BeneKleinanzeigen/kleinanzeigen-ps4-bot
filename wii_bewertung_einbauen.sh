#!/bin/bash
# Stellt die Wii-Live-Meldungen auf Marge in Prozent um (wie PS4).
# Ersetzt wii_live.py, bewertung.py und wa_gruppe.py (Sicherung: *.vor_wii_bewertung), stellt die
# WhatsApp-Weiterleitung in altleads.py sicher und startet den PS4-Bot neu.
# Aufruf:         bash wii_bewertung_einbauen.sh <Adresse des Commits auf raw.githubusercontent.com>
# Rueckgaengig:   bash wii_bewertung_einbauen.sh zurueck
cd "${PS4BOT_ORDNER:-/root/ps4bot}" || exit 1
DATEIEN="wa_gruppe.py bewertung.py wii_live.py"
WA=${WA_ADRESSE:-https://raw.githubusercontent.com/BeneKleinanzeigen/kleinanzeigen-ps4-bot/4137b62edbe2579e04a3d3a31323c3f67510cad0/whatsapp_gruppe}

if [ "$1" = "zurueck" ]; then
  for f in $DATEIEN; do
    [ -f "$f.vor_wii_bewertung" ] || { echo "ABBRUCH: keine Sicherung von $f"; exit 1; }
  done
  for f in wii_live.py bewertung.py wa_gruppe.py; do mv "$f.vor_wii_bewertung" "$f"; done
  systemctl restart ps4bot-webhook
  echo "OK: alter Stand ist wieder da. PS4-Bot: $(systemctl is-active ps4bot-webhook)"
  exit 0
fi

abbruch() { echo "ABBRUCH, es wurde NICHTS geaendert: $1"; echo "Bitte diese Ausgabe an Claude schicken."; exit 1; }
[ -f wii_live.py ] || abbruch "wii_live.py fehlt"
grep -q "PATCH" wii_live.py && abbruch "wii_live.py wurde auf dem Server angepasst"
grep -q "# PATCH bewertung" webhook_server.py || abbruch "die PS4-Bewertung ist noch nicht eingebaut"

NEU=$(mktemp -d)
trap 'rm -rf "$NEU"' EXIT
laden() { curl -sSfL -o "$NEU/$2" "$1/$2" || abbruch "$2 konnte nicht geladen werden"; }
laden "$1" bewertung.py; laden "$1" wii_live.py; laden "$WA" wa_gruppe.py; laden "$WA" patch_wa_altleads.py
# Passen die neuen Dateien zu den uebrigen auf dem Server? (keine KI, keine Nachrichten)
PYTHONDONTWRITEBYTECODE=1 python3 - "$NEU" "$PWD" <<'PY' || abbruch "die Dateien passen nicht zusammen"
import inspect
import sys
sys.path[:0] = sys.argv[1:3]  # neue Dateien zuerst
import wa_gruppe
import wii_live as L
L.B.melden
assert "nur_leads" in inspect.signature(wa_gruppe.senden).parameters, "alte wa_gruppe.py"
for modul, namen in ((L.W, "pruefe bild_urls nur_abholung konto_zu_neu WARN_WII inhalt_text referenz_bloecke"),
                     (L.A, "hole_detail parse_detail parse_suche such_url telegram lade_env Geblockt")):
    for n in namen.split():
        getattr(modul, n)
PY

for f in $DATEIEN; do
  [ -f "$f.vor_wii_bewertung" ] || cp -p "$f" "$f.vor_wii_bewertung"
done
for f in $DATEIEN; do cp "$NEU/$f" "$f.neu" && mv "$f.neu" "$f"; done
python3 "$NEU/patch_wa_altleads.py" "$PWD/altleads.py"
systemctl restart ps4bot-webhook
sleep 1
echo "PS4-Bot: $(systemctl is-active ps4bot-webhook)"
if crontab -l 2>/dev/null | grep -v '^#' | grep -q wii_live.py; then echo "Wii-Live: an"; else echo "Wii-Live: AUS (kein Cron-Eintrag)"; fi
for f in webhook_server.py altleads.py; do
  grep -q "PATCH wa_gruppe" $f || echo "ACHTUNG: In $f fehlt die WhatsApp-Weiterleitung. Bitte an Claude schicken."
done
echo "OK: Wii wird jetzt nach Marge in Prozent bewertet, alle Leads gehen auch in die WhatsApp-Gruppe."
