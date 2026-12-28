#!/usr/bin/env python3
"""Le central, cas par cas : ordres en attente, redémarrages, pannes de
reseau.md §8.6, les 4 places d'une Game Boy, et ses paquets un à un."""
import json
import pathlib
import tempfile
import unittest

from scene import Scene, appareils, pai1, registre
import stockage  # noqa: E402  (le chemin est posé par scene)

CENTRAL = bytes.fromhex("C0C1C2C3C4C5C6C7")
GB1 = appareils.identite_console(1)
GB2 = appareils.identite_console(2)
ECRAN = appareils.identite_ecran(1)


def pose(perte=0.0, **qui):
    """Une scène où tout le monde s'est présenté."""
    s = Scene(perte=perte, **qui)
    s.jusqu_a(lambda: all((p := s.panneau(c)) is not None and p["present"]
                          and p.get("paire_connue", True) for c in s.monde.appareils),
              quoi="tous visibles")
    return s


def lie(s, console, ecran="ecran"):
    s.jusqu_a(lambda: s[ecran].lien is s[console] and s.panneau(ecran)["situation"] == "lie"
              and s.panneau(ecran)["ordre"] is None, quoi=f"{ecran} lié à {console}")


class OrdreEnAttente(unittest.TestCase):
    def setUp(self):
        self.s = pose()
        self.s.choisir("ecran", "gb1")
        lie(self.s, "gb1")
        self.s["ecran"].eteindre()
        self.s.passer(8)

    def test_visible_puis_applique_au_retour(self):
        s = self.s
        s.choisir("ecran", "gb2")
        o = s.panneau("ecran")["ordre"]
        self.assertEqual((o["numero"], o["console"], o["envoye"]), (2, GB2.hex(), False))
        self.assertEqual(s.panneau("ecran")["console"], GB1.hex(), "l'écran fait foi")
        s.passer(30)
        self.assertFalse(s.panneau("ecran")["ordre"]["envoye"], "rien ne part vers un éteint")
        s["ecran"].allumer()
        lie(s, "gb2")
        self.assertEqual(s["ecran"].dernier_ordre, 2)

    def test_survit_au_redemarrage(self):
        s = self.s
        s.choisir("ecran", "gb2")
        s.redemarrer_central()
        self.assertEqual(s.panneau("ecran")["ordre"]["console"], GB2.hex())
        s["ecran"].allumer()
        lie(s, "gb2")

    def test_annule(self):
        s = self.s
        s.choisir("ecran", "gb2")
        s.annuler("ecran")
        self.assertIsNone(s.panneau("ecran")["ordre"])
        s.redemarrer_central()
        s["ecran"].allumer()
        lie(s, "gb1")
        s.passer(15)
        self.assertEqual((s.paire(), s["ecran"].dernier_ordre), ("gb1", 1))

    def test_revenir_en_arriere_avant_tout_envoi_efface_l_ordre(self):
        s = self.s
        s.choisir("ecran", "gb2")
        s.choisir("ecran", "gb1")
        self.assertIsNone(s.panneau("ecran")["ordre"])

    def test_oublier(self):
        s = self.s
        s.choisir("ecran", None)
        self.assertIsNone(s.panneau("ecran")["ordre"]["console"])
        s["ecran"].allumer()
        s.jusqu_a(lambda: s["ecran"].console == pai1.PERSONNE
                  and s.panneau("ecran")["ordre"] is None
                  and s.panneau("ecran")["situation"] == "attente", quoi="paire oubliée")
        self.assertIsNone(s.panneau("ecran")["console"])
        s.passer(15)
        self.assertEqual(s["ecran"].lien, appareils.CENTRAL)


