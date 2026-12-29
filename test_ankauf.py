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


# So steht es auf den echten Seiten (seiten_test.py, 29.12.)
SCHALTER = ' showPublicTransportationWarningOverlay: false, showPausedVeil: {1}, showDeletedVeil: {0}, libertyPageType: "VIP"'


class Basis(unittest.TestCase):
    def setUp(self):
        o = tempfile.TemporaryDirectory()
        self.addCleanup(o.cleanup)
        self.ordner = o.name
        for name, wert in (("GEMERKT", o.name + "/b.json"), ("PAUSE_DATEI", o.name + "/p")):
            self.setze(K, name, wert)
        self.setze(K.time, "sleep", lambda s: None)
        self.setze(B, "in_gruppe", lambda t: self.gruppe.extend(t))
        self.laut, self.leise, self.gruppe = [], [], []

    def setze(self, wo, name, wert):
        p = mock.patch.object(wo, name, wert)
        p.start()
        self.addCleanup(p.stop)

    def seite(self, preis="80 €", seit="01.01.2020", text="Alles ok"):
        return SEITE.format(preis=preis, seit=seit, text=text) + SCHALTER.format("false", "false")


class OhneDirektkauf(Basis):
    def test_schalter(self):
        self.setze(K, "PS4_OHNE_DIREKTKAUF", False)
        self.assertEqual(self.los(self.seite())[::2], (False, False))

    def los(self, html, **ad):
        ad = {"ad_id": 1, "title": "PS4 Slim", "ad_url": "u", "price": {"amount": 80}, **ad}
        abruf = mock.Mock(side_effect=html) if isinstance(html, Exception) else mock.Mock(return_value=html)
        with mock.patch.object(altleads, "hole_detail", abruf):
            return K.ohne_direktkauf_ok(ad, lambda *_: None), ad, abruf.called

    def test_altes_konto_kommt_dran(self):
        ok, ad, _ = self.los(self.seite())
        self.assertTrue(ok and ad["_ohne_direkt"] and "Sicher bezahlen" in ad["_hinweis"])
        self.assertNotIn("Versand anbieten", ad["_hinweis"])
        self.assertIn("Versand anbieten", self.los(self.seite(text="Nur Abholung"))[1]["_hinweis"])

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
            self.assertIn(f"Ich zahle dir {min(preis, 76)} € plus Versand, auch die Gebühren", self.leise[-1])
            self.assertEqual(self.gruppe[-1], self.leise[-1])


