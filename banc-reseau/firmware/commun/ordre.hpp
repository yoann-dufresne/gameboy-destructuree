/**
 * Banc R4 - que faire d'un ORDRE d'appairage (reseau.md §8.3)
 *
 * La décision seule, sans flash ni radio : se teste sur PC (test/test_r4.cpp).
 */
#pragma once

#include "pai1.h"

namespace ordre {

struct Paire {
    pai1_id console;        /* personne : jamais appairé */
    uint32_t dernier_ordre; /* 0 : aucun                 */
};

enum class Suite : uint8_t {
    APPLIQUER, /* nouveau : écrire en flash, confirmer, changer de réseau */
    REPETER,   /* déjà appliqué : confirmer à nouveau, sans rien réécrire */
    PERIME,    /* numéro dépassé, ou le même avec une autre paire         */
};

inline Suite decider(const Paire &p, const pai1_ordre &o) {
    if (o.numero > p.dernier_ordre)
        return Suite::APPLIQUER;
    if (o.numero == p.dernier_ordre && pai1_meme(o.console, p.console))
        return Suite::REPETER;
    return Suite::PERIME;
}

} // namespace ordre
