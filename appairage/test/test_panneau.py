#!/usr/bin/env python3
"""Le central en marche, comme le navigateur le voit : de vraies prises UDP sur
la boucle locale, la page et ses requêtes HTTP, et les appareils simulés. Le
temps de la simulation y va cinq fois plus vite."""
import http.client
import json
import pathlib
import tempfile
import time
import unittest

from scene import RACINE  # noqa: F401  (pose les chemins)
import serveur  # noqa: E402
import simuler  # noqa: E402


class Page(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lancer()

    def lancer(self):
        self.banc = simuler.Banc(self.tmp.name, vitesse=5.0, web_port=0,
                                 afficher=lambda texte: None)
        self.banc.demarrer()

    def tearDown(self):
        self.banc.fermer()
        self.tmp.cleanup()

    def requete(self, methode, chemin, corps=None, entetes=None):
        c = http.client.HTTPConnection("127.0.0.1", self.banc.panneau.port_web, timeout=10)
        h = {"Content-Type": "application/json"} if methode == "POST" else {}
        h.update(entetes or {})
        c.request(methode, chemin, corps, h)
        r = c.getresponse()
        d = r.read()
        c.close()
        return r.status, d

    def etat(self):
        code, d = self.requete("GET", "/api/etat")
        self.assertEqual(code, 200)
        return json.loads(d)

    def poster(self, chemin, attendu=200, **corps):
        code, d = self.requete("POST", chemin, json.dumps(corps))
        self.assertEqual(code, attendu, d)
        return json.loads(d)

    def jusqu_a(self, condition, limite=20.0):
        fin = time.monotonic() + limite
        while time.monotonic() < fin:
            e = self.etat()
            try:
                if condition(e):
                    return e
            except (KeyError, IndexError, StopIteration, TypeError):
                pass
            time.sleep(0.05)
        self.fail(f"toujours pas : {json.dumps(e, ensure_ascii=False)}")

    def allumer(self, cle, oui):
        self.poster("/api/simulation", action="allumer", cle=cle, oui=oui)

    def les_trois(self, e):
        v = e["vue"]
        return (len(v["ecrans"]), len(v["consoles"])) == (1, 2) and all(
            a["present"] for a in v["ecrans"] + v["consoles"])

    def lie(self, console):
        def bon(e):
            x = e["vue"]["ecrans"][0]
            return (self.les_trois(e) and x["situation"] == "lie" and x["ordre"] is None
                    and x["console"] == console)
        return self.jusqu_a(bon)

    def test_l_exemple_par_la_page(self):
        e = self.jusqu_a(lambda e: self.les_trois(e) and e["vue"]["ecrans"][0]["paire_connue"])
        ecran = e["vue"]["ecrans"][0]["id"]
        gb = {c["court"]: c["id"] for c in e["vue"]["consoles"]}
        gb1, gb2 = gb["1A2B"], gb["3C4D"]
        self.poster("/api/nom", id=gb1, nom="La rouge")

        self.poster("/api/choix", ecran=ecran, console=gb1)
        self.lie(gb1)
        for cle in ("ecran", "gb1", "gb2"):
            self.allumer(cle, False)
            self.jusqu_a(lambda e: not all(
                a["present"] for a in e["vue"]["ecrans"] + e["vue"]["consoles"]))
            self.allumer(cle, True)
            self.lie(gb1)

        # Le central s'éteint : rien à montrer, et rien à lui demander.
        self.allumer("central", False)
        self.assertIsNone(self.etat()["vue"])
        self.poster("/api/choix", 503, ecran=ecran, console=gb2)
        self.allumer("central", True)
        e = self.lie(gb1)
        self.assertIn("La rouge", [c["affiche"] for c in e["vue"]["consoles"]])

        self.poster("/api/choix", ecran=ecran, console=gb2)
        e = self.lie(gb2)
        relies = {c["id"]: c["ecrans"] for c in e["vue"]["consoles"]}
        self.assertEqual(relies, {gb1: [], gb2: [ecran]})

        # Ordre en attente : visible, et gardé quand le central redémarre.
        self.allumer("ecran", False)
        self.jusqu_a(lambda e: not e["vue"]["ecrans"][0]["present"])
        self.poster("/api/choix", ecran=ecran, console=gb1)
        self.allumer("central", False)
        self.allumer("central", True)
        self.assertEqual(self.etat()["vue"]["ecrans"][0]["ordre"]["console"], gb1)
        self.allumer("ecran", True)
        self.lie(gb1)

        # Tout le programme relancé : noms et paires sont toujours là.
        self.banc.fermer()
        self.lancer()
        e = self.lie(gb1)
        self.assertIn("La rouge", [c["affiche"] for c in e["vue"]["consoles"]])

        self.allumer("ecran", False)
        self.jusqu_a(lambda e: not e["vue"]["ecrans"][0]["present"])
        self.poster("/api/choix", ecran=ecran, console=gb2)
        self.poster("/api/annuler", ecran=ecran)
        self.assertIsNone(self.etat()["vue"]["ecrans"][0]["ordre"])
        self.poster("/api/retirer", id=ecran)
        self.assertEqual(self.etat()["vue"]["ecrans"], [])

    def test_page_et_refus(self):
        code, d = self.requete("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn("le central", d.decode("utf-8"))
        self.assertEqual(self.requete("GET", "/../central.py")[0], 404)
        self.poster("/api/choix", 409, ecran="11" * 8, console=None)
        self.poster("/api/choix", 400, ecran="xx", console=None)
        self.poster("/api/nom", 400, id="11" * 8, nom=4)
        self.poster("/api/simulation", 400, action="allumer", cle="inconnu", oui=True)
        self.poster("/api/rien", 404)
        for corps in ("[1]", "{", "[" * 3000):
            self.assertEqual(self.requete("POST", "/api/annuler", corps)[0], 400)

    def test_un_autre_site_ne_peut_rien(self):
        for entetes in ({"Content-Type": "text/plain"},
                        {"Origin": "http://ailleurs.example"},
                        {"Host": "ailleurs.example"}):
            with self.subTest(entetes):
                code, _ = self.requete("POST", "/api/simulation",
                                       '{"action":"perte","taux":0.5}', entetes)
                self.assertEqual(code, 403)
        self.assertEqual(self.requete("GET", "/api/etat",
                                      entetes={"Host": "ailleurs.example"})[0], 403)
        self.assertEqual(self.etat()["simulation"]["perte"], 0.0)

    def test_port_pris(self):
        with self.assertRaises(OSError):
            serveur.Panneau(pathlib.Path(self.tmp.name) / "x.json",
                            udp=("127.0.0.1", self.banc.panneau.port_udp),
                            web=("127.0.0.1", 0))
        self.assertFalse((pathlib.Path(self.tmp.name) / "x.json").exists())

    def test_memoire_abimee_mise_de_cote(self):
        self.banc.fermer()
        chemin = pathlib.Path(self.tmp.name) / "central.json"
        chemin.write_text("{ abîmé", encoding="utf-8")
        self.lancer()
        cotes = [p for p in chemin.parent.iterdir() if ".abime-" in p.name]
        self.assertEqual([p.read_text(encoding="utf-8") for p in cotes], ["{ abîmé"])
        self.assertTrue(any("illisible" in j["texte"] for j in self.etat()["journal"]))


if __name__ == "__main__":
    unittest.main()
