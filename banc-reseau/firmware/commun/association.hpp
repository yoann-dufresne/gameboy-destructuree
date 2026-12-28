/**
 * Banc de coexistence - quand rejoindre un réseau, quand le quitter
 *
 * La décision seule, sans la radio : elle se teste sur PC (test/test_r4.cpp).
 * station.cpp et radio.cpp l'appliquent.
 *
 * ⚠️ Deux pièges du pilote cyw43, lus dans cyw43_ctrl.c :
 *   - quand le point d'accès disparaît, le lien tombe mais l'état reste
 *     « association en cours », pour toujours (constaté sur le sniffer le
 *     26/10/2026). D'où le délai de garde, puis un départ ;
 *   - un départ s'achève par un événement qui remet l'état à zéro. S'il arrive
 *     après la nouvelle demande, l'association aboutit sans que le pilote le
 *     voie. D'où la pause entre le départ et la demande.
 */
#pragma once

#include <cstdint>

namespace association {

enum class Lien : uint8_t {
    HORS,     /* rien en cours, ou un échec : on peut redemander */
    EN_COURS, /* association demandée                            */
    SANS_IP,  /* associé, en attente de DHCP                     */
    PRET,
};

enum class Action : uint8_t { RIEN, QUITTER, REJOINDRE };

constexpr uint32_t GARDE_MS = 8000;     /* association sans issue           */
constexpr uint32_t GARDE_IP_MS = 15000; /* associé, mais jamais d'adresse   */
constexpr uint32_t PAUSE_MS = 200;      /* entre un départ et une demande   */

class Suivi {
public:
    explicit Suivi(uint32_t periode_ms) : periode(periode_ms) {}

    /* Le réseau visé vient de changer, ou le lien est jugé mort : partir. */
    void changer() { a_changer = true; }

    Action suivre(uint32_t t, Lien lien) {
        if (en_pause) {
            if (t - t_pause < PAUSE_MS)
                return Action::RIEN;
            en_pause = false;
            return demander(t);
        }
        if (a_changer) {
            a_changer = false;
            return lien == Lien::HORS ? demander(t) : partir(t);
        }
        if (lien != avant) {
            avant = lien;
            t_etat = t;
        }
        switch (lien) {
        case Lien::PRET:
            return Action::RIEN;
        case Lien::EN_COURS:
            return t - t_etat < GARDE_MS ? Action::RIEN : partir(t);
        case Lien::SANS_IP:
            return t - t_etat < GARDE_IP_MS ? Action::RIEN : partir(t);
        default:
            return demande && t - t_demande < periode ? Action::RIEN : demander(t);
        }
    }

private:
    Action demander(uint32_t t) {
        demande = true;
        a_changer = false; /* la demande porte déjà le réseau visé */
        t_demande = t_etat = t;
        avant = Lien::EN_COURS;
        return Action::REJOINDRE;
    }
    Action partir(uint32_t t) {
        en_pause = true;
        t_pause = t;
        return Action::QUITTER;
    }

    uint32_t periode; /* entre deux demandes, quand le réseau est introuvable */
    uint32_t t_demande = 0, t_etat = 0, t_pause = 0;
    Lien avant = Lien::HORS;
    bool demande = false, en_pause = false, a_changer = false;
};

} // namespace association
