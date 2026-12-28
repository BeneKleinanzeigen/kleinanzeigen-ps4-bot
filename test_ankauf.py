"""Tests fuer ankauf.py. Braucht altleads.py, foto_check.py und wii_altleads.py:
  python3 -m unittest test_ankauf"""
import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import altleads
import ankauf as K
import bewertung as B
import patch_ankauf
import wii_live as L

B.LEADS_DATEI = "/dev/null"
SEITE = ('123 <h2 id="viewad-price">{preis}</h2> Aktiv seit {seit} <p id="viewad-description-text">{text}</p>')
BOT = '''# PATCH bewertung
import json
def load_json(path, default):
    return default
def save_json(path, data):
    json.dump(data, open(path, "w"))
def process_ad(ad, pricelist):
    if not (ad.get("buy_now_available") or ad.get("shipping_available")):
        return "uebersprungen"
    return "geprueft"
'''


class Basis(unittest.TestCase):
    def setUp(self):
        o = tempfile.TemporaryDirectory()
        self.addCleanup(o.cleanup)
        self.ordner = o.name
        for name, wert in (("BEOBACHTET", o.name + "/b.json"), ("PAUSE_DATEI", o.name + "/p")):
            self.setze(K, name, wert)
        self.setze(K.time, "sleep", lambda s: None)
        self.setze(B, "in_gruppe", lambda t: self.gruppe.extend(t))
        self.laut, self.leise, self.gruppe = [], [], []

    def setze(self, wo, name, wert):
        p = mock.patch.object(wo, name, wert)
        p.start()
        self.addCleanup(p.stop)

    def seite(self, preis="80 €", seit="01.01.2020", text="Alles ok"):
        return SEITE.format(preis=preis, seit=seit, text=text)


class OhneDirektkauf(Basis):
    def los(self, html, **ad):
        ad = {"ad_id": 1, "title": "PS4 Slim", "ad_url": "u", "price": {"amount": 80}, **ad}
        abruf = mock.Mock(side_effect=html) if isinstance(html, Exception) else mock.Mock(return_value=html)
        with mock.patch.object(altleads, "hole_detail", abruf):
            return K.ohne_direktkauf_ok(ad, lambda *_: None), ad, abruf.called

    def test_altes_konto_kommt_dran(self):
        ok, ad, _ = self.los(self.seite())
        self.assertTrue(ok and ad["_ohne_direkt"] and "Sicher bezahlen" in ad["_hinweis"])

    def test_aussortiert(self):
        neu = f"{datetime.now() - timedelta(days=60):%d.%m.%Y}"
        for html in (self.seite(seit=neu), self.seite(seit="?"), self.seite(text="bitte per WhatsApp"), None):
            self.assertFalse(self.los(html)[0], html)

    def test_offensichtliches_ohne_abruf(self):
        for ad in ({"title": "PS5"}, {"price": {"amount": 5}}, {"price": {}}, {"description": "Laufwerk defekt"}):
            self.assertEqual(self.los(self.seite(), **ad)[::2], (False, False), ad)

    def test_ablehnung_macht_pause(self):
        self.assertFalse(self.los(altleads.Geblockt(403))[0])
        self.assertEqual(self.los(self.seite())[::2], (False, False))

    def test_nachricht_mit_kauftext(self):
        for preis, stufe, liste in ((70, "GRUEN", self.laut), (97, "GELB", self.leise)):
            ad = {"ad_id": 1, "title": "PS4", "ad_url": "u", "price": {"amount": preis}, "_ohne_direkt": True,
                  "_hinweis": K.HINWEIS_OHNE}
            a = {"variante": "PS4 Slim", "controller_anzahl": 2, "spiele_anzahl": 10, "gesamtwert": 134}
            self.assertEqual(B.verarbeite(ad, {}, lambda *_: a, self.laut.append, self.leise.append,
                                          lambda *_: None), stufe)
            self.assertTrue(any(K.HINWEIS_OHNE in t for t in liste), stufe)
            self.assertIn(f"für {preis} € plus Versand", self.leise[-1])
            self.assertEqual(self.gruppe[-1], self.leise[-1])


