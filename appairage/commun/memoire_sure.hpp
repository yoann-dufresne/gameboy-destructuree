/**
 * Garder une petite valeur en flash, même si le courant est coupé pendant
 * l'écriture (reseau.md §8.1 : la paire de l'écran, l'adresse du central).
 *
 * Deux emplacements, un secteur de flash chacun. On écrit toujours dans celui
 * qui ne porte pas la valeur en cours : à tout instant, l'un des deux est
 * intact. Une coupure laisse donc l'ancienne valeur ou la nouvelle, jamais un
 * mélange : le CRC écarte un bloc à moitié écrit, et le numéro de suite dit
 * lequel des deux est le plus récent.
 */
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <type_traits>

namespace appairage {

constexpr size_t FLASH_PAGE = 256;

/* Ce que le firmware fournit : deux secteurs réservés à cette valeur, numérotés
 * 0 et 1, que rien d'autre n'utilise. */
struct FlashES {
    virtual ~FlashES() = default;
    virtual void lire(uint8_t emplacement, uint8_t *d, size_t n) = 0;
    /* false : l'opération n'a pas eu lieu, ou a échoué */
    virtual bool effacer(uint8_t emplacement) = 0;
    virtual bool ecrire(uint8_t emplacement, const uint8_t page[FLASH_PAGE]) = 0;
};

inline uint32_t crc32(const uint8_t *d, size_t n) {
    uint32_t c = ~0u;
    for (size_t i = 0; i < n; ++i) {
        c ^= d[i];
        for (int b = 0; b < 8; ++b)
            c = c & 1 ? (c >> 1) ^ 0xEDB88320u : c >> 1;
    }
    return ~c;
}

/* `usage` distingue les valeurs : une flash qui servait à autre chose, ou une
 * autre version de T, se lit comme vide. */
template <class T> class MemoireSure {
    static_assert(std::has_unique_object_representations_v<T>, "T a des octets de remplissage");
    struct __attribute__((packed)) Entete {
        uint32_t usage, taille, suite;
    };
    static constexpr size_t UTILE = sizeof(Entete) + sizeof(T);
    static_assert(UTILE + 4 <= FLASH_PAGE, "la valeur ne tient pas dans une page");

public:
    MemoireSure(FlashES &f, uint32_t usage) : flash_(f), usage_(usage) {}

    /* Rend false, sans toucher à `v`, si rien de valide n'a jamais été écrit. */
    bool charger(T &v) {
        actif_ = -1;
        for (uint8_t i = 0; i < 2; ++i) {
            uint8_t b[UTILE + 4];
            flash_.lire(i, b, sizeof(b));
            Entete e;
            uint32_t crc;
            std::memcpy(&e, b, sizeof(e));
            std::memcpy(&crc, b + UTILE, 4);
            if (e.usage != usage_ || e.taille != sizeof(T) || crc != crc32(b, UTILE))
                continue;
            if (actif_ >= 0 && (int32_t)(e.suite - suite_) <= 0)
                continue;
            actif_ = (int8_t)i;
            suite_ = e.suite;
            std::memcpy(&v, b + sizeof(e), sizeof(T));
        }
        return actif_ >= 0;
    }

    /* Rend true quand la valeur est en flash, relue. Sinon, l'ancienne y est
     * toujours. */
    bool ecrire(const T &v) {
        const uint8_t cible = actif_ == 0 ? 1 : 0;
        const Entete e{usage_, (uint32_t)sizeof(T), suite_ + 1};
        uint8_t page[FLASH_PAGE], relue[FLASH_PAGE];
        std::memset(page, 0xFF, sizeof(page));
        std::memcpy(page, &e, sizeof(e));
        std::memcpy(page + sizeof(e), &v, sizeof(T));
        const uint32_t crc = crc32(page, UTILE);
        std::memcpy(page + UTILE, &crc, 4);
        if (!flash_.effacer(cible))
            return false;
        bool ok = flash_.ecrire(cible, page);
        if (ok) {
            flash_.lire(cible, relue, sizeof(relue));
            ok = std::memcmp(page, relue, sizeof(page)) == 0;
        }
        if (!ok) {
            flash_.effacer(cible); /* « rien n'a changé » doit rester vrai au prochain démarrage */
            return false;
        }
        actif_ = (int8_t)cible;
        ++suite_;
        return true;
    }

private:
    FlashES &flash_;
    uint32_t usage_;
    uint32_t suite_ = 0;
    int8_t actif_ = -1;
};

} // namespace appairage
