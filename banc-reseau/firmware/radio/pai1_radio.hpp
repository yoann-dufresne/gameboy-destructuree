/**
 * Banc R4 - ce que la fausse Game Boy et l'écran partagent de PAI1
 */
#pragma once

#include <cstdio>

#include "lwip/pbuf.h"
#include "pai1.h"
#include "pico/unique_id.h"

namespace pai1_radio {

inline pai1_id mon_identite() {
    pico_unique_board_id_t u;
    pico_get_unique_board_id(&u);
    pai1_id id;
    static_assert(sizeof(u.id) == sizeof(id.o));
    std::memcpy(id.o, u.id, sizeof(id.o));
    return id;
}

struct Hexa {
    char t[17];
};
inline Hexa hexa(const pai1_id &id) {
    Hexa h;
    for (int i = 0; i < 8; ++i)
        std::snprintf(h.t + 2 * i, 3, "%02X", id.o[i]);
    return h;
}

/* Copie le paquet dans `d` (PAI1_TAILLE_MAX octets). Rend sa taille, ou 0 s'il
 * n'est pas un message PAI1 valide. Ne libère pas `p`. */
inline uint16_t lire(pbuf *p, uint8_t *d) {
    if (p == nullptr || p->tot_len > PAI1_TAILLE_MAX)
        return 0;
    const uint16_t n = pbuf_copy_partial(p, d, PAI1_TAILLE_MAX, 0);
    return pai1_valide(d, n) ? n : 0;
}

inline pai1_entete entete(const uint8_t *d) {
    pai1_entete e;
    std::memcpy(&e, d, sizeof(e));
    return e;
}

} // namespace pai1_radio
