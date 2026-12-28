"""Le protocole `PAI1` en Python, pour le central et les outils du PC.

Le format fait foi dans commun/pai1.h ; test/test_pai1.py vérifie que les deux
disent la même chose, octet pour octet. Bibliothèque standard seulement.

    d = ecrire(Ordre(numero=8, genre=APPAIRER, console=gb2), emetteur=moi, destinataire=ecran)
    m = lire(d)          # Message, ou None si le paquet est mal formé
    m.emetteur, m.relais, m.charge.numero
"""
import struct
from dataclasses import dataclass
from typing import ClassVar

PORT = 4246
VERSION = 1
MAGIC = b"PAI1"
ENTETE = struct.Struct("<4sBBH8s8s8s")

PRESENCE_S, ETAT_S, ORDRE_S, ABSENT_S, PERDU_S = 2.0, 1.0, 1.0, 5.0, 6.0

IMAGE, SON, MANETTES, CARTOUCHE = range(4)
CONSOLE, PERIPHERIQUE = range(2)
EMET, SANS_PAIRE, CHERCHE, LIE = range(4)
CENTRAL_JOINT = 0x01
APPAIRER, OUBLIER = range(2)
APPLIQUE, PERIME, ECHEC = range(3)

PERSONNE = bytes(8)
PREFIXES = {IMAGE: "gb-image-", SON: "gb-son-", MANETTES: "gb-manettes-",
            CARTOUCHE: "gb-cartouche-"}


@dataclass(frozen=True)
class Presence:
    TYPE: ClassVar[int] = 0
    FORMAT: ClassVar[struct.Struct] = struct.Struct("<BBBB16s")
    media: int
    role: int
    canal: int = 0
    places: int = 0
    firmware: str = ""

    def octets(self):
        texte = self.firmware.encode("ascii")
        if len(texte) > 15:
            raise ValueError("firmware : 15 caractères au plus")
        return self.FORMAT.pack(self.media, self.role, self.canal, self.places, texte)

    @classmethod
    def depuis(cls, d):
        media, role, canal, places, brut = cls.FORMAT.unpack(d)
        texte = brut.rstrip(b"\0")
        if len(texte) > 15 or any(not 0x20 <= c <= 0x7E for c in texte):
            return None
        return cls(media, role, canal, places, texte.decode("ascii"))

    def valide(self):
        if self.media > CARTOUCHE or self.role > PERIPHERIQUE:
            return False
        if self.role == CONSOLE:
            return 1 <= self.canal <= 13 and self.places > 0
        return self.canal == 0 and self.places == 0


@dataclass(frozen=True)
class Etat:
    TYPE: ClassVar[int] = 1
    FORMAT: ClassVar[struct.Struct] = struct.Struct("<8sIIBBbxHH")
    console: bytes = PERSONNE
    dernier_ordre: int = 0
    duree_s: int = 0
    phase: int = EMET
    relies: int = 0
    rssi: int = 0
    cadence: int = 0
    pertes: int = 0

    def octets(self):
        return self.FORMAT.pack(self.console, self.dernier_ordre, self.duree_s, self.phase,
                                self.relies, self.rssi, self.cadence, self.pertes)

    @classmethod
    def depuis(cls, d):
        return cls(*cls.FORMAT.unpack(d))

    def valide(self):
        appaire = self.phase in (CHERCHE, LIE)
        return self.phase <= LIE and appaire == (self.console != PERSONNE)


@dataclass(frozen=True)
class Accueil:
    TYPE: ClassVar[int] = 2
    FORMAT: ClassVar[struct.Struct] = struct.Struct("<B3x")
    drapeaux: int = 0

    def octets(self):
        return self.FORMAT.pack(self.drapeaux)

    @classmethod
    def depuis(cls, d):
        return cls(*cls.FORMAT.unpack(d))

    def valide(self):
        return True


@dataclass(frozen=True)
class Ordre:
    TYPE: ClassVar[int] = 3
    FORMAT: ClassVar[struct.Struct] = struct.Struct("<IB3x8s")
    numero: int
    genre: int
    console: bytes = PERSONNE

    def octets(self):
        return self.FORMAT.pack(self.numero, self.genre, self.console)

    @classmethod
    def depuis(cls, d):
        return cls(*cls.FORMAT.unpack(d))

    def valide(self):
        return (self.numero != 0 and self.genre <= OUBLIER
                and (self.genre == OUBLIER) == (self.console == PERSONNE))


@dataclass(frozen=True)
class Confirmation:
    TYPE: ClassVar[int] = 4
    FORMAT: ClassVar[struct.Struct] = struct.Struct("<IB3x8s")
    numero: int
    resultat: int
    console: bytes = PERSONNE

    def octets(self):
        return self.FORMAT.pack(self.numero, self.resultat, self.console)

    @classmethod
    def depuis(cls, d):
        return cls(*cls.FORMAT.unpack(d))

    def valide(self):
        return self.numero != 0 and self.resultat <= ECHEC


CHARGES = {c.TYPE: c for c in (Presence, Etat, Accueil, Ordre, Confirmation)}
DESCENDENT = (Accueil.TYPE, Ordre.TYPE)


@dataclass(frozen=True)
class Message:
    emetteur: bytes
    destinataire: bytes
    relais: bytes
    charge: object


def _coherent(m):
    descend = m.charge.TYPE in DESCENDENT
    return (m.emetteur != PERSONNE and descend == (m.destinataire != PERSONNE)
            and m.charge.valide())


def ecrire(charge, emetteur, destinataire=PERSONNE, relais=PERSONNE):
    """Les octets d'un message. ValueError s'il serait refusé à l'arrivée."""
    for i in (emetteur, destinataire, relais):
        if len(i) != 8:
            raise ValueError("une identité fait 8 octets")
    if not _coherent(Message(emetteur, destinataire, relais, charge)):
        raise ValueError(f"message incohérent : {charge}")
    corps = charge.octets()
    return ENTETE.pack(MAGIC, charge.TYPE, VERSION, len(corps),
                       emetteur, destinataire, relais) + corps


def lire(d):
    """Le message, ou None si le paquet est mal formé."""
    if len(d) < ENTETE.size:
        return None
    magic, type_, version, longueur, emetteur, destinataire, relais = ENTETE.unpack_from(d)
    classe = CHARGES.get(type_)
    if magic != MAGIC or version != VERSION or classe is None:
        return None
    corps = d[ENTETE.size:]
    if longueur != classe.FORMAT.size or len(corps) != longueur:
        return None
    charge = classe.depuis(corps)
    if charge is None:
        return None
    m = Message(emetteur, destinataire, relais, charge)
    return m if _coherent(m) else None


def nom_reseau(media, identite):
    """Le réseau qu'émet cette console : gb-image-1A2B."""
    return PREFIXES[media] + identite[6:].hex().upper()
