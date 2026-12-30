/**
 * Banc de coexistence - ce qu'un écran reçoit : images complètes, pertes, gels
 *
 * Le réassemblage des tranches PXL1, sans la radio : il se teste sur PC
 * (test/test_r4.cpp). Sorti de radio/faux_ecran.cpp pour servir aussi à
 * l'écran qui change de Game Boy (radio/ecran_paires.cpp).
 */
#pragma once

#include <cstdint>

#include "banc.h"

namespace images {

constexpr uint32_t GEL_US = 50'000;
constexpr int REPRISE = 60; /* une seconde d'images : aucun paquet n'a ce retard */
constexpr uint32_t PERIODE_US = BANC_IMAGE_PERIODE_NS / 1000;

struct Comptes {
    uint32_t paquets, completes, incompletes, doublons, trous50;
    uint32_t gel_total_ms; /* durée cumulée des gels                       */
    uint32_t gel_max_ms;   /* le plus long depuis la remise à zéro         */
    uint32_t trou_max_us, ecart_max_us; /* sur la dernière seconde         */
};

class Suivi {
public:
    Comptes cpt{};
    uint32_t t_complete = 0; /* la dernière image complète */
    bool vue = false;        /* il y en a eu une           */

    /* Une tranche reçue à `t` (us). Rend true si elle complète une image. */
    bool tranche(uint16_t id, uint16_t offset, uint32_t lg, bool derniere, uint32_t t) {
        cpt.paquets++;
        if (t_paquet && t - t_paquet > cpt.trou_max_us)
            cpt.trou_max_us = t - t_paquet;
        t_paquet = t;
        if (!amorce) {
            amorce = true;
            image = id;
            soldee = true; /* la première image est prise en route */
        }
        int16_t ecart = (int16_t)(id - image);
        if (ecart < -REPRISE) { /* l'émetteur a redémarré : il renumérote de 0 */
            reprendre();
            amorce = true;
            image = id;
            ecart = 0;
        }
        if (ecart < 0) {
            cpt.doublons++;
            return false;
        }
        if (ecart > 0)
            nouvelle(id);
        for (uint8_t i = 0; i < nb_offsets; ++i)
            if (offsets[i] == offset) {
                cpt.doublons++;
                return false;
            }
        if (soldee)
            return false;
        if (nb_offsets < 16)
            offsets[nb_offsets++] = offset;
        octets += lg;
        if (derniere)
            total = offset + lg;
        if (!total || octets != total)
            return false;
        soldee = true;
        cpt.completes++;
        if (vue) {
            const uint32_t dt = t - t_complete;
            if (dt > GEL_US) {
                cpt.trous50++;
                cpt.gel_total_ms += dt / 1000;
                if (dt / 1000 > cpt.gel_max_ms)
                    cpt.gel_max_ms = dt / 1000;
            }
            const uint32_t ec = dt > PERIODE_US ? dt - PERIODE_US : PERIODE_US - dt;
            if (ec > cpt.ecart_max_us)
                cpt.ecart_max_us = ec;
        }
        vue = true;
        t_complete = t;
        return true;
    }

    /* Une autre source, ou une remise à zéro : ce qui suit repart de rien, et
     * l'attente n'est pas comptée comme un gel. */
    void reprendre() {
        amorce = vue = false;
        soldee = true;
        nb_offsets = 0;
        octets = total = 0;
        t_paquet = 0;
    }

    void zero() {
        cpt = Comptes{};
        reprendre();
    }

private:
    void nouvelle(uint16_t id) {
        if (!soldee)
            cpt.incompletes++;
        /* Des numéros sautés : des images entières n'ont rien livré. */
        const uint16_t saut = (uint16_t)(id - image);
        if (saut > 1)
            cpt.incompletes += saut - 1u;
        image = id;
        nb_offsets = 0;
        octets = total = 0;
        soldee = false;
    }

    bool amorce = false, soldee = true;
    uint16_t image = 0;
    uint16_t offsets[16]{};
    uint8_t nb_offsets = 0;
    uint32_t octets = 0, total = 0, t_paquet = 0;
};

} // namespace images