class Beobachter(Basis):
    def setUp(self):
        super().setUp()
        self.mittags()

    def eintrag(self, geraet="PS4", preis=130, vk=134, tage_her=1.5):
        self.assertTrue(K.merken("123", "https://www.kleinanzeigen.de/123", "PS4 Slim", geraet, B.bewerte(vk, preis)))
        with K._liste() as d:
            d["123"]["seit"] = time.time() - tage_her * 86400

    def lauf(self, html, wert=134):
        self.ki = 0

        def analyse(*_):
            self.ki += 1
            return {"variante": "PS4 Slim", "controller_anzahl": 2, "spiele_anzahl": 10, "gesamtwert": wert,
                    "begruendung": "[claude-a + claude-b]"}

        def wii(*_):
            self.ki += 1
            return {"variante": "Wii", "wert": wert, "grund": None, "modell": "h + o"}, "3 Fotos"
        import foto_check
        with mock.patch.object(altleads, "hole_detail", return_value=html), \
                mock.patch.object(altleads, "telegram", lambda env, t: self.laut.append(t)), \
                mock.patch.object(L, "leise_senden", lambda env, t: self.leise.append(t)), \
                mock.patch.object(L, "als_gemeldet_merken"), mock.patch.object(L.W, "referenz_bloecke", list), \
                mock.patch.object(L.W, "pruefe", wii), mock.patch.object(foto_check, "webhook_analyse", analyse), \
                mock.patch.dict(os.environ, ANTHROPIC_API_KEY="x"):
            K.beobachten()
        return K.load_json(K.BEOBACHTET, {})

    def test_grenzpreis_ist_genau_die_meldegrenze(self):
        for vk in range(60, 300):
            g = K.grenzpreis(vk)
            self.assertNotEqual(B.bewerte(vk, g - 0.01)["stufe"], "ROT")
            self.assertEqual(B.bewerte(vk, g + 0.01)["stufe"], "ROT")

    def test_viel_zu_teuer_wird_nicht_gemerkt(self):
        self.assertFalse(K.merken("1", "u", "t", "PS4", B.bewerte(70, 150)))

    def test_noch_zu_teuer_ohne_ki(self):
        self.eintrag()
        d = self.lauf(self.seite("120 €"))
        self.assertEqual((d["123"]["stufe"], self.ki, self.laut + self.leise), (1, 0, []))
        self.assertEqual(self.lauf(self.seite("70 €"))["123"]["stufe"], 1)   # erst an Tag 3 wieder
        self.assertEqual(self.ki, 0)

    def test_gesenkt_wird_gemeldet(self):
        self.eintrag()
        self.assertEqual(self.lauf(self.seite("70 €")), {})
        self.assertIn("📉 Preis gesenkt: 130 € → 70 €", self.laut[0])
        self.assertTrue(self.laut[0].startswith("🟢 40 %"))

    def mittags(self, stunde=12):
        """Uhr anhalten: K.beobachten soll nicht von der echten Uhrzeit abhaengen."""
        t = datetime(2026, 12, 28, stunde, tzinfo=K.ZoneInfo("Europe/Berlin")).timestamp()
        self.setze(K.time, "time", lambda: t)

    def test_nach_drei_tagen_verhandeln_ohne_ki(self):
        self.eintrag(preis=120, tage_her=2.9)
        self.lauf(self.seite("120 €"))
        self.assertEqual(self.leise, [])
        self.eintrag(preis=120, tage_her=3.1)
        d = self.lauf(self.seite("120 € VB"))
        self.assertEqual((self.ki, len(self.leise), self.laut, d["123"]["verhandelt"]), (0, 2, [], True))
        self.assertTrue(self.leise[0].startswith(
            "⏳ Seit 3 Tagen online, jetzt verhandeln\n🤝 BIETE 84 € |"), self.leise[0])
        self.assertIn("Angebot 120 € VB | EK bei 84 €: 95,19 €", self.leise[0])
        self.assertIn("für 84 € plus Versand", self.leise[1])
        self.assertEqual(self.gruppe, self.leise)
        self.eintrag(preis=120, tage_her=5.1)          # nur einmal vorschlagen
        self.lauf(self.seite("120 €"))
        self.assertEqual(len(self.leise), 2)

    def test_verhandeln_nicht_nachts_nicht_reserviert_nicht_verkauft(self):
        self.mittags(23)
        self.eintrag(preis=120, tage_her=3.1)
        self.assertEqual(self.lauf(self.seite("120 €"))["123"]["stufe"], 0)
        self.mittags()
        marke = '<span class="pvap-reserved-title badge{}">Reserviert</span>'
        d = self.lauf(self.seite("120 €") + marke.format(""))
        self.assertEqual((self.leise, d["123"]["verhandelt"]), ([], False))
        self.eintrag(preis=120, tage_her=5.1)
        self.assertEqual(self.lauf(None), {})
        self.assertEqual(self.leise, [])
        self.eintrag(preis=120, tage_her=5.1)
        self.lauf(self.seite("120 €") + marke.format(" is-hidden"))
        self.assertEqual(len(self.leise), 2)

    def test_gebot_ist_immer_20_bis_30_prozent_tiefer_und_ein_lead(self):
        for vk in range(60, 300):
            for preis in range(40, 300):
                z = K.gebot({"vk": vk}, preis)
                if z:
                    self.assertTrue(preis * 0.7 <= z["angebot"] <= preis * 0.8, (vk, preis))
                    self.assertGreaterEqual(z["gewinn"], 15)

    def test_wii_gesenkt(self):
        self.eintrag("Wii")
        self.assertEqual(self.lauf(self.seite("70 € VB")), {})
        self.assertIn("📉 Preis gesenkt", self.laut[0])

    def test_genaue_pruefung_ergibt_weniger(self):
        self.eintrag()
        d = self.lauf(self.seite("95 €"), wert=100)
        self.assertEqual((self.ki, self.laut, d["123"]["preis"], d["123"]["stufe"]), (1, [], 95, 1))

    def test_verkauft_oder_abgelaufen_verschwindet(self):
        self.eintrag()
        self.assertEqual(self.lauf(None), {})
        self.eintrag(tage_her=40)
        self.assertEqual(self.lauf(self.seite("120 €"))["123"]["stufe"], len(K.TAGE))
        self.assertEqual(self.lauf(self.seite("70 €")), {})
        self.assertEqual(self.ki, 0)


