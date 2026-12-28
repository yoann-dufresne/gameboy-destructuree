#!/usr/bin/env python3
"""Un faux central pour le banc R4 : il répond aux appareils, et change les paires.

À lancer avec le Python de Windows, pas celui de WSL2 : derrière le NAT de WSL2,
les diffusions des Pico n'arriveraient pas (reseau.md §8.4). Depuis WSL2 :

    python.exe "$(wslpath -w tools/faux_central.py)"

    faux_central.py                          # répond, et montre qui est là
    faux_central.py --alterner 20 --fois 20  # deuxième partie : l'écran passe d'une
                                             #   Game Boy à l'autre toutes les 20 s

Bibliothèque standard seulement. Ctrl-C pour arrêter. Le format des messages est
celui de appairage/commun/pai1.h, par appairage/tools/pai1.py.
"""
import argparse
import os
import platform
import socket
import sys
import time

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ICI, "..", "..", "appairage", "tools"))
import pai1  # noqa: E402

PHASES = {pai1.EMET: "émet", pai1.SANS_PAIRE: "sans paire", pai1.CHERCHE: "cherche",
          pai1.LIE: "lié"}


def court(identite):
    """Les quatre derniers chiffres : ceux du nom de réseau."""
    return identite[6:].hex().upper()


class Appareil:
    def __init__(self, identite, t):
        self.identite = identite
        self.vu = t
        self.adresse = None      # d'où viennent ses messages : lui, ou son relais
        self.relais = pai1.PERSONNE
        self.presence = None
        self.etat = None

    @property
    def nom(self):
        if self.presence is None:
            return f"? {court(self.identite)}"
        genre = "Game Boy" if self.presence.role == pai1.CONSOLE else "écran"
        return f"{genre} {court(self.identite)}"

    def ligne(self):
        morceaux = [f"{self.nom:14}"]
        if self.presence and self.presence.role == pai1.CONSOLE:
            morceaux.append(f"canal {self.presence.canal}")
        if self.etat:
            e = self.etat
            morceaux.append(PHASES[e.phase] + (f" à {court(e.console)}" if e.console != pai1.PERSONNE else ""))
            if self.presence and self.presence.role == pai1.CONSOLE:
                morceaux.append(f"{e.relies} écran(s)")
            morceaux.append(f"{e.cadence} img/s" + (f", {e.pertes} perdue(s)" if e.pertes else ""))
            if e.rssi:
                morceaux.append(f"{e.rssi} dBm")
        morceaux.append(f"par {court(self.relais)}" if self.relais != pai1.PERSONNE
                        else f"en direct, {self.adresse[0]}")
        return " | ".join(morceaux)


class Changement:
    """Un ordre en cours : répété chaque seconde jusqu'à sa confirmation, puis
    suivi jusqu'à ce que l'écran se dise lié à sa nouvelle Game Boy."""

    def __init__(self, ecran, console, numero, t):
        self.ecran, self.console, self.numero = ecran, console, numero
        self.debut = t
        self.prochain = t
        self.confirme = False


class Central:
    """Toute la logique, sans socket ni horloge : chaque méthode rend les paquets
    à envoyer, [(octets, adresse)]."""

    def __init__(self, identite=None, dire=print):
        self.identite = identite or os.urandom(8)
        self.dire = dire
        self.appareils = {}
        self.changement = None
        self.durees = []

    def recevoir(self, d, adresse, t):
        m = pai1.lire(d)
        if m is None or isinstance(m.charge, (pai1.Accueil, pai1.Ordre)):
            return []
        a = self.appareils.get(m.emetteur)
        nouveau = a is None
        if nouveau:
            a = self.appareils[m.emetteur] = Appareil(m.emetteur, t)
        a.vu, a.adresse, a.relais = t, adresse, m.relais
        if isinstance(m.charge, pai1.Presence):
            if a.presence is None:
                nouveau = True
            a.presence = m.charge
        elif isinstance(m.charge, pai1.Etat):
            a.etat = m.charge
        if nouveau and a.presence:
            self.dire(f"+ {a.nom} apparaît, {a.ligne().split(' | ')[-1]}")
        self._suivre(a, m.charge, t)
        # L'ACCUEIL ne vaut que d'un voisin à l'autre : rien pour un message relayé.
        if isinstance(m.charge, pai1.Presence) and m.relais == pai1.PERSONNE:
            return [(pai1.ecrire(pai1.Accueil(pai1.CENTRAL_JOINT), self.identite, m.emetteur),
                     adresse)]
        return []

    def _suivre(self, a, charge, t):
        c = self.changement
        if c is None or a.identite != c.ecran:
            return
        if isinstance(charge, pai1.Confirmation) and charge.numero == c.numero:
            if charge.resultat == pai1.APPLIQUE:
                c.confirme = True
            else:
                self.dire(f"! ordre {c.numero} refusé : "
                          f"{'périmé' if charge.resultat == pai1.PERIME else 'échec en flash'}")
                self.changement = None
        elif isinstance(charge, pai1.Etat):
            # Une confirmation perdue ne bloque rien : l'état la vaut (§8.3).
            if charge.console == c.console and charge.dernier_ordre >= c.numero:
                c.confirme = True
                if charge.phase == pai1.LIE:
                    duree = t - c.debut
                    self.durees.append(duree)
                    self.dire(f"  {a.nom} lié à {court(c.console)}, {duree:.1f} s après l'ordre")
                    self.changement = None

    def appairer(self, ecran, console, t):
        a = self.appareils[ecran]
        numero = (a.etat.dernier_ordre if a.etat else 0) + 1
        self.changement = Changement(ecran, console, numero, t)
        self.dire(f"> ordre {numero} : {a.nom} vers la Game Boy {court(console)}")
        return self.tic(t)

    def tic(self, t):
        for i, a in list(self.appareils.items()):
            if t - a.vu > pai1.ABSENT_S:
                self.dire(f"- {a.nom} ne répond plus")
                del self.appareils[i]
        c = self.changement
        if c is None or c.confirme or t < c.prochain or c.ecran not in self.appareils:
            return []
        c.prochain = t + pai1.ORDRE_S
        return [(pai1.ecrire(pai1.Ordre(c.numero, pai1.APPAIRER, c.console), self.identite,
                             c.ecran), self.appareils[c.ecran].adresse)]

    def presents(self, role):
        return sorted(i for i, a in self.appareils.items()
                      if a.presence and a.presence.role == role)


