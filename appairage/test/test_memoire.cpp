/**
 * La mémoire en flash sous les coupures, à chaque instant de l'écriture.
 *
 *     g++ -std=c++20 -O2 -Wall -Wextra -Icommun test/test_memoire.cpp -o /tmp/test_memoire
 *     /tmp/test_memoire
 *
 * Une coupure laisse l'ancienne valeur ou la nouvelle, jamais autre chose, et la
 * carte sait encore écrire ensuite. Une écriture dite réussie est là pour de bon.
 */
#include "fausse_flash.hpp"
#include "ecran.hpp"

#include <cstdio>

using namespace appairage;

namespace {

int echecs = 0, verifications = 0;
#define VERIFIER(cond, ...)                                                    \
    do {                                                                       \
        ++verifications;                                                       \
        if (!(cond) && ++echecs <= 20) {                                       \
            std::printf("  ECHEC %s:%d  ", __FILE__, __LINE__);                \
            std::printf(__VA_ARGS__);                                          \
            std::printf("\n");                                                 \
        }                                                                      \
    } while (0)

Paire paire(uint8_t c, uint32_t n) { return Paire{pai1_id{{1, 2, 3, 4, 5, 6, 7, c}}, n}; }
bool meme(const Paire &a, const Paire &b) {
    return pai1_meme(a.console, b.console) && a.dernier_ordre == b.dernier_ordre;
}

} // namespace

int main() {
    /* `passees` écritures réussies avant celle qu'on coupe : les deux
     * emplacements sont éprouvés, et la flash vierge. */
    for (uint32_t passees = 0; passees < 4; ++passees)
        for (long op = 0; op <= FausseFlash::OPERATIONS; ++op)
            for (uint32_t graine = 0; graine < 20; ++graine) {
                FausseFlash f(graine * 7919 + (uint32_t)op);
                MemoireSure<Paire> m(f, 1);
                Paire v{};
                VERIFIER(!m.charger(v), "flash vierge lue");
                for (uint32_t i = 1; i <= passees; ++i)
                    VERIFIER(m.ecrire(paire((uint8_t)i, i)), "ecriture %u", i);
                f.coupure = op;
                bool coupee = false;
                try {
                    VERIFIER(m.ecrire(paire(99, passees + 1)), "ecriture refusee");
                } catch (const Coupure &) {
                    coupee = true;
                }
                f.coupure = -1;
                VERIFIER(coupee == (op < FausseFlash::OPERATIONS), "op %ld", op);

                MemoireSure<Paire> m2(f, 1);
                Paire lue{};
                const bool a = m2.charger(lue);
                const bool ancienne = passees ? a && meme(lue, paire((uint8_t)passees, passees)) : !a;
                const bool nouvelle = a && meme(lue, paire(99, passees + 1));
                VERIFIER(coupee ? ancienne || nouvelle : nouvelle,
                         "op %ld apres %u ecritures : ni l'ancienne ni la nouvelle", op, passees);
                VERIFIER(m2.ecrire(paire(50, 1000)), "la carte ne sait plus ecrire");
                MemoireSure<Paire> m3(f, 1);
                VERIFIER(m3.charger(lue) && meme(lue, paire(50, 1000)), "ecriture suivante perdue");
            }

    /* Une flash qui refuse, ou qui écrit de travers. */
    for (int panne = 1; panne <= 3; ++panne) {
        FausseFlash f(5);
        MemoireSure<Paire> m(f, 1);
        VERIFIER(m.ecrire(paire(1, 1)) && m.ecrire(paire(2, 2)), "ecriture");
        f.panne = (FausseFlash::Panne)panne;
        VERIFIER(!m.ecrire(paire(3, 3)), "panne %d dite reussie", panne);
        f.panne = FausseFlash::AUCUNE;
        MemoireSure<Paire> m2(f, 1);
        Paire lue{};
        VERIFIER(m2.charger(lue) && meme(lue, paire(2, 2)), "panne %d : valeur perdue", panne);
        VERIFIER(m.ecrire(paire(3, 3)), "panne %d finie", panne);
    }

    /* Une autre valeur au même endroit se lit comme vide. */
    {
        FausseFlash f(6);
        MemoireSure<Paire> m(f, 1);
        m.ecrire(paire(1, 1));
        MemoireSure<Paire> autre(f, 2);
        Paire lue{};
        VERIFIER(!autre.charger(lue), "usage non verifie");
    }
    /* Beaucoup d'écritures, la suite des numéros franchie comprise. */
    {
        FausseFlash f(7);
        MemoireSure<Paire> m(f, 1);
        for (uint32_t i = 1; i < 500; ++i) {
            m.ecrire(paire((uint8_t)i, i));
            MemoireSure<Paire> r(f, 1);
            Paire lue{};
            VERIFIER(r.charger(lue) && meme(lue, paire((uint8_t)i, i)), "ecriture %u", i);
        }
    }
    std::printf("test_memoire : %d verifications, %d echec(s)\n", verifications, echecs);
    return echecs ? 1 : 0;
}
