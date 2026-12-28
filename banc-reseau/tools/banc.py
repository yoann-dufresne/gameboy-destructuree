#!/usr/bin/env python3
"""Le banc de coexistence, vu du PC : il règle les cartes, enregistre, et donne
le verdict en clair (reseau.md §7, tests R1 à R4).

    ./tools/banc.py ports                         # les cartes branchées, et qui elles sont
    ./tools/banc.py plan 3                        # points d'accès sur le plan à trois canaux
    ./tools/banc.py plan 1                        #   … ou à un seul canal
    ./tools/banc.py num /dev/ttyACM4 2            # un client ou un faux écran devient le n° 2
    ./tools/banc.py eco /dev/ttyACM5 2            # économie de la radio d'un client (0 à 3)
    ./tools/banc.py mesure --duree 600 --sortie r1-plan3.log
    ./tools/banc.py verdict r1-plan3.log
    ./tools/banc.py comparer r1-plan3.log r1-plan1.log
    ./tools/banc.py gb chercher                   # R4 : une commande à la fausse Game Boy
    ./tools/banc.py comparer r4-*.log             # R4 : tous les cas, contre la référence
    ./tools/banc.py simuler r1-bon --sortie /tmp/essai.log   # un enregistrement fabriqué

`mesure` lit toutes les cartes Raspberry Pi branchées en USB, remet leurs
compteurs à zéro, puis enregistre leurs lignes `BNC …` avec l'heure du PC.
`verdict` reconnaît seul le test enregistré, R1, R2, R3 ou R4, à ce qu'il contient.

Les seuils sont écrits ici, avant la mesure, avec ce qui les justifie : ce sont
des propositions, que la première mesure peut corriger, pas le résultat qu'on
espérait.

Dépendance : pyserial, pour ports, plan, num, gb et mesure.
"""
import argparse
import math
import os
import queue
import random
import sys
import threading
import time

# ⚠️ La copie de BANC_BORNES_US de firmware/commun/banc.h : bornes supérieures
# des seaux, en µs ; le dernier seau prend le reste. tools/test_banc.py vérifie
# qu'elles restent identiques.
BORNES_US = [500, 1000, 1500, 2000, 3000, 4000, 5000, 6000,
             8000, 10000, 12000, 15000, 20000, 25000, 30000, 40000,
             50000, 60000, 80000, 100000, 150000, 200000, 300000, 500000]

# ─────────────────────────────────────────────────── les exigences des modules
#
# Image (reseau.md §2.1, module écran) : quelques millisecondes et aucun gel.
IMAGE_PERTE_MAX = 0.0001     # une image sur 10 000 : ce que la tête a vu, via une box, le 29/09
IMAGE_GELS_MAX = 0           # aucun intervalle de plus de 50 ms entre deux images d'une copie
IMAGE_RTT_MEDIANE_MS = 5     # le sniffer mesure 1,85 ms en moyenne, en direct (08/10/2026)
IMAGE_RTT_P99_MS = 20
# Son (module son, plan-de-tests T4.2 et §7) : moins de 0,1 % de pertes ; le
# tampon du haut-parleur, 20 à 50 ms, doit absorber la gigue.
SON_PERTE_MAX = 0.001
SON_TAMPON_COURT_MS = 20
SON_TAMPON_LONG_MS = 50
# Manettes (module manette, T3.4) : médiane 10 ms, 99 % sous 30 ms, d'un bout
# à l'autre. Le banc mesure l'ALLER-RETOUR, qui majore l'aller : un aller-retour
# dans les seuils les tient a fortiori.
MANETTE_MEDIANE_MS = 10
MANETTE_P99_MS = 30
MANETTE_PERTE_MAX = 0.01
# Cartouche (module cartouche §9) : 1 Mo en une seconde environ.
CARTOUCHE_BON_MS = 2000
CARTOUCHE_ACCEPTABLE_MS = 5000
# R2 : une tranche part toutes les 35 lignes, 3,8 ms. Émettre ses copies doit
# prendre moins, sinon la file de tranches déborde et la capture perd des images.
TRANCHE_BUDGET_US = 3805

# R4 (reseau.md §8.5) : aucun gel de plus que sans central. La référence est
# mesurée le même jour, au même endroit ; elle-même doit tenir les seuils de l'image.
R4_COUPURE_MIN_S = 20        # le central absent moins longtemps : la recherche n'est pas éprouvée
R4_JOINT_MIN_S = 60          # de même pour le central allumé
R4_DUREE_MIN_S = 280         # un gel rare se cache dans une mesure courte
R4_ACCUEILS_MIN = 0.9        # part des PRESENCE auxquelles le central répond
# Changer de Game Boy : du dernier affichage de l'ancienne au premier de la
# nouvelle. Aucune exigence n'existe ; proposition : 5 s se supportent, 10 s non.
CHANGEMENT_BON_MS = 5000
CHANGEMENT_ACCEPTABLE_MS = 10000
SANS_PAIRE = "0" * 16

CADENCE_IMAGE = 59.727
COPIES = 4

PLAN_TROIS = {"image": 11, "son": 1, "manettes": 6, "cartouche": 6}


def fr(x, decimales=1):
    """Un nombre à la française : virgule décimale."""
    return f"{x:.{decimales}f}".replace(".", ",")


def pct(x, decimales=3):
    return fr(100 * x, decimales) + " %"


# ─────────────────────────────────────────────────────────────── les lignes

def lire_histo(texte):
    """« 3:12,4:5 » → [0, 0, 0, 12, 5, 0…] ; « - » → que des zéros."""
    h = [0] * (len(BORNES_US) + 1)
    if texte and texte != "-":
        for paire in texte.split(","):
            i, n = paire.split(":")
            h[int(i)] += int(n)
    return h


TEXTES = {"id", "console", "nom", "bssid"}  # une identité peut n'avoir que des chiffres


def lire_valeur(cle, v):
    if cle in TEXTES:
        return v
    if cle == "rtt":
        return lire_histo(v)
    if ":" in v and "," in v:  # bus_maitre : « ok:12,ecr:0,… »
        return {k: int(x) for k, x in (p.split(":") for p in v.split(","))}
    try:
        return int(v)
    except ValueError:
        return v


def lire_ligne(texte):
    """« BNC role=ap res=image t=12 … » → dict, ou None."""
    i = texte.find("BNC ")
    if i < 0:
        return None
    d = {}
    for jeton in texte[i + 4:].split():
        if "=" in jeton:
            cle, v = jeton.split("=", 1)
            d[cle] = lire_valeur(cle, v)
    return d if "role" in d else None


class Enregistrement:
    """Les lignes d'une séance, rangées par carte."""

    def __init__(self, lignes):
        self.series = {}         # clé → [(t_pc, dict)]
        self.demarrages = []     # (t_pc, carte) : un redémarrage pendant la mesure
        self.t0 = self.t1 = None
        vus = set()
        for t, port, d in lignes:
            if self.t0 is None:
                self.t0 = t
            self.t1 = t
            if "evenement" in d:
                if d["evenement"] == "demarrage":
                    self.demarrages.append((t, f"{d['role']} {d.get('res', '')} {port}"))
                continue
            role = d["role"]
            if role == "client":
                # Un client relié au PC imprime son bilan, que son point d'accès
                # relaie aussi : on ne le compte qu'une fois.
                cle_unique = (d.get("res"), d.get("num"), d.get("ct"))
                if cle_unique in vus:
                    continue
                vus.add(cle_unique)
                cle = ("client", d.get("res"), d.get("num"))
            elif role == "ap":
                cle = ("ap", d.get("res"))
            elif role == "faux_ecran":
                cle = ("faux_ecran", d.get("num"))
            elif role == "sniffer_ecran":
                cle = ("sniffer_ecran", d.get("ip"))
            elif role in ("fausse_gb", "ecran_paires"):
                cle = (role, d.get("id"))
            elif role == "bus_esclave":
                cle = ("bus_esclave", d.get("a"))
            else:
                cle = (role,)
            self.series.setdefault(cle, []).append((t, d))

    @property
    def duree(self):
        return (self.t1 - self.t0) if self.t0 is not None else 0.0

    def serie(self, *cle):
        return self.series.get(tuple(cle), [])

    def cles(self, role):
        return sorted((k for k in self.series if k[0] == role), key=str)


def lire_fichier(chemin):
    lignes = []
    with open(chemin, encoding="utf-8", errors="replace") as f:
        for brut in f:
            morceaux = brut.rstrip("\n").split(" ", 2)
            if len(morceaux) < 3:
                continue
            try:
                t = float(morceaux[0])
            except ValueError:
                continue
            d = lire_ligne(morceaux[2])
            if d is not None:
                lignes.append((t, morceaux[1], d))
    return Enregistrement(lignes)


# ───────────────────────────────────────────────────────────── les calculs

def cumul(serie, cle):
    """L'accroissement d'un compteur cumulé sur la séance. Une baisse est une
    remise à zéro ou un redémarrage : on repart de la nouvelle valeur."""
    total, avant = 0, None
    for _, d in serie:
        v = d.get(cle)
        if not isinstance(v, int):
            continue
        if avant is not None:
            total += v - avant if v >= avant else v
        avant = v
    return total


