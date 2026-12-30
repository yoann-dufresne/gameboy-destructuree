#!/usr/bin/env python3
"""Éprouve tools/banc.py sans carte.

    python3 tools/test_banc.py

Ce qu'on vérifie :
  - les seaux de l'histogramme sont ceux de firmware/commun/banc.h ;
  - chaque champ que l'outil lit existe bien dans les lignes qu'impriment les
    firmwares, y compris celui du sniffer : un champ renommé d'un côté seulement
    ferait un verdict faux sans bruit ;
  - les enregistrements fabriqués donnent le verdict attendu : les scénarios
    « bon » sont tenus, chaque défaut des scénarios « mauvais » est vu ;
  - les compteurs cumulés survivent à une remise à zéro.
"""
import io
import os
import re
import contextlib
import queue
import random
import sys
import tempfile
import unittest
import unittest.mock

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ICI)
import banc  # noqa: E402

FIRMWARE = os.path.join(ICI, "..", "firmware")
SNIFFER = os.path.join(ICI, "..", "..", "capture", "firmware", "sniffer", "src", "net", "reseau.cpp")


def source(*chemin):
    with open(os.path.join(*chemin), encoding="utf-8") as f:
        return f.read()


def champs(texte):
    """Les noms de champs écrits par les printf d'un fichier : « cle=% » et « cle:% »."""
    return set(re.findall(r"(\w+)[=:]%", texte)) | set(re.findall(r'"(rtt)"', texte))


class Bornes(unittest.TestCase):
    def test_identiques_a_banc_h(self):
        h = source(FIRMWARE, "commun", "banc.h")
        bloc = re.search(r"BANC_BORNES_US\[[^\]]*\]\s*=\s*\{([^}]*)\}", h).group(1)
        bornes = [int(x) for x in re.findall(r"\d+", bloc)]
        self.assertEqual(bornes, banc.BORNES_US)


class Champs(unittest.TestCase):
    LUS = {
        ("radio", "point_acces.cpp"): {"canal", "sta", "emis", "echecs", "recus", "perdus", "acc",
                                       "retards", "copies", "abandons", "redemandes", "faux",
                                       "duree_ms", "rafale", "rtt", "num", "ct", "eco",
                                       "completes", "incompletes", "trous50", "envoyes",
                                       "gigue_us"},
        ("radio", "client.cpp"): {"num", "ct", "eco", "recus", "perdus", "completes",
                                  "incompletes", "trous50", "envoyes", "acc", "gigue_us", "rtt"},
        ("radio", "faux_ecran.cpp"): {"num", "completes", "incompletes", "trous50", "gel_ms",
                                      "gel_max_ms", "reco"},
        ("radio", "fausse_gb.cpp"): {"id", "canal", "canal_ap", "ecrans", "tranches_perdues",
                                     "hors_budget", "emission_max_us", "echecs", "central",
                                     "canal_central", "itinerance", "lien", "relie", "joint",
                                     "conflit", "canal_sta", "essais", "bloque_max_us",
                                     "presences", "accueils", "rtt", "rssi", "bssid"},
        ("radio", "ecran_paires.cpp"): {"id", "console", "ordre", "completes", "incompletes",
                                        "trous50", "gel_ms", "gel_max_ms", "changements",
                                        "abandons", "chg_ordre", "chg_flash_ms", "chg_lien_ms",
                                        "chg_ip_ms", "chg_image_ms", "chg_noir_ms"},
        ("bus", "maitre.cpp"): {"cycles", "ok", "ecr", "lec", "crc", "seq", "refus", "feux"},
        ("bus", "esclave.cpp"): {"recus", "refus", "incoherents"},
    }

    def test_firmwares_du_banc(self):
        for chemin, lus in self.LUS.items():
            with self.subTest(fichier=chemin[1]):
                manquants = lus - champs(source(FIRMWARE, *chemin))
                self.assertFalse(manquants, f"{chemin[1]} n'imprime pas {sorted(manquants)}")

    def test_enregistrements_fabriques(self):
        """Les lignes fabriquées pour R4 ont les champs des firmwares, dans leur ordre."""
        for scenario, role, fichier in (("r4-allume", "fausse_gb", "fausse_gb.cpp"),
                                        ("r4-allume", "faux_ecran", "faux_ecran.cpp"),
                                        ("r4-paires", "ecran_paires", "ecran_paires.cpp")):
            with self.subTest(role=role):
                fonction, genre = banc.SCENARIOS[scenario]
                ligne = next(l for l in fonction(5, genre, random.Random(1)) if f"role={role} " in l)
                fabriques = re.findall(r"(\w+)=", ligne)
                texte = source(FIRMWARE, "radio", fichier)
                debut = texte.index(f'"BNC role={role} res=image t=')
                bloc = texte[debut:texte.index(";", debut)]
                bloc = "".join(re.findall(r'"([^"]*)"', bloc))
                imprimes = re.findall(r"(\w+)=", bloc)
                self.assertEqual([x for x in fabriques if x != "rtt"], imprimes)

    def test_sniffer(self):
        lus = {"tranches_perdues", "perdues", "douteuses", "echecs", "emission_max_us",
               "ecrans", "refuses", "rtt_n", "rtt_moy_us", "rtt_max_us", "ip"}
        texte = source(SNIFFER)
        manquants = (lus - {"ip"}) - champs(texte)
        self.assertFalse(manquants, f"le sniffer n'imprime pas {sorted(manquants)}")
        self.assertIn("ip=%s", texte)


