/**
 * Banc de coexistence - la fausse capture : des tranches à l'heure de la console
 *
 * Une vraie Game Boy n'attend pas la radio. Les tranches tombent à heure fixe,
 * et le sniffer en garde 7 au plus en attente (FILE_N, capture.cpp) : au-delà,
 * la nouvelle est perdue. Ce modèle fait de même, pour qu'une radio qui bloque
 * le Pico se voie comme elle se verrait dans l'installation.
 *
 * Sans la radio ni l'horloge : se teste sur PC (test/test_r4.cpp).
 */
#pragma once

#include <cstdint>

#include "banc.h"

namespace cadence {

constexpr uint8_t FILE_MAX = 7;

struct Tranche {
    uint32_t image;
    uint8_t rang; /* 0 à BANC_IMAGE_TRANCHES - 1 */
};

/* Quand part la tranche `k`, en µs depuis le début de l'image : ses 35 lignes
 * capturées ; la dernière, de 4 lignes, à la 144e. */
inline uint32_t depart_us(int k) {
    int lignes = (k + 1) * BANC_IMAGE_LIGNES_TRANCHE;
    if (lignes > BANC_IMAGE_LIGNES_VISIBLES)
        lignes = BANC_IMAGE_LIGNES_VISIBLES;
    return (uint32_t)((uint64_t)lignes * BANC_IMAGE_LIGNE_NS / 1000);
}

class Capture {
public:
    uint32_t perdues = 0; /* file pleine */

    void demarrer(uint64_t t_us) {
        t0_ns = t_us * 1000;
        produite = Tranche{0, 0};
        tete = nb = 0;
    }

    /* À appeler souvent. Rend true et la plus ancienne tranche à émettre. */
    bool suivante(uint64_t t_us, Tranche &tr) {
        while (echeance_ns() <= t_us * 1000) {
            if (nb == FILE_MAX)
                perdues++;
            else
                file[(tete + nb++) % FILE_MAX] = produite;
            if (++produite.rang == BANC_IMAGE_TRANCHES) {
                produite.rang = 0;
                produite.image++;
            }
        }
        if (!nb)
            return false;
        tr = file[tete];
        tete = (uint8_t)((tete + 1) % FILE_MAX);
        nb--;
        return true;
    }

private:
    uint64_t echeance_ns() const {
        return t0_ns + (uint64_t)produite.image * BANC_IMAGE_PERIODE_NS +
               (uint64_t)depart_us(produite.rang) * 1000;
    }

    uint64_t t0_ns = 0;
    Tranche produite{0, 0};
    Tranche file[FILE_MAX]{};
    uint8_t tete = 0, nb = 0;
};

} // namespace cadence