def cumul_histo(serie, cle="rtt"):
    h = [0] * (len(BORNES_US) + 1)
    avant = None
    for _, d in serie:
        v = d.get(cle)
        if not isinstance(v, list):
            continue
        if avant is not None:
            baisse = any(a > b for a, b in zip(avant, v))
            for i, (a, b) in enumerate(zip(avant, v)):
                h[i] += b if baisse else b - a
        avant = v
    return h


def centile(h, p):
    """Le retard sous lequel tombe la fraction p des mesures, en ms : la borne
    haute de son seau, donc une majoration. None si aucune mesure."""
    total = sum(h)
    if not total:
        return None
    seuil, cumule = p * total, 0
    for i, n in enumerate(h):
        cumule += n
        if cumule >= seuil:
            return BORNES_US[i] / 1000 if i < len(BORNES_US) else float("inf")
    return float("inf")


def ms(x):
    if x is None:
        return "—"
    if x == float("inf"):
        return "> 500 ms"
    return f"≤ {fr(x, 1)} ms"


class Verdict:
    """Une liste de constats : ✅ tenu, ⚠️ à surveiller, ❌ non tenu, ❔ pas éprouvé."""

    def __init__(self, titre):
        self.titre = titre
        self.constats = []
        self.chiffres = {}

    def ok(self, texte):
        self.constats.append(("✅", texte))

    def attention(self, texte):
        self.constats.append(("⚠️ ", texte))

    def echec(self, texte):
        self.constats.append(("❌", texte))

    def manque(self, texte):
        self.constats.append(("❔", texte))

    def selon(self, tenu, texte):
        (self.ok if tenu else self.echec)(texte)

    @property
    def tenu(self):
        return all(s != "❌" for s, _ in self.constats)

    @property
    def concluant(self):
        return all(s != "❔" for s, _ in self.constats)

    def imprimer(self):
        print(f"\n  {self.titre}")
        for symbole, texte in self.constats:
            print(f"    {symbole} {texte}")


# ─────────────────────────────────────────────────────────────── R1

def rafales(enr):
    """Les instants (heure du PC) où la cartouche copiait."""
    return [t for t, d in enr.serie("ap", "cartouche") if d.get("rafale") == 1]


def pendant(t, instants, avant=1.5, apres=0.5):
    return any(t - avant <= x <= t + apres for x in instants)


def r1_image(enr, v, instants_rafale):
    ap = enr.serie("ap", "image")
    clients = enr.cles("client")
    clients = [k for k in clients if k[1] == "image"]
    if not ap:
        v.echec("aucune ligne du point d'accès image : est-il branché au PC ?")
        return
    if not clients:
        v.echec(f"aucun bilan de l'écran : le client n'est pas associé "
                f"(stations vues par le point d'accès : {ap[-1][1].get('sta', '?')})")
        return
    completes = sum(cumul(enr.series[k], "completes") for k in clients)
    incompletes = sum(cumul(enr.series[k], "incompletes") for k in clients)
    gels = sum(cumul(enr.series[k], "trous50") for k in clients)
    images = completes + incompletes
    perte = incompletes / images if images else 1.0
    h = cumul_histo(ap)
    med, p99 = centile(h, 0.5), centile(h, 0.99)
    v.chiffres.update(images=images, perte=perte, gels=gels, mediane=med, p99=p99)
    attendu = CADENCE_IMAGE * COPIES * enr.duree
    if images < 0.9 * attendu:
        v.attention(f"{images} images reçues pour {int(attendu)} attendues en "
                    f"{fr(enr.duree, 0)} s : le trafic n'a pas tourné tout le temps")
    v.selon(perte <= IMAGE_PERTE_MAX,
            f"images perdues : {incompletes} sur {images}, {pct(perte)} "
            f"(au plus {pct(IMAGE_PERTE_MAX, 2)})")
    v.selon(gels <= IMAGE_GELS_MAX,
            f"gels de plus de 50 ms : {gels} (aucun admis)")
    v.selon(med is not None and med <= IMAGE_RTT_MEDIANE_MS and p99 <= IMAGE_RTT_P99_MS,
            f"aller-retour : médiane {ms(med)}, 99 % {ms(p99)} "
            f"(au plus {IMAGE_RTT_MEDIANE_MS} et {IMAGE_RTT_P99_MS} ms)")
    if cumul(ap, "retards"):
        v.attention(f"le point d'accès a pris du retard {cumul(ap, 'retards')} fois : "
                    "le trafic émis est en dessous du vrai")
    if instants_rafale:
        for k in clients:
            serie = enr.series[k]
            perdues = [0, 0]
            secondes = [0, 0]
            for (t, d), (_, d0) in zip(serie[1:], serie):
                i = 1 if pendant(t, instants_rafale) else 0
                secondes[i] += 1
                perdues[i] += max(0, d.get("incompletes", 0) - d0.get("incompletes", 0))
                perdues[i] += max(0, d.get("trous50", 0) - d0.get("trous50", 0))
            v.chiffres["pendant_rafales"] = perdues[1]
            texte = (f"pendant les copies de cartouche ({secondes[1]} s) : "
                     f"{perdues[1]} image(s) perdue(s) ou gel(s) ; hors copies : {perdues[0]}")
            (v.ok if perdues[1] == 0 else v.attention)(texte)


def r1_son(enr, v, instants_rafale):
    clients = [k for k in enr.cles("client") if k[1] == "son"]
    if not enr.serie("ap", "son"):
        v.echec("aucune ligne du point d'accès son : est-il branché au PC ?")
        return
    if not clients:
        v.echec("aucun bilan du haut-parleur : le client n'est pas associé")
        return
    recus = sum(cumul(enr.series[k], "recus") for k in clients)
    perdus = sum(cumul(enr.series[k], "perdus") for k in clients)
    total = recus + perdus
    perte = perdus / total if total else 1.0
    gigues = sorted(d.get("gigue_us", 0) for k in clients for _, d in enr.series[k][1:])
    gigue_max = gigues[-1] / 1000 if gigues else None
    v.chiffres.update(blocs=total, perte=perte, gigue_max=gigue_max)
    attendu = COPIES * 200 * enr.duree
    if total < 0.9 * attendu:
        v.attention(f"{total} blocs pour {int(attendu)} attendus : le trafic n'a pas "
                    "tourné tout le temps")
    v.selon(perte < SON_PERTE_MAX,
            f"blocs perdus : {perdus} sur {total}, {pct(perte)} (moins de {pct(SON_PERTE_MAX, 1)})")
    if gigue_max is None:
        v.echec("aucune mesure de gigue")
    elif gigue_max <= SON_TAMPON_COURT_MS:
        v.ok(f"gigue la plus forte sur une seconde : {fr(gigue_max)} ms : "
             f"un tampon de {SON_TAMPON_COURT_MS} ms suffit")
    elif gigue_max <= SON_TAMPON_LONG_MS:
        v.attention(f"gigue la plus forte sur une seconde : {fr(gigue_max)} ms : "
                    f"il faut un tampon de {SON_TAMPON_LONG_MS} ms, le haut du budget")
    else:
        v.echec(f"gigue la plus forte sur une seconde : {fr(gigue_max)} ms : "
                f"au-delà des {SON_TAMPON_LONG_MS} ms du budget")
    if instants_rafale and gigues:
        pire = [0.0, 0.0]
        for k in clients:
            for t, d in enr.series[k][1:]:
                i = 1 if pendant(t, instants_rafale) else 0
                pire[i] = max(pire[i], d.get("gigue_us", 0) / 1000)
        texte = (f"gigue pendant les copies de cartouche : {fr(pire[1])} ms ; "
                 f"hors copies : {fr(pire[0])} ms")
        (v.ok if pire[1] <= SON_TAMPON_COURT_MS else v.attention)(texte)


def r1_manettes(enr, v):
    ap = enr.serie("ap", "manettes")
    clients = [k for k in enr.cles("client") if k[1] == "manettes"]
    if not ap:
        v.echec("aucune ligne du point d'accès manettes : est-il branché au PC ?")
        return
    if not clients:
        v.echec("aucun bilan des manettes : le client n'est pas associé")
        return
    h = [0] * (len(BORNES_US) + 1)
    for k in clients:
        h = [a + b for a, b in zip(h, cumul_histo(enr.series[k]))]
    med, p99 = centile(h, 0.5), centile(h, 0.99)
    recus, perdus = cumul(ap, "recus"), cumul(ap, "perdus")
    perte_aller = perdus / (recus + perdus) if recus + perdus else 1.0
    accuses_emis = cumul(ap, "emis")
    accuses_recus = sum(cumul(enr.series[k], "acc") for k in clients)
    perte_retour = (1 - accuses_recus / accuses_emis) if accuses_emis else 1.0
    eco = enr.series[clients[0]][-1][1].get("eco", 0)
    v.chiffres.update(mediane=med, p99=p99, perte=perte_aller)
    v.selon(med is not None and med <= MANETTE_MEDIANE_MS and p99 <= MANETTE_P99_MS,
            f"aller-retour : médiane {ms(med)}, 99 % {ms(p99)} "
            f"(au plus {MANETTE_MEDIANE_MS} et {MANETTE_P99_MS} ms, majorant de l'aller)")
    v.selon(perte_aller < MANETTE_PERTE_MAX,
            f"paquets perdus vers la console : {perdus} sur {recus + perdus}, {pct(perte_aller)}")
    (v.ok if perte_retour < MANETTE_PERTE_MAX else v.attention)(
        f"accusés perdus vers la manette : {pct(max(0.0, perte_retour))}")
    if eco:
        v.attention(f"radio de la manette en économie (mode {eco}) : c'est l'accusé, vers "
                    "la manette, qui attend ; l'aller seul est plus court")