class Morgenliste(Basis):
    def setUp(self):
        super().setUp()
        self.uhr = datetime(2026, 12, 28, 7, 30, tzinfo=K.ZoneInfo("Europe/Berlin")).timestamp()
        self.setze(K.time, "time", lambda: self.uhr)
        self.setze(K, "telegram_html", lambda env, t: self.laut.append(t))

    def eintrag(self, nr="123", preis=100, vk=112, tage_her=4, **kw):
        ok = K.merken(nr, f"https://www.kleinanzeigen.de/{nr}-279", "PS4 <Slim>", "PS4", B.bewerte(vk, preis), **kw)
        if ok:
            with K._liste() as d:
                d[nr]["seit"] = self.uhr - tage_her * 86400
        return ok

    def lauf(self, *seiten, spaeter=None):
        """Jede Adresse bekommt die naechste Seite; beim zweiten Abruf dieselbe nochmal (oder `spaeter`)."""
        rest, bekannt = list(seiten), {}

        def hole(url):
            if url in bekannt:
                return bekannt[url] if spaeter is None else spaeter
            x = bekannt[url] = rest.pop(0)
            if isinstance(x, Exception):
                raise x
            return x
        with mock.patch.object(altleads, "hole_detail", hole):
            K.morgenliste()
        return K.load_json(K.GEMERKT, {})

    def test_nur_ab_null_euro_gewinn(self):
        self.assertTrue(self.eintrag(vk=112))    # EK 111,99
        self.assertFalse(self.eintrag(vk=111))

    def test_liste(self):
        self.eintrag(was="PS4 Slim, 1 Controller")
        self.assertEqual(self.lauf(self.seite("100 € VB")), {})
        text = "\n".join(self.laut)
        self.assertIn("1. PS4 Slim, 1 Controller\n100 € VB (0 € Gewinn)\n🤝 Biete 70 € = 32 € Gewinn", text)
        self.assertIn("<code>Hallo, ich interessiere mich für deine PS4. Würdest du sie mir für 70 €", text)
        self.assertEqual(self.gruppe[-1], K.VORLAGE)
        self.assertNotIn("<code>", self.gruppe[0])
        self.lauf()                               # kommt nur einmal
        self.assertEqual(len(self.laut), 1)

    def test_liste_ohne_direkt_kaufen(self):
        self.eintrag(ohne_direkt=True)
        self.lauf(self.seite("100 €"))
        self.assertIn("OHNE „Direkt kaufen“", self.laut[0])
        self.assertIn("Ich zahle dir 70 € plus Versand", self.laut[0])
        self.assertIn("Ich zahle dir ___ € plus Versand", self.gruppe[-1])

    def test_erst_nach_vier_tagen(self):
        self.eintrag(tage_her=3)
        self.assertIn("123", self.lauf())
        self.assertEqual(self.laut, [])

    def test_ganzer_tag_zaehlt(self):
        self.eintrag(tage_her=3.4)                # 24.12. abends
        self.assertEqual(self.lauf(self.seite("100 €")), {})

    def test_verkauft_reserviert_und_teurer_fallen_raus(self):
        marke = '<span class="pvap-reserved-title badge{}">Reserviert</span>'
        for nr in ("1231", "1232", "1233", "1234"):
            self.eintrag(nr)
        s = self.seite("100 €").replace("123 ", "1231 1232 1233 1234 ")
        self.assertEqual(self.lauf(None, s + marke.format(""), s.replace("100 €", "130 €"),
                                   s + marke.format(" is-hidden")), {})
        self.assertIn("1 Inserate", self.laut[0])
        self.assertIn("2 sind inzwischen", self.laut[0])
        self.assertIn("/1234", self.laut[0])

    def test_schalter_im_quelltext(self):
        for geloescht, pausiert, soll in (("false", "false", True), ("true", "false", False), ("false", "true", False)):
            self.assertIs(K.aktiv(SCHALTER.format(geloescht, pausiert)), soll)
        self.assertIs(K.aktiv(SCHALTER.format("false", "false") + ", adExpired:true"), False)
        self.assertIsNone(K.aktiv("showDeletedVeil: false"))
        self.assertIsNone(K.aktiv("<html>"))

    def test_geloescht_und_reserviert_fallen_raus(self):
        for nr in ("1231", "1232", "1233"):
            self.eintrag(nr)
        frei = self.seite("100 €").replace("123 ", "1231 1232 1233 ")
        self.assertEqual(self.lauf(frei.replace("showDeletedVeil: false", "showDeletedVeil: true"),
                                   frei.replace("showPausedVeil: false", "showPausedVeil: true"), frei), {})
        self.assertIn("1 Inserate", self.laut[0])
        self.assertIn("/1233", self.laut[0])
        self.assertNotIn("/1231", self.laut[0])

    def test_kurz_vor_dem_versand_verkauft(self):
        self.eintrag()
        s = self.seite("100 €")
        self.lauf(s, spaeter=s.replace("showDeletedVeil: false", "showDeletedVeil: true"))
        self.assertIn("0 Inserate", self.laut[0])
        self.assertNotIn("/123", self.laut[0])

    def test_unklar_gilt_nicht_als_frei(self):
        self.eintrag()
        self.assertIn("123", self.lauf(self.seite("100 €").replace("Veil", "Neu")))
        self.assertNotIn("/123", self.laut[0])
        self.assertIn("1 konnte ich nicht prüfen", self.laut[0])
        self.uhr += 5 * 86400
        self.assertEqual(self.lauf(), {})         # nach einigen Tagen aufgeben

    def test_gesenkter_preis(self):
        self.eintrag()
        self.lauf(self.seite("80 €"))
        self.assertIn("📉 100 € → 80 €", self.laut[0])

    def test_gesperrt_kommt_morgen(self):
        self.eintrag("1231"), self.eintrag("1232")
        s = self.seite("100 €").replace("123 ", "1231 1232 ")
        self.assertEqual(list(self.lauf(s, altleads.Geblockt(403))), ["1232"])
        self.assertIn("1 konnte ich nicht prüfen", self.laut[0])

    def test_alles_weg_ist_verdaechtig(self):
        for i in range(5):
            self.eintrag(f"123{i}")
        self.assertEqual(len(self.lauf(*[None] * 5)), 5)

    def test_sendefehler_loescht_nichts(self):
        self.eintrag()

        def kaputt(env, t):
            raise RuntimeError("Telegram 500")
        self.setze(K, "telegram_html", kaputt)
        with self.assertRaises(RuntimeError):
            self.lauf(self.seite("100 €"))
        self.assertIn("123", K.load_json(K.GEMERKT, {}))

    def test_gebot_20_bis_30_prozent_tiefer(self):
        for vk in range(60, 300):
            for preis in range(40, 250):
                if B.bewerte(vk, preis)["gewinn"] >= 0:
                    z = K.gebot(vk, preis)
                    self.assertTrue(preis * 0.7 <= z["angebot"] <= preis * 0.8, (vk, preis))
                    self.assertGreater(z["gewinn"], 7)

    def test_neue_preise(self):
        self.setze(K, "HERE", self.ordner)
        self.setze(K, "NEUE_PREISE_FERTIG", self.ordner + "/f")
        self.setze(K, "NEUE_LEADS", self.ordner + "/l")
        self.eintrag("7", vk=112, tage_her=0)                       # heute mit alten Preisen gespeichert
        z = "{} 10:00:00 Anzeige {}: Angebot {} EUR, VK {} EUR, EK 1 EUR, Gewinn 1 EUR, Marge 1 % -> {} | PS4 FAT [h]\n"
        with open(self.ordner + "/log.txt", "w") as f:
            f.write(z.format("25.12.", 1, 100, 134, "GELB") + z.format("24.12.", 2, 100, 125, "ROT")
                    + z.format("22.12.", 3, 100, 125, "ROT") + z.format("27.12.", 4, 100, 103, "ROT")
                    + z.format("27.12.", 5, 100, 101, "ROT") + z.format("27.12.", 6, 100, 125, "ROT")
                    + "27.12. 10:00:01 Anzeige 6: als Verhandlungs-Lead verschickt, Gebot 75 EUR\n")
        K.neue_preise()
        K.neue_preise()                                             # nur einmal
        d = K.load_json(K.GEMERKT, {})
        self.assertEqual({nr: e["vk"] for nr, e in d.items()}, {"7": 122, "2": 135, "4": 113, "6": 135})
        self.assertEqual((d["2"]["was"], d["6"]["gemeldet"], K.berlin(d["2"]["seit"]).day), ("PS4 FAT", True, 24))
        echt = '<link rel="canonical" href="https://www.kleinanzeigen.de/s-anzeige/ps4/2-279-1"/>'
        with mock.patch.object(altleads, "hole_detail", side_effect=[None] + [self.seite("100 €") + echt] * 2):
            K.neue_leads()
        self.assertIn("🆕 1 PS4", self.laut[0])
        self.assertIn("/s-anzeige/ps4/2-279-1", self.laut[0])
        self.assertEqual(set(K.load_json(K.GEMERKT, {})), {"7", "4", "6"})
        K.neue_leads()
        self.assertEqual(len(self.laut), 1)
        # Die schon angesehene Liste kommt nie wieder, auch wenn sie erneut vorgemerkt war
        self.setze(K, "GESEHEN_FERTIG", self.ordner + "/n")
        os.utime(self.ordner + "/f", (self.uhr, self.uhr))
        self.eintrag("2", vk=135)
        K._schreibe(K.NEUE_LEADS, ["2"])
        K.liste_gesehen()
        self.assertEqual(K.load_json(K.NEUE_LEADS, None), [])
        self.assertEqual(set(K.load_json(K.GEMERKT, {})), {"7", "4", "6"})

    def test_viele_in_einer_nachricht(self):
        nummern = [str(5000 + i) for i in range(32)]
        for nr in nummern:
            self.eintrag(nr, was="PS4 Slim, 2 Controller, 10 Spiele & Kabel", vk=134, ohne_direkt=nr == "5003")
        self.lauf(*[self.seite("100 € VB") + " ".join(nummern)] * 32)
        self.assertEqual(len(self.laut), 1)
        self.assertLessEqual(K.sichtbar(self.laut[0]), 4096)
        self.assertEqual(self.laut[0].count("<a href="), 32)
        self.assertIn("für ___ € plus Versand", self.laut[0])
        self.assertIn("Ich zahle dir ___ €", self.laut[0])
        self.assertEqual(len(self.gruppe), 3)               # eine Liste, zwei Texte zum Kopieren
        self.assertEqual(self.gruppe[0].count("https://"), 32)

    def test_lange_liste_wird_geteilt(self):
        p = K.pakete(["x" * 1000] * 10)
        self.assertEqual((len(p), max(map(len, p)) <= 3500), (4, True))


