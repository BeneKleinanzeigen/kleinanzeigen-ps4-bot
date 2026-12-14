#!/bin/bash
# Richtet die taegliche KI-Kosten-Meldung ein (einmal ausfuehren, im Ordner /root/ps4bot).
#  - foto_check.py bekommt eine Zeile "import ki_kosten" (Sicherung: foto_check.py.vor_kosten)
#  - cron: jede volle Stunde pruefen, um 22 Uhr deutscher Zeit Bericht per Telegram + WhatsApp-Gruppe
#  - PS4-Live-Bot neu starten, damit er mitschreibt
# Ausschalten:  bash ki_kosten_einrichten.sh aus
cd /root/ps4bot || exit 1

if [ "$1" = "aus" ]; then
  crontab -l 2>/dev/null | grep -v "ki_kosten.py" | crontab -
  [ -f foto_check.py.vor_kosten ] && cp foto_check.py.vor_kosten foto_check.py
  systemctl restart ps4bot-webhook
  echo "KI-Kosten-Meldung AUS."
  exit 0
fi

[ -f ki_kosten.py ] || { echo "ABBRUCH: ki_kosten.py fehlt"; exit 1; }

if ! grep -q "import ki_kosten" foto_check.py; then
  cp foto_check.py foto_check.py.vor_kosten
  sed -i '0,/^import requests$/s//import requests\n\ntry:\n    import ki_kosten  # noqa: F401  (schreibt KI-Kosten mit)\nexcept Exception:\n    pass/' foto_check.py
fi

if ! python3 -c "import foto_check, requests, sys; sys.exit(0 if getattr(requests.post, '_ki_kosten', False) else 1)"; then
  echo "ABBRUCH: Einbau hat nicht geklappt, alte foto_check.py wird zurueckgeholt."
  [ -f foto_check.py.vor_kosten ] && cp foto_check.py.vor_kosten foto_check.py
  exit 1
fi

( crontab -l 2>/dev/null | grep -v "ki_kosten.py"
  echo "0 * * * * cd /root/ps4bot && python3 ki_kosten.py bericht --telegram --whatsapp --nur-um-22 >> ki_kosten.log 2>&1"
) | crontab -

systemctl restart ps4bot-webhook
sleep 2
echo "PS4-Live-Bot: $(systemctl is-active ps4bot-webhook)"
echo "FERTIG: KI-Kosten werden ab jetzt mitgeschrieben, Bericht jeden Abend um 22 Uhr per Telegram und WhatsApp-Gruppe."
