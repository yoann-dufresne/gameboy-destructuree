#!/usr/bin/env python3
"""Le central avec des appareils simulés : l'exemple à jouer dans le navigateur.

    py simulation\\simuler.py                  # Windows
    python3 simulation/simuler.py             # Linux

Un écran et deux Game Boy. La page s'ouvre sur http://127.0.0.1:8246 ; en bas, on
allume, éteint, éloigne les appareils et on règle les pertes. Le central est le
vrai ; les appareils lui parlent en UDP, sur cette machine seulement : ni
pare-feu ni réseau à régler. Ctrl-C pour arrêter.
"""
import argparse
import json
import pathlib
import sys
import threading
import time
import webbrowser

ICI = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ICI))
sys.path.insert(0, str(ICI.parent / "central"))
import appareils  # noqa: E402
import monde as mondes  # noqa: E402
import serveur  # noqa: E402
import stockage  # noqa: E402

pai1 = appareils.pai1


class Banc:
    """Les appareils simulés et leurs commandes, ajoutés à la page du central."""

    def __init__(self, dossier, ecrans=1, consoles=2, perte=0.0, vitesse=1.0, web_port=8246,
                 afficher=print):
        dossier = pathlib.Path(dossier)
        self.flash = dossier / "appareils.json"
        t0 = time.monotonic()
        self.horloge = lambda: (time.monotonic() - t0) * vitesse
        self.monde = mondes.Monde(graine=time.time_ns(), perte=perte)
        appareils.peupler(self.monde, ecrans, consoles)
        self._relire_flash()
        # UDP sur un port quelconque de la boucle locale : un vrai central peut
        # tourner à côté sur le 4246.
        self.panneau = serveur.Panneau(
            dossier / "central.json", udp=("127.0.0.1", 0), web=("127.0.0.1", web_port),
            horloge=self.horloge, simulation=self, afficher=afficher)
        self.liaison = mondes.LiaisonUDP(self.monde, ("127.0.0.1", self.panneau.port_udp))
        for a in self.monde.appareils.values():
            a.allumer()
        self.arret = threading.Event()
        self.fil = threading.Thread(target=self._tourner, daemon=True)

    def demarrer(self):
        self.panneau.demarrer()
        self.fil.start()

    def fermer(self):
        self.arret.set()
        if self.fil.is_alive():
            self.fil.join(timeout=2)
        self.panneau.fermer()
        self.liaison.fermer()

    def _tourner(self):
        while not self.arret.is_set():
            with self.panneau.verrou:
                cible = self.horloge()
                if cible - self.monde.t > 20:  # le PC sort de veille : on ne rejoue pas
                    self.monde.t = cible - 1
                while self.monde.t + mondes.PAS <= cible:
                    self.monde.pas()
            time.sleep(0.01)

    # ------------------------------------------------- la flash des écrans

    def _ecrans(self):
        return [a for a in self.monde.appareils.values() if a.genre == "ecran"]

    def _relire_flash(self):
        try:
            memoire = stockage.lire(self.flash) or {}
            for e in self._ecrans():
                if e.cle in memoire:
                    e.console = bytes.fromhex(memoire[e.cle]["console"])
                    e.dernier_ordre = int(memoire[e.cle]["dernier_ordre"])
                    assert len(e.console) == 8
        except (ValueError, KeyError, TypeError, AssertionError, json.JSONDecodeError):
            sys.exit(f"{self.flash} est illisible : relance avec --neuf")
        for e in self._ecrans():
            e.ecrit = self._ecrire_flash

    def _ecrire_flash(self, _ecran):
        stockage.ecrire(self.flash, {
            e.cle: {"console": e.console.hex(), "dernier_ordre": e.dernier_ordre}
            for e in self._ecrans()})

    # ---------------------------------------------- ce que la page demande

    def _nom_console(self, identite):
        for g in self.monde.consoles():
            if g.identite == identite:
                return g.libelle
        return identite[6:].hex().upper()

    def _realite(self, a):
        if a.genre == "console":
            if not a.allume:
                return "éteinte"
            if not a.emet:
                return "démarre"
            return (f"émet gb-image-{a.identite[6:].hex().upper()}, {len(a.stations)} écran(s), "
                    + ("relié au central" if a.central_joint() else "sans central"))
        paire = self._nom_console(a.console) if a.appaire else None
        memoire = f"en mémoire : {paire}" if paire else "en mémoire : aucune paire"
        if not a.allume:
            return f"éteint ; {memoire}"
        if a.lien == appareils.CENTRAL:
            ou = "sur le réseau du central"
        elif a.lien is not None:
            ou = f"relié à {a.lien.libelle}"
        else:
            ou = "cherche un réseau"
        return f"{ou} ; {memoire}"

    def vue(self):
        liste = [{"cle": a.cle, "libelle": a.libelle, "allume": a.allume,
                  "realite": self._realite(a)} for a in self.monde.appareils.values()]
        allume = self.panneau.registre is not None
        liste.append({"cle": "central", "libelle": "Central (le programme)", "allume": allume,
                      "realite": "répond" if allume else "arrêté ; sa mémoire est sur le disque"})
        liste.append({"cle": "reseau", "libelle": "Réseau gb-central (la box)",
                      "allume": self.monde.reseau_central, "realite": ""})
        portees = []
        for a, b in self._paires():
            portees.append({"a": a[0], "b": b[0], "libelle": f"{a[1]} et {b[1]}",
                            "coupee": not self.monde.portee(a[0], b[0])})
        return {"appareils": liste, "portees": portees, "perte": self.monde.perte}

    def _paires(self):
        """Ce qu'on peut éloigner : chaque écran de chaque Game Boy, et chacun du
        central."""
        tous = list(self.monde.appareils.values())
        for e in self._ecrans():
            for g in self.monde.consoles():
                yield (e.cle, e.libelle), (g.cle, g.libelle)
        for a in tous:
            yield (a.cle, a.libelle), ("central", "le central")

    def commander(self, c):
        action = c["action"]
        if action == "allumer":
            cle, oui = c["cle"], c["oui"] is True
            if cle == "central":
                if oui and self.panneau.registre is None:
                    self.panneau.rallumer()
                    self.panneau.dire("[simulation] central rallumé")
                elif not oui:
                    self.panneau.eteindre()
                    self.panneau.dire("[simulation] central éteint")
                return
            if cle == "reseau":
                self.monde.reseau_central = oui
                quoi = "Réseau gb-central"
            else:
                a = self.monde.appareils[cle]
                (a.allumer if oui else a.eteindre)()
                quoi = a.libelle
            self.panneau.dire(f"[simulation] {quoi} : {'allumé' if oui else 'éteint'}")
        elif action == "portee":
            connues = {(a[0], b[0]) for a, b in self._paires()}
            if (c["a"], c["b"]) not in connues:
                raise ValueError("portée inconnue")
            self.monde.couper(c["a"], c["b"], c["coupee"] is True)
        elif action == "perte":
            taux = float(c["taux"])
            if not 0 <= taux <= 0.9:
                raise ValueError("taux")
            self.monde.perte = taux
        else:
            raise ValueError(action)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--ecrans", type=int, default=1, choices=range(1, 7), metavar="N")
    p.add_argument("--consoles", type=int, default=2, choices=range(1, 7), metavar="N")
    p.add_argument("--perte", type=float, default=0.0, help="paquets perdus, de 0 à 0.5")
    p.add_argument("--web-port", type=int, default=8246)
    p.add_argument("--neuf", action="store_true", help="oublier les paires et les noms")
    p.add_argument("--sans-navigateur", action="store_true")
    p.add_argument("--donnees", type=pathlib.Path,
                   default=stockage.dossier_par_defaut() / "simulation",
                   help="le dossier qui garde la mémoire du central et des écrans simulés")
    args = p.parse_args(argv)
    for flux in (sys.stdout, sys.stderr):
        flux.reconfigure(errors="replace")
    if not 0 <= args.perte <= 0.9:
        p.error("--perte va de 0 à 0.9")
    if args.neuf:
        for nom in ("central.json", "appareils.json"):
            try:
                (args.donnees / nom).unlink()
            except FileNotFoundError:
                pass

    try:
        banc = Banc(args.donnees, args.ecrans, args.consoles, args.perte,
                    web_port=args.web_port, afficher=lambda texte: print(texte, flush=True))
    except OSError as e:
        sys.exit(f"impossible de démarrer ({e}) : le port {args.web_port} est-il déjà pris ?")
    url = f"http://127.0.0.1:{banc.panneau.port_web}/"
    banc.panneau.dire(f"simulation prête : {url}")
    banc.demarrer()
    if not args.sans_navigateur:
        webbrowser.open(url)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        banc.fermer()
    return 0


if __name__ == "__main__":
    sys.exit(main())