class ConfirmationJamaisRecue(unittest.TestCase):
    """L'écran a appliqué l'ordre et s'est tu avant qu'on le sache : revenir à la
    paire que le panneau affiche encore demande un vrai ordre."""

    def setUp(self):
        s = self.s = pose()
        s.choisir("ecran", "gb1")
        lie(s, "gb1")
        s.choisir("ecran", "gb2")  # l'ordre 2 part
        recevoir = s.central.recevoir
        s.central.recevoir = lambda d, a, t: []  # plus rien n'arrive au central
        s.jusqu_a(lambda: s.paire() == "gb2", quoi="ordre appliqué")
        s["ecran"].eteindre()
        s.central.recevoir = recevoir
        s.passer(8)
        self.assertEqual(s.panneau("ecran")["console"], GB1.hex(), "le central ne sait pas")

    def revenir(self):
        self.assertEqual(self.s.panneau("ecran")["ordre"]["console"], GB1.hex())
        self.s["ecran"].allumer()
        lie(self.s, "gb1")

    def test_par_aucune_puis_l_ancienne(self):
        self.s.choisir("ecran", None)
        self.s.choisir("ecran", "gb1")
        self.revenir()

    def test_directement(self):
        self.s.choisir("ecran", "gb1")
        self.revenir()

    def test_apres_un_redemarrage(self):
        self.s.redemarrer_central()
        self.s.choisir("ecran", "gb1")
        self.revenir()


class Pannes(unittest.TestCase):
    def test_game_boy_qui_n_atteint_pas_le_central(self):
        s = pose()
        s.choisir("ecran", "gb1")
        lie(s, "gb1")
        s.monde.couper("gb1", "central")
        s.jusqu_a(lambda: not s.panneau("ecran")["present"], quoi="écran disparu du panneau")
        self.assertIs(s["ecran"].lien, s["gb1"], "les images continuent")
        s.choisir("ecran", "gb2")
        s.passer(20)
        self.assertIsNotNone(s.panneau("ecran")["ordre"])
        self.assertEqual(s.paire(), "gb1")
        s["gb1"].eteindre()  # reseau.md §8.6 : il ira sur le central
        lie(s, "gb2")

    def test_nouvelle_game_boy_eteinte(self):
        s = pose()
        s["gb2"].eteindre()
        s.choisir("ecran", "gb2")  # connue du central, mais éteinte
        s.jusqu_a(lambda: s.paire() == "gb2" and s.panneau("ecran")["ordre"] is None
                  and s.panneau("ecran")["situation"] == "attente", quoi="paire changée")
        s["gb2"].allumer()
        lie(s, "gb2")

    def test_ecran_hors_de_portee_de_sa_game_boy(self):
        s = pose()
        s.choisir("ecran", "gb1")
        lie(s, "gb1")
        s.monde.couper("ecran", "gb1")
        s.jusqu_a(lambda: s["ecran"].lien == appareils.CENTRAL
                  and s.panneau("ecran")["situation"] == "attente", quoi="repli sur le central")
        s.monde.couper("ecran", "gb1", False)
        lie(s, "gb1")

    def test_reseau_du_central_coupe(self):
        s = pose()
        s.choisir("ecran", "gb1")
        lie(s, "gb1")
        s.monde.reseau_central = False
        s.jusqu_a(lambda: not s.panneau("gb1")["present"])
        s.passer(20)
        self.assertIs(s["ecran"].lien, s["gb1"])
        s.monde.reseau_central = True
        lie(s, "gb1")

    def test_confirmations_toutes_perdues(self):
        """L'ETAT qui suit vaut confirmation (§8.3)."""
        s = pose()
        recevoir = s.central.recevoir
        s.central.recevoir = lambda d, a, t: (
            [] if isinstance(pai1.lire(d).charge, pai1.Confirmation) else recevoir(d, a, t))
        s.choisir("ecran", "gb1")
        lie(s, "gb1")

    def test_ordres_perdus_puis_repetes(self):
        s = pose()
        s.monde.couper("ecran", "central")
        s.choisir("ecran", "gb1")
        s.passer(3)
        self.assertEqual(s.paire(), None)
        s.monde.couper("ecran", "central", False)
        lie(s, "gb1")

    def test_echec_d_ecriture_en_flash(self):
        s = pose()
        s["ecran"].flash_defaillante = True
        s.choisir("ecran", "gb1")
        s.jusqu_a(lambda: s.panneau("ecran")["ordre"] is None)
        self.assertIn("écrire", s.panneau("ecran")["probleme"])
        self.assertIsNone(s.paire())
        s["ecran"].flash_defaillante = False
        s.choisir("ecran", "gb1")
        lie(s, "gb1")
        self.assertEqual(s.panneau("ecran")["probleme"], "")

    def test_ordre_depasse_par_un_autre_central(self):
        """Un ordre en attente que l'écran a dépassé ne défait rien."""
        s = pose()
        s["ecran"].eteindre()
        s.passer(8)
        s.choisir("ecran", "gb1")
        s["ecran"].console, s["ecran"].dernier_ordre = GB2, 9  # par le Raspberry Pi, disons
        s["ecran"].allumer()
        s.jusqu_a(lambda: s.panneau("ecran")["ordre"] is None)
        self.assertIn("périmé", s.panneau("ecran")["probleme"])
        lie(s, "gb2")
        self.assertEqual(s["ecran"].dernier_ordre, 9)
        s.choisir("ecran", "gb1")  # le suivant part du numéro de l'écran
        lie(s, "gb1")
        self.assertEqual(s["ecran"].dernier_ordre, 10)

    def test_vieille_sauvegarde_du_central(self):
        s = pose()
        s.choisir("ecran", "gb1")
        lie(s, "gb1")
        vieille = s.disque
        s.choisir("ecran", "gb2")
        lie(s, "gb2")
        s.eteindre_central()
        s.disque = vieille
        s.allumer_central()
        lie(s, "gb2")
        s.passer(20)
        self.assertEqual(s.paire(), "gb2")
        self.assertEqual(s.panneau("ecran")["console"], GB2.hex(), "l'écran fait foi")

    def test_nouveau_choix_avant_confirmation(self):
        """Le deuxième ordre porte un numéro plus grand, même si le premier n'est
        jamais revenu."""
        s = pose()
        s.monde.couper("ecran", "central")
        s.choisir("ecran", "gb1")
        s.choisir("ecran", "gb2")
        self.assertEqual(s.panneau("ecran")["ordre"]["numero"], 2)
        s.monde.couper("ecran", "central", False)
        lie(s, "gb2")


