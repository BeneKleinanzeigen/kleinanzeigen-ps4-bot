"""Tests fuer die Wii-Bewertung. Braucht altleads.py, foto_check.py und wii_altleads.py:
  python3 -m unittest test_wii_live"""
import unittest
from datetime import datetime, timedelta
from unittest import mock

import wii_live as L

L.B.LEADS_DATEI = "/dev/null"  # Tests sollen nichts in die echte Lead-Liste schreiben

HTML = '<h2 id="viewad-price">{preis}</h2><p id="viewad-description-text">{text}</p>'


class WiiLive(unittest.TestCase):
    def setUp(self):
        ersatz = mock.patch.object(L.B, "vormerken")
        ersatz.start()
        self.addCleanup(ersatz.stop)

    def los(self, preis, wert=100.0, vb=False, text="Alles funktioniert", modell="haiku + opus", direkt=True):
        self.laut, self.leise, self.schwelle = [], [], None
        a = {"id": "1", "titel": "Nintendo Wii Set", "url": "https://www.kleinanzeigen.de/1", "preis": preis,
             "preis_text": f"{preis} €" + (" VB" if vb else ""), "direkt": direkt}
        html = HTML.format(preis=a["preis_text"], text=text)

        def pruefe(urls, p, schwelle, key):
            self.schwelle = schwelle
            return {"variante": "Wii", "wert": wert, "grund": None, "modell": modell,
                    "teile": ["2x Wiimote (Wii-Logo)"], "spiele": ["Mario Kart"], "sonstige": 1}, "3 Fotos"
        with mock.patch.object(L.A, "hole_detail", return_value=html), mock.patch.object(L.A.time, "sleep"), \
                mock.patch.object(L.W, "pruefe", pruefe):
            lead, self.text, a = L.pruefe_inserat(a, {"ANTHROPIC_API_KEY": "x"}, datetime.now())
        return L.melde(a, self.laut.append, self.leise.append) if lead else None

    def test_stufen(self):
        self.assertEqual([self.los(p) for p in (45, 54, 68, 76, 84)], ["TOP", "GRUEN", "GELB", None, None])

    def test_format(self):
        self.los(54)
        self.assertEqual(self.laut, ["🟢 36 % | 36 € Gewinn\nWii, 2x Wiimote (Wii-Logo), Mario Kart, + 1 andere Spiele\n"
                                     "Angebot 54 € | EK 63,69 € | VK 100 € | Zielpreis bis 55 €\n"
                                     "https://www.kleinanzeigen.de/1"])
        self.los(54, direkt=False)
        self.assertIn("ohne Sicher bezahlen", self.laut[0])

    def test_unter_15_euro_gewinn_erst_in_der_morgenliste(self):
        with mock.patch.object(L.B, "vormerken") as gemerkt:
            self.assertIsNone(self.los(27, wert=50))      # 29 % aber nur 14,66 EUR
            self.assertIsNone(self.los(76, vb=True))
            self.assertEqual([c.args[-1] for c in gemerkt.call_args_list], [False, False])
            self.assertEqual(self.los(68), "GELB")
            self.assertTrue(gemerkt.call_args.args[-1])   # kam schon als Lead
        self.assertEqual(len(self.leise), 2)
        self.assertIn("die Wii noch da", self.leise[1])

    def test_kontoalter(self):
        def seit(tage):
            return f"Alles gut</p> Aktiv seit {datetime.now() - timedelta(days=tage):%d.%m.%Y} <p>"
        self.assertEqual(self.los(45, text=seit(5)), "TOP")
        self.assertIsNone(self.los(45, text=seit(4)))
        self.assertIn("Konto neu", self.text)
        self.assertIsNone(self.los(45, text=seit(170), direkt=False))
        self.assertEqual(self.los(45, text=seit(185), direkt=False), "TOP")

    def test_titel(self):
        for ok, titel in ((True, "Verkaufe Nintendo Wii"), (True, "old school wii zu verkaufen"),
                          (True, "Wii Konsole, kein Tausch"), (False, "Kaufe Wii Konsole"), (False, "Suche Wii"),
                          (False, "Ankauf Wii"), (False, "Tausche Wii Konsole"), (False, "Wii defekt zu verkaufen"),
                          (False, "Verkaufe Wii Controller")):
            self.assertEqual(L.titel_ok({"titel": titel, "preis": 50}), ok, titel)

    def test_defekt_ohne_ki(self):
        self.assertIsNone(self.los(45, text="Laufwerk funktioniert nicht"))
        self.assertIsNone(self.schwelle)


if __name__ == "__main__":
    unittest.main()