class Nachholen(Basis):
    def setUp(self):
        super().setUp()
        self.setze(K, "NACHHOLEN", self.ordner + "/n.json")
        self.setze(K, "WARNUNG_DATEI", self.ordner + "/w")
        self.setze(B, "vormerken", mock.Mock())
        self.setze(L, "leise_senden", lambda env, t: self.leise.append(t))
        self.setze(L, "als_gemeldet_merken", mock.Mock())
        self.setze(L.W, "referenz_bloecke", list)
        self.setze(altleads, "telegram", lambda env, t: self.laut.append(t))
        self.setze(altleads, "lade_env", lambda: {"ANTHROPIC_API_KEY": "x"})

    def lauf(self, ki, html):
        import foto_check
        with mock.patch.object(altleads, "hole_detail", return_value=html), \
                mock.patch.object(foto_check, "webhook_analyse", ki), mock.patch.object(L.W, "pruefe", ki):
            K.nachholen()
        return K.load_json(K.NACHHOLEN, {})

    def test_live_ausfall_wird_gemerkt(self):
        aus = {"gesamtwert": 0, "begruendung": "Foto-Pruefung fehlgeschlagen: Claude-Fehler 400: credit balance"}
        ad = {"ad_id": 123, "title": "PS4", "ad_url": "u", "price": {"amount": 70}}
        self.assertIsNone(B.verarbeite(ad, {}, lambda *_: aus, None, None, lambda *_: None))
        self.assertIn("123", K.load_json(K.NACHHOLEN, {}))
        ad["ad_id"] = 5
        B.verarbeite(ad, {}, lambda *_: {"gesamtwert": 0, "begruendung": "keine PS4"}, None, None, lambda *_: None)
        self.assertNotIn("5", K.load_json(K.NACHHOLEN, {}))

    def test_geloescht_kommt_nicht_und_nachgeholt_steht_dabei(self):
        ki = mock.Mock(return_value={"variante": "PS4 Slim", "controller_anzahl": 2, "spiele_anzahl": 10, "gesamtwert": 154})
        s = self.seite("70 €")
        for html in (s.replace("showDeletedVeil: false", "showDeletedVeil: true"), s):
            K.nachholen_merken("123", "https://x/123", "PS4 Slim", "PS4", "aus dem Protokoll")
            n = len(self.laut)
            self.lauf(ki, html)
        self.assertEqual((n, len(self.laut)), (0, 1))
        self.assertIn(K.HINWEIS_NACHGEHOLT, self.laut[0])

    def test_leer_warnt_einmal_und_wartet_dann_kommt_der_lead(self):
        for nr in ("123", "1234"):
            K.nachholen_merken(nr, "https://x/" + nr, "PS4 Slim", "PS4", "credit balance")
        ki = mock.Mock(side_effect=ValueError("Claude-Fehler 400: credit balance"))
        for _ in range(2):
            self.assertEqual(len(self.lauf(ki, self.seite("70 €"))), 2)
        self.assertEqual((ki.call_count, len(self.laut)), (2, 1))      # je Lauf nur ein Versuch, eine Warnung
        self.assertIn("2 Inserate warten", self.laut[0])
        gut = mock.Mock(return_value={"variante": "PS4 Slim", "controller_anzahl": 2, "spiele_anzahl": 10,
                                      "gesamtwert": 144, "begruendung": ""})
        self.assertEqual(self.lauf(gut, self.seite("70 €").replace("123", "123 1234")), {})
        self.assertEqual(len(self.laut), 3)

    def test_ohne_direkt_kaufen_bleibt_gekennzeichnet(self):
        gut = mock.Mock(return_value={"variante": "PS4 Slim", "controller_anzahl": 2, "spiele_anzahl": 10,
                                      "gesamtwert": 154, "begruendung": ""})
        K.nachholen_merken("123", "https://x/123", "PS4 Slim", "PS4", "x", False)
        self.assertEqual(self.lauf(gut, self.seite("70 €")), {})
        self.assertIn("OHNE „Direkt kaufen“", self.laut[0])
        K.nachholen_merken("123", "https://x/123", "PS4 Slim", "PS4", "x", False)
        self.lauf(gut, self.seite("70 €", seit=f"{datetime.now():%d.%m.%Y}"))
        self.assertEqual(len(self.laut), 1)

    def test_wii(self):
        K.nachholen_merken("123", "https://x/123", "Nintendo Wii", "Wii", "Claude nicht erreichbar")
        self.assertEqual(len(self.lauf(mock.Mock(return_value=(None, "Claude-Fehler 529")), self.seite("70 €"))), 1)
        gut = mock.Mock(return_value=({"variante": "Wii", "wert": 134, "grund": None, "modell": "h + o"}, "3 Fotos"))
        self.assertEqual(self.lauf(gut, self.seite("70 €")), {})
        self.assertTrue(self.laut[0].startswith("🟢"))

    def test_aus_dem_protokoll(self):
        self.setze(K, "HERE", self.ordner)
        self.setze(K, "AUS_LOG_FERTIG", self.ordner + "/f")
        tag = f"{datetime.now():%d.%m.}"
        with open(self.ordner + "/log.txt", "w") as f:
            f.write(f"{tag} 10:00:00 Anzeige 11: kein Lead, Foto-Pruefung fehlgeschlagen: Your credit balance is\n"
                    f"{tag} 10:00:00 Anzeige 12: kein Lead, Foto-Pruefung fehlgeschlagen: Your credit balance is\n"
                    f"{tag} 10:00:00 Anzeige 13: kein Lead, keine PS4\n")
        with open(self.ordner + "/wii_live.log", "w") as f:
            f.write(f"{tag} 10:00 50 EUR Verkaufe Wii (Konsole) (Nr. 21) -> Titel passt nicht\n"
                    f"{tag} 10:00 50 EUR Wii defekt (Nr. 22) -> Titel passt nicht\n"
                    f"{tag} 10:00 50 EUR Wii (Nr. 23) -> Foto-Pruefung fehlgeschlagen: Claude-Fehler 400\n"
                    f"{tag} 10:00 50 EUR Verkaufe Wii (Nr. 24) -> ROT (VK 1)\n")
        with open(self.ordner + "/ankauf.log", "w") as f:
            f.write(f"{tag} 10:00 nachgeholt PS4 12 -> TOP\n{tag} 10:00 nachgeholt PS4 11 -> wieder ausgefallen\n")
        K.nachholen_aus_log()
        d = K.load_json(K.NACHHOLEN, {})
        self.assertEqual({k: (e["geraet"], e["titel"]) for k, e in d.items()},
                         {"11": ("PS4", ""), "21": ("Wii", "Verkaufe Wii (Konsole)"), "23": ("Wii", "Wii")})

    def test_junge_konten(self):
        self.setze(K, "HERE", self.ordner)
        self.setze(K, "JUNGE_KONTEN_FERTIG", self.ordner + "/f")
        jetzt = datetime.now()
        with open(self.ordner + "/wii_live.log", "w") as f:
            for nr, alter, wie in ((31, 20, "mit"), (32, 2, "mit"), (33, 20, "ohne")):
                f.write(f"{jetzt:%d.%m.} 10:00 50 EUR Wii (Nr. {nr}) -> Konto neu (seit "
                        f"{jetzt - timedelta(days=alter):%d.%m.%Y}, {wie} Sicher bezahlen)\n")
        K.junge_konten_aus_log()
        self.assertEqual(list(K.load_json(K.NACHHOLEN, {})), ["31"])

    def test_nicht_mehr_online_oder_zu_alt(self):
        ki = mock.Mock()
        K.nachholen_merken("123", "u", "PS4", "PS4", "x")
        self.assertEqual(self.lauf(ki, None), {})
        K.nachholen_merken("123", "u", "PS4", "PS4", "x")
        with K._warteschlange() as d:
            d["123"]["seit"] -= 49 * 3600
        self.assertEqual(self.lauf(ki, self.seite()), {})
        ki.assert_not_called()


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