class Places(unittest.TestCase):
    """Une Game Boy n'a que 4 places."""

    def setUp(self):
        self.s = pose(ecrans=5)
        self.ecrans = ["ecran", "ecran2", "ecran3", "ecran4"]
        for e in self.ecrans:
            self.s.choisir(e, "gb1")
        for e in self.ecrans:
            lie(self.s, "gb1", e)

    def test_le_cinquieme_est_refuse(self):
        s = self.s
        self.assertIn("4 écrans", s.panneau("ecran5")["refus"][GB1.hex()])
        with self.assertRaisesRegex(registre.Refus, "4 écrans"):
            s.choisir("ecran5", "gb1")
        self.assertIsNone(s.panneau("ecran5")["ordre"])
        s.choisir("ecran5", "gb2")
        lie(s, "gb2", "ecran5")

    def test_les_eteints_comptent(self):
        s = self.s
        for e in self.ecrans:
            s[e].eteindre()
        s.passer(8)
        with self.assertRaises(registre.Refus):
            s.choisir("ecran5", "gb1")

    def test_la_place_se_libere_a_la_confirmation(self):
        s = self.s
        s["ecran"].eteindre()
        s.passer(8)
        s.choisir("ecran", "gb2")
        with self.assertRaises(registre.Refus):
            s.choisir("ecran5", "gb1")
        s.annuler("ecran")
        s.choisir("ecran", "gb2")
        s["ecran"].allumer()
        lie(s, "gb2")
        s.choisir("ecran5", "gb1")
        lie(s, "gb1", "ecran5")

    def test_les_ordres_en_attente_comptent(self):
        s = self.s
        for e in ("ecran", "ecran2", "ecran3"):
            s.choisir(e, "gb2")
            lie(s, "gb2", e)
        s["ecran"].eteindre()
        s.passer(8)
        s.choisir("ecran", "gb1")  # 1 relié + 1 attendu
        self.assertEqual(len(s.panneau("gb1")["ecrans"]), 2)

    def test_retirer_un_ecran_disparu_libere_sa_place(self):
        s = self.s
        with self.assertRaisesRegex(registre.Refus, "allumé"):
            s.central.retirer(s["ecran"].identite, s.monde.t)
        s["ecran"].eteindre()
        s.passer(8)
        s.central.retirer(s["ecran"].identite, s.monde.t)
        self.assertIsNone(s.panneau("ecran"))
        s.choisir("ecran5", "gb1")
        lie(s, "gb1", "ecran5")

    def test_la_game_boy_refuse_elle_aussi(self):
        """Un écran que le central ne connaît pas encore : la Game Boy le refuse,
        il attend sur le central."""
        s = self.s
        s["ecran5"].eteindre()
        s["ecran5"].console = GB1
        s["ecran5"].allumer()
        s.passer(30)
        self.assertEqual(len(s["gb1"].stations), 4)
        self.assertIsNot(s["ecran5"].lien, s["gb1"])
        self.assertEqual(s.panneau("ecran5")["situation"], "attente")


