/**
 * Rejoindre un réseau, le quitter, en chercher un : ce que l'écran et la Game
 * Boy partagent.
 *
 * Aucune décision d'appairage ici, seulement les pièges du pilote cyw43
 * (reseau.md §8.5, banc-reseau/firmware/commun/association.hpp) :
 *   - un lien mort peut rester « association en cours » pour toujours : on
 *     renonce au bout de GARDE_MS ;
 *   - une demande trop proche d'un départ passe inaperçue : PAUSE_MS entre les
 *     deux ;
 *   - une recherche de réseau en cours ne s'interrompt pas : on attend sa fin
 *     avant de quitter ou de rejoindre quoi que ce soit.
 */
#pragma once

#include "pai1.h"

#include <cstddef>
#include <cstdint>
#include <cstring>

namespace appairage {

/* Une adresse IPv4, telle que le firmware la range ; l'automate ne fait que la
 * comparer et la rendre. */
using Adresse = uint32_t;
constexpr Adresse DIFFUSION = 0;

enum class Lien : uint8_t {
    HORS,     /* rien, ou un échec : introuvable, refusé, mot de passe */
    EN_COURS, /* association demandée                                  */
    SANS_IP,  /* associé, en attente de DHCP                           */
    PRET,
};

struct Bssid {
    uint8_t o[6];
    bool operator==(const Bssid &) const = default;
};

enum class Reseau : uint8_t { CENTRAL, IMAGE }; /* lequel des deux mots de passe */

struct Cible {
    Reseau reseau = Reseau::CENTRAL;
    char nom[33] = {};
    /* Avec l'adresse radio et le canal, le pilote ne cherche que sur ce canal ;
     * sans, il les balaie tous. */
    bool par_adresse = false;
    Bssid bssid{};
    uint8_t canal = 0;
};

/* Ce que le firmware fournit : le côté « station » du WiFi. Rien n'y bloque. */
struct RadioES {
    virtual ~RadioES() = default;
    virtual void rejoindre(const Cible &c) = 0;
    /* Quitte le réseau rejoint, ou abandonne la demande. Arrête DHCP et VIDE LA
     * TABLE ARP : toutes les Game Boy sont en 192.168.4.1. Ne touche pas au
     * réseau que la carte émet. */
    virtual void quitter() = 0;
    virtual Lien lien() = 0;
    virtual int8_t rssi() = 0; /* du réseau rejoint ; 0 : inconnu */
    /* Lance un balayage de tous les canaux ; chaque réseau entendu revient par
     * sur_reseau_vu(). false : la puce refuse. */
    virtual bool chercher(const char *nom) = 0;
    virtual bool recherche_en_cours() = 0;
    /* Vers le réseau rejoint, port PAI1_PORT. */
    virtual void envoyer(Adresse a, const uint8_t *d, size_t n) = 0;
};

constexpr uint32_t PAUSE_MS = 200;             /* entre un départ et une demande */
constexpr uint32_t GARDE_MS = 8000;            /* association sans issue         */
constexpr uint32_t GARDE_IP_MS = 15000;        /* associé, mais jamais d'adresse */
constexpr uint32_t GARDE_RECHERCHE_MS = 8000;  /* balayage qui ne finit pas      */

class Liaison {
public:
    enum class Fait : uint8_t { RIEN, RELIE, ECHEC, PERDU, RECHERCHE_FINIE };

    struct Vu {
        bool trouve = false;
        Bssid bssid{};
        uint8_t canal = 0;
        int16_t rssi = 0;
        uint8_t autre_canal = 0; /* vu, mais seulement hors du canal voulu */
    };

    explicit Liaison(RadioES &r) : radio_(r) {}

    /* Quitte ce qui est en cours et rejoint `c`. L'issue vient par tic(). */
    void viser(const Cible &c) {
        cible_ = c;
        veut_ = true;
        partir();
    }
    void liberer() {
        veut_ = false;
        partir();
    }

    /* Cherche `nom`, dès que la radio est libre ; le lien en cours est gardé.
     * `canal` : le seul qui convienne, 0 pour tous. `ecarte` : à ne pas voir. */
    void chercher(const char *nom, uint8_t canal, const Bssid *ecarte) {
        std::strncpy(nom_, nom, sizeof(nom_) - 1);
        canal_ = canal;
        a_ecarte_ = ecarte != nullptr;
        if (ecarte)
            ecarte_ = *ecarte;
        a_chercher_ = true;
        perimee_ = cherche_;
    }
    void abandonner_recherche() {
        a_chercher_ = false;
        perimee_ = cherche_;
    }