class MerkDatei(Basis):
    def test_kaputte_datei(self):
        p = self.ordner + "/state.json"
        with open(p, "w") as f:
            f.write('{"seen": {"1": "x"}}"}}')
        self.assertEqual(K.load_json(p, {}), {"seen": {"1": "x"}})

    def test_viele_gleichzeitig(self):
        p, jetzt = self.ordner + "/state.json", datetime.now(timezone.utc).isoformat()

        def einer(i):
            s = K.load_json(p, {"seen": {}})
            s["seen"][str(i)] = jetzt
            K.save_json(p, s)
        t = [threading.Thread(target=einer, args=(i,)) for i in range(40)]
        [x.start() for x in t]
        [x.join() for x in t]
        with open(p) as f:
            self.assertEqual(len(json.load(f)["seen"]), 40)

    def test_alte_werden_vergessen(self):
        p = self.ordner + "/state.json"
        K.save_json(p, {"seen": {"alt": (datetime.now(timezone.utc) - timedelta(days=9)).isoformat()}})
        K.save_json(p, {"seen": {}})
        self.assertEqual(K.load_json(p, None), {"seen": {}})


class PatchUndZahlen(Basis):
    def test_patch(self):
        neu = patch_ankauf.patch(BOT)
        self.assertEqual(patch_ankauf.patch(neu), neu)
        g = {}
        exec(neu, g)
        self.assertIs(g["save_json"], K.save_json)
        with mock.patch.object(K, "ohne_direktkauf_ok", side_effect=[True, False]):
            self.assertEqual([g["process_ad"]({}, {}) for _ in range(2)], ["geprueft", "uebersprungen"])
        self.assertEqual(g["process_ad"]({"buy_now_available": True}, {}), "geprueft")
        with self.assertRaises(ValueError):
            patch_ankauf.patch(BOT.replace("shipping_available", "x"))

    def test_zahlen(self):
        z, g = K.ps4_zahlen(["28.12. 10:00:00 Anzeige 1 uebersprungen (buy_now_available=False)",
                             "28.12. 10:00:00 Anzeige 2: Angebot 9 EUR, VK 1 EUR, Marge 1 % -> ROT | x",
                             "28.12. 10:00:00 Anzeige 3: Angebot 9 EUR, VK 1 EUR, Marge 1 % -> ROT | x",
                             "28.12. 10:00:01 Anzeige 3: als Verhandlungs-Lead verschickt, Zielpreis 7 EUR",
                             "28.12. 10:00:00 Anzeige 4: kein Lead, keine PS4 [claude]",
                             "01.12. 10:00:00 Anzeige 5 uebersprungen"], {"28.12."})
        self.assertEqual({k: v for k, v in z.items()},
                         {"ohne Direkt kaufen": 1, "ROT": 1, "VERHANDELN": 1, "aussortiert": 1})
        self.assertEqual(g, {"keine PS4": 1})


if __name__ == "__main__":
    unittest.main()
