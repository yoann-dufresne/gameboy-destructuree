/**
 * Deux secteurs de flash qui se comportent comme les vrais : effacer met tout à
 * 1, écrire ne sait que mettre des bits à 0, et une coupure au milieu laisse un
 * mélange au hasard. Pour test_memoire.cpp et simulation.cpp.
 */
#pragma once

#include "memoire_sure.hpp"

#include <algorithm>
#include <functional>
#include <random>
#include <vector>

struct Coupure {}; /* le courant est parti : lancée au milieu d'une écriture */

struct FausseFlash : appairage::FlashES {
    static constexpr size_t SECTEUR = 4096;
    static constexpr long EFFACEMENT = 40, ECRITURE = 260; /* instants où couper */
    static constexpr long OPERATIONS = EFFACEMENT + ECRITURE;
    enum Panne { AUCUNE, REFUSE, REFUSE_PAGE, DE_TRAVERS };

    std::vector<uint8_t> secteurs[2];
    std::mt19937 h;
    long coupure = -1; /* instants avant la coupure ; -1 : jamais */
    Panne panne = AUCUNE;
    int ecritures = 0;
    std::function<void()> observateur = [] {}; /* avant chaque effacement */

    explicit FausseFlash(uint32_t graine) : h(graine) {
        for (auto &s : secteurs)
            s.assign(SECTEUR, 0xFF);
    }
    void lire(uint8_t e, uint8_t *d, size_t n) override {
        std::copy_n(secteurs[e].begin(), n, d);
    }
    bool effacer(uint8_t e) override {
        observateur();
        if (panne == REFUSE)
            return false;
        const double part = couper(EFFACEMENT);
        for (auto &o : secteurs[e])
            for (int b = 0; b < 8; ++b)
                if (part >= 1 || u() < part)
                    o |= (uint8_t)(1 << b);
        if (part < 1)
            throw Coupure{};
        return true;
    }
    bool ecrire(uint8_t e, const uint8_t page[appairage::FLASH_PAGE]) override {
        if (panne == REFUSE_PAGE)
            return false;
        const double part = couper(ECRITURE);
        bool manque = panne == DE_TRAVERS; /* un bit au moins reste à 1 */
        for (size_t i = 0; i < appairage::FLASH_PAGE; ++i)
            for (int b = 0; b < 8; ++b)
                if (!(page[i] >> b & 1) && (part >= 1 || u() < part)) {
                    if (!manque)
                        secteurs[e][i] &= (uint8_t)~(1 << b);
                    manque = panne == DE_TRAVERS && u() < 0.02;
                }
        if (part < 1)
            throw Coupure{};
        ++ecritures;
        return true;
    }

private:
    double u() { return (double)(h() & 0xFFFFFF) / 0x1000000; }
    /* La part de l'opération accomplie avant la coupure ; 1 : entière. */
    double couper(long duree) {
        if (coupure < 0)
            return 1;
        if (coupure >= duree) {
            coupure -= duree;
            return 1;
        }
        const double p = (double)coupure / (double)duree;
        coupure = -1;
        return p;
    }
};