def r1_cartouche(enr, v):
    ap = enr.serie("ap", "cartouche")
    if not ap:
        v.echec("aucune ligne du point d'accès cartouche : est-il branché au PC ?")
        return
    durees, avant = [], None
    for _, d in ap:
        n = d.get("copies", 0)
        if avant is not None and n > avant:
            durees.append(d.get("duree_ms", 0))
        avant = n
    abandons, faux = cumul(ap, "abandons"), cumul(ap, "faux")
    v.chiffres.update(copies=len(durees), duree_max=max(durees) if durees else None)
    if not durees:
        v.echec("aucune copie de 1 Mo terminée : le lecteur est-il associé ?")
        return
    pire = max(durees)
    texte = (f"{len(durees)} copies de 1 Mo : de {fr(min(durees) / 1000, 2)} à "
             f"{fr(pire / 1000, 2)} s (environ 1 s attendue)")
    if pire <= CARTOUCHE_BON_MS:
        v.ok(texte)
    elif pire <= CARTOUCHE_ACCEPTABLE_MS:
        v.attention(texte + " : acceptable, la console attend plus longtemps")
    else:
        v.echec(texte)
    v.selon(abandons == 0, f"copies abandonnées : {abandons}")
    v.selon(faux == 0, f"blocs abîmés : {faux}")
    redem = cumul(ap, "redemandes")
    if redem:
        v.attention(f"{redem} fenêtre(s) redemandée(s) : des blocs se sont perdus en route")


def plan_vu(enr):
    canaux = {}
    for res in PLAN_TROIS:
        s = enr.serie("ap", res)
        if s:
            canaux[res] = s[-1][1].get("canal")
    if canaux and len(set(canaux.values())) == 1:
        return f"plan à un canal ({next(iter(canaux.values()))})", canaux
    if canaux == PLAN_TROIS:
        return "plan à trois canaux (11, 1, 6, 6)", canaux
    return "canaux " + ", ".join(f"{k} {c}" for k, c in canaux.items()), canaux


def verdict_r1(enr):
    instants = rafales(enr)
    resultats = []
    for nom, fonction in (("image", r1_image), ("son", r1_son)):
        v = Verdict(f"Réseau {nom}")
        fonction(enr, v, instants)
        resultats.append(v)
    for nom, fonction in (("manettes", r1_manettes), ("cartouche", r1_cartouche)):
        v = Verdict(f"Réseau {nom}")
        fonction(enr, v)
        resultats.append(v)
    return resultats


# ─────────────────────────────────────────────────────────────── R2

def verdict_r2(enr):
    resultats = []
    sn = enr.serie("sniffer")
    v = Verdict("Le sniffer, point d'accès du réseau image")
    if not sn:
        v.echec("aucune ligne du sniffer : compilé avec -DPOINT_ACCES=ON, et branché au PC ?")
    else:
        dernier = sn[-1][1]
        for cle, texte in (("tranches_perdues", "tranches perdues, file pleine : la boucle n'a pas suivi"),
                           ("perdues", "images capturées jamais lues par la boucle"),
                           ("douteuses", "images douteuses à la capture"),
                           ("echecs", "émissions refusées par lwIP")):
            n = cumul(sn, cle)
            v.selon(n == 0, f"{texte} : {n}")
        emission = max(d.get("emission_max_us", 0) for _, d in sn)
        marge = 1 - emission / TRANCHE_BUDGET_US
        texte = (f"émettre une tranche et ses copies : {fr(emission / 1000, 2)} ms au plus, "
                 f"pour {fr(TRANCHE_BUDGET_US / 1000, 2)} ms entre deux tranches "
                 f"(marge {pct(marge, 0)})")
        if emission < TRANCHE_BUDGET_US / 2:
            v.ok(texte)
        elif emission < TRANCHE_BUDGET_US:
            v.attention(texte + " : marge mince")
        else:
            v.echec(texte)
        v.chiffres.update(ecrans=dernier.get("ecrans"), emission_max_us=emission)
        if dernier.get("refuses"):
            v.attention(f"{dernier['refuses']} écran(s) refusé(s) : plus de quatre se sont signalés")
    resultats.append(v)

    for k in enr.cles("faux_ecran"):
        serie = enr.series[k]
        v = Verdict(f"Faux écran n° {k[1]}")
        completes, incompletes = cumul(serie, "completes"), cumul(serie, "incompletes")
        gels = cumul(serie, "trous50")
        images = completes + incompletes
        perte = incompletes / images if images else 1.0
        attendu = CADENCE_IMAGE * enr.duree
        if images < 0.9 * attendu:
            v.attention(f"{images} images reçues pour {int(attendu)} attendues : "
                        "associé tout le temps ?")
        v.selon(perte <= IMAGE_PERTE_MAX,
                f"images perdues : {incompletes} sur {images}, {pct(perte)}")
        v.selon(gels <= IMAGE_GELS_MAX, f"gels de plus de 50 ms : {gels}")
        v.chiffres.update(images=images, perte=perte, gels=gels)
        resultats.append(v)

    for k in enr.cles("sniffer_ecran"):
        d = enr.series[k][-1][1]
        v = Verdict(f"Aller-retour vers {k[1]}, mesuré par le sniffer")
        moy = d.get("rtt_moy_us", 0) / 1000
        v.selon(d.get("rtt_n", 0) > 0 and moy <= IMAGE_RTT_MEDIANE_MS,
                f"moyenne {fr(moy, 2)} ms, au pire {fr(d.get('rtt_max_us', 0) / 1000, 1)} ms, "
                f"sur {d.get('rtt_n', 0)} accusés")
        resultats.append(v)
    return resultats


# ─────────────────────────────────────────────────────────────── R3

def verdict_r3(enr):
    resultats = []
    maitre = enr.serie("bus_maitre")
    v = Verdict("Le maître du bus (l'injecteur)")
    if not maitre:
        v.echec("aucune ligne du maître : est-il branché au PC ?")
        resultats.append(v)
        return resultats
    cycles = cumul(maitre, "cycles")
    attendu = enr.duree * 1e6 / 20000
    if cycles < 0.95 * attendu:
        v.attention(f"{cycles} interrogations pour {int(attendu)} attendues")
    for esclave in ("sniffer", "son", "doublure"):
        serie = [(t, d[esclave]) for t, d in maitre if isinstance(d.get(esclave), dict)]
        if not serie:
            v.echec(f"{esclave} : jamais interrogé")
            continue
        ok = cumul(serie, "ok")
        erreurs = {c: cumul(serie, c) for c in ("ecr", "lec", "crc", "seq")}
        refus = serie[-1][1].get("refus", 0)
        detail = ", ".join(f"{c} {n}" for c, n in erreurs.items())
        v.selon(sum(erreurs.values()) == 0 and refus == 0 and ok > 0,
                f"{esclave} : {ok} échanges réussis ; erreurs : {detail} ; "
                f"ordres refusés par l'esclave : {refus}")
        if esclave == "doublure":
            feux = cumul(serie, "feux")
            v.selon(feux > 0, f"le feu vert de la doublure a basculé {feux} fois")
    resultats.append(v)
    for k in enr.cles("bus_esclave"):
        serie = enr.series[k]
        v = Verdict(f"Esclave {k[1]}")
        inc, refus = cumul(serie, "incoherents"), cumul(serie, "refus")
        v.selon(inc == 0 and refus == 0,
                f"{cumul(serie, 'recus')} ordres reçus ; refusés : {refus} ; "
                f"intacts au CRC mais faux : {inc}")
        resultats.append(v)
    return resultats


# ─────────────────────────────────────────────────────────────── R4

RECHERCHES = {0: "sans central", 1: "par adresse et canal", 2: "en balayant"}
CAS = {
    "sans": "sans central, la référence",
    "jamais": "le central n'a jamais été joint",
    "allume": "central allumé",
    "coupure": "central éteint puis rallumé",
    "perdu": "central éteint, pas revenu",
}


def majorite(valeurs):
    """La valeur la plus fréquente, zéros exclus ; 0 s'il n'y a rien. Pendant une
    recherche, la puce peut rapporter un instant le canal qu'elle écoute."""
    valeurs = [v for v in valeurs if v]
    return max(set(valeurs), key=valeurs.count) if valeurs else 0


