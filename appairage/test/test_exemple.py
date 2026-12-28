#!/usr/bin/env python3
"""L'exemple de Yoann, en entier, en simulation : un écran, deux Game Boy.

« Les 3 se connectent sur un réseau central. Je les vois depuis un panneau
admin. Je connecte l'écran à la Game Boy 1. Si j'éteins et que je rallume
n'importe quel appareil, les appairages restent les mêmes. Dans le panneau, je
vois toujours les 3 appareils quand ils sont allumés. À un moment je décide de
connecter la Game Boy 2 à l'écran. La Game Boy 1 perd sa connexion et c'est
maintenant la 2 qui est appairée par défaut à l'écran. »

Le central y est éteint et rallumé lui aussi. Sans pertes, puis avec 20 % de
paquets perdus sur chaque saut, pour plusieurs tirages.
"""
import unittest

from scene import Scene

TOUS = ("ecran", "gb1", "gb2")


class Exemple(unittest.TestCase):
    def tous_visibles(self, s):
        return all((p := s.panneau(c)) is not None and p["present"] for c in TOUS)

    def etabli(self, s, console):
        """L'écran relié à `console`, et le panneau qui le dit."""
        autre = "gb2" if console == "gb1" else "gb1"

        def bon():
            e, g, h = s.panneau("ecran"), s.panneau(console), s.panneau(autre)
            return (self.tous_visibles(s) and s["ecran"].lien is s[console]
                    and e["situation"] == "lie" and e["ordre"] is None
                    and e["console"] == s[console].identite.hex()
                    and e["via"] == s[console].identite.hex()
                    and g["relies"] == 1 and h["relies"] == 0
                    and g["ecrans"] == [s["ecran"].identite.hex()] and h["ecrans"] == [])
        s.jusqu_a(bon, quoi=f"écran relié à {console}, les trois visibles")
        self.assertEqual(s.paire(), console)

    def coupures(self, s, console):
        """Chaque appareil éteint puis rallumé, chacun à son tour : la paire reste."""
        ordres = s["ecran"].dernier_ordre
        for cle in TOUS:
            with self.subTest(eteint=cle, paire=console):
                s[cle].eteindre()
                s.jusqu_a(lambda: not s.panneau(cle)["present"], quoi=f"{cle} disparu")
                self.assertEqual(s.paire(), console)
                if cle == console:  # sans sa Game Boy, l'écran attend sur le central
                    s.jusqu_a(lambda: s.panneau("ecran")["situation"] == "attente"
                              and s.panneau("ecran")["via"] is None, quoi="écran en attente")
                    self.assertEqual(s.panneau("ecran")["console"], s[console].identite.hex())
                elif cle != "ecran":
                    s.passer(8)
                    self.assertIs(s["ecran"].lien, s[console])
                s[cle].allumer()
                self.etabli(s, console)
        with self.subTest(eteint="central", paire=console):
            s.eteindre_central()
            s.passer(20)
            self.assertIs(s["ecran"].lien, s[console], "les images continuent sans central")
            s["ecran"].eteindre()  # et la paire tient, même après une coupure
            s.passer(8)
            s["ecran"].allumer()
            s.jusqu_a(lambda: s["ecran"].lien is s[console], quoi="relié sans central")
            s.allumer_central()
            self.etabli(s, console)
        with self.subTest(eteint="tout", paire=console):
            for cle in TOUS:
                s[cle].eteindre()
            s.eteindre_central()
            s.passer(10)
            s.allumer_central()
            for cle in ("ecran", "gb2", "gb1"):  # l'écran d'abord, avant sa Game Boy
                s[cle].allumer()
                s.passer(7)
            self.etabli(s, console)
        self.assertEqual(s["ecran"].dernier_ordre, ordres, "aucun ordre n'a été nécessaire")

    def derouler(self, s):
        # Les trois se présentent au central.
        s.jusqu_a(lambda: self.tous_visibles(s), quoi="les trois visibles")
        e = s.panneau("ecran")
        self.assertEqual((e["situation"], e["console"], e["via"]), ("attente", None, None))
        # « Je connecte l'écran à la Game Boy 1. »
        s.choisir("ecran", "gb1")
        self.etabli(s, "gb1")
        self.coupures(s, "gb1")
        # « Je décide de connecter la Game Boy 2 à l'écran. »
        s.choisir("ecran", "gb2")
        self.etabli(s, "gb2")
        self.assertNotIn("ecran", s["gb1"].stations, "la Game Boy 1 a perdu sa connexion")
        self.coupures(s, "gb2")

    def test_sans_pertes(self):
        self.derouler(Scene())

    def test_avec_20_pour_cent_de_pertes(self):
        for graine in range(10):
            with self.subTest(graine=graine):
                self.derouler(Scene(perte=0.2, graine=graine))

    def test_les_noms_survivent(self):
        s = Scene()
        s.jusqu_a(lambda: self.tous_visibles(s))
        for cle, nom in zip(TOUS, ("Salon", "La rouge", "La bleue")):
            s.central.nommer(s[cle].identite, nom)
        s.redemarrer_central()
        self.assertEqual([s.panneau(c)["affiche"] for c in TOUS],
                         ["Salon", "La rouge", "La bleue"])
        self.assertFalse(any(s.panneau(c)["present"] for c in TOUS))
        s.jusqu_a(lambda: self.tous_visibles(s))


if __name__ == "__main__":
    unittest.main()