class Paquets(unittest.TestCase):
    """La logique seule, un message à la fois."""

    def setUp(self):
        self.r = registre.Registre(identite=CENTRAL)

    def dire(self, charge, qui, t, relais=pai1.PERSONNE, adresse="a"):
        return [(pai1.lire(d), a) for d, a in
                self.r.recevoir(pai1.ecrire(charge, qui, relais=relais), adresse, t)]

    def presenter(self, t=0.0, relais=pai1.PERSONNE):
        self.dire(pai1.Presence(pai1.IMAGE, pai1.CONSOLE, 11, 4, "v"), GB1, t)
        self.dire(pai1.Presence(pai1.IMAGE, pai1.PERIPHERIQUE), ECRAN, t, relais)

    def test_accueil_en_direct_seulement(self):
        presence = pai1.Presence(pai1.IMAGE, pai1.PERIPHERIQUE)
        [(m, adresse)] = self.dire(presence, ECRAN, 0, adresse="chez lui")
        self.assertEqual((m.emetteur, m.destinataire, m.charge, adresse),
                         (CENTRAL, ECRAN, pai1.Accueil(pai1.CENTRAL_JOINT), "chez lui"))
        self.assertEqual(self.dire(presence, ECRAN, 1, relais=GB1), [])

    def test_ignore_ce_qui_descend_et_le_bruit(self):
        for d in (b"", b"PAI1", b"\0" * 56,
                  pai1.ecrire(pai1.Accueil(1), GB1, ECRAN),
                  pai1.ecrire(pai1.Ordre(1, pai1.APPAIRER, GB1), GB2, ECRAN),
                  pai1.ecrire(pai1.Etat(), CENTRAL)):
            self.assertEqual(self.r.recevoir(d, "a", 0), [])
        self.assertEqual(self.r.appareils, {})

    def test_ordre_repete_chaque_seconde_par_le_relais(self):
        self.presenter(relais=GB1)
        self.dire(pai1.Etat(dernier_ordre=6, phase=pai1.SANS_PAIRE), ECRAN, 0, GB1, "gb1")
        envois = self.r.choisir(ECRAN, GB1, 0.5)
        self.assertEqual([(pai1.lire(d).charge, pai1.lire(d).destinataire, a)
                          for d, a in envois],
                         [(pai1.Ordre(7, pai1.APPAIRER, GB1), ECRAN, "gb1")])
        self.assertEqual(self.r.tic(1.4), [])
        self.assertEqual(self.r.tic(1.5), envois)
        self.assertEqual(self.r.tic(2.5), envois)
        # Une confirmation d'un autre numéro, en retard, ne dit rien de celui-ci.
        self.dire(pai1.Confirmation(6, pai1.PERIME, GB2), ECRAN, 2.6, GB1, "gb1")
        self.assertIsNotNone(self.r.appareils[ECRAN].ordre)
        self.dire(pai1.Confirmation(7, pai1.APPLIQUE, GB1), ECRAN, 2.7, GB1, "gb1")
        self.assertIsNone(self.r.appareils[ECRAN].ordre)
        self.assertEqual(self.r.tic(3.5), [])

    def test_pas_d_ordre_avant_de_connaitre_son_numero(self):
        self.presenter()
        with self.assertRaisesRegex(registre.Refus, "réessaie"):
            self.r.choisir(ECRAN, GB1, 0)

    def test_eteint_apres_5_s_de_silence(self):
        self.presenter(t=10)
        self.r.tic(15)
        self.assertTrue(self.r.vue(15)["ecrans"][0]["present"])
        self.r.tic(15.01)
        self.assertFalse(self.r.vue(15.01)["ecrans"][0]["present"])

    def test_choix_impossibles(self):
        self.presenter()
        self.dire(pai1.Etat(phase=pai1.SANS_PAIRE), ECRAN, 0)
        for ecran, console in ((GB1, GB1), (ECRAN, ECRAN), (ECRAN, GB2), (GB2, GB1)):
            with self.assertRaises(registre.Refus):
                self.r.choisir(ecran, console, 0)

    def test_l_etat_d_avant_le_silence_est_oublie(self):
        self.presenter()
        self.dire(pai1.Etat(GB1, 1, 9, pai1.LIE), ECRAN, 0)
        self.r.tic(10)
        self.presenter(t=11)  # de retour, sans ETAT encore
        self.assertEqual(self.r.vue(11)["ecrans"][0]["situation"], "allume")

    def test_la_game_boy_compte_des_appareils_inconnus(self):
        """Le PC de mise au point prend une place, par exemple (reseau.md §4)."""
        self.presenter()
        self.dire(pai1.Etat(phase=pai1.SANS_PAIRE), ECRAN, 0)
        self.dire(pai1.Etat(phase=pai1.EMET, relies=4), GB1, 0)
        with self.assertRaisesRegex(registre.Refus, "dit avoir déjà 4"):
            self.r.choisir(ECRAN, GB1, 0)
        self.assertIn(GB1.hex(), self.r.vue(0)["ecrans"][0]["refus"])
        self.dire(pai1.Etat(phase=pai1.EMET, relies=3), GB1, 1)
        self.r.choisir(ECRAN, GB1, 1)

    def test_nom_nettoye(self):
        self.presenter()
        self.r.nommer(ECRAN, "  le \x00 grand\n\técran \ud800" + "x" * 80)
        self.assertEqual(self.r.appareils[ECRAN].nom, ("le grand écran " + "x" * 80)[:40])

    def test_pas_plus_de_64_appareils(self):
        for n in range(200):
            self.dire(pai1.Presence(pai1.IMAGE, pai1.PERIPHERIQUE),
                      n.to_bytes(7, "big") + b"\1", 0)
        self.assertEqual(len(self.r.appareils), registre.APPAREILS_MAX)


