"""Tests fuer bewertung.py:  python3 -m unittest test_bewertung"""
import os
import tempfile
import unittest
from decimal import Decimal as D

import bewertung as B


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
        self.assertEqual(B.nachricht(B.bewerte(138, 70), "PS4 Slim", 2, 10, "LINK"),
                         "🟢 42 % | 58 € Gewinn\nPS4 Slim, 2 Controller, 10 Spiele\n"
                         "Angebot 70 € | EK 80,49 € | VK 138 € | Zielpreis bis 78 €\nLINK")

    def test_warnung_ab_60_prozent(self):
        self.assertIn("⚠️ Betrug/Defekt prüfen", B.nachricht(B.bewerte(138, 20), "PS4", 0, 0, ""))

    def test_grenzen(self):
        # EK = 6,99 bei Preis 0, damit sind die Grenzen exakt einstellbar
        for vk, stufe in ((D("6.99") / D("0.55") * 4, "TOP"), (D("21.98"), "GELB"), (D("9.32"), "GELB"),
                          (D("9.31"), "ROT")):
            self.assertEqual(B.bewerte(vk, 0)["stufe"], stufe, vk)

    def test_zielpreis_ist_hoechster_gruener_preis(self):
        for vk in range(45, 400):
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
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        alt = B.SAMMLUNG
        B.SAMMLUNG = os.path.join(self.dir.name, "rot.jsonl")
        self.addCleanup(setattr, B, "SAMMLUNG", alt)
        self.laut, self.leise, self.ki = [], [], 0

    def los(self, preis, wert=134, **ad):
        def analyse(ad, pl):
            self.ki += 1
            return {"variante": "PS4 Slim", "controller_anzahl": 2, "spiele_anzahl": 10, "gesamtwert": wert}
        ad = {"ad_id": 1, "title": "PS4 Slim", "ad_url": "https://www.kleinanzeigen.de/1",
              "price": {"amount": preis}, **ad}
        return B.verarbeite(ad, B.PREISE, analyse, self.laut.append, self.leise.append, lambda *_: None)

    def test_wege(self):
        self.assertEqual([self.los(p) for p in (50, 70, 85, 120)], ["TOP", "GRUEN", "GELB", "ROT"])
        self.assertEqual((len(self.laut), len(self.leise), len(B._lies(B.SAMMLUNG))), (2, 1, 1))

    def test_defekt_ohne_ki_und_ohne_meldung(self):
        self.assertIsNone(self.los(70, description="Laufwerk defekt"))
        self.assertIsNone(self.los(70, wert=0))
        self.assertEqual((self.ki, self.laut, self.leise, B._lies(B.SAMMLUNG)), (1, [], [], []))

    def test_abend(self):
        for p in range(100, 180):
            self.los(p)
        n = len(B._lies(B.SAMMLUNG))
        texte = []
        self.assertGreater(n, 60)
        self.assertEqual(B.abend(lambda t: len(texte) < 1 and not texte.append(t)), texte[0].count("Zielpreis"))
        self.assertEqual(len(B._lies(B.SAMMLUNG)), n - texte[0].count("Zielpreis"))  # Rest bleibt liegen
        B.abend(lambda t: not texte.append(t))
        self.assertEqual(sum(t.count("Zielpreis") for t in texte), n)
        self.assertTrue(all(len(t) <= 4096 for t in texte))
        self.assertEqual(B.abend(texte.append), 0)


if __name__ == "__main__":
    unittest.main()
