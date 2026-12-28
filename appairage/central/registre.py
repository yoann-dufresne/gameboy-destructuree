"""La logique du central (reseau.md §8) : qui est là, et qui va avec qui.

Sans socket, sans horloge, sans fichier : chaque méthode reçoit l'heure `t` (en
secondes, monotone) et rend les paquets à envoyer, [(octets, adresse)]. Ce qui
doit survivre à un redémarrage est passé à `sauver`, avant que les paquets
partent ; `memoire` le rend au démarrage suivant.

Les règles :
- la paire appartient à l'écran : le central recopie ce que dit son ETAT, et
  n'envoie un ORDRE que si on le lui a demandé ;
- un ordre est numéroté une fois, puis répété chaque seconde tant que l'écran
  est là, jusqu'à sa confirmation (CONFIRMATION, ou ETAT qui la vaut) ;
- un ordre que l'écran a dépassé est abandonné, jamais renuméroté : une vieille
  sauvegarde du central ne défait aucune paire ;
- une Game Boy n'a que ses places : on compte les écrans qui y sont, et ceux
  qu'un ordre y envoie.
"""
import os
import pathlib
import sys
from dataclasses import dataclass, field
from typing import Optional

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tools"))
import pai1  # noqa: E402

VERSION_MEMOIRE = 1
PLACES_PAR_DEFAUT = 4
APPAREILS_MAX = 64      # au-delà, les nouveaux venus sont ignorés
NOM_MAX = 40
REESSAI_S = 5.0         # entre deux essais d'écriture, quand le disque refuse
DEPART_S = 4.0          # le temps qu'une Game Boy oublie un écran parti (§2.3), et le dise


class Refus(ValueError):
    """Une demande que le central n'exécute pas ; le texte s'affiche tel quel."""


def court(identite):
    """Les quatre derniers chiffres : ceux du nom de réseau."""
    return identite[6:].hex().upper()


@dataclass
class Ordre:
    numero: int
    console: bytes          # PERSONNE : oublier la paire
    envoye: bool = False

    @property
    def genre(self):
        return pai1.OUBLIER if self.console == pai1.PERSONNE else pai1.APPAIRER


@dataclass
class Appareil:
    identite: bytes
    # Gardé d'un démarrage à l'autre.
    nom: str = ""
    role: Optional[int] = None          # None tant qu'il n'a pas dit PRESENCE
    media: int = pai1.IMAGE
    places: int = 0
    firmware: str = ""
    canal: int = 0
    console: Optional[bytes] = None     # la paire selon l'écran ; None : pas su
    dernier_ordre: int = 0
    numero_donne: int = 0               # le plus grand numéro que ce central a donné
    numero_envoye: int = 0              # le plus grand qui est réellement parti
    ordre: Optional[Ordre] = None
    # Depuis ce démarrage seulement.
    vu: Optional[float] = None
    la: bool = False
    adresse: object = None              # d'où viennent ses messages : lui, ou son relais
    relais: bytes = pai1.PERSONNE
    etat: Optional[pai1.Etat] = None
    relayes: dict = field(default_factory=dict)  # Game Boy -> dernière heure
    recues: int = 0
    perdues: int = 0
    prochain_envoi: float = 0.0
    depuis_ordre: Optional[float] = None
    probleme: str = ""                  # ce qui est arrivé au dernier ordre