class Memoire(unittest.TestCase):
    def test_fichier(self):
        with tempfile.TemporaryDirectory() as d:
            chemin = pathlib.Path(d) / "sous" / "central.json"
            self.assertIsNone(stockage.lire(chemin))
            r = registre.Registre(sauver=lambda m: stockage.ecrire(chemin, m))
            relu = registre.Registre(stockage.lire(chemin))
            self.assertEqual(relu.identite, r.identite)
            self.assertEqual([p.name for p in chemin.parent.iterdir()], ["central.json"])

    def test_illisible(self):
        bonne = registre.Registre(identite=CENTRAL).memoire()
        for fausse in ([], 3, {}, dict(bonne, version=2), dict(bonne, identite="00"),
                       dict(bonne, appareils=[]), dict(bonne, appareils={"zz": {}}),
                       dict(bonne, appareils={GB1.hex(): {"nom": "x"}})):
            with self.subTest(fausse=json.dumps(fausse)[:60]), self.assertRaises(ValueError):
                registre.Registre(fausse)

    def test_disque_plein(self):
        def refuse(m):
            raise OSError("disque plein")
        dits, essais, ecrits = [], [], []

        def sauver(m):
            essais.append(m)
            if len(essais) < 4:
                refuse(m)
            ecrits.append(m)
        r = registre.Registre(sauver=sauver, dire=dits.append)
        for n in range(400):  # 20 s, à 20 tics par seconde
            r.tic(n / 20)
        self.assertEqual(len(essais), 4, "un essai toutes les 5 s, puis plus rien à écrire")
        self.assertEqual(len(ecrits), 1)
        self.assertEqual(len(dits), 2, dits)
        self.assertIn("non enregistrée", dits[0])
        self.assertIn("de nouveau", dits[1])


if __name__ == "__main__":
    unittest.main()
