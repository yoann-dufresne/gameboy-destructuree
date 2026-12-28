#!/usr/bin/env python3
"""Le vrai central (central/registre.py) au bout d'un tube, pour simulation.cpp.

Une demande par ligne, une réponse par ligne. L'heure est en millisecondes.

    R <t> <adresse> <hexa>        un paquet reçu   -> <adresse>:<hexa> ...
    T <t>                         le temps passe   -> <adresse>:<hexa> ...
    C <t> <écran> <console>       choisir          -> « ok », ou « refus »
    V <t> <écran>                 ce que le panneau montre de cet écran :
                                  <présent> <situation> <console> <ordre en attente>
    N                             un central neuf, sans mémoire
    M                             un redémarrage : sa mémoire, et rien d'autre
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "central"))
import registre  # noqa: E402

IDENTITE = bytes.fromhex("C0C1C2C3C4C5C6C7")


def main():
    garde = {}

    def neuf(memoire=None):
        return registre.Registre(memoire, sauver=lambda m: garde.update(m=m), identite=IDENTITE)

    r = neuf()
    en_attente = []  # ce que choisir() veut envoyer aussitôt : part au prochain T

    def ligne(envois):
        return " ".join(f"{a}:{d.hex()}" for d, a in envois)

    for l in sys.stdin:
        m = l.split()
        t = float(m[1]) / 1000 if len(m) > 1 else 0.0
        if m[0] == "R":
            print(ligne(r.recevoir(bytes.fromhex(m[3]), int(m[2]), t)))
        elif m[0] == "T":
            print(ligne(en_attente + r.tic(t)))
            en_attente = []
        elif m[0] == "C":
            try:
                en_attente += r.choisir(bytes.fromhex(m[2]), bytes.fromhex(m[3]), t)
                print("ok")
            except registre.Refus as e:
                print("refus", e)
        elif m[0] == "V":
            e = next((e for e in r.vue(t)["ecrans"] if e["id"] == m[2]), None)
            if e is None:
                print("0 inconnu", "0" * 16, 0)
            else:
                print(int(e["present"]), e["situation"], e["console"] or "0" * 16,
                      int(e["ordre"] is not None))
        elif m[0] == "N":
            r, en_attente = neuf(), []
            print("ok")
        elif m[0] == "M":
            r, en_attente = neuf(garde["m"]), []
            print("ok")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