class Registre:
    def __init__(self, memoire=None, sauver=None, dire=None, identite=None):
        """`memoire` : ce que `sauver` a reçu la dernière fois, ou None.
        ValueError si elle est illisible."""
        self.sauver = sauver or (lambda memoire: None)
        self.dire = dire or (lambda texte: None)
        self.appareils = {}
        self.identite = identite or _identite_neuve()
        if memoire is not None:
            self._relire(memoire)
        self._gardee = self._ratee = None
        self._t = self._reessai = 0.0
        self._enregistrer()

    # ------------------------------------------------------------ la mémoire

    def memoire(self):
        appareils = {}
        for a in self.appareils.values():
            if a.role is None:
                continue
            appareils[a.identite.hex()] = {
                "nom": a.nom, "role": a.role, "media": a.media, "places": a.places,
                "firmware": a.firmware, "canal": a.canal,
                "console": None if a.console is None else a.console.hex(),
                "dernier_ordre": a.dernier_ordre, "numero_donne": a.numero_donne,
                "numero_envoye": a.numero_envoye,
                "ordre": None if a.ordre is None else {
                    "numero": a.ordre.numero, "console": a.ordre.console.hex(),
                    "envoye": a.ordre.envoye},
            }
        return {"version": VERSION_MEMOIRE, "identite": self.identite.hex(),
                "appareils": appareils}

    def _relire(self, m):
        try:
            if m["version"] != VERSION_MEMOIRE:
                raise ValueError(f"version {m['version']} inconnue")
            self.identite = _identite(m["identite"])
            for cle, d in m["appareils"].items():
                o = d["ordre"]
                a = Appareil(
                    _identite(cle), nom=str(d["nom"]), role=int(d["role"]),
                    media=int(d["media"]), places=int(d["places"]),
                    firmware=str(d["firmware"]), canal=int(d["canal"]),
                    console=None if d["console"] is None else bytes.fromhex(d["console"]),
                    dernier_ordre=int(d["dernier_ordre"]),
                    numero_donne=int(d["numero_donne"]),
                    numero_envoye=int(d["numero_envoye"]),
                    ordre=None if o is None else Ordre(
                        int(o["numero"]), bytes.fromhex(o["console"]), bool(o["envoye"])))
                if a.console is not None and len(a.console) != 8:
                    raise ValueError("paire illisible")
                if a.ordre and (len(a.ordre.console) != 8
                                or not 0 < a.ordre.numero < 2 ** 32):
                    raise ValueError("ordre illisible")
                self.appareils[a.identite] = a
        except (KeyError, TypeError, AttributeError) as e:
            raise ValueError(f"mémoire illisible : {e!r}") from e

    def _enregistrer(self):
        m = self.memoire()
        if m == self._gardee or (m == self._ratee and self._t < self._reessai):
            return
        try:
            self.sauver(m)
        except OSError as e:
            if self._ratee is None:
                self.dire(f"! mémoire non enregistrée : {e}")
            self._ratee, self._reessai = m, self._t + REESSAI_S
            return
        if self._ratee is not None:
            self.dire("  mémoire de nouveau enregistrée")
        self._gardee, self._ratee = m, None

    # ------------------------------------------------------------- recevoir

    def recevoir(self, d, adresse, t):
        m = pai1.lire(d)
        if (m is None or isinstance(m.charge, (pai1.Accueil, pai1.Ordre))
                or m.emetteur == self.identite):
            return []
        a = self.appareils.get(m.emetteur)
        if a is None:
            if len(self.appareils) >= APPAREILS_MAX:
                return []
            a = self.appareils[m.emetteur] = Appareil(m.emetteur)
        self._t = t
        a.vu, a.adresse, a.relais = t, adresse, m.relais
        if m.relais in self.appareils:  # relayé par elle : il est sur son réseau
            a.relayes[m.relais] = t
        c = m.charge
        envois = []
        if isinstance(c, pai1.Presence):
            a.role, a.media, a.places = c.role, c.media, c.places
            a.canal, a.firmware = c.canal, c.firmware
            if c.role == pai1.CONSOLE:
                a.console, a.ordre = None, None
            # L'ACCUEIL ne vaut que d'un voisin à l'autre : rien pour un message relayé.
            if m.relais == pai1.PERSONNE:
                envois.append((pai1.ecrire(pai1.Accueil(pai1.CENTRAL_JOINT),
                                           self.identite, m.emetteur), adresse))
        elif isinstance(c, pai1.Etat):
            a.etat = c
            a.recues += c.cadence
            a.perdues += c.pertes
            if c.phase != pai1.EMET:
                a.console, a.dernier_ordre = c.console, c.dernier_ordre
                self._suivre_etat(a, c, t)
        else:
            self._suivre_confirmation(a, c, t)
        if a.role is not None and not a.la:
            a.la = True
            via = (f"à travers {self.nom_de(a.relais)}" if a.relais != pai1.PERSONNE
                   else "en direct")
            self.dire(f"+ {self.nom_de(a.identite)} apparaît, {via}")
        self._enregistrer()
        return envois

    def _suivre_etat(self, a, c, t):
        o = a.ordre
        if o is None or c.dernier_ordre < o.numero:
            return
        if c.console == o.console:
            self._conclure(a, t)  # une confirmation perdue ne bloque rien (§8.3)
        else:
            self._abandonner(a, "l'écran a reçu un autre ordre depuis : celui-ci est périmé")

    def _suivre_confirmation(self, a, c, t):
        o = a.ordre
        if o is None or c.numero != o.numero:
            return
        if c.resultat == pai1.APPLIQUE:
            a.console, a.dernier_ordre = c.console, c.numero
            self._conclure(a, t)
        elif c.resultat == pai1.PERIME:
            self._abandonner(a, "l'écran a reçu un autre ordre depuis : celui-ci est périmé")
        else:
            self._abandonner(a, "l'écran n'a pas pu écrire sa paire en mémoire ; "
                                "rien n'a changé, tu peux recommencer")

    def _conclure(self, a, t):
        o, a.ordre = a.ordre, None
        a.probleme = ""
        duree = "" if a.depuis_ordre is None else f", {t - a.depuis_ordre:.1f} s après la demande"
        quoi = ("n'a plus de Game Boy" if o.console == pai1.PERSONNE
                else f"est appairé à {self.nom_de(o.console)}")
        self.dire(f"  {self.nom_de(a.identite)} {quoi} (ordre {o.numero} confirmé{duree})")

    def _abandonner(self, a, raison):
        o, a.ordre = a.ordre, None
        a.probleme = raison
        self.dire(f"! ordre {o.numero} pour {self.nom_de(a.identite)} abandonné : {raison}")

    # ------------------------------------------------------------- le temps

    def present(self, a, t):
        return a.vu is not None and t - a.vu <= pai1.ABSENT_S

    def tic(self, t):
        self._t = t
        envois = []
        for i, a in list(self.appareils.items()):
            if a.vu is not None and not self.present(a, t):
                if a.la:
                    a.la, a.etat = False, None
                    self.dire(f"- {self.nom_de(i)} ne répond plus")
                elif a.role is None:
                    del self.appareils[i]  # jamais présenté : rien à retenir
                    continue
            o = a.ordre
            if o is not None and self.present(a, t) and t >= a.prochain_envoi:
                a.prochain_envoi = t + pai1.ORDRE_S
                o.envoye = True
                a.numero_envoye = max(a.numero_envoye, o.numero)
                envois.append((pai1.ecrire(pai1.Ordre(o.numero, o.genre, o.console),
                                           self.identite, i), a.adresse))
        self._enregistrer()
        return envois

    # --------------------------------------------------------- les demandes

    def nom_de(self, identite):
        a = self.appareils.get(identite)
        if a is not None and a.nom:
            return a.nom
        role = None if a is None else a.role
        genre = {pai1.CONSOLE: "Game Boy", pai1.PERIPHERIQUE: "Écran"}.get(role, "Appareil")
        if a is None:
            genre = "Game Boy"  # on ne nomme un inconnu que comme paire d'un écran
        return f"{genre} {court(identite)}"

    def places(self, console):
        a = self.appareils.get(console)
        return a.places if a is not None and a.places else PLACES_PAR_DEFAUT

    def occupants(self, console):
        """Les écrans qui y sont appairés, et ceux qu'un ordre y envoie. Un écran
        qui doit en partir y compte tant qu'il ne l'a pas confirmé."""
        return [a.identite for a in self.appareils.values()
                if a.role == pai1.PERIPHERIQUE
                and (a.console == console or (a.ordre is not None and a.ordre.console == console))]

    def refus_de_choix(self, ecran, console, t):
        """Pourquoi `console` ne peut pas prendre cet écran de plus ; None si elle
        le peut."""
        if console == pai1.PERSONNE:
            return None
        autres = [i for i in self.occupants(console) if i != ecran.identite]
        places = self.places(console)
        if len(autres) >= places:
            return f"{self.nom_de(console)} a déjà ses {places} écrans"
        # La Game Boy peut aussi servir des appareils que le central ne connaît pas.
        # Un écran qui vient de partir est encore compté par elle un instant : il
        # n'est pas un inconnu pour autant.
        a = self.appareils.get(console)
        if ecran.console != console and a is not None and a.la and a.etat is not None:
            recents = sum(1 for b in self.appareils.values()
                          if console in b.relayes and t - b.relayes[console] <= DEPART_S)
            inconnus = max(0, a.etat.relies - recents)
            if len(autres) + inconnus >= places:
                return (f"{self.nom_de(console)} dit avoir déjà {a.etat.relies} "
                        f"appareils reliés, pour {places} places")
        return None

    def _ecran(self, identite):
        a = self.appareils.get(identite)
        if a is None or a.role != pai1.PERIPHERIQUE:
            raise Refus("écran inconnu")
        return a

    def choisir(self, ecran, console, t):
        """Appairer `ecran` à `console`, ou oublier sa paire (PERSONNE)."""
        a = self._ecran(ecran)
        if console != pai1.PERSONNE:
            c = self.appareils.get(console)
            if c is None or c.role != pai1.CONSOLE or c.media != a.media:
                raise Refus("Game Boy inconnue")
        if a.console is None:
            raise Refus("cet écran n'a pas encore dit où il en est : réessaie dans un instant")
        if a.ordre is not None and a.ordre.console == console:
            return []
        # Un ordre parti a pu être appliqué sans qu'on le sache (confirmation
        # perdue, écran éteint aussitôt) : revenir à la paire affichée demande
        # alors un nouvel ordre, et non d'oublier celui qui attend.
        if console == a.console and a.numero_envoye <= a.dernier_ordre:
            return [] if a.ordre is None else self.annuler(ecran, t)
        refus = self.refus_de_choix(a, console, t)
        if refus:
            raise Refus(refus)
        numero = max(a.dernier_ordre, a.numero_donne) + 1
        if numero >= 2 ** 32:
            raise Refus("plus de numéro d'ordre disponible pour cet écran")
        a.ordre, a.numero_donne = Ordre(numero, console), numero
        a.depuis_ordre, a.prochain_envoi, a.probleme = t, t, ""
        quoi = "oublier sa Game Boy" if console == pai1.PERSONNE else f"vers {self.nom_de(console)}"
        self.dire(f"> ordre {numero} : {self.nom_de(ecran)}, {quoi}"
                  + ("" if self.present(a, t) else " (il est éteint : l'ordre attend)"))
        return self.tic(t)

    def annuler(self, ecran, t):
        """Cesser d'envoyer l'ordre en attente. S'il est déjà arrivé, l'écran
        fait foi et son ETAT le dira."""
        a = self._ecran(ecran)
        if a.ordre is not None:
            self.dire(f"  ordre {a.ordre.numero} pour {self.nom_de(ecran)} annulé")
            a.ordre, a.probleme = None, ""
            self._enregistrer()
        return []

    def nommer(self, identite, nom):
        a = self.appareils.get(identite)
        if a is None or a.role is None:
            raise Refus("appareil inconnu")
        a.nom = " ".join("".join(c for c in nom if c.isprintable() or c.isspace()).split())[:NOM_MAX]
        self._enregistrer()

    def retirer(self, identite, t):
        """Oublier un appareil éteint. Sa paire reste dans sa propre mémoire : s'il
        revient, il réapparaît."""
        a = self.appareils.get(identite)
        if a is None:
            raise Refus("appareil inconnu")
        if self.present(a, t):
            raise Refus("il est allumé : on ne retire que les appareils éteints")
        if any(b.ordre is not None and b.ordre.console == identite
               for b in self.appareils.values()):
            raise Refus("un ordre en attente vise cette Game Boy : annule-le d'abord")
        self.dire(f"  {self.nom_de(identite)} retiré de la liste")
        del self.appareils[identite]
        self._enregistrer()

    # ------------------------------------------------------------- le panneau

    def vue(self, t):
        """Tout ce que montre le panneau, prêt pour JSON."""
        consoles, ecrans = [], []
        connus = sorted((a for a in self.appareils.values() if a.role is not None),
                        key=lambda a: (self.nom_de(a.identite).lower(), a.identite))
        for a in connus:
            la = self.present(a, t)
            e = a.etat if la else None
            commun = {
                "id": a.identite.hex(), "court": court(a.identite), "nom": a.nom,
                "affiche": self.nom_de(a.identite), "present": la, "media": a.media,
                "firmware": a.firmware,
                "rssi": e.rssi if e and e.rssi else None,
                "cadence": e.cadence if e else None,
                "via": a.relais.hex() if la and a.relais != pai1.PERSONNE else None,
            }
            if a.role == pai1.CONSOLE:
                occupants = self.occupants(a.identite)
                consoles.append(dict(commun, canal=a.canal, places=self.places(a.identite),
                                     relies=e.relies if e else None,
                                     ecrans=[i.hex() for i in occupants]))
                continue
            if not la:
                situation = "eteint"
            elif e is None:
                situation = "allume"
            else:
                situation = "lie" if e.phase == pai1.LIE else "attente"
            console = None if a.console in (None, pai1.PERSONNE) else a.console
            ordre = None
            if a.ordre is not None:
                vise = a.ordre.console
                ordre = {"numero": a.ordre.numero, "envoye": a.ordre.envoye,
                         "console": None if vise == pai1.PERSONNE else vise.hex(),
                         "console_nom": None if vise == pai1.PERSONNE else self.nom_de(vise)}
            refus = {}
            for c in connus:
                if c.role == pai1.CONSOLE and c.media == a.media:
                    r = self.refus_de_choix(a, c.identite, t)
                    if r:
                        refus[c.identite.hex()] = r
            ecrans.append(dict(
                commun, situation=situation,
                paire_connue=a.console is not None,
                console=None if console is None else console.hex(),
                console_nom=None if console is None else self.nom_de(console),
                pertes=e.pertes if e else None,
                recues_total=a.recues, perdues_total=a.perdues,
                ordre=ordre, probleme=a.probleme, refus=refus))
        return {"central": court(self.identite), "consoles": consoles, "ecrans": ecrans}


def _identite(hexa):
    i = bytes.fromhex(hexa)
    if len(i) != 8 or i == pai1.PERSONNE:
        raise ValueError(f"identité illisible : {hexa}")
    return i


def _identite_neuve():
    while True:
        i = os.urandom(8)
        if i != pai1.PERSONNE:
            return i
