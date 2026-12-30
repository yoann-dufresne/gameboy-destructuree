"""Ce que les tests de la simulation partagent : un monde, un central dont la
mémoire passe par du JSON comme sur le disque, et de quoi attendre."""
import json
import pathlib
import sys

RACINE = pathlib.Path(__file__).resolve().parent.parent
for dossier in ("tools", "central", "simulation"):
    sys.path.insert(0, str(RACINE / dossier))
import appareils  # noqa: E402
import monde as mondes  # noqa: E402
import pai1  # noqa: E402
import registre  # noqa: E402


class Scene:
    def __init__(self, ecrans=1, consoles=2, perte=0.0, graine=1):
        self.monde = mondes.Monde(graine=graine, perte=perte)
        appareils.peupler(self.monde, ecrans, consoles)
        self.disque = None
        self.journal = []
        self.liaison = mondes.LiaisonDirecte(self.monde)
        self.allumer_central()
        for a in self.monde.appareils.values():
            a.allumer()

    # ------------------------------------------------------------ le central

    @property
    def central(self):
        return self.liaison.registre

    def allumer_central(self):
        def sauver(memoire):
            self.disque = json.dumps(memoire)
        self.liaison.registre = registre.Registre(
            None if self.disque is None else json.loads(self.disque), sauver,
            dire=lambda texte: self.journal.append((round(self.monde.t, 2), texte)))

    def eteindre_central(self):
        self.liaison.registre = None

    def redemarrer_central(self):
        self.eteindre_central()
        self.allumer_central()

    # -------------------------------------------------------------- appareils

    def __getitem__(self, cle):
        return self.monde.appareils[cle]

    def choisir(self, ecran, console):
        vise = pai1.PERSONNE if console is None else self[console].identite
        self.liaison.livrer(self.central.choisir(self[ecran].identite, vise, self.monde.t))

    def annuler(self, ecran):
        self.liaison.livrer(self.central.annuler(self[ecran].identite, self.monde.t))

    def panneau(self, cle):
        """Ce que la page dit de cet appareil, ou None s'il n'y figure pas."""
        a = self[cle]
        vue = self.central.vue(self.monde.t)
        liste = vue["ecrans"] if a.genre == "ecran" else vue["consoles"]
        return next((x for x in liste if x["id"] == a.identite.hex()), None)

    def paire(self, ecran="ecran"):
        """La Game Boy que l'écran a en mémoire : sa clé, ou None."""
        for g in self.monde.consoles():
            if g.identite == self[ecran].console:
                return g.cle
        return None

    # ----------------------------------------------------------------- le temps

    def passer(self, duree):
        self.monde.avancer(duree)

    def jusqu_a(self, condition, limite=40.0, quoi=""):
        """Avance jusqu'à ce que la condition soit vraie ; rend le temps mis."""
        debut = self.monde.t
        while self.monde.t - debut < limite:
            if condition():
                return self.monde.t - debut
            self.monde.avancer(0.1)
        raise AssertionError(
            f"toujours pas après {limite:.0f} s : {quoi}\n"
            + "\n".join(f"{t:8.2f} {x}" for t, x in self.journal[-25:])
            + f"\npanneau : {self.central and self.central.vue(self.monde.t)}")