def cas_r4(gb):
    """Ce que la fausse Game Boy a vécu, d'après ses seules lignes."""
    d = gb[-1][1]
    absences, debut = [], None
    joint_s = 0.0
    deja = False
    for (t0, a), (t1, b) in zip(gb, gb[1:]):
        if a.get("relie"):
            deja = True
            joint_s += t1 - t0
            if not b.get("relie"):
                debut = t1
        elif b.get("relie") and debut is not None:
            absences.append((debut, t1))
            debut = None
    deja = deja or bool(gb[-1][1].get("relie"))
    longues = [a for a in absences if a[1] - a[0] >= R4_COUPURE_MIN_S]
    recherche = d.get("central", 0)
    canal, canal_sta = d.get("canal", 0), majorite([x.get("canal_sta") for _, x in gb])
    if recherche == 0:
        cas = "sans"
    elif not deja:
        cas = "jamais"
    elif debut is not None and gb[-1][0] - debut >= R4_COUPURE_MIN_S:
        cas = "perdu"
    elif longues:
        cas = "coupure"
    else:
        cas = "allume"
    # Jamais joint : son canal se sait encore par la recherche qui a gardé l'adresse.
    canal_central = canal_sta or (d.get("canal_central", 0) if recherche == 1 else 0)
    return {"cas": cas, "recherche": recherche, "canal": canal, "canal_central": canal_central,
            "autre_canal": bool(canal_central) and canal_central != canal,
            "absences": absences, "absent_depuis": debut, "joint_s": joint_s}


def titre_cas(c):
    if c["cas"] == "sans":
        return f"{CAS['sans']} (image sur le canal {c['canal']})"
    ou = (f"canal {c['canal_central']}, image sur le {c['canal']}" if c["autre_canal"]
          else f"même canal que l'image, le {c['canal']}")
    return f"{CAS[c['cas']]}, cherché {RECHERCHES[c['recherche']]} ({ou})"


def images_r4(enr, role, v, chiffres, canal_change=False):
    """Pertes et gels d'un écran, contre les seuils de l'image."""
    for k in enr.cles(role):
        serie = enr.series[k]
        completes, incompletes = cumul(serie, "completes"), cumul(serie, "incompletes")
        gels = cumul(serie, "trous50")
        images = completes + incompletes
        perte = incompletes / images if images else 1.0
        pire = max(d.get("gel_max_ms", 0) for _, d in serie)
        chiffres["images"] = chiffres.get("images", 0) + images
        chiffres["incompletes"] = chiffres.get("incompletes", 0) + incompletes
        chiffres["gels"] = chiffres.get("gels", 0) + gels
        chiffres["gel_max_ms"] = max(chiffres.get("gel_max_ms", 0), pire)
        duree = serie[-1][0] - serie[0][0]
        attendu = CADENCE_IMAGE * duree
        if not canal_change and images < 0.98 * attendu:
            v.echec(f"{images} images reçues pour {int(attendu)} attendues : l'écran a passé "
                    "du temps sans image")
        v.selon(perte <= IMAGE_PERTE_MAX,
                f"images perdues : {incompletes} sur {images}, {pct(perte)} "
                f"(au plus {pct(IMAGE_PERTE_MAX, 2)})")
        v.selon(gels <= IMAGE_GELS_MAX,
                f"gels de plus de 50 ms : {gels}" +
                (f", le plus long {pire} ms, en tout {fr(cumul(serie, 'gel_ms') / 1000)} s"
                 if gels else ""))
        if cumul(serie, "reco"):
            v.attention(f"l'écran a perdu puis rejoint le réseau {cumul(serie, 'reco')} fois")


def gels_par_phase(enr, c, gb):
    """Les secondes où l'écran a vu un gel ou une perte, central joint ou absent."""
    absences = list(c["absences"])
    if c["absent_depuis"] is not None:
        absences.append((c["absent_depuis"], gb[-1][0]))
    compte = {"joint": 0, "absent": 0}
    for k in enr.cles("faux_ecran"):
        serie = enr.series[k]
        for (_, a), (t, b) in zip(serie, serie[1:]):
            if any(b.get(x, 0) > a.get(x, 0) for x in ("trous50", "incompletes")):
                # La perte du lien et le retour comptent avec l'absence : deux
                # secondes de marge, le temps d'être rapportés.
                absent = any(d - 2 <= t <= f + 2 for d, f in absences)
                compte["absent" if absent else "joint"] += 1
    return compte


def verdict_r4(enr):
    resultats = []
    consoles = enr.cles("fausse_gb")
    paires = bool(enr.cles("ecran_paires"))
    if not consoles:
        v = Verdict("La fausse Game Boy")
        v.echec("aucune ligne de la fausse Game Boy : est-elle branchée au PC ?")
        return [v]

    for k in consoles:
        gb = enr.series[k]
        c = cas_r4(gb)
        d = gb[-1][1]
        v = Verdict(f"Fausse Game Boy {str(k[1])[-4:]} : {titre_cas(c)}")
        v.chiffres["cas"] = c

        if c["cas"] == "jamais":
            aide = {"BADAUTH": "mot de passe refusé", "NONET": "réseau introuvable",
                    "NOIP": "associé, mais sans adresse"}.get(d.get("lien"), f"état {d.get('lien')}")
            if c["recherche"] == 1 and not d.get("canal_central"):
                aide = "adresse inconnue, commencer par « gb chercher »"
            v.manque(f"le central n'a jamais été joint ({aide}) : ce cas n'est pas éprouvé")
        elif c["cas"] != "sans":
            presences, accueils = cumul(gb, "presences"), cumul(gb, "accueils")
            texte = (f"central joint {fr(c['joint_s'], 0)} s ; il a répondu à {accueils} "
                     f"PRESENCE sur {presences}")
            if not accueils:
                v.manque(texte + " : le programme tourne-t-il, avec le Python de Windows ? "
                                 "Le pare-feu laisse-t-il entrer l'UDP 4246 ?")
            elif c["cas"] == "allume" and c["joint_s"] < R4_JOINT_MIN_S:
                v.manque(texte + f" : il faut {R4_JOINT_MIN_S} s au moins")
            elif accueils < R4_ACCUEILS_MIN * presences:
                v.attention(texte + " : le programme s'est-il arrêté ? Pour le cas « éteint », "
                                    "c'est le réseau du central qu'il faut couper")
            else:
                v.ok(texte)
            for debut, fin in c["absences"]:
                v.ok(f"central perdu à {fr(debut - enr.t0, 0)} s, retrouvé seul "
                     f"{fr(fin - debut, 0)} s plus tard")
            if c["cas"] == "perdu":
                v.manque("central perdu et pas retrouvé : resté éteint, ou jamais rejoint "
                         "à son retour ?")
        if d.get("conflit"):
            v.echec("le réseau du central est en 192.168.4.x, comme celui de l'image : "
                    "en changer (reseau.md §8.4)")
        if c["recherche"] and d.get("itinerance") == -1:
            v.attention("la puce ne confirme pas qu'elle a cessé de chercher seule un "
                        "meilleur réseau : elle a pu balayer d'elle-même")

        reel = majorite([x.get("canal_ap") for _, x in gb])
        if reel and reel != c["canal"]:
            v.echec(f"le réseau de l'image est passé seul du canal {c['canal']} au {reel} : "
                    "la puce ne tient pas deux canaux")
        n = cumul(gb, "tranches_perdues")
        emission = max(x.get("emission_max_us", 0) for _, x in gb[1:] or gb)
        bloque = max(x.get("bloque_max_us", 0) for _, x in gb)
        v.chiffres.update(emission_max_us=emission, bloque_max_us=bloque, tranches_perdues=n)
        v.selon(n == 0, f"tranches perdues avant l'émission, file pleine : {n}")
        texte = (f"émettre une tranche : {fr(emission / 1000, 2)} ms au plus, pour "
                 f"{fr(TRANCHE_BUDGET_US / 1000, 2)} ms entre deux ; "
                 f"{cumul(gb, 'hors_budget')} hors budget")
        (v.ok if emission < TRANCHE_BUDGET_US else v.attention)(texte)
        if c["recherche"]:
            v.ok(f"{cumul(gb, 'essais')} demande(s) d'association, qui ont bloqué le Pico "
                 f"{fr(bloque / 1000)} ms au plus")
        if cumul(gb, "echecs"):
            v.attention(f"émissions refusées par lwIP : {cumul(gb, 'echecs')}")
        if not paires:
            med = centile(cumul_histo(gb), 0.5)
            p99 = centile(cumul_histo(gb), 0.99)
            (v.ok if med is not None and med <= IMAGE_RTT_MEDIANE_MS and p99 <= IMAGE_RTT_P99_MS
             else v.attention)(f"aller-retour avec l'écran : médiane {ms(med)}, 99 % {ms(p99)}")
            v.chiffres["p99"] = p99
        resultats.append(v)

    if paires:
        for k in enr.cles("ecran_paires"):
            resultats.append(verdict_paires(enr, k))
        return resultats

    c = resultats[0].chiffres["cas"]
    v = Verdict("L'écran")
    if not enr.cles("faux_ecran"):
        v.echec("aucune ligne du faux écran : est-il branché au PC ?")
    else:
        images_r4(enr, "faux_ecran", v, v.chiffres)
        phases = gels_par_phase(enr, c, enr.series[consoles[0]])
        if c["cas"] in ("coupure", "perdu") and sum(phases.values()):
            v.attention(f"secondes touchées : {phases['absent']} pendant que le central était "
                        f"absent, {phases['joint']} pendant qu'il était joint")
        if enr.duree < R4_DUREE_MIN_S:
            v.attention(f"{fr(enr.duree / 60)} min de mesure : 5 au moins, 10 de préférence")
    resultats.append(v)
    return resultats