class Alternance:
    """Fait passer le premier écran d'une Game Boy à l'autre, toutes les `periode` s."""

    ATTENTE = 60.0  # un changement qui n'aboutit pas : on le dit, et on continue

    def __init__(self, central, periode, fois):
        self.central, self.periode, self.reste = central, periode, fois
        self.prochain = None
        self.incomplet = None

    def tic(self, t):
        c = self.central
        if self.reste <= 0:
            return []
        if c.changement is not None:
            if t - c.changement.debut < self.ATTENTE:
                return []
            c.dire(f"! ordre {c.changement.numero} sans suite après {self.ATTENTE:.0f} s")
            c.changement = None
        ecrans, consoles = c.presents(pai1.PERIPHERIQUE), c.presents(pai1.CONSOLE)
        if not ecrans or len(consoles) < 2 or c.appareils[ecrans[0]].etat is None:
            self.prochain = None
            manque = (len(ecrans), len(consoles))
            if manque != self.incomplet:
                self.incomplet = manque
                c.dire(f"  j'attends un écran et deux Game Boy : {manque[0]} et {manque[1]} ici")
            return []
        self.incomplet = None
        if self.prochain is None:
            self.prochain = t + self.periode
        if t < self.prochain:
            return []
        self.prochain = t + self.periode
        self.reste -= 1
        actuelle = c.appareils[ecrans[0]].etat.console
        autre = next(x for x in consoles if x != actuelle)
        return c.appairer(ecrans[0], autre, t)


def ouvrir(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("", port))
    s.settimeout(0.05)
    return s


def tourner(s, central, alternance=None, tableau=5.0, continuer=lambda: True):
    prochain_tableau = time.monotonic() + tableau
    while continuer():
        envois = []
        try:
            d, adresse = s.recvfrom(2048)
            envois += central.recevoir(d, adresse, time.monotonic())
        except (socket.timeout, ConnectionResetError):
            # Windows rapporte ici, par une erreur, qu'un envoi PRÉCÉDENT n'a
            # trouvé personne : un appareil qui vient de partir. Sans gravité.
            pass
        t = time.monotonic()
        envois += central.tic(t)
        if alternance:
            envois += alternance.tic(t)
        for octets, adresse in envois:
            try:
                s.sendto(octets, adresse)
            except OSError as e:  # le réseau vient de tomber : c'est un cas du banc
                central.dire(f"! envoi impossible vers {adresse[0]} : {e}")
        if t >= prochain_tableau:
            prochain_tableau = t + tableau
            for a in sorted(central.appareils.values(), key=lambda a: a.nom):
                central.dire("    " + a.ligne())


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--port", type=int, default=pai1.PORT)
    p.add_argument("--alterner", type=float, metavar="S",
                   help="changer l'écran de Game Boy toutes les S secondes (20 conseillé)")
    p.add_argument("--fois", type=int, default=20, help="nombre de changements (20)")
    args = p.parse_args(argv)
    for flux in (sys.stdout, sys.stderr):
        flux.reconfigure(errors="replace")

    def dire(texte):
        print(time.strftime("%H:%M:%S ") + texte, flush=True)

    try:
        s = ouvrir(args.port)
    except OSError as e:
        sys.exit(f"port UDP {args.port} indisponible ({e}) : un autre central tourne déjà ?")
    central = Central(dire=dire)
    alternance = Alternance(central, args.alterner, args.fois) if args.alterner else None
    dire(f"central {court(central.identite)}, UDP {args.port} : j'attends les appareils")
    if "microsoft" in platform.release().lower():
        dire("! ce Python est celui de WSL2 : les Pico ne l'atteindront sans doute pas. "
             "Lancer python.exe")
    try:
        tourner(s, central, alternance)
    except KeyboardInterrupt:
        pass
    if central.durees:
        d = sorted(central.durees)
        dire(f"{len(d)} changements : médiane {d[len(d) // 2]:.1f} s, au pire {d[-1]:.1f} s, "
             "de l'ordre à « lié »")
    return 0


if __name__ == "__main__":
    sys.exit(main())
