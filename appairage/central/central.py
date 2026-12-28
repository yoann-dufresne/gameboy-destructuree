#!/usr/bin/env python3
"""Le central : il montre les appareils, et change les paires (reseau.md §8).

Sous Windows, avec le Python de Windows (pas celui de WSL2) :

    py central\\central.py --navigateur

Sous Linux (Raspberry Pi) :

    python3 central/central.py --web-adresse 0.0.0.0

La page est à http://127.0.0.1:8246. Bibliothèque standard seulement. Ctrl-C
pour arrêter.
"""
import argparse
import pathlib
import platform
import socket
import sys
import time
import webbrowser

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import serveur  # noqa: E402
import stockage  # noqa: E402

PORT_WEB = 8246


def adresses_genantes():
    """Les adresses de cette machine prises par les réseaux des consoles (§8.4)."""
    try:
        adresses = socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        return []
    return [a for a in adresses if a.startswith(tuple(f"192.168.{n}." for n in range(4, 8)))]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--port", type=int, default=serveur.pai1.PORT, help="port UDP (4246)")
    p.add_argument("--web-port", type=int, default=PORT_WEB, help="port de la page (8246)")
    p.add_argument("--web-adresse", default="127.0.0.1",
                   help="0.0.0.0 pour ouvrir la page aux autres machines du réseau, "
                        "sans mot de passe (127.0.0.1)")
    p.add_argument("--donnees", type=pathlib.Path,
                   default=stockage.dossier_par_defaut() / "central.json",
                   help="le fichier qui garde les noms et les ordres en attente")
    p.add_argument("--navigateur", action="store_true", help="ouvrir la page")
    args = p.parse_args(argv)
    for flux in (sys.stdout, sys.stderr):
        flux.reconfigure(errors="replace")

    def afficher(texte):
        print(texte, flush=True)

    try:
        panneau = serveur.Panneau(args.donnees, udp=("0.0.0.0", args.port),
                                  web=(args.web_adresse, args.web_port), afficher=afficher)
    except OSError as e:
        sys.exit(f"impossible de démarrer ({e}) : un autre central tourne déjà ?")
    local = "127.0.0.1" if args.web_adresse in ("0.0.0.0", "127.0.0.1") else args.web_adresse
    url = f"http://{local}:{panneau.port_web}/"
    panneau.dire(f"central {serveur.registre.court(panneau.registre.identite)}, "
                 f"UDP {panneau.port_udp} : j'attends les appareils")
    panneau.dire(f"panneau : {url}   mémoire : {args.donnees}")
    if "microsoft" in platform.release().lower():
        panneau.dire("! ce Python est celui de WSL2 : les Pico ne l'atteindront sans doute "
                     "pas. Lancer python.exe")
    for a in adresses_genantes():
        panneau.dire(f"! {a} est dans les adresses des consoles (192.168.4 à 7) : "
                     "les écrans ne sauront pas joindre le central")
    panneau.demarrer()
    if args.navigateur:
        webbrowser.open(url)
    try:
        while True:  # un sommeil court laisse passer Ctrl-C sous Windows
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        panneau.fermer()
    return 0


if __name__ == "__main__":
    sys.exit(main())