    bool reliee() const { return etat_ == Etat::RELIEE && !partir_; }
    /* Un balayage est lancé ou va l'être : la radio n'écoute guère. */
    bool cherche() const { return cherche_ || a_chercher_; }
    /* Demandé, pas encore lancé : on peut toujours y renoncer. */
    bool recherche_en_attente() const { return a_chercher_; }
    const Vu &vu() const { return vu_; }

    void reseau_vu(const char *nom, size_t lg, const Bssid &b, uint8_t canal, int16_t rssi) {
        if (!cherche_ || perimee_ || lg != std::strlen(nom_) || std::memcmp(nom, nom_, lg) != 0)
            return;
        if (a_ecarte_ && b == ecarte_)
            return;
        if (canal_ && canal != canal_) {
            vu_.autre_canal = canal;
            return;
        }
        if (vu_.trouve && rssi <= vu_.rssi)
            return;
        vu_.trouve = true;
        vu_.bssid = b;
        vu_.canal = canal;
        vu_.rssi = rssi;
    }

    Fait tic(uint32_t t) {
        if (cherche_) {
            if (radio_.recherche_en_cours() && t - t_recherche_ < GARDE_RECHERCHE_MS)
                return etat_ == Etat::RELIEE && !partir_ && radio_.lien() != Lien::PRET
                           ? finir(Fait::PERDU) : Fait::RIEN;
            cherche_ = false;
            if (!perimee_)
                return Fait::RECHERCHE_FINIE;
        }
        if (partir_) {
            partir_ = false;
            radio_.quitter();
            etat_ = Etat::PAUSE;
            t_ = t;
            return Fait::RIEN;
        }
        switch (etat_) {
        case Etat::PAUSE:
            if (t - t_ < PAUSE_MS)
                return Fait::RIEN;
            if (veut_) {
                radio_.rejoindre(cible_);
                etat_ = Etat::ESSAI;
                avant_ = Lien::EN_COURS;
                t_ = t;
                return Fait::RIEN;
            }
            etat_ = Etat::LIBRE;
            break;
        case Etat::ESSAI: {
            const Lien l = radio_.lien();
            if (l == Lien::PRET) {
                etat_ = Etat::RELIEE;
                return Fait::RELIE;
            }
            if (l != avant_) {
                avant_ = l;
                t_ = t;
            }
            if (l == Lien::HORS || t - t_ >= (l == Lien::SANS_IP ? GARDE_IP_MS : GARDE_MS))
                return finir(Fait::ECHEC);
            return Fait::RIEN;
        }
        case Etat::RELIEE:
            if (radio_.lien() != Lien::PRET)
                return finir(Fait::PERDU);
            break;
        case Etat::LIBRE:
            break;
        }
        if (a_chercher_) {
            a_chercher_ = perimee_ = false;
            vu_ = Vu{};
            if (!radio_.chercher(nom_))
                return Fait::RECHERCHE_FINIE;
            cherche_ = true;
            t_recherche_ = t;
        }
        return Fait::RIEN;
    }

private:
    enum class Etat : uint8_t { LIBRE, PAUSE, ESSAI, RELIEE };

    /* Un départ annule aussi la recherche : celui qui part en redemandera une. */
    void partir() {
        partir_ = true;
        abandonner_recherche();
    }
    /* Le pilote garde parfois l'état d'un lien mort : toujours repartir de zéro. */
    Fait finir(Fait f) {
        liberer();
        return f;
    }

    RadioES &radio_;
    Cible cible_{};
    Vu vu_{};
    char nom_[33] = {};
    Bssid ecarte_{};
    uint32_t t_ = 0, t_recherche_ = 0;
    uint8_t canal_ = 0;
    Etat etat_ = Etat::LIBRE;
    Lien avant_ = Lien::HORS;
    bool veut_ = false, partir_ = false;
    bool a_chercher_ = false, cherche_ = false, perimee_ = false, a_ecarte_ = false;
};

/* Copie `nom` dans une cible, tronqué à 32 caractères, la limite du WiFi. */
inline void nommer(Cible &c, const char *nom) {
    std::memset(c.nom, 0, sizeof(c.nom));
    std::strncpy(c.nom, nom, sizeof(c.nom) - 1);
}

inline void remplir_firmware(char (&d)[16], const char *nom) {
    std::memset(d, 0, sizeof(d));
    std::strncpy(d, nom, sizeof(d) - 1);
}

} // namespace appairage
