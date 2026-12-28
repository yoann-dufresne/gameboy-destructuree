#include "memoire.hpp"

#include <cstring>

#include "hardware/flash.h"
#include "pico/flash.h"
#include "pico/stdlib.h"

namespace memoire {
namespace {

constexpr uint32_t MAGIC = 0x4D345242u; /* 'B','R','4','M' */

struct Entete {
    uint32_t magic;
    uint32_t n;
    uint32_t somme;
};

uint32_t somme(const uint8_t *o, size_t n) { /* FNV-1a */
    uint32_t h = 2166136261u;
    for (size_t i = 0; i < n; ++i)
        h = (h ^ o[i]) * 16777619u;
    return h;
}

uint32_t decalage(Secteur s) {
    return PICO_FLASH_SIZE_BYTES - (uint32_t)(s + 1) * FLASH_SECTOR_SIZE;
}

uint8_t page[FLASH_PAGE_SIZE];
uint32_t cible;

void effacer_et_ecrire(void *) {
    flash_range_erase(cible, FLASH_SECTOR_SIZE);
    flash_range_program(cible, page, FLASH_PAGE_SIZE);
}

} // namespace

bool lire(Secteur s, void *d, size_t n) {
    const auto *o = reinterpret_cast<const uint8_t *>(XIP_BASE + decalage(s));
    Entete e;
    std::memcpy(&e, o, sizeof(e));
    if (e.magic != MAGIC || e.n != n || e.somme != somme(o + sizeof(e), n))
        return false;
    std::memcpy(d, o + sizeof(e), n);
    return true;
}

bool ecrire(Secteur s, const void *d, size_t n) {
    if (sizeof(Entete) + n > sizeof(page))
        return false;
    const Entete e{MAGIC, (uint32_t)n, somme(static_cast<const uint8_t *>(d), n)};
    std::memset(page, 0xFF, sizeof(page));
    std::memcpy(page, &e, sizeof(e));
    std::memcpy(page + sizeof(e), d, n);
    cible = decalage(s);
    if (flash_safe_execute(effacer_et_ecrire, nullptr, 100) != PICO_OK)
        return false;
    return std::memcmp(reinterpret_cast<const void *>(XIP_BASE + cible), page, sizeof(page)) == 0;
}

} // namespace memoire
