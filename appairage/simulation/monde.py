"""Un monde simulé : le temps, la radio qui perd des paquets, les portées.

Les appareils (appareils.py) s'y parlent ; le central est au bout d'une
« liaison » : directe, avec sa logique dans le même programme (les tests), ou
par de vraies prises UDP (simuler.py).
"""
import heapq
import random
import socket

PAS = 0.02  # secondes


class Monde:
    def __init__(self, graine=0, perte=0.0):
        self.hasard = random.Random(graine)
        self.perte = perte
        self.t = 0.0
        self.appareils = {}          # clé -> appareil
        self.coupures = set()        # paires de clés hors de portée
        self.reseau_central = True   # gb-central : la box, ou le point d'accès
        self.liaison = None
        self._file, self._rang = [], 0

    def ajouter(self, appareil):
        self.appareils[appareil.cle] = appareil
        return appareil

    def consoles(self):
        return [a for a in self.appareils.values() if a.genre == "console"]

    # -------------------------------------------------------------- la radio

    def portee(self, a, b):
        return frozenset((a, b)) not in self.coupures

    def couper(self, a, b, coupee=True):
        (self.coupures.add if coupee else self.coupures.discard)(frozenset((a, b)))

    def passe(self, a, b):
        """Un paquet de a vers b arrive-t-il ?"""
        return self.portee(a, b) and self.hasard.random() >= self.perte

    def apres(self, delai, quoi):
        self._rang += 1
        heapq.heappush(self._file, (self.t + delai, self._rang, quoi))

    def radio(self, a, b, quoi):
        if self.passe(a, b):
            self.apres(self.hasard.uniform(0.002, 0.02), quoi)

    def vers_central(self, appareil, d):
        def arrivee():
            if self.reseau_central:
                self.liaison.envoyer(appareil, d)
        if self.reseau_central:
            self.radio(appareil.cle, "central", arrivee)

    def du_central(self, appareil, d):
        def arrivee():
            if self.reseau_central and appareil.allume:
                appareil.du_central(d)
        if self.reseau_central:
            self.radio("central", appareil.cle, arrivee)

    # ------------------------------------------------------------- le temps

    def pas(self):
        self.t += PAS
        while self._file and self._file[0][0] <= self.t:
            heapq.heappop(self._file)[2]()
        for a in self.appareils.values():
            if a.allume:
                a.tic()
        self.liaison.tic()

    def avancer(self, duree):
        for _ in range(round(duree / PAS)):
            self.pas()


class LiaisonDirecte:
    """La logique du central dans le même programme, sans réseau : pour les
    tests. `registre` vaut None quand le central est éteint."""

    def __init__(self, monde, registre=None):
        self.monde, self.registre = monde, registre
        monde.liaison = self

    def envoyer(self, appareil, d):
        if self.registre is not None:
            self.livrer(self.registre.recevoir(d, appareil.cle, self.monde.t))

    def livrer(self, envois):
        for d, cle in envois:
            self.monde.du_central(self.monde.appareils[cle], d)

    def tic(self):
        if self.registre is not None:
            self.livrer(self.registre.tic(self.monde.t))


class LiaisonUDP:
    """Chaque appareil simulé a sa prise UDP, comme un vrai Pico."""

    def __init__(self, monde, central):
        self.monde, self.central = monde, central
        self.prises = {}
        for cle in monde.appareils:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.bind((central[0] if central[0].startswith("127.") else "", 0))
            s.setblocking(False)
            self.prises[cle] = s
        monde.liaison = self

    def envoyer(self, appareil, d):
        try:
            self.prises[appareil.cle].sendto(d, self.central)
        except OSError:
            pass  # perdu, comme sur l'air

    def tic(self):
        for cle, s in self.prises.items():
            for _ in range(20):
                try:
                    d, _adresse = s.recvfrom(2048)
                except BlockingIOError:
                    break
                except OSError:  # Windows : un envoi précédent n'a trouvé personne
                    break
                self.monde.du_central(self.monde.appareils[cle], d)

    def fermer(self):
        for s in self.prises.values():
            s.close()
