/**
 * Protocole PAI1 - qui est là, et qui va avec qui, sur UDP, version 1
 *
 * Ce fichier fait foi pour les Pico comme pour le central, dont le pendant en
 * Python est tools/pai1.py. Les règles d'usage sont dans reseau.md, §8.
 *
 * Mêmes conventions que PXL1, SON1, MAN1 et CAR1 : champs en little-endian,
 * comme le RP2350 ; les structures se lisent directement.
 *
 * « Console » : un Pico de la console, qui émet un réseau (le sniffer pour
 * l'image). « Périphérique » : celui qui le rejoint (un écran).
 *
 *   type          sens                      quand
 *   PRESENCE      appareil -> central        toutes les 2 s : qui je suis
 *   ETAT          appareil -> central        chaque seconde : où j'en suis
 *   ACCUEIL       central ou console        en réponse à chaque PRESENCE
 *                 -> appareil                reçue en direct
 *   ORDRE         central -> périphérique    au changement de paire, puis chaque
 *                                           seconde jusqu'à sa confirmation
 *   CONFIRMATION  périphérique -> central    une par ORDRE reçu
 *
 * Un écran appairé n'est pas sur le réseau du central : sa console relaie ses
 * messages, et ceux qui lui sont destinés. Un seul relais, jamais deux.
 *
 * Aucun mot de passe ne voyage ici : ils sont dans les secrets.h.
 */
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>

#define PAI1_PORT      4246
#define PAI1_VERSION      1
#define PAI1_ENTETE      32
#define PAI1_TAILLE_MAX  56 /* le plus long message, un ETAT */

/* 'P','A','I','1' lus en little-endian */
#define PAI1_MAGIC 0x31494150u

/* Les cadences. */
#define PAI1_PRESENCE_MS 2000u
#define PAI1_ETAT_MS     1000u
#define PAI1_ORDRE_MS    1000u /* répétition d'un ordre non confirmé */
#define PAI1_ABSENT_MS   5000u /* sans nouvelles : l'appareil est éteint ou parti */
#define PAI1_PERDU_MS    6000u /* trois PRESENCE sans ACCUEIL : le lien est mort */

enum : uint8_t {
    PAI1_PRESENCE     = 0,
    PAI1_ETAT         = 1,
    PAI1_ACCUEIL      = 2,
    PAI1_ORDRE        = 3,
    PAI1_CONFIRMATION = 4,
};

/* L'identité d'un appareil : les 8 octets de pico_get_unique_board_id(), dans
 * leur ordre. En hexadécimal, c'est le numéro de série USB de la carte. Le
 * central tire la sienne au hasard une fois pour toutes. Tout à zéro : personne. */
struct __attribute__((packed)) pai1_id {
    uint8_t o[8];
};
static_assert(sizeof(pai1_id) == 8, "identite PAI1 non compacte");

struct __attribute__((packed)) pai1_entete {
    uint32_t magic;       /*  0 */
    uint8_t  type;        /*  4 */
    uint8_t  version;     /*  5 */
    uint16_t longueur;    /*  6 : octets de charge après l'en-tête */
    pai1_id  emetteur;    /*  8 : l'auteur du message, jamais celui qui le relaie */
    pai1_id  destinataire;/* 16 : personne pour PRESENCE, ETAT et CONFIRMATION */
    pai1_id  relais;      /* 24 : la console qui l'a relayé, personne si direct */
};
static_assert(sizeof(pai1_entete) == PAI1_ENTETE, "en-tete PAI1 non compact");

/* ---- PRESENCE : qui je suis --------------------------------------------- */

/* Les réseaux de reseau.md §2.1, dans le même ordre. */
enum : uint8_t {
    PAI1_IMAGE     = 0,
    PAI1_SON       = 1,
    PAI1_MANETTES  = 2,
    PAI1_CARTOUCHE = 3,
};

enum : uint8_t {
    PAI1_CONSOLE      = 0, /* émet son réseau */
    PAI1_PERIPHERIQUE = 1, /* rejoint celui de sa console */
};

struct __attribute__((packed)) pai1_presence {
    uint8_t media;        /*  0 : PAI1_IMAGE... */
    uint8_t role;         /*  1 */
    uint8_t canal;        /*  2 : console : canal émis, 1 à 13 ; périphérique : 0 */
    uint8_t places;       /*  3 : console : périphériques acceptés ; périphérique : 0 */
    char    firmware[16]; /*  4 : ASCII imprimable, complété par des zéros, un au moins */
};
static_assert(sizeof(pai1_presence) == 20, "PRESENCE PAI1 non compacte");

/* ---- ETAT : où j'en suis ------------------------------------------------ */

