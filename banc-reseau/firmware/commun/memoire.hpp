/**
 * Banc R4 - de petits blocs gardés en flash
 *
 * Un secteur par usage, à partir de la fin. Le dernier est celui de
 * reglages.cpp, que R1 et R2 gardent.
 */
#pragma once

#include <cstddef>
#include <cstdint>

namespace memoire {

enum Secteur : uint8_t {
    R4 = 1,    /* les réglages de la fausse Game Boy        */
    PAIRE = 2, /* la paire de l'écran, écrite en marche     */
};

/* Rend false, sans toucher à `d`, si le secteur n'a rien de valide. */
bool lire(Secteur s, void *d, size_t n);

/* Écrit et relit. Coupe les interruptions quelques dizaines de ms : à appeler
 * depuis la boucle, jamais depuis un rappel de lwIP. */
bool ecrire(Secteur s, const void *d, size_t n);

} // namespace memoire
