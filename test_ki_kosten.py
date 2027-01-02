"""python3 -m unittest test_ki_kosten"""
import json
import os
import tempfile
import time
import unittest
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo

import ki_kosten as KK


class Bericht(unittest.TestCase):
    def setUp(self):
        o = tempfile.TemporaryDirectory()
        self.addCleanup(o.cleanup)
        for name in ("DATEI", "LEADS", "MORGENLISTE"):
            p = mock.patch.object(KK, name, os.path.join(o.name, name))
            p.start()
            self.addCleanup(p.stop)
        self.jetzt = datetime(2026, 12, 29, 22, 0, tzinfo=ZoneInfo("Europe/Berlin"))

    def liste(self, *eintraege):
        with open(KK.MORGENLISTE, "w") as f:
            json.dump({str(i): {"geraet": g, "seit": self.jetzt.timestamp() - tage * 86400, "gemeldet": m}
                       for i, (g, tage, m) in enumerate(eintraege)}, f)

    def test_zaehlt_heute_und_morgen_faellig(self):
        # 29.12. abends: morgen ist der 30.12., dran ist alles bis zum 26.12.
        self.liste(("PS4", 0.1, False), ("PS4", 0.5, True), ("Wii", 0.2, False), ("PS4", 2, False),
                   ("PS4", 3.1, False), ("Wii", 5, False))
        self.assertEqual(KK.morgenliste_zeilen(self.jetzt.timestamp() - 86400, self.jetzt),
                         ["Neu für die 4-Tage-Liste: 3 (PS4 2, Wii 1)", "Davon kamen 1 auch schon als Lead (🟡/🤝)",
                          "Morgen um 8 Uhr sind 2 dran, verkaufte lasse ich vorher weg"])

    def test_ohne_datei(self):
        self.assertEqual(KK.morgenliste_zeilen(0, self.jetzt)[0], "Neu für die 4-Tage-Liste: 0")

    def test_ganzer_bericht(self):
        with open(KK.DATEI, "w") as f:
            f.write(json.dumps({"t": time.time(), "usd": 0.5, "modell": "claude-haiku-5-5", "skript": "x"}) + "\n")
        text = KK.bericht()
        self.assertIn("Gemeldete Leads: keine", text)
        self.assertIn("Neu für die 4-Tage-Liste: 0", text)


if __name__ == "__main__":
    unittest.main()