class Fabriques:
    """De quoi lire les enregistrements fabriqués."""

    def enregistrement(self, scenario, duree=600):
        fonction, mauvais = banc.SCENARIOS[scenario]
        lignes = []
        for brut in fonction(duree, mauvais, random.Random(3)):
            t, port, texte = brut.split(" ", 2)
            lignes.append((float(t), port, banc.lire_ligne(texte)))
        return banc.Enregistrement(lignes)

    def resultats(self, scenario):
        with contextlib.redirect_stdout(io.StringIO()):
            return dict(banc.analyser(self.enregistrement(scenario)))

    @staticmethod
    def echecs(resultats):
        return [texte for v in resultats for s, texte in v.constats if s == "❌"]


class Verdicts(Fabriques, unittest.TestCase):
    def test_bons_scenarios_tenus(self):
        for sc, test in (("r1-bon", "R1"), ("r2-bon", "R2"), ("r3-bon", "R3"), ("r4-sans", "R4"),
                         ("r4-allume", "R4"), ("r4-coupure", "R4"), ("r4-paires", "R4")):
            with self.subTest(scenario=sc):
                (nom, res), = self.resultats(sc).items()
                self.assertTrue(nom.startswith(test))
                self.assertEqual(self.echecs(res), [])
                self.assertEqual(banc.conclusion(res), "TENU")

    def test_r1_mauvais(self):
        (res,) = self.resultats("r1-mauvais").values()
        echecs = " | ".join(self.echecs(res))
        for attendu in ("images perdues", "gels", "blocs perdus", "copies de 1 Mo"):
            self.assertIn(attendu, echecs)
        manettes = res[2]
        self.assertFalse(manettes.tenu, "l'aller-retour lent des manettes n'est pas vu")

    def test_r2_mauvais(self):
        (res,) = self.resultats("r2-mauvais").values()
        echecs = " | ".join(self.echecs(res))
        for attendu in ("tranches perdues", "émettre une tranche", "images perdues"):
            self.assertIn(attendu, echecs)

    def test_r3_mauvais(self):
        (res,) = self.resultats("r3-mauvais").values()
        echecs = self.echecs(res)
        self.assertEqual(len(echecs), 1)
        self.assertIn("son", echecs[0])


