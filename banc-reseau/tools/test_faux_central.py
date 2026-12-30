#!/usr/bin/env python3
"""Éprouve tools/faux_central.py sans carte, avec de faux appareils.

    python3 tools/test_faux_central.py
"""
import os
import socket
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import faux_central  # noqa: E402
from faux_central import pai1  # noqa: E402

GB1 = bytes.fromhex("E6614104031A1A2B")
GB2 = bytes.fromhex("E6614104032B3C4D")
ECRAN = bytes.fromhex("E661410403F0F1F2")
A1, A2, A3 = ("10.0.0.1", 4246), ("10.0.0.2", 4246), ("10.0.0.3", 4246)

PRESENCE_GB = pai1.Presence(pai1.IMAGE, pai1.CONSOLE, 11, 4, "banc R4")
PRESENCE_ECRAN = pai1.Presence(pai1.IMAGE, pai1.PERIPHERIQUE, firmware="banc R4")


class Banc:
    """Un central, deux Game Boy et un écran, horloge comprise."""

    def __init__(self, periode=20, fois=3, perdre_confirmation=False):
        self.dits = []
        self.c = faux_central.Central(bytes(range(1, 9)), self.dits.append)
        self.alt = faux_central.Alternance(self.c, periode, fois)
        self.paire, self.dernier = pai1.PERSONNE, 0
        self.perdre = perdre_confirmation
        self.ordres = []
        self.arrivee = 0.0  # l'écran est entre deux réseaux jusque-là

    def ecran(self, charge, t):
        relais = self.paire
        adresse = {GB1: A1, GB2: A2}.get(relais, A3)
        return self.c.recevoir(pai1.ecrire(charge, ECRAN, relais=relais), adresse, t)

    def seconde(self, t):
        for i, a in ((GB1, A1), (GB2, A2)):
            self.c.recevoir(pai1.ecrire(PRESENCE_GB, i), a, t)
            self.c.recevoir(pai1.ecrire(pai1.Etat(phase=pai1.EMET), i), a, t)
        if t >= self.arrivee:
            self.ecran(PRESENCE_ECRAN, t)
            phase = pai1.SANS_PAIRE if self.paire == pai1.PERSONNE else pai1.LIE
            self.ecran(pai1.Etat(self.paire, self.dernier, int(t), phase), t)
        for d, adresse in self.c.tic(t) + self.alt.tic(t):
            m = pai1.lire(d)
            if isinstance(m.charge, pai1.Ordre):
                self.ordres.append((t, m.charge, adresse))
                if t < self.arrivee:
                    continue
                avant = self.paire
                if m.charge.numero > self.dernier:
                    if not self.perdre:
                        self.ecran(pai1.Confirmation(m.charge.numero, pai1.APPLIQUE,
                                                     m.charge.console), t)
                    self.paire, self.dernier = m.charge.console, m.charge.numero
                    if avant != self.paire:
                        self.arrivee = t + 3


class Logique(unittest.TestCase):
    def test_accueil_a_chaque_presence_directe(self):
        c = faux_central.Central(dire=lambda _: None)
        (d, adresse), = c.recevoir(pai1.ecrire(PRESENCE_GB, GB1), A1, 0)
        m = pai1.lire(d)
        self.assertEqual((adresse, m.destinataire), (A1, GB1))
        self.assertEqual(m.charge, pai1.Accueil(pai1.CENTRAL_JOINT))
        # Relayée : pas d'accueil. Un état, un paquet abîmé : rien.
        self.assertEqual(c.recevoir(pai1.ecrire(PRESENCE_ECRAN, ECRAN, relais=GB1), A1, 0), [])
        self.assertEqual(c.recevoir(pai1.ecrire(pai1.Etat(), GB1), A1, 0), [])
        self.assertEqual(c.recevoir(b"PAI1 n'importe quoi", A1, 0), [])

    def test_absent_apres_cinq_secondes(self):
        dits = []
        c = faux_central.Central(dire=dits.append)
        c.recevoir(pai1.ecrire(PRESENCE_GB, GB1), A1, 0)
        c.tic(4.9)
        self.assertIn(GB1, c.appareils)
        c.tic(5.1)
        self.assertEqual(c.appareils, {})
        self.assertIn("ne répond plus", dits[-1])

    def test_alternance(self):
        b = Banc(fois=3)
        for t in range(120):
            b.seconde(float(t))
        self.assertEqual([o.numero for _, o, _ in b.ordres], [1, 2, 3])
        self.assertEqual([o.console for _, o, _ in b.ordres], [GB1, GB2, GB1])
        # Le premier ordre va à l'écran en direct, les suivants par sa Game Boy.
        self.assertEqual([a for _, _, a in b.ordres], [A3, A1, A2])
        self.assertEqual(b.c.durees, [3.0, 3.0, 3.0])

    def test_confirmation_perdue(self):
        b = Banc(fois=2, perdre_confirmation=True)
        for t in range(90):
            b.seconde(float(t))
        # L'ordre se répète, l'écran ne l'applique qu'une fois, l'état confirme.
        self.assertGreater(len(b.ordres), 2)
        self.assertEqual(b.dernier, 2)
        self.assertEqual(len(b.c.durees), 2)
        self.assertIsNone(b.c.changement)

    def test_ordre_refuse(self):
        dits = []
        c = faux_central.Central(dire=dits.append)
        c.recevoir(pai1.ecrire(PRESENCE_ECRAN, ECRAN), A3, 0)
        c.recevoir(pai1.ecrire(pai1.Etat(phase=pai1.SANS_PAIRE, dernier_ordre=9), ECRAN), A3, 0)
        (d, _), = c.appairer(ECRAN, GB1, 1)
        self.assertEqual(pai1.lire(d).charge.numero, 10)
        c.recevoir(pai1.ecrire(pai1.Confirmation(10, pai1.PERIME), ECRAN), A3, 1)
        self.assertIsNone(c.changement)
        self.assertIn("périmé", dits[-1])

    def test_alternance_attend_deux_game_boy(self):
        dits = []
        c = faux_central.Central(dire=dits.append)
        alt = faux_central.Alternance(c, 5, 3)
        for t in range(20):
            c.recevoir(pai1.ecrire(PRESENCE_GB, GB1), A1, t)
            self.assertEqual(alt.tic(t), [])
        self.assertEqual(sum("j'attends" in x for x in dits), 1)


class Reseau(unittest.TestCase):
    def test_par_une_vraie_socket(self):
        s = faux_central.ouvrir(0)
        port = s.getsockname()[1]
        fini = threading.Event()
        c = faux_central.Central(dire=lambda _: None)
        fil = threading.Thread(target=faux_central.tourner, args=(s, c),
                               kwargs={"continuer": lambda: not fini.is_set()})
        fil.start()
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as gb:
                gb.settimeout(2)
                gb.sendto(pai1.ecrire(PRESENCE_GB, GB1), ("127.0.0.1", port))
                m = pai1.lire(gb.recv(2048))
                self.assertEqual(m.destinataire, GB1)
                self.assertIsInstance(m.charge, pai1.Accueil)
        finally:
            fini.set()
            fil.join()
            s.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