def verdict_paires(enr, cle):
    """Deuxième partie : l'écran qui passe d'une Game Boy à l'autre."""
    serie = enr.series[cle]
    v = Verdict(f"L'écran {str(cle[1])[-4:]}, qui change de Game Boy")
    chgs, premiers = [], 0
    for (_, a), (_, b) in zip(serie, serie[1:]):
        if b.get("changements", 0) <= a.get("changements", 0):
            continue
        # Sa Game Boy d'avant : personne, au premier appairage.
        avant = [d for _, d in serie if d.get("ordre", 0) < b.get("chg_ordre", 0)]
        if avant and avant[-1].get("console") == SANS_PAIRE:
            premiers += 1
        else:
            chgs.append(b)
    abandons = cumul(serie, "abandons")
    if premiers:
        v.ok(f"premier appairage, depuis le central : {premiers}")
    if not chgs:
        v.manque("aucun changement d'une Game Boy à l'autre : le faux central tourne-t-il avec "
                 "--alterner ?")
    else:
        noirs = sorted(d["chg_noir_ms"] for d in chgs)
        mediane, pire = noirs[len(noirs) // 2], noirs[-1]
        v.chiffres.update(changements=len(chgs), noir_mediane_ms=mediane, noir_max_ms=pire)
        texte = (f"{len(chgs)} changements ; sans image pendant {fr(mediane / 1000)} s en médiane, "
                 f"{fr(pire / 1000)} s au pire")
        if pire <= CHANGEMENT_BON_MS:
            v.ok(texte)
        elif pire <= CHANGEMENT_ACCEPTABLE_MS:
            v.attention(texte + f" : au-delà des {CHANGEMENT_BON_MS // 1000} s visées")
        else:
            v.echec(texte + f" : {CHANGEMENT_ACCEPTABLE_MS // 1000} s au plus")

        def etape(cle_fin, cle_debut=None):
            x = sorted(d[cle_fin] - (d[cle_debut] if cle_debut else 0) for d in chgs)
            return fr(x[len(x) // 2] / 1000, 2) + " s"
        v.ok(f"en médiane, depuis l'ordre : écrire la paire {etape('chg_flash_ms')}, rejoindre "
             f"{etape('chg_lien_ms', 'chg_flash_ms')}, obtenir une adresse "
             f"{etape('chg_ip_ms', 'chg_lien_ms')}, première image "
             f"{etape('chg_image_ms', 'chg_ip_ms')}")
    v.selon(abandons == 0, f"changements qui n'ont pas abouti : {abandons}")
    images_r4(enr, "ecran_paires", v, v.chiffres, canal_change=True)
    return v


def comparer_r4(chemins):
    """Chaque cas contre la référence : aucun gel de plus que sans central."""
    essais = []
    for chemin in chemins:
        enr = lire_fichier(chemin)
        if not enr.cles("fausse_gb") or not enr.cles("faux_ecran"):
            print(f"  {chemin} : sans fausse Game Boy ou sans faux écran, ignoré")
            continue
        gb, ecran = verdict_r4(enr)[:2]
        essais.append((os.path.basename(chemin), enr, gb, ecran))
    reference = next((e for e in essais if e[2].chiffres["cas"]["cas"] == "sans"), None)

    print()
    for nom, enr, gb, ecran in essais:
        x = ecran.chiffres
        print(f"  {nom} : {titre_cas(gb.chiffres['cas'])}")
        print(f"      {fr(enr.duree / 60)} min ; {x['gels']} gel(s)"
              + (f", le plus long {x['gel_max_ms']} ms" if x["gels"] else "")
              + f" ; {x['incompletes']} image(s) perdue(s) sur {x['images']} ; "
              f"tranche émise en {fr(gb.chiffres['emission_max_us'] / 1000, 2)} ms au plus")

    v = Verdict("Contre la référence")
    if reference is None:
        v.manque("il manque la mesure sans central (« gb central 0 »)")
    else:
        _, enr0, gb0, ecran0 = reference
        ref = ecran0.chiffres
        perte0 = ref["incompletes"] / ref["images"] if ref["images"] else 1.0
        if not (gb0.tenu and ecran0.tenu):
            v.manque("la référence elle-même gèle ou perd des images : rapprocher les cartes, "
                     "changer de canal, et la refaire")
        vus = set()
        for nom, enr, gb, ecran in essais:
            c, x = gb.chiffres["cas"], ecran.chiffres
            if c["cas"] == "sans":
                continue
            admis = math.ceil(ref["gels"] * enr.duree / enr0.duree) if enr0.duree else 0
            perte = x["incompletes"] / x["images"] if x["images"] else 1.0
            recu = x["images"] >= 0.98 * CADENCE_IMAGE * enr.duree
            pareil = (recu and x["gels"] <= admis and perte <= max(IMAGE_PERTE_MAX, perte0)
                      and gb.tenu)
            # Ce que l'installation fera : par adresse, sur le canal de l'image.
            retenu = c["recherche"] == 1 and not c["autre_canal"]
            texte = f"{nom}, {titre_cas(c)} : " + ("rien de plus que sans central" if pareil else
                                                   f"{x['gels']} gel(s) pour {admis} admis, "
                                                   f"{pct(perte)} d'images perdues")
            if not gb.concluant:
                (v.manque if retenu else v.attention)(texte + " ; cas pas éprouvé, voir son verdict")
                continue
            if retenu:
                v.selon(pareil, texte)
                vus.add(c["cas"])
            else:
                (v.ok if pareil else v.attention)(texte + " (pour savoir, ne décide pas)")
        for cas in ("allume", "coupure"):
            if cas not in vus:
                v.manque(f"il manque le cas « {CAS[cas]} », cherché par adresse, sur le canal "
                         "de l'image")
    v.imprimer()
    print(f"\n  → R4, première partie : {conclusion([v])}\n")
    return 0 if v.tenu and v.concluant else 1


# ─────────────────────────────────────────────────────────────── verdict

def conclusion(resultats):
    if not all(v.tenu for v in resultats):
        return "NON TENU"
    return "TENU" if all(v.concluant for v in resultats) else "NON CONCLUANT"


def analyser(enr):
    """(nom du test, résultats) pour chaque test présent dans l'enregistrement."""
    tests = []
    roles = {k[0] for k in enr.series}
    if roles & {"ap", "client"}:
        tests.append(("R1, quatre radios côte à côte", verdict_r1(enr)))
    if roles & {"fausse_gb", "ecran_paires"}:
        tests.append(("R4, deux liaisons à la fois", verdict_r4(enr)))
    elif roles & {"sniffer", "faux_ecran", "sniffer_ecran"}:
        tests.append(("R2, le sniffer et ses écrans", verdict_r2(enr)))
    if roles & {"bus_maitre", "bus_esclave"}:
        tests.append(("R3, le bus de la console", verdict_r3(enr)))
    return tests


def commande_verdict(args):
    enr = lire_fichier(args.fichier)
    if not enr.series:
        sys.exit(f"{args.fichier} : aucune ligne BNC. Est-ce un enregistrement de « mesure » ?")
    print(f"\n{args.fichier} : {fr(enr.duree / 60, 1)} min enregistrées")
    if enr.demarrages:
        print("  ⚠️  carte(s) redémarrée(s) pendant la mesure :")
        for t, carte in enr.demarrages:
            print(f"      à {fr(t - enr.t0, 0)} s : {carte}")
    tous_tenus = True
    for nom, resultats in analyser(enr):
        print(f"\n═══ {nom}")
        if nom.startswith("R1"):
            print(f"  {plan_vu(enr)[0]}")
        for v in resultats:
            v.imprimer()
        fin = conclusion(resultats)
        tous_tenus &= fin == "TENU"
        if nom.startswith("R4") and "ecran_paires" not in {k[0] for k in enr.series}:
            print(f"\n  → ce cas de R4 : {fin}. Le verdict de R4 compare les cas : "
                  "./tools/banc.py comparer r4-*.log")
        else:
            print(f"\n  → {nom.split(',')[0]} {fin}")
    print()
    return 0 if tous_tenus else 1


def commande_comparer(args):
    if any(lire_fichier(f).cles("fausse_gb") for f in args.fichiers):
        return comparer_r4(args.fichiers)
    if len(args.fichiers) != 2:
        sys.exit("R1 se compare à deux enregistrements : le plan à trois canaux, et à un")
    a, b = (lire_fichier(f) for f in args.fichiers)
    va, vb = verdict_r1(a), verdict_r1(b)

    def plan_court(enr):
        texte = plan_vu(enr)[0]
        return texte.split(" (")[0] if texte.startswith("plan") else texte[:28]

    print(f"\n{'':26}{os.path.basename(args.fichiers[0])[:28]:>30}{os.path.basename(args.fichiers[1])[:28]:>30}")
    print(f"{'':26}{plan_court(a):>30}{plan_court(b):>30}")

    def f(v, cle, forme):
        x = v.chiffres.get(cle)
        return "—" if x is None else forme(x)

    lignes = [
        ("image : perdues", 0, "perte", pct),
        ("image : gels", 0, "gels", str),
        ("image : aller-retour 99 %", 0, "p99", ms),
        ("son : perdus", 1, "perte", pct),
        ("son : gigue max", 1, "gigue_max", lambda x: f"{fr(x)} ms"),
        ("manettes : médiane", 2, "mediane", ms),
        ("manettes : 99 %", 2, "p99", ms),
        ("cartouche : copie max", 3, "duree_max", lambda x: f"{fr(x / 1000, 2)} s"),
    ]
    for titre, i, cle, forme in lignes:
        print(f"{titre:26}{f(va[i], cle, forme):>30}{f(vb[i], cle, forme):>30}")
    tenu = ["oui" if all(v.tenu for v in x) else "non" for x in (va, vb)]
    print(f"{'R1 tenu':26}{tenu[0]:>30}{tenu[1]:>30}\n")
    return 0


# ───────────────────────────────────────────────────────────── les cartes

def ports_pico(demandes=None):
    try:
        from serial.tools import list_ports
    except ImportError:
        sys.exit("pyserial est requis :  pip install pyserial")
    if demandes:
        return demandes
    return sorted(p.device for p in list_ports.comports() if p.vid == 0x2E8A)


class Carte(threading.Thread):
    """Une carte en USB : ses lignes, horodatées par le PC, versées dans une file."""

    def __init__(self, port, file):
        super().__init__(daemon=True)
        import serial
        self.port, self.file = port, file
        self.s = serial.Serial(port, 115200, timeout=0.2)
        self.s.dtr = True   # sans DTR, le firmware n'écrit rien
        self.s.rts = True
        self.vivante = True

    def run(self):
        reste = b""
        while self.vivante:
            try:
                reste += self.s.read(self.s.in_waiting or 1)
            except Exception:
                self.file.put((time.time(), self.port, "BNC role=? evenement=deconnexion"))
                return
            *completes, reste = reste.split(b"\n")
            for l in completes:
                self.file.put((time.time(), self.port, l.decode("utf-8", "replace").rstrip("\r")))

    def ecrire(self, texte):
        self.s.write(texte.encode() + b"\n")

    def fermer(self):
        self.vivante = False
        try:
            self.s.close()
        except Exception:
            pass


def identifier(ports, duree=3.0):
    """port → la première ligne BNC qu'il a dite, et ses Carte ouvertes."""
    file = queue.Queue()
    cartes = {}
    for p in ports:
        try:
            cartes[p] = Carte(p, file)
            cartes[p].start()
        except Exception as e:
            print(f"  {p} : {e}")
    qui = {}
    fin = time.time() + duree
    while time.time() < fin and len(qui) < len(cartes):
        try:
            _, port, texte = file.get(timeout=0.2)
        except queue.Empty:
            continue
        d = lire_ligne(texte)
        if d and port not in qui and d["role"] != "?":
            qui[port] = d
    return qui, cartes


def nom_carte(d):
    if d is None:
        return "muette (pas un firmware du banc, ou rien ne sort)"
    role = d["role"]
    return " ".join(str(x) for x in (role, d.get("res", ""), f"n° {d['num']}" if "num" in d else "",
                                      str(d.get("id", ""))[-4:], d.get("a", "")) if x)


def commande_ports(args):
    ports = ports_pico(args.ports)
    if not ports:
        print("Aucune carte Raspberry Pi branchée en USB.")
        return 1
    qui, cartes = identifier(ports)
    for p in ports:
        print(f"  {p:16} {nom_carte(qui.get(p))}")
    for c in cartes.values():
        c.fermer()
    return 0


def commande_plan(args):
    qui, cartes = identifier(ports_pico(args.ports))
    aps = [p for p, d in qui.items() if d["role"] == "ap"]
    if not aps:
        print("Aucun point d'accès du banc trouvé en USB.")
    for p in aps:
        cartes[p].ecrire(f"plan {args.plan}")
        print(f"  {p} : {nom_carte(qui[p])} → plan à {args.plan} canal(aux), redémarrage")
    time.sleep(0.5)
    for c in cartes.values():
        c.fermer()
    print("Les clients rejoignent seuls leur réseau sur son nouveau canal. "
          "Vérifier dans une dizaine de secondes : ./tools/banc.py ports")
    return 0 if aps else 1


def commande_num(args):
    qui, cartes = identifier([args.port])
    d = qui.get(args.port)
    if d is None or d["role"] not in ("client", "faux_ecran"):
        print(f"{args.port} : {nom_carte(d)} — « num » ne vaut que pour un client ou un faux écran")
        code = 1
    else:
        cartes[args.port].ecrire(f"num {args.numero}")
        print(f"  {args.port} : {nom_carte(d)} → n° {args.numero}, adresse .{1 + args.numero}, "
              "redémarrage")
        code = 0
    time.sleep(0.5)
    for c in cartes.values():
        c.fermer()
    return code


def commande_gb(args):
    """Une commande de la console de la fausse Game Boy, et ce qu'elle répond."""
    texte = " ".join(args.texte)
    qui, cartes = identifier([args.port] if args.port else ports_pico())
    gbs = [p for p, d in qui.items() if d["role"] == "fausse_gb"]
    if not gbs:
        print("Aucune fausse Game Boy trouvée en USB.")
    for p in gbs:
        file = cartes[p].file
        while not file.empty():
            file.get()
        cartes[p].ecrire(texte)
        print(f"  {p} : {nom_carte(qui[p])} → {texte}")
        fin = time.time() + (20 if texte == "chercher" else 2)
        while time.time() < fin:
            try:
                _, port, ligne = file.get(timeout=0.2)
            except queue.Empty:
                continue
            if port != p or not ligne.strip():
                continue
            d = lire_ligne(ligne)
            if d is None:
                print(f"      {ligne.strip()}")
            elif d.get("evenement") == "central_trouve":
                print(f"      central trouvé : canal {d['canal_central']}, {d['rssi']} dBm, "
                      f"adresse {d['bssid']} (gardés)")
                fin = min(fin, time.time() + 1)
            elif d.get("evenement") in ("central_introuvable", "deconnexion"):
                fin = min(fin, time.time() + 0.5)
    for c in cartes.values():
        c.fermer()
    return 0 if gbs else 1


def commande_eco(args):
    qui, cartes = identifier([args.port])
    d = qui.get(args.port)
    if d is None or d["role"] != "client":
        print(f"{args.port} : {nom_carte(d)} — « eco » ne vaut que pour un client")
        code = 1
    else:
        cartes[args.port].ecrire(f"eco {args.mode}")
        print(f"  {args.port} : {nom_carte(d)} → économie {args.mode}, redémarrage")
        code = 0
    time.sleep(0.5)
    for c in cartes.values():
        c.fermer()
    return code


def resume_direct(lignes):
    """Une ligne par carte, pendant la mesure : de quoi voir que tout tourne."""
    enr = Enregistrement(lignes)
    morceaux = []
    for k, serie in sorted(enr.series.items(), key=lambda x: str(x[0])):
        d = serie[-1][1]
        if k[0] == "ap":
            morceaux.append(f"{k[1]}:sta{d.get('sta')}")
        elif k[0] == "client":
            morceaux.append(f"{k[1]}{k[2]}:{d.get('recus', 0) or d.get('acc', 0)}")
        elif k[0] == "faux_ecran":
            morceaux.append(f"écran{k[1]}:{d.get('completes')}, {cumul(serie, 'trous50')} gel(s)")
        elif k[0] == "fausse_gb":
            morceaux.append(f"gb{str(k[1])[-4:]}:{d.get('ecrans')} écran(s), central "
                            + ("joint" if d.get("joint") else "relié" if d.get("relie")
                               else str(d.get("lien"))))
        elif k[0] == "ecran_paires":
            morceaux.append(f"écran:sur {str(d.get('console'))[-4:]}, "
                            f"{d.get('changements')} changement(s)")
        elif k[0] == "sniffer":
            morceaux.append(f"sniffer:{d.get('ecrans')} écrans")
        elif k[0] == "bus_maitre":
            morceaux.append(f"bus:{d.get('cycles')}")
    return "  ".join(morceaux)


def commande_mesure(args):
    ports = ports_pico(args.ports)
    if not ports:
        sys.exit("Aucune carte Raspberry Pi branchée en USB.")
    file = queue.Queue()
    cartes = []
    for p in ports:
        try:
            c = Carte(p, file)
            c.start()
            cartes.append(c)
        except Exception as e:
            print(f"  {p} : {e}")
    print(f"{len(cartes)} carte(s) : {', '.join(c.port for c in cartes)}")
    print("Trois secondes pour s'installer, puis remise à zéro de tous les compteurs.")
    time.sleep(3)
    while not file.empty():
        file.get()
    for c in cartes:
        c.ecrire("r")
    debut = time.time()
    lignes = []
    t_resume = debut
    with open(args.sortie, "w", encoding="utf-8") as sortie:
        try:
            while time.time() - debut < args.duree:
                try:
                    t, port, texte = file.get(timeout=0.5)
                except queue.Empty:
                    continue
                sortie.write(f"{t:.3f} {port} {texte}\n")
                d = lire_ligne(texte)
                if d is not None:
                    lignes.append((t, port, d))
                if time.time() - t_resume >= 10:
                    t_resume = time.time()
                    sortie.flush()
                    print(f"  {fr(time.time() - debut, 0):>5} s  {resume_direct(lignes)}")
        except KeyboardInterrupt:
            print("\n  interrompu : l'enregistrement est gardé jusqu'ici")
    for c in cartes:
        c.fermer()
    print(f"Enregistré dans {args.sortie}. Le verdict :  ./tools/banc.py verdict {args.sortie}")
    return 0


# ─────────────────────────────────────────────────────── l'enregistrement fabriqué
#
# Pour éprouver l'outil sans carte : des lignes au format exact des firmwares,
# avec des compteurs cumulés qui avancent à la cadence réelle. Les scénarios
# « mauvais » dérèglent chacun un réseau d'une façon qui doit être vue.

def histo_texte(h):
    return ",".join(f"{i}:{n}" for i, n in enumerate(h) if n) or "-"


def tirer(h, us, alea):
    us = max(0, int(us * (0.6 + 0.8 * alea.random())))
    i = 0
    while i < len(BORNES_US) and us > BORNES_US[i]:
        i += 1
    h[i] += 1


def simuler_r1(duree, mauvais, alea):
    lignes = []
    t0 = 1_700_000_000.0
    canaux = PLAN_TROIS
    etat = {res: dict(emis=0, recus=0, perdus=0, acc=0, h=[0] * 25, copies=0, duree_ms=0)
            for res in canaux}
    cli = {res: dict(recus=0, perdus=0, completes=0, incompletes=0, trous50=0, envoyes=0,
                     acc=0, h=[0] * 25) for res in canaux}
    for s in range(duree + 1):
        t = t0 + s
        rafale = 1 if s % 20 < 1 else 0
        # image : 4 copies × 59,73 images/s
        n = int(CADENCE_IMAGE * COPIES)
        perdues = (3 if mauvais and s % 30 == 7 else 0)
        cli["image"]["completes"] += n - perdues
        cli["image"]["incompletes"] += perdues
        cli["image"]["recus"] += 5 * n - perdues
        cli["image"]["perdus"] += perdues
        cli["image"]["trous50"] += 1 if mauvais and s % 45 == 9 else 0
        etat["image"]["emis"] += 5 * n
        for _ in range(n - perdues):
            tirer(etat["image"]["h"], 1800 if not mauvais else 7000, alea)
        etat["image"]["acc"] += n - perdues
        # son : 4 × 200 blocs/s
        perdus = (6 if mauvais else 0) if s % 3 == 0 else 0
        cli["son"]["recus"] += 800 - perdus
        cli["son"]["perdus"] += perdus
        cli["son"]["completes"] += 800 - perdus
        etat["son"]["emis"] += 800
        # manettes : 4 × 20 états/s et quelques appuis
        envoyes = 80 + 3
        etat["manettes"]["recus"] += envoyes
        etat["manettes"]["emis"] += envoyes
        cli["manettes"]["envoyes"] += envoyes
        cli["manettes"]["acc"] += envoyes
        for _ in range(envoyes):
            tirer(cli["manettes"]["h"], 3500 if not mauvais else 18000, alea)
        # cartouche : une copie toutes les 20 s
        if s % 20 == 1 and s > 1:
            etat["cartouche"]["copies"] += 1
            etat["cartouche"]["duree_ms"] = 900 + alea.randint(0, 300) if not mauvais else 6200
        gigue = 3000 + alea.randint(0, 4000) + (40000 if mauvais and rafale else 0)
        for res in canaux:
            e = etat[res]
            ligne = (f"BNC role=ap res={res} t={s * 1000} canal={canaux[res]} sta=1 cli=1 "
                     f"emis={e['emis']} echecs=0 recus={e['recus']} perdus={e['perdus']} "
                     f"doublons=0 acc={e['acc']} sans_client=0 retards=0")
            if res == "cartouche":
                ligne += (f" copies={e['copies']} abandons=0 redemandes=0 faux=0 "
                          f"duree_ms={e['duree_ms']} duree_max_ms={e['duree_ms']} rafale={rafale}")
            ligne += f" rtt={histo_texte(e['h'])}"
            lignes.append(f"{t:.3f} /dev/ttyACM{list(canaux).index(res)} {ligne}")
            c = cli[res]
            lignes.append(
                f"{t + 0.01:.3f} /dev/ttyACM{list(canaux).index(res)} BNC role=client res={res} "
                f"t={s * 1000} num=1 ct={s * 1000 + 7} eco=0 rssi=-41 recus={c['recus']} "
                f"perdus={c['perdus']} doublons=0 completes={c['completes']} "
                f"incompletes={c['incompletes']} trous50={c['trous50']} envoyes={c['envoyes']} "
                f"echecs=0 acc={c['acc']} reco=1 gigue_us={gigue if res == 'son' else 0} "
                f"trou_max_us=9000 rtt={histo_texte(c['h'])}")
    return lignes


def simuler_r2(duree, mauvais, alea):
    lignes = []
    t0 = 1_700_000_000.0
    ecr = {n: dict(completes=0, incompletes=0, trous50=0) for n in (1, 2, 3)}
    trames = 0
    for s in range(0, duree + 1):
        t = t0 + s
        trames += 60
        for n, e in ecr.items():
            perdues = 2 if mauvais and n == 2 and s % 20 == 5 else 0
            e["completes"] += 60 - perdues
            e["incompletes"] += perdues
            e["trous50"] += 1 if perdues else 0
            lignes.append(f"{t + n / 100:.3f} /dev/ttyACM{n} BNC role=faux_ecran res=image "
                          f"t={s * 1000} num={n} rssi=-45 reco=1 lien=1 paquets={trames * 5} "
                          f"ctrl={s} rejets=0 completes={e['completes']} "
                          f"incompletes={e['incompletes']} doublons=0 trous50={e['trous50']} "
                          f"acc={e['completes']} trou_max_us=8000 ecart_max_us=1200")
        if s % 5 == 0:
            emission = 1400 if not mauvais else 4100
            lignes.append(f"{t:.3f} /dev/ttyACM0 BNC role=sniffer res=image t={s * 1000} ecrans=3 "
                          f"refuses=0 trames={trames} paquets={trames * 15} echecs=0 "
                          f"acc={trames * 3} emission_max_us={emission} attente_max_us=300 "
                          f"capture_trames={trames} douteuses=0 incompletes=0 rejetees=0 "
                          f"debordements=0 perdues=0 "
                          f"tranches_perdues={(s // 50) if mauvais else 0}")
            for n in (1, 2, 3):
                lignes.append(f"{t:.3f} /dev/ttyACM0 BNC role=sniffer_ecran res=image "
                              f"t={s * 1000} ip=192.168.4.{1 + n} bail=0 acc={trames} "
                              f"rtt_n={trames} rtt_moy_us={2100 if not mauvais else 9000} "
                              f"rtt_max_us=14000")
    return lignes


def simuler_r3(duree, mauvais, alea):
    lignes = []
    t0 = 1_700_000_000.0
    cpt = {e: dict(ok=0, ecr=0, lec=0, crc=0, seq=0, refus=0, feux=0) for e in ("sniffer", "son", "doublure")}
    for s in range(duree + 1):
        t = t0 + s
        for e, c in cpt.items():
            c["ok"] += 50
            if mauvais and e == "son" and s % 60 == 30:
                c["crc"] += 1
                c["ok"] -= 1
            if e == "doublure" and s % 5 == 0 and s:
                c["feux"] += 1
        champs = " ".join(f"{e}=" + ",".join(f"{k}:{v}" for k, v in c.items()) +
                          ",duree_max_us:410" for e, c in cpt.items())
        lignes.append(f"{t:.3f} /dev/ttyACM0 BNC role=bus_maitre t={s * 1000} cycles={50 * s} {champs}")
        for i, a in enumerate(("0x41", "0x42", "0x43")):
            lignes.append(f"{t:.3f} /dev/ttyACM{i + 1} BNC role=bus_esclave a={a} t={s * 1000} "
                          f"recus={50 * s} refus=0 incoherents=0 lectures={50 * s}")
    return lignes


def simuler_r4(duree, genre, alea):
    """La première partie. `genre` : le cas, et ce qui y va mal."""
    lignes = []
    t0 = 1_700_000_000.0
    recherche = {"sans": 0, "sans-gels": 0, "balayage": 2}.get(genre, 1)
    canal, canal_central = 11, 1 if genre == "canal" else 11
    coupure = (duree // 3, 2 * duree // 3) if genre in ("coupure", "coupure-gels", "balayage") else None
    e = dict(completes=0, incompletes=0, trous50=0, gel_ms=0, gel_max_ms=0, reco=1)
    g = dict(images=0, perdues=0, hors=0, essais=0, reussites=0, pertes=0, presences=0, accueils=0,
             h=[0] * 25)
    relie = False
    for s in range(duree + 1):
        t = t0 + s
        present = recherche and genre != "jamais" and not (coupure and coupure[0] <= s < coupure[1])
        essai = recherche and not relie and s % 5 == 0
        if essai:
            g["essais"] += 1
        if relie and not present:
            relie = False
            g["pertes"] += 1
        elif essai and present:
            relie = True
            g["reussites"] += 1
        if relie and s % 2 == 0:
            g["presences"] += 1
            g["accueils"] += genre != "muet"
        gel = 0
        if genre == "coupure-gels" and essai and s > 5 or genre == "balayage" and essai:
            gel = 400 + alea.randint(0, 900)
        if genre == "canal" and relie and s % 3 == 0:
            gel = 120
        if genre == "sans-gels" and s % 100 == 50:
            gel = 80
        manquees = gel * 60 // 1000
        e["completes"] += 60 - min(60, manquees)
        e["incompletes"] += manquees
        if gel:
            e["trous50"] += 1
            e["gel_ms"] += gel
            e["gel_max_ms"] = max(e["gel_max_ms"], gel)
        g["images"] += 60
        for _ in range(60):
            tirer(g["h"], 1900, alea)
        emission = 700 + alea.randint(0, 400) + (gel * 300 if gel else 0)
        g["hors"] += emission > TRANCHE_BUDGET_US
        lignes.append(
            f"{t:.3f} /dev/ttyACM0 BNC role=fausse_gb res=image t={s * 1000} id=E6614104031A1A2B "
            f"nom=gb-image canal={canal} canal_ap={canal} "
            f"sta=1 ecrans=1 images={g['images']} tranches={5 * g['images']} echecs=0 "
            f"tranches_perdues={g['perdues']} hors_budget={g['hors']} emission_max_us={emission} "
            f"boucle_max_us={emission + 200} acc={e['completes']} central={recherche} "
            f"canal_central={canal_central if recherche == 1 else 0} itinerance=0 "
            f"lien={'SANS' if not recherche else 'UP' if relie else 'NONET'} relie={int(relie)} "
            f"joint={int(relie and genre != 'muet')} conflit=0 "
            f"canal_sta={canal_central if relie else 0} rssi={-52 if relie else 0} "
            f"essais={g['essais']} reussites={g['reussites']} pertes={g['pertes']} "
            f"bloque_max_us={6200 if g['essais'] else 0} presences={g['presences']} "
            f"accueils={g['accueils']} relayes_haut=0 relayes_bas=0 rtt={histo_texte(g['h'])}")
        lignes.append(
            f"{t + 0.02:.3f} /dev/ttyACM1 BNC role=faux_ecran res=image t={s * 1000} num=1 rssi=-41 "
            f"reco={e['reco']} lien=1 paquets={5 * e['completes']} ctrl=0 rejets=0 "
            f"completes={e['completes']} incompletes={e['incompletes']} doublons=0 "
            f"trous50={e['trous50']} gel_ms={e['gel_ms']} gel_max_ms={e['gel_max_ms']} "
            f"acc={e['completes']} trou_max_us={gel * 1000 or 8000} ecart_max_us=1200")
    return lignes


def simuler_r4_paires(duree, mauvais, alea):
    """La deuxième partie : un changement toutes les 20 s, le premier depuis le central."""
    lignes = []
    t0 = 1_700_000_000.0
    ids = ("E6614104031A1A2B", "E6614104032B3C4D")
    console, ordre, faits, abandons, completes, incompletes, noir = SANS_PAIRE, 0, 0, 0, 0, 0, 0
    chg = dict(ordre=0, flash=0, lien=0, ip=0, image=0, noir=0)
    fin = None
    for s in range(duree + 1):
        t = t0 + s
        if s and s % 20 == 0:
            ordre += 1
            premier = console == SANS_PAIRE
            console = ids[(ordre + 1) % 2]
            flash = 48
            lien = flash + (2100 if not mauvais else 9000) + alea.randint(0, 600)
            ip = lien + 350 + alea.randint(0, 200)
            image = ip + 60
            if mauvais and ordre % 5 == 4:
                abandons += 1
                fin = None
            else:
                fin = (s + image // 1000 + 1,
                       dict(ordre=ordre, flash=flash, lien=lien, ip=ip, image=image,
                            noir=image + (0 if premier else 12)))
            noir = 1
        if fin and s >= fin[0]:
            chg, fin, noir = fin[1], None, 0
            faits += 1
        if console != SANS_PAIRE and not noir:
            completes += 60
        for i, x in enumerate(ids):
            images = 60 * (s + 1)
            lignes.append(
                f"{t:.3f} /dev/ttyACM{i} BNC role=fausse_gb res=image t={s * 1000} id={x} "
                f"nom=gb-image-{x[-4:]} canal=11 canal_ap=11 sta=1 "
                f"ecrans={int(x == console and not noir)} images={images} tranches={completes * 5} "
                f"echecs=0 tranches_perdues=0 hors_budget=0 emission_max_us=900 boucle_max_us=1100 "
                f"acc={completes} central=1 canal_central=11 itinerance=0 lien=UP relie=1 joint=1 "
                f"conflit=0 canal_sta=11 rssi=-50 essais=1 reussites=1 pertes=0 "
                f"bloque_max_us=6000 presences={s // 2 + 1} accueils={s // 2 + 1} "
                f"relayes_haut={s} relayes_bas={ordre} rtt=-")
        lignes.append(
            f"{t + 0.02:.3f} /dev/ttyACM2 BNC role=ecran_paires res=image t={s * 1000} "
            f"id=E661410403F0F1F2 console={console} ordre={ordre} vise=console lien=UP rssi=-44 "
            f"completes={completes} incompletes={incompletes} doublons=0 trous50=0 gel_ms=0 "
            f"gel_max_ms=0 acc={completes} changements={faits} abandons={abandons} "
            f"en_cours={int(bool(fin))} chg_ordre={chg['ordre']} chg_flash_ms={chg['flash']} "
            f"chg_lien_ms={chg['lien']} chg_ip_ms={chg['ip']} chg_image_ms={chg['image']} "
            f"chg_noir_ms={chg['noir']}")
    return lignes


SCENARIOS = {
    "r1-bon": (simuler_r1, False), "r1-mauvais": (simuler_r1, True),
    "r2-bon": (simuler_r2, False), "r2-mauvais": (simuler_r2, True),
    "r3-bon": (simuler_r3, False), "r3-mauvais": (simuler_r3, True),
    "r4-sans": (simuler_r4, "sans"), "r4-allume": (simuler_r4, "allume"),
    "r4-coupure": (simuler_r4, "coupure"), "r4-coupure-gels": (simuler_r4, "coupure-gels"),
    "r4-balayage": (simuler_r4, "balayage"), "r4-canal": (simuler_r4, "canal"),
    "r4-jamais": (simuler_r4, "jamais"), "r4-muet": (simuler_r4, "muet"),
    "r4-reference-gels": (simuler_r4, "sans-gels"),
    "r4-paires": (simuler_r4_paires, False), "r4-paires-mauvais": (simuler_r4_paires, True),
}


def commande_simuler(args):
    fonction, mauvais = SCENARIOS[args.scenario]
    lignes = fonction(args.duree, mauvais, random.Random(args.graine))
    with open(args.sortie, "w", encoding="utf-8") as f:
        f.write("\n".join(lignes) + "\n")
    print(f"{len(lignes)} lignes, scénario {args.scenario}, dans {args.sortie}")
    return 0


# ─────────────────────────────────────────────────────────────── main

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sous = p.add_subparsers(dest="commande", required=True)

    s = sous.add_parser("ports", help="les cartes branchées, et qui elles sont")
    s.add_argument("ports", nargs="*")
    s.set_defaults(f=commande_ports)

    s = sous.add_parser("plan", help="régler les points d'accès : plan à 3 canaux ou à 1")
    s.add_argument("plan", type=int, choices=(1, 3))
    s.add_argument("--ports", nargs="*")
    s.set_defaults(f=commande_plan)

    s = sous.add_parser("num", help="numéro d'un client ou d'un faux écran (1 à 4)")
    s.add_argument("port")
    s.add_argument("numero", type=int, choices=(1, 2, 3, 4))
    s.set_defaults(f=commande_num)

    s = sous.add_parser("eco", help="économie de la radio d'un client : 0 aucune, "
                                    "1 performance, 2 défaut du pilote, 3 agressive")
    s.add_argument("port")
    s.add_argument("mode", type=int, choices=(0, 1, 2, 3))
    s.set_defaults(f=commande_eco)

    s = sous.add_parser("gb", help="R4 : une commande à la fausse Game Boy (« h » les donne)")
    s.add_argument("texte", nargs="+", help="par exemple : chercher ; central 1 ; canal 6")
    s.add_argument("--port")
    s.set_defaults(f=commande_gb)

    s = sous.add_parser("mesure", help="enregistrer toutes les cartes branchées")
    s.add_argument("--duree", type=float, default=600, help="en secondes (600 par défaut)")
    s.add_argument("--sortie", required=True)
    s.add_argument("--ports", nargs="*")
    s.set_defaults(f=commande_mesure)

    s = sous.add_parser("verdict", help="le verdict d'un enregistrement")
    s.add_argument("fichier")
    s.set_defaults(f=commande_verdict)

    s = sous.add_parser("comparer", help="deux enregistrements R1 côte à côte, ou tous "
                                         "les cas de R4 contre la référence")
    s.add_argument("fichiers", nargs="+")
    s.set_defaults(f=commande_comparer)

    s = sous.add_parser("simuler", help="fabriquer un enregistrement, pour éprouver l'outil")
    s.add_argument("scenario", choices=sorted(SCENARIOS))
    s.add_argument("--sortie", required=True)
    s.add_argument("--duree", type=int, default=600)
    s.add_argument("--graine", type=int, default=1)
    s.set_defaults(f=commande_simuler)

    args = p.parse_args(argv)
    return args.f(args)


if __name__ == "__main__":
    sys.exit(main())