class R4(Fabriques, unittest.TestCase):
    """Chaque cas est reconnu à ses seules lignes, et chaque défaut est vu."""

    def res(self, scenario, duree=600):
        with contextlib.redirect_stdout(io.StringIO()):
            return banc.verdict_r4(self.enregistrement(scenario, duree))

    def comparer(self, *scenarios, duree=600):
        with tempfile.TemporaryDirectory() as d:
            chemins = []
            for sc in scenarios:
                fonction, genre = banc.SCENARIOS[sc]
                chemins.append(os.path.join(d, sc + ".log"))
                with open(chemins[-1], "w", encoding="utf-8") as f:
                    f.write("\n".join(fonction(duree, genre, random.Random(3))) + "\n")
            sortie = io.StringIO()
            with contextlib.redirect_stdout(sortie):
                code = banc.main(["comparer", *chemins])
            return code, sortie.getvalue()

    def test_cas_reconnus(self):
        for sc, cas, recherche, autre in (
                ("r4-sans", "sans", 0, False), ("r4-allume", "allume", 1, False),
                ("r4-coupure", "coupure", 1, False), ("r4-balayage", "coupure", 2, False),
                ("r4-canal", "allume", 1, True), ("r4-jamais", "jamais", 1, False)):
            with self.subTest(scenario=sc):
                c = self.res(sc)[0].chiffres["cas"]
                self.assertEqual((c["cas"], c["recherche"], c["autre_canal"]),
                                 (cas, recherche, autre))

    def test_gels_pendant_l_absence(self):
        res = self.res("r4-coupure-gels")
        self.assertEqual(banc.conclusion(res), "NON TENU")
        self.assertIn("gels de plus de 50 ms : 40", " | ".join(self.echecs(res)))
        texte = " | ".join(t for v in res for _, t in v.constats)
        self.assertIn("40 pendant que le central était absent, 0 pendant qu'il était joint", texte)

    def test_cas_pas_eprouves(self):
        for sc in ("r4-jamais", "r4-muet"):
            with self.subTest(scenario=sc):
                self.assertEqual(banc.conclusion(self.res(sc)), "NON CONCLUANT")

    def test_canal_suivi(self):
        fonction, genre = banc.SCENARIOS["r4-canal"]
        lignes = [(float(x.split(" ", 2)[0]), "p",
                   banc.lire_ligne(x.replace("canal_ap=11", "canal_ap=1")))
                  for x in fonction(300, genre, random.Random(3))]
        with contextlib.redirect_stdout(io.StringIO()):
            res = banc.verdict_r4(banc.Enregistrement(lignes))
        self.assertIn("passé seul du canal 11 au 1", " | ".join(self.echecs(res)))

    def test_paires(self):
        v = self.res("r4-paires")[-1]
        self.assertEqual(v.chiffres["changements"], 28)
        self.assertLess(v.chiffres["noir_max_ms"], banc.CHANGEMENT_BON_MS)
        echecs = " | ".join(self.echecs(self.res("r4-paires-mauvais")))
        self.assertIn("sans image pendant", echecs)
        self.assertIn("pas abouti : 6", echecs)

    def test_comparer(self):
        code, texte = self.comparer("r4-sans", "r4-allume", "r4-coupure", "r4-balayage", "r4-canal")
        self.assertEqual(code, 0, texte)
        self.assertIn("première partie : TENU", texte)
        code, texte = self.comparer("r4-sans", "r4-allume", "r4-coupure-gels")
        self.assertEqual(code, 1)
        self.assertIn("première partie : NON TENU", texte)

    def test_comparer_sans_tout_ce_qu_il_faut(self):
        for scenarios in (("r4-allume", "r4-coupure"), ("r4-sans", "r4-allume"),
                          ("r4-sans", "r4-allume", "r4-jamais"),
                          ("r4-reference-gels", "r4-allume", "r4-coupure"),
                          ("r4-sans", "r4-muet", "r4-coupure")):
            with self.subTest(scenarios=scenarios):
                code, texte = self.comparer(*scenarios)
                self.assertEqual(code, 1)
                self.assertIn("NON CONCLUANT", texte)

    def test_comparer_r1_inchange(self):
        code, texte = self.comparer("r1-bon", "r1-mauvais", duree=60)
        self.assertEqual(code, 0)
        self.assertIn("R1 tenu", texte)


class CommandeGb(unittest.TestCase):
    def test_chercher(self):
        class Carte:
            def __init__(self):
                self.file, self.ecrits = queue.Queue(), []

            def ecrire(self, texte):
                self.ecrits.append(texte)
                for l in ("BNC role=fausse_gb res=image t=5 id=1234567890123456",
                          "BNC role=fausse_gb res=image evenement=central_trouve canal_central=6 "
                          "rssi=-48 bssid=02:11:22:33:44:55", "  reglages gardes, redemarrage"):
                    self.file.put((0.0, "p", l))

            def fermer(self):
                pass
        carte = Carte()
        qui = {"p": banc.lire_ligne("BNC role=fausse_gb res=image id=1234567890123456")}
        sortie = io.StringIO()
        with unittest.mock.patch.object(banc, "identifier", return_value=(qui, {"p": carte})), \
                contextlib.redirect_stdout(sortie):
            self.assertEqual(banc.main(["gb", "chercher", "--port", "p"]), 0)
        self.assertEqual(carte.ecrits, ["chercher"])
        self.assertIn("fausse_gb image 3456", sortie.getvalue())
        self.assertIn("canal 6, -48 dBm, adresse 02:11:22:33:44:55", sortie.getvalue())
        self.assertIn("redemarrage", sortie.getvalue())


class Calculs(unittest.TestCase):
    def test_cumul_apres_remise_a_zero(self):
        serie = [(0, {"n": 0}), (1, {"n": 10}), (2, {"n": 25}), (3, {"n": 4}), (4, {"n": 9})]
        self.assertEqual(banc.cumul(serie, "n"), 25 + 9)

    def test_centile(self):
        h = [0] * 25
        h[3] = 90   # ≤ 2 ms
        h[9] = 10   # ≤ 10 ms
        self.assertEqual(banc.centile(h, 0.5), 2.0)
        self.assertEqual(banc.centile(h, 0.99), 10.0)
        self.assertIsNone(banc.centile([0] * 25, 0.5))

    def test_lecture_d_une_ligne(self):
        d = banc.lire_ligne("bruit BNC role=bus_maitre t=5 cycles=50 son=ok:49,ecr:1,lec:0 "
                            "rtt=3:2,24:1")
        self.assertEqual(d["son"], {"ok": 49, "ecr": 1, "lec": 0})
        self.assertEqual(d["rtt"][3], 2)
        self.assertEqual(d["rtt"][24], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
