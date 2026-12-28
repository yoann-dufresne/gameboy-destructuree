#!/usr/bin/env python3
"""Éprouve `PAI1` côté Python, et le confronte à vecteurs.txt.

    python3 test/test_pai1.py                        # les tests
    python3 test/test_pai1.py --melange 200000 /tmp/melange.txt
                                                     # des paquets abîmés et le verdict
                                                     # du Python, à rejouer par test_pai1.cpp

vecteurs.txt est lu aussi par test_pai1.cpp : chaque ligne donne un verdict
(accepte, refuse), un nom et les octets du paquet. Les deux langages doivent
rendre le même verdict, et fabriquer les mêmes octets pour les paquets acceptés.
"""
import pathlib
import random
import sys
import unittest

ICI = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ICI.parent / "tools"))
import pai1  # noqa: E402

CENTRAL = bytes.fromhex("C0C1C2C3C4C5C6C7")
GB1 = bytes.fromhex("E6614104031A1A2B")
GB2 = bytes.fromhex("E6614104032B3C4D")
ECRAN = bytes.fromhex("E661410403F0F1F2")

# Les mêmes messages, avec les mêmes valeurs, dans test_pai1.cpp.
MESSAGES = {
    "presence_console": pai1.ecrire(
        pai1.Presence(pai1.IMAGE, pai1.CONSOLE, 11, 4, "sniffer 1.0"), GB1),
    "presence_ecran": pai1.ecrire(
        pai1.Presence(pai1.IMAGE, pai1.PERIPHERIQUE, firmware="tete 1.0"), ECRAN),
    "etat_console": pai1.ecrire(
        pai1.Etat(duree_s=3600, phase=pai1.EMET, relies=1, rssi=-48, cadence=60), GB1),
    "etat_ecran_relaye": pai1.ecrire(
        pai1.Etat(GB1, 7, 86400, pai1.LIE, 0, -61, 59, 1), ECRAN, relais=GB1),
    "accueil_central": pai1.ecrire(pai1.Accueil(pai1.CENTRAL_JOINT), CENTRAL, GB1),
    "accueil_console_seule": pai1.ecrire(pai1.Accueil(0), GB1, ECRAN),
    "ordre_appairer": pai1.ecrire(pai1.Ordre(8, pai1.APPAIRER, GB2), CENTRAL, ECRAN),
    "ordre_oublier": pai1.ecrire(pai1.Ordre(0x01020304, pai1.OUBLIER), CENTRAL, ECRAN),
    "confirmation": pai1.ecrire(
        pai1.Confirmation(8, pai1.APPLIQUE, GB2), ECRAN, relais=GB1),
}


def lire_vecteurs():
    lignes = (ICI / "vecteurs.txt").read_text(encoding="utf-8").splitlines()
    for ligne in lignes:
        if ligne and not ligne.startswith("#"):
            verdict, nom, octets = ligne.split(" ")
            yield verdict, nom, bytes.fromhex(octets)


class Vecteurs(unittest.TestCase):
    def test_verdicts(self):
        for verdict, nom, d in lire_vecteurs():
            with self.subTest(nom):
                self.assertEqual("refuse" if pai1.lire(d) is None else "accepte", verdict)

    def test_memes_octets(self):
        attendus = {n: d for v, n, d in lire_vecteurs() if v == "accepte"}
        self.assertEqual(attendus, MESSAGES)


class Format(unittest.TestCase):
    def test_aller_retour(self):
        for nom, d in MESSAGES.items():
            with self.subTest(nom):
                m = pai1.lire(d)
                self.assertEqual(pai1.ecrire(m.charge, m.emetteur, m.destinataire, m.relais), d)

    def test_tronque_ou_trop_long(self):
        for nom, d in MESSAGES.items():
            for n in range(len(d)):
                self.assertIsNone(pai1.lire(d[:n]), f"{nom} coupé à {n}")
            self.assertIsNone(pai1.lire(d + b"\0"), nom)

    def test_ecrire_refuse_l_incoherent(self):
        fautes = [
            (pai1.Ordre(0, pai1.APPAIRER, GB2), CENTRAL, ECRAN),
            (pai1.Ordre(1, pai1.APPAIRER), CENTRAL, ECRAN),
            (pai1.Ordre(1, pai1.APPAIRER, GB2), CENTRAL, pai1.PERSONNE),
            (pai1.Etat(phase=pai1.LIE), ECRAN, pai1.PERSONNE),
            (pai1.Presence(pai1.IMAGE, pai1.CONSOLE), GB1, pai1.PERSONNE),
            (pai1.Accueil(), pai1.PERSONNE, GB1),
        ]
        for charge, emetteur, destinataire in fautes:
            with self.subTest(charge), self.assertRaises(ValueError):
                pai1.ecrire(charge, emetteur, destinataire)

    def test_nom_du_reseau(self):
        self.assertEqual(pai1.nom_reseau(pai1.IMAGE, GB1), "gb-image-1A2B")
        self.assertEqual(pai1.nom_reseau(pai1.CARTOUCHE, GB2), "gb-cartouche-3C4D")


def melange(n, chemin):
    """n messages dont un à trois octets sont changés, et le verdict du Python."""
    alea = random.Random(1)
    bases = list(MESSAGES.values())
    interessants = (0, 1, 2, 3, 4, 5, 13, 14, 0x1F, 0x20, 0x7E, 0x7F, 0x80, 0xFF)
    comptes = {"accepte": 0, "refuse": 0}
    with open(chemin, "w", encoding="ascii") as f:
        for i in range(n):
            d = bytearray(alea.choice(bases))
            for _ in range(alea.randint(1, 3)):
                d[alea.randrange(len(d))] = alea.choice(interessants)
            verdict = "refuse" if pai1.lire(bytes(d)) is None else "accepte"
            comptes[verdict] += 1
            f.write(f"{verdict} melange_{i} {d.hex()}\n")
    print(f"{chemin} : {comptes['accepte']} acceptés, {comptes['refuse']} refusés")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--melange":
        melange(int(sys.argv[2]), sys.argv[3])
    else:
        unittest.main()
