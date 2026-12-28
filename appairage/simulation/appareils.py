"""Des Game Boy et des écrans simulés, qui suivent les règles de reseau.md §8.2.

L'écran, à l'allumage :
  1. il a une paire : il cherche sa Game Boy, et la rejoint si elle est là ;
  2. sinon, il rejoint le central ; toutes les 5 s, il cherche à nouveau sa
     Game Boy, et la rejoint dès qu'elle revient ;
  3. ni l'une ni l'autre : il recommence en 1.
Un lien est mort après 6 s sans réponse ni image.

La Game Boy émet son réseau, puis rejoint le central ; elle relaie une fois les
messages de ses écrans et les ordres qui leur sont destinés.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tools"))
import pai1  # noqa: E402

MICROLOGICIEL = "simule 1.0"
CANAL_IMAGE = 11
PLACES = 4
IMAGES_PAR_S = 60
RECHERCHE_S = 5.0       # sur le central, entre deux recherches de sa Game Boy
OUBLI_S = 2.0           # la Game Boy libère la place d'un écran muet (§2.3)
DEMARRAGE_GB_S = 1.0    # avant que son réseau existe
ECHEC_ABSENT_S = 3.0    # un réseau introuvable : le temps d'y renoncer
ECHEC_PLEIN_S = 0.5     # une Game Boy pleine refuse aussitôt

CENTRAL, CONSOLE = "central", "console"


class Appareil:
    genre = ""

    def __init__(self, monde, cle, identite, libelle):
        self.monde, self.cle, self.identite, self.libelle = monde, cle, identite, libelle
        self.allume = False
        self.t_demarrage = 0.0

    def allumer(self):
        if not self.allume:
            self.allume, self.t_demarrage = True, self.monde.t
            self.demarrer()

    def eteindre(self):
        if self.allume:
            self.allume = False
            self.arreter()

    def rssi(self):
        base = -46 - self.identite[-1] % 18
        return base + self.monde.hasard.randint(-2, 2)

    def message(self, charge, destinataire=pai1.PERSONNE):
        return pai1.ecrire(charge, self.identite, destinataire)

    def duree_s(self):
        return int(self.monde.t - self.t_demarrage)


class GameBoy(Appareil):
    genre = "console"

    def demarrer(self):
        self.emet = False
        self.lien_central = False
        self.essai_fin = None
        self.stations = {}   # clé d'écran -> dernière nouvelle
        self.connus = {}     # identité -> clé, apprise de ses messages
        self.t_reessai = 0.0

    def arreter(self):
        self.emet = self.lien_central = False
        self.stations = {}

    def accepte(self, ecran):
        return (self.allume and self.emet and self.monde.portee(ecran.cle, self.cle)
                and (ecran.cle in self.stations or len(self.stations) < PLACES))

    def central_joint(self):
        return self.lien_central and self.monde.t - self.t_accueil <= pai1.PERDU_S

    def tic(self):
        t = self.monde.t
        if not self.emet:
            if t - self.t_demarrage < DEMARRAGE_GB_S:
                return
            self.emet = True
        for cle, vu in list(self.stations.items()):
            if t - vu > OUBLI_S:
                del self.stations[cle]
        if not self.lien_central:
            joignable = self.monde.reseau_central and self.monde.portee(self.cle, "central")
            if self.essai_fin is None:
                if t >= self.t_reessai:
                    self.essai_fin = t + self.monde.hasard.uniform(0.3, 1.5)
            elif t >= self.essai_fin:
                self.essai_fin = None
                if joignable:
                    self.lien_central = True
                    self.t_accueil = self.t_presence = self.t_etat = t
                else:
                    self.t_reessai = t + RECHERCHE_S
            return
        if t - self.t_accueil > pai1.PERDU_S:  # plus de réponse : nouvelle association
            self.lien_central = False
            return
        if t >= self.t_presence:
            self.t_presence = t + pai1.PRESENCE_S
            self.monde.vers_central(self, self.message(pai1.Presence(
                pai1.IMAGE, pai1.CONSOLE, CANAL_IMAGE, PLACES, MICROLOGICIEL)))
        if t >= self.t_etat:
            self.t_etat = t + pai1.ETAT_S
            self.monde.vers_central(self, self.message(pai1.Etat(
                duree_s=self.duree_s(), phase=pai1.EMET, relies=len(self.stations),
                rssi=self.rssi(), cadence=IMAGES_PAR_S)))

    def de_station(self, ecran, d):
        m = pai1.lire(d)
        if m is None or isinstance(m.charge, (pai1.Accueil, pai1.Ordre)):
            return
        self.stations[ecran.cle] = self.monde.t
        self.connus[m.emetteur] = ecran.cle
        if isinstance(m.charge, pai1.Presence):
            drapeaux = pai1.CENTRAL_JOINT if self.central_joint() else 0
            self.vers_ecran(ecran, self.message(pai1.Accueil(drapeaux), m.emetteur))
        if self.lien_central and m.relais == pai1.PERSONNE:
            self.monde.vers_central(self, pai1.ecrire(m.charge, m.emetteur, m.destinataire,
                                                      relais=self.identite))

    def du_central(self, d):
        m = pai1.lire(d)
        if not self.lien_central or m is None:
            return
        if isinstance(m.charge, pai1.Accueil) and m.destinataire == self.identite:
            self.t_accueil = self.monde.t
        elif isinstance(m.charge, pai1.Ordre) and m.relais == pai1.PERSONNE:
            cle = self.connus.get(m.destinataire)
            if cle in self.stations:
                self.vers_ecran(self.monde.appareils[cle], pai1.ecrire(
                    m.charge, m.emetteur, m.destinataire, relais=self.identite))

    def vers_ecran(self, ecran, d):
        def arrivee():
            if ecran.allume and ecran.lien is self:
                ecran.recevoir(d, self)
        self.monde.radio(self.cle, ecran.cle, arrivee)


class Ecran(Appareil):
    genre = "ecran"

    def __init__(self, monde, cle, identite, libelle):
        super().__init__(monde, cle, identite, libelle)
        # Sa flash : elle survit aux coupures.
        self.console = pai1.PERSONNE
        self.dernier_ordre = 0
        self.flash_defaillante = False
        self.ecrit = lambda ecran: None
        self.lien = self.essai = None

    def demarrer(self):
        self.lien = self.essai = self.bascule = None
        self.recues = self.perdues = 0
        self._images = 0.0
        self.recommencer()

    def arreter(self):
        self.quitter()

    @property
    def appaire(self):
        return self.console != pai1.PERSONNE

    def sa_console(self):
        """La Game Boy qui émet le réseau de sa paire, s'il est là."""
        if not self.appaire:
            return None
        nom = pai1.nom_reseau(pai1.IMAGE, self.console)
        for g in self.monde.consoles():
            if (g.allume and g.emet and self.monde.portee(self.cle, g.cle)
                    and pai1.nom_reseau(pai1.IMAGE, g.identite) == nom):
                return g
        return None

    def recommencer(self):
        self.viser(CONSOLE if self.appaire else CENTRAL)

    def viser(self, cible):
        self.quitter()
        duree = self.monde.hasard.uniform(0.3, 1.5)
        if cible == CONSOLE:
            g = self.sa_console()
            if g is None:
                duree = ECHEC_ABSENT_S
            elif not g.accepte(self):
                duree = ECHEC_PLEIN_S
        elif not (self.monde.reseau_central and self.monde.portee(self.cle, "central")):
            duree = ECHEC_ABSENT_S
        self.essai = (cible, self.monde.t + duree)

    def quitter(self):
        # La Game Boy n'en apprend rien : elle l'oubliera à son silence.
        self.lien = self.essai = None

    def _aboutir(self):
        cible = self.essai[0]
        self.essai = None
        if cible == CONSOLE:
            g = self.sa_console()
            if g is None or not g.accepte(self):
                return self.viser(CENTRAL)
            self.lien = g
            g.stations[self.cle] = self.monde.t
        elif self.monde.reseau_central and self.monde.portee(self.cle, "central"):
            self.lien = CENTRAL
        else:
            return self.recommencer()
        t = self.monde.t
        self.t_accueil = self.t_image = self.t_presence = t
        self.t_etat = t + 0.3
        self.t_recherche = t + RECHERCHE_S
        self.recues = self.perdues = 0

    def tic(self):
        t = self.monde.t
        if self.bascule is not None and t >= self.bascule:
            self.bascule = None
            if self.appaire or self.lien != CENTRAL:
                self.recommencer()
        if self.essai is not None:
            if t >= self.essai[1]:
                self._aboutir()
            return
        if self.lien is None:
            return
        if isinstance(self.lien, GameBoy):
            self._recevoir_images()
        if t - self.t_accueil > pai1.PERDU_S and t - self.t_image > pai1.PERDU_S:
            return self.recommencer()
        if self.lien == CENTRAL and self.appaire and t >= self.t_recherche:
            self.t_recherche = t + RECHERCHE_S
            if self.sa_console() is not None:
                return self.viser(CONSOLE)
        if t >= self.t_presence:
            self.t_presence = t + pai1.PRESENCE_S
            self.envoyer(self.message(pai1.Presence(
                pai1.IMAGE, pai1.PERIPHERIQUE, firmware=MICROLOGICIEL)))
        if t >= self.t_etat:
            self.t_etat = t + pai1.ETAT_S
            phase = (pai1.SANS_PAIRE if not self.appaire
                     else pai1.LIE if isinstance(self.lien, GameBoy) else pai1.CHERCHE)
            self.envoyer(self.message(pai1.Etat(
                self.console, self.dernier_ordre, self.duree_s(), phase, 0, self.rssi(),
                self.recues, self.perdues)))
            self.recues = self.perdues = 0

    def _recevoir_images(self):
        g = self.lien
        if not (g.allume and g.emet and self.monde.portee(g.cle, self.cle)
                and self.cle in g.stations):
            if self.cle not in g.stations and g.accepte(self):
                g.stations[self.cle] = self.monde.t  # elle nous avait oublié
            return
        self._images += IMAGES_PAR_S * 0.02
        while self._images >= 1:
            self._images -= 1
            if self.monde.passe(g.cle, self.cle):
                self.recues += 1
                self.t_image = self.monde.t
                g.stations[self.cle] = self.monde.t  # son accusé de réception
            else:
                self.perdues += 1

    def envoyer(self, d):
        lien = self.lien
        if lien == CENTRAL:
            self.monde.vers_central(self, d)
        elif lien is not None:
            def arrivee():
                if lien.allume and lien.emet and self.lien is lien:
                    lien.de_station(self, d)
            self.monde.radio(self.cle, lien.cle, arrivee)

    def du_central(self, d):
        if self.lien == CENTRAL:
            self.recevoir(d, None)

    def recevoir(self, d, console):
        m = pai1.lire(d)
        if m is None or m.destinataire != self.identite:
            return
        if isinstance(m.charge, pai1.Accueil):
            if console is not None and m.emetteur != self.console:
                return self.viser(CENTRAL)  # même nom de réseau, autre Game Boy (§8.6)
            self.t_accueil = self.monde.t
        elif isinstance(m.charge, pai1.Ordre):
            self._obeir(m.charge)

    def _obeir(self, o):
        avant = self.console
        if o.numero > self.dernier_ordre:
            if self.flash_defaillante:
                resultat = pai1.ECHEC
            else:
                self.console, self.dernier_ordre = o.console, o.numero
                self.ecrit(self)
                resultat = pai1.APPLIQUE
        elif o.numero == self.dernier_ordre and o.console == self.console:
            resultat = pai1.APPLIQUE
        else:
            resultat = pai1.PERIME
        self.envoyer(self.message(pai1.Confirmation(o.numero, resultat, self.console)))
        if self.console != avant:
            self.bascule = self.monde.t + 0.05  # la confirmation part d'abord


def identite_console(n):
    fixes = {1: "E6614104031A1A2B", 2: "E6614104032B3C4D"}
    return bytes.fromhex(fixes.get(n, f"E661410403{n:02X}{0x50 + n:02X}{n:02X}"))


def identite_ecran(n):
    return bytes.fromhex("E661410403F0F1F2" if n == 1 else f"E661410403E0{n:02X}{n:02X}")


def peupler(monde, ecrans=1, consoles=2):
    """Les appareils du banc, éteints : ecran (ecran2...), gb1, gb2..."""
    for n in range(1, ecrans + 1):
        i = identite_ecran(n)
        nom = "Écran" if ecrans == 1 else f"Écran {n}"
        monde.ajouter(Ecran(monde, "ecran" if n == 1 else f"ecran{n}", i,
                            f"{nom} ({i[6:].hex().upper()})"))
    for n in range(1, consoles + 1):
        i = identite_console(n)
        monde.ajouter(GameBoy(monde, f"gb{n}", i, f"Game Boy {n} ({i[6:].hex().upper()})"))
    return monde.appareils