enum : uint8_t {
    PAI1_EMET       = 0, /* console : elle émet son réseau */
    PAI1_SANS_PAIRE = 1, /* périphérique jamais appairé, ou dont on a effacé la paire */
    PAI1_CHERCHE    = 2, /* appairé, mais sa console est introuvable ou pleine */
    PAI1_LIE        = 3, /* appairé, et sur le réseau de sa console */
};

struct __attribute__((packed)) pai1_etat {
    pai1_id  console;       /*  0 : la paire en mémoire ; personne s'il n'y en a pas */
    uint32_t dernier_ordre; /*  8 : numéro du dernier ORDRE appliqué, gardé en flash ; 0 : aucun */
    uint32_t duree_s;       /* 12 : depuis le démarrage */
    uint8_t  phase;         /* 16 : PAI1_EMET... */
    uint8_t  relies;        /* 17 : console : périphériques reliés ; périphérique : 0 */
    int8_t   rssi;          /* 18 : dBm, du réseau rejoint ; 0 : inconnu */
    uint8_t  reserve;       /* 19 : 0 */
    uint16_t cadence;       /* 20 : images (ou paquets) de la dernière seconde */
    uint16_t pertes;        /* 22 : celles qui ont manqué, dans la même seconde */
};
static_assert(sizeof(pai1_etat) == 24, "ETAT PAI1 non compact");

/* ---- ACCUEIL : je t'entends --------------------------------------------- */

enum : uint8_t {
    PAI1_CENTRAL_JOINT = 0x01, /* l'émetteur est le central, ou il l'entend */
};

struct __attribute__((packed)) pai1_accueil {
    uint8_t drapeaux;   /* 0 */
    uint8_t reserve[3]; /* 1 : 0 */
};
static_assert(sizeof(pai1_accueil) == 4, "ACCUEIL PAI1 non compact");

/* ---- ORDRE et CONFIRMATION ---------------------------------------------- */

enum : uint8_t {
    PAI1_APPAIRER = 0, /* retenir `console`, et la rejoindre */
    PAI1_OUBLIER  = 1, /* effacer la paire ; `console` : personne */
};

/* Le numéro est propre à chaque périphérique : son `dernier_ordre`, plus un.
 * Un ordre en retard porte donc un numéro déjà dépassé, et ne défait rien. */
struct __attribute__((packed)) pai1_ordre {
    uint32_t numero;     /* 0 : jamais 0 */
    uint8_t  genre;      /* 4 */
    uint8_t  reserve[3]; /* 5 : 0 */
    pai1_id  console;    /* 8 */
};
static_assert(sizeof(pai1_ordre) == 16, "ORDRE PAI1 non compact");

enum : uint8_t {
    PAI1_APPLIQUE = 0, /* la paire est en flash ; vaut aussi pour un ordre répété */
    PAI1_PERIME   = 1, /* numéro déjà dépassé : rien n'a changé */
    PAI1_ECHEC    = 2, /* l'écriture en flash a échoué : rien n'a changé */
};

struct __attribute__((packed)) pai1_confirmation {
    uint32_t numero;     /* 0 : celui de l'ORDRE */
    uint8_t  resultat;   /* 4 */
    uint8_t  reserve[3]; /* 5 : 0 */
    pai1_id  console;    /* 8 : la paire en mémoire après l'ordre */
};
static_assert(sizeof(pai1_confirmation) == 16, "CONFIRMATION PAI1 non compacte");

static_assert(PAI1_ENTETE + sizeof(pai1_etat) == PAI1_TAILLE_MAX, "PAI1_TAILLE_MAX");

/* ---- Lire et écrire ----------------------------------------------------- */

inline bool pai1_personne(const pai1_id &id) {
    for (uint8_t o : id.o)
        if (o)
            return false;
    return true;
}

inline bool pai1_meme(const pai1_id &a, const pai1_id &b) {
    return std::memcmp(a.o, b.o, sizeof(a.o)) == 0;
}

/* Octets de charge d'un type, ou -1 s'il est inconnu. */
inline int pai1_charge(uint8_t type) {
    switch (type) {
    case PAI1_PRESENCE:     return (int)sizeof(pai1_presence);
    case PAI1_ETAT:         return (int)sizeof(pai1_etat);
    case PAI1_ACCUEIL:      return (int)sizeof(pai1_accueil);
    case PAI1_ORDRE:        return (int)sizeof(pai1_ordre);
    case PAI1_CONFIRMATION: return (int)sizeof(pai1_confirmation);
    default:                return -1;
    }
}

/* Écrit un message dans `d`, PAI1_TAILLE_MAX octets au moins. Rend sa taille,
 * 0 si le type est inconnu. `charge` est la structure du type. */
