"""Tests fuer bewertung.py:  python3 -m unittest test_bewertung"""
import unittest
from decimal import Decimal as D
from unittest import mock

import bewertung as B

B.LEADS_DATEI = "/dev/null"  # Tests sollen nichts in die echte Lead-Liste schreiben


class Rechnen(unittest.TestCase):
    def test_beispiel_mit_17_euro_controller(self):
        b = B.bewerte(70 + 2 * 17 + 10 * 3, 70)
        self.assertEqual((b["vk"], b["ek"], b["gewinn"], b["stufe"], b["zielpreis"]),
                         (134, D("80.49"), D("53.51"), "GRUEN", 76))
        self.assertEqual(f"{b['marge'] * 100:.1f}", "39.9")

    def test_formeln_mit_vk_138_aus_der_vorgabe(self):
        b = B.bewerte(138, 70)
        self.assertEqual((b["ek"], b["gewinn"], b["stufe"], b["zielpreis"]), (D("80.49"), D("57.51"), "GRUEN", 78))
        self.assertEqual(f"{b['marge'] * 100:.1f}", "41.7")

    def test_nachricht(self):
        self.assertEqual(B.nachricht(B.bewerte(138, 70), B.inhalt("PS4 Slim", 2, 10), "LINK"),
                         "🟢 42 % | 58 € Gewinn\nPS4 Slim, 2 Controller, 10 Spiele\n"
                         "Angebot 70 € | EK 80,49 € | VK 138 € | Zielpreis bis 78 €\nLINK")

    def test_warnung_ab_60_prozent(self):
        self.assertIn("⚠️ Betrug/Defekt prüfen", B.nachricht(B.bewerte(138, 20), "PS4", ""))

    def test_grenzen(self):
        # VK 100: EK 55 / 65 / 85 sind genau 45 / 35 / 15 % Marge
        for ek, genau, knapp in ((55, "TOP", "GRUEN"), (65, "GRUEN", "GELB"), (85, "GELB", "ROT")):
            preis = (D(ek) - B.VERSAND) / B.GEBUEHR
            self.assertEqual(B.bewerte(100, preis - D("0.001"))["stufe"], genau)
            self.assertEqual(B.bewerte(100, preis + D("0.001"))["stufe"], knapp)

    def test_nie_unter_15_euro_gewinn_oder_15_prozent(self):
        for preis in range(0, 200):
            for vk in range(60, 300):
                b = B.bewerte(vk, preis)
                self.assertEqual(b["stufe"] != "ROT", b["gewinn"] >= 15 and b["gewinn"] * 100 >= vk * 15)
                if b["stufe"] in ("TOP", "GRUEN"):
                    self.assertGreaterEqual(b["gewinn"], 20)

    def test_zielpreis_ist_hoechster_gruener_preis(self):
        for vk in range(30, 400):
            z = B.bewerte(vk, 0)["zielpreis"]
            if z:
                self.assertIn(B.bewerte(vk, z)["stufe"], ("GRUEN", "TOP"), vk)
            self.assertNotIn(B.bewerte(vk, z + 1)["stufe"], ("GRUEN", "TOP"), vk)

    def test_gelb_schwelle_passt_zur_stufe(self):
        for preis in range(0, 200):
            for vk in range(60, 300):
                self.assertEqual(vk - preis >= B.gelb_schwelle(preis), B.bewerte(vk, preis)["stufe"] != "ROT")


class Text(unittest.TestCase):
    def test_defekt(self):
        for t in ("PS4 defekt", "Geht nicht an, für Bastler", "Laufwerk ist kaputt", "Konsole ist gesperrt",
                  "PSN gebannt", "läuft nicht mehr, defekt", "Sie funktioniert leider nicht", "liest keine Discs",
                  "schaltet sich nicht ein", "Nicht getestet. Laufwerk defekt", "blinkt blau", "Konsolensperre"):
            self.assertTrue(B.defekt_oder_gesperrt("PS4", t), t)

    def test_in_ordnung(self):
        for t in ("Funktioniert einwandfrei", "nicht defekt", "keine Defekte", "ohne Defekt", "Nicht gesperrt",
                  "keine Haftung für Defekte", "Die Konsole ist nicht gebannt", "nie kaputt gewesen",
                  "Leichte Kratzer, voll funktionsfähig", "kein Versand, nur Abholung"):
            self.assertIsNone(B.defekt_oder_gesperrt("PS4 Slim 500GB", t), t)


