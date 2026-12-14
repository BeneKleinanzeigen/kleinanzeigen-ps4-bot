#!/usr/bin/env python3
"""
Test der Wii-Foto-Pruefung an EINEM Inserat (zeigt Foto fuer Foto, was die KI erkennt).

    python3 wii_foto_check.py <Inserat-Nummer oder Link>

Die KI bekommt nur die Fotos (kein Titel, kein Text) plus die Referenzbilder aus wii_referenz/.
Erst Claude Haiku, dann Claude Opus. Original-Controller zaehlen nur, wenn beide das Wii-Logo sehen.
"""
import sys

import altleads as A
import wii_altleads as W

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Aufruf: python3 wii_foto_check.py <Inserat-Nummer oder Link>")
        sys.exit(1)
    try:
        W.einzel_test(sys.argv[1], A.lade_env())
    except A.Geblockt as e:
        print(f"Kleinanzeigen hat abgelehnt (Code {e}). Bitte nicht gleich nochmal starten.")