inline size_t pai1_ecrire(uint8_t *d, uint8_t type, const pai1_id &emetteur,
                          const pai1_id &destinataire, const void *charge) {
    const int n = pai1_charge(type);
    if (n < 0)
        return 0;
    pai1_entete e{};
    e.magic = PAI1_MAGIC;
    e.type = type;
    e.version = PAI1_VERSION;
    e.longueur = (uint16_t)n;
    e.emetteur = emetteur;
    e.destinataire = destinataire;
    std::memcpy(d, &e, PAI1_ENTETE);
    std::memcpy(d + PAI1_ENTETE, charge, (size_t)n);
    return PAI1_ENTETE + (size_t)n;
}

/* Lit la charge d'un message que pai1_valide() a accepté. */
template <class T> inline T pai1_lire(const uint8_t *d) {
    T t;
    std::memcpy(&t, d + PAI1_ENTETE, sizeof(T));
    return t;
}

/* Un message bien formé ? Tout le reste s'ignore en silence. Les octets
 * réservés ne sont pas vérifiés : une version 1 enrichie pourra s'en servir. */
inline bool pai1_valide(const uint8_t *d, size_t n) {
    if (n < PAI1_ENTETE)
        return false;
    pai1_entete e;
    std::memcpy(&e, d, PAI1_ENTETE);
    const int charge = e.magic == PAI1_MAGIC && e.version == PAI1_VERSION ? pai1_charge(e.type) : -1;
    if (charge < 0 || e.longueur != charge || n != PAI1_ENTETE + (size_t)charge)
        return false;
    if (pai1_personne(e.emetteur))
        return false;
    /* Seul ce qui descend a un destinataire. */
    const bool descend = e.type == PAI1_ACCUEIL || e.type == PAI1_ORDRE;
    if (descend == pai1_personne(e.destinataire))
        return false;

    switch (e.type) {
    case PAI1_PRESENCE: {
        const auto p = pai1_lire<pai1_presence>(d);
        if (p.media > PAI1_CARTOUCHE || p.role > PAI1_PERIPHERIQUE)
            return false;
        if (p.role == PAI1_CONSOLE ? (p.canal < 1 || p.canal > 13 || p.places == 0)
                                   : (p.canal != 0 || p.places != 0))
            return false;
        /* Ce texte finit dans une page web : rien que de l'ASCII imprimable. */
        bool fini = false;
        for (char c : p.firmware) {
            if (c == 0)
                fini = true;
            else if (fini || c < 0x20 || c > 0x7E)
                return false;
        }
        return fini;
    }
    case PAI1_ETAT: {
        const auto s = pai1_lire<pai1_etat>(d);
        if (s.phase > PAI1_LIE)
            return false;
        const bool appaire = s.phase == PAI1_CHERCHE || s.phase == PAI1_LIE;
        return appaire != pai1_personne(s.console);
    }
    case PAI1_ORDRE: {
        const auto o = pai1_lire<pai1_ordre>(d);
        if (o.numero == 0 || o.genre > PAI1_OUBLIER)
            return false;
        return (o.genre == PAI1_OUBLIER) == pai1_personne(o.console);
    }
    case PAI1_CONFIRMATION: {
        const auto c = pai1_lire<pai1_confirmation>(d);
        return c.numero != 0 && c.resultat <= PAI1_ECHEC;
    }
    default:
        return true;
    }
}

/* Marque un message valide comme relayé par la console `moi`, dans un sens
 * comme dans l'autre. Refuse ce qui ne se relaie pas : un message déjà
 * relayé, ou un ACCUEIL, qui ne vaut que d'un voisin à l'autre. */
inline bool pai1_relayer(uint8_t *d, const pai1_id &moi) {
    pai1_entete e;
    std::memcpy(&e, d, PAI1_ENTETE);
    if (e.type == PAI1_ACCUEIL || !pai1_personne(e.relais))
        return false;
    e.relais = moi;
    std::memcpy(d, &e, PAI1_ENTETE);
    return true;
}

/* Le réseau qu'émet la console `id` : gb-image-1A2B, les quatre derniers
 * chiffres de son identité. Le périphérique le déduit de sa paire ; aucun nom
 * de réseau ne voyage. `nom` : 32 octets au moins. */
#define PAI1_NOM_MAX 32
inline bool pai1_nom_reseau(char *nom, uint8_t media, const pai1_id &id) {
    const char *prefixe;
    switch (media) {
    case PAI1_IMAGE:     prefixe = "gb-image-"; break;
    case PAI1_SON:       prefixe = "gb-son-"; break;
    case PAI1_MANETTES:  prefixe = "gb-manettes-"; break;
    case PAI1_CARTOUCHE: prefixe = "gb-cartouche-"; break;
    default:             return false;
    }
    static const char hexa[] = "0123456789ABCDEF";
    size_t n = std::strlen(prefixe);
    std::memcpy(nom, prefixe, n);
    for (int i = 6; i < 8; ++i) {
        nom[n++] = hexa[id.o[i] >> 4];
        nom[n++] = hexa[id.o[i] & 15];
    }
    nom[n] = 0;
    return true;
}