class Ablauf(unittest.TestCase):
    def setUp(self):
        self.laut, self.leise, self.gruppe, self.ki = [], [], [], 0
        ersatz = mock.patch.object(B, "in_gruppe", self.gruppe.extend)
        ersatz.start()
        self.addCleanup(ersatz.stop)
        ohne_datei = mock.patch.object(B, "vormerken")
        ohne_datei.start()
        self.addCleanup(ohne_datei.stop)

    def los(self, preis, wert=134, vb=False, **ad):
        def analyse(ad, pl):
            self.ki += 1
            return {"variante": "PS4 Slim", "controller_anzahl": 2, "spiele_anzahl": 10, "gesamtwert": wert}
        ad = {"ad_id": 1, "title": "PS4 Slim", "ad_url": "https://www.kleinanzeigen.de/1",
              "price": {"amount": preis, "price_type": "NEGOTIABLE" if vb else "FIXED", "negotiable": vb}, **ad}
        return B.verarbeite(ad, B.PREISE, analyse, self.laut.append, self.leise.append, lambda *_: None)

    def test_wege(self):
        self.assertEqual([self.los(p) for p in (50, 70, 95, 120)], ["TOP", "GRUEN", "GELB", "ROT"])
        self.assertEqual((len(self.laut), len(self.leise)), (2, 2))  # GELB: Lead und Verkaeufer-Text
        self.assertEqual(self.gruppe, self.leise)  # laut schickt selbst in die Gruppe

    def test_verhandeln_auch_bei_festpreis(self):
        # VK 134: GELB bis 101,82, ab 8 EUR Gewinn bis 113,34, 0 EUR Gewinn bei 120,96
        for vb, wort in ((True, "VB"), (False, "Festpreis")):
            self.leise.clear()
            self.assertEqual(self.los(105, vb=vb), "VERHANDELN")
            self.assertTrue(self.leise[0].startswith(
                "🤝 BIETE 76 € | 35 % Marge | 47 € Gewinn\nPS4 Slim, 2 Controller, 10 Spiele\n"
                f"Angebot 105 € {wort} (17 € Gewinn) | EK bei 76 €: 86,79 €"), self.leise[0])
            self.assertIn("für 76 € plus Versand", self.leise[1])
        self.assertEqual(self.los(113), "VERHANDELN")
        self.assertIn("für 80 € plus Versand", self.leise[-1])     # nie mehr als 30 % weniger
        self.assertEqual((self.laut, self.gruppe[-2:]), ([], self.leise[-2:]))

    def test_vb_wie_der_agent_es_liefert(self):
        self.assertTrue(B.ist_vb({"price": {"price_type": "PLEASE_CONTACT", "negotiable": False}}))
        self.assertFalse(B.ist_vb({"price": {"price_type": "SPECIFIED_AMOUNT", "negotiable": False}}))

    def test_plus_minus_null_kommt_nicht_sofort(self):
        self.assertEqual([self.los(p, vb=True) for p in (114, 118, 120)], ["ROT"] * 3)
        self.assertEqual((self.laut, self.leise, self.gruppe), ([], [], []))
        self.assertEqual(B.vormerken.call_count, 3)      # aber alle fuer die Morgenliste

    def test_gelb_bekommt_immer_text(self):
        for vb in (True, False):
            self.leise.clear()
            self.assertEqual(self.los(98, vb=vb), "GELB")
            self.assertEqual(len(self.leise), 2)
            self.assertIn("🤝 BIETE 76 € | 35 % Marge | 47 € Gewinn\nEK bei 76 €: 86,79 €", self.leise[0])

    def test_defekt_ohne_ki_und_ohne_meldung(self):
        self.assertIsNone(self.los(70, description="Laufwerk defekt"))
        self.assertIsNone(self.los(70, wert=0))
        self.assertEqual((self.ki, self.laut, self.leise), (1, [], []))


if __name__ == "__main__":
    unittest.main()
