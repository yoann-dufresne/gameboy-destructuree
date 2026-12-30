/**
 * Éprouve sur PC ce que le banc R4 décide sans radio - aucune carte nécessaire.
 *
 *     g++ -std=c++20 -O2 -Wall -Wextra -I../commun -I../../../appairage/commun \
 *         test_r4.cpp -o /tmp/test_r4 && /tmp/test_r4
 *
 * Ce qu'on vérifie : la fausse capture tient son heure et perd ce que le vrai
 * sniffer perdrait ; l'écran compte juste images, pertes et gels ; une
 * association bloquée est relancée, jamais avant l'heure ; un ordre
 * d'appairage en retard ou répété ne défait rien.
 */
#include <cstdio>
#include <vector>

#include "association.hpp"
#include "cadence.hpp"
#include "images.hpp"
#include "ordre.hpp"

namespace {

int echecs = 0;

#define VERIFIER(cond, ...)                                          \
    do {                                                             \
        if (!(cond)) {                                               \
            if (++echecs <= 20) {                                    \
                std::printf("  ECHEC %s:%d  ", __FILE__, __LINE__);  \
                std::printf(__VA_ARGS__);                            \
                std::printf("\n");                                   \
            }                                                        \
        }                                                            \
    } while (0)

/* ──────────────────────────────────────────────────────── la fausse capture */

void capture_a_l_heure() {
    cadence::Capture c;
    const uint64_t t0 = 5'000'000;
    c.demarrer(t0);
    uint32_t n = 0, dernieres = 0;
    uint64_t pire = 0;
    for (uint64_t t = t0; t < t0 + 60'000'000; t += 20) {
        cadence::Tranche tr;
        while (c.suivante(t, tr)) {
            VERIFIER(tr.image == n / 5 && tr.rang == n % 5, "tranche %u : image %u rang %u", n,
                     tr.image, tr.rang);
            const uint64_t due = t0 + (uint64_t)tr.image * BANC_IMAGE_PERIODE_NS / 1000 +
                                 cadence::depart_us(tr.rang);
            if (t - due > pire && t >= due)
                pire = t - due;
            n++;
            dernieres += tr.rang == 4;
        }
    }
    VERIFIER(dernieres == 3583 || dernieres == 3584, "%u images en 60 s, attendu 59,73/s",
             dernieres);
    VERIFIER(c.perdues == 0, "%u tranches perdues sans blocage", c.perdues);
    VERIFIER(pire <= 21, "une tranche partie %u us apres l'heure", (unsigned)pire);
}

void capture_bloquee() {
    /* Une radio qui bloque 100 ms : 100/16,74 = 6 images, 30 tranches environ ;
     * 7 attendent, les autres sont perdues, et le rythme reprend sans rafale. */
    cadence::Capture c;
    c.demarrer(0);
    cadence::Tranche tr;
    uint32_t avant = 0;
    for (uint64_t t = 0; t < 1'000'000; t += 20)
        while (c.suivante(t, tr))
            avant++;
    uint32_t rafale = 0;
    while (c.suivante(1'100'000, tr))
        rafale++;
    VERIFIER(rafale == cadence::FILE_MAX, "%u tranches en attente, attendu 7", rafale);
    VERIFIER(c.perdues >= 20 && c.perdues <= 25, "%u tranches perdues", c.perdues);
    uint32_t apres = 0;
    for (uint64_t t = 1'100'000; t < 2'000'000; t += 20)
        while (c.suivante(t, tr))
            apres++;
    const uint32_t total = avant + rafale + c.perdues + apres;
    VERIFIER(total >= 596 && total <= 598, "%u tranches en 2 s, attendu 597", total);

    /* 2 ms de retard : rien ne se perd. */
    cadence::Capture d;
    d.demarrer(0);
    for (uint64_t t = 0; t < 10'000'000; t += 2'000)
        while (d.suivante(t, tr)) {
        }
    VERIFIER(d.perdues == 0, "%u tranches perdues pour 2 ms de retard", d.perdues);
}

/* ─────────────────────────────────────────────────────────── ce que voit l'écran */

struct Emetteur {
    images::Suivi &s;
    uint32_t t = 1'000'000;
    int completees = 0;
    void image(uint16_t id, unsigned manquantes = 0) {
        for (int k = 0; k < 5; ++k)
            if (!(manquantes & (1u << k)))
                completees += s.tranche(id, (uint16_t)(1400 * k), k == 4 ? 160 : 1400, k == 4,
                                        t + (uint32_t)k * 3000);
        t += images::PERIODE_US;
    }
};

void ecran() {
    images::Suivi s;
    Emetteur e{s};
    for (uint16_t i = 0; i < 100; ++i)
        e.image(i);
    /* La première est prise en route : elle n'est ni complète ni perdue. */
    VERIFIER(s.cpt.completes == 99 && e.completees == 99, "%u completes", s.cpt.completes);
    VERIFIER(s.cpt.incompletes == 0 && s.cpt.trous50 == 0, "pertes ou gels sans raison");

    e.image(100, 1u << 2); /* une tranche manque */
    e.image(101);
    VERIFIER(s.cpt.incompletes == 1 && s.cpt.trous50 == 0, "une image perdue : %u, %u gel",
             s.cpt.incompletes, s.cpt.trous50);
    e.t += 9 * images::PERIODE_US; /* 102 à 110 ne sont jamais arrivées */
    e.image(111);
    VERIFIER(s.cpt.incompletes == 10, "%u perdues, attendu 10", s.cpt.incompletes);
    VERIFIER(s.cpt.trous50 == 1 && s.cpt.gel_max_ms == 167, "%u gel(s), %u ms", s.cpt.trous50,
             s.cpt.gel_max_ms);
    const uint32_t d = s.cpt.doublons;
    s.tranche(111, 0, 1400, false, e.t); /* un doublon, puis une tranche en retard */
    s.tranche(110, 0, 1400, false, e.t);
    VERIFIER(s.cpt.doublons == d + 2, "doublons : %u", s.cpt.doublons - d);

    /* La Game Boy redémarre et renumérote de zéro : on la suit aussitôt. */
    const uint32_t avant = s.cpt.completes;
    for (uint16_t i = 0; i < 10; ++i)
        e.image(i);
    VERIFIER(s.cpt.completes == avant + 9, "apres un redemarrage : %u", s.cpt.completes - avant);

    /* Le numéro repasse par zéro au bout de 18 minutes. */
    images::Suivi w;
    Emetteur f{w};
    for (uint32_t i = 65500; i < 65600; ++i)
        f.image((uint16_t)i);
    VERIFIER(w.cpt.completes == 99 && w.cpt.incompletes == 0, "au tour du compteur : %u, %u",
             w.cpt.completes, w.cpt.incompletes);

    /* Un changement de Game Boy n'est pas un gel. */
    w.reprendre();
    f.t += 3'000'000;
    f.image(7);
    f.image(8);
    VERIFIER(w.cpt.trous50 == 0 && w.vue, "un changement compte comme un gel");
}

/* ───────────────────────────────────────────────────────────── l'association */

using association::Action;
using association::Lien;

struct Etape {
    uint32_t t;
    Action a;
};

/* Déroule `ms` millisecondes ; `lien(t)` dit ce que rapporte le pilote. */
template <class F> std::vector<Etape> derouler(association::Suivi &s, uint32_t t0, uint32_t ms, F lien) {
    std::vector<Etape> v;
    for (uint32_t t = t0; t < t0 + ms; t += 10) {
        const Action a = s.suivre(t, lien(t));
        if (a != Action::RIEN)
            v.push_back({t, a});
    }
    return v;
}

void associations() {
    { /* introuvable : une demande toutes les 5 s, pas plus */
        association::Suivi s(5000);
        s.changer();
        const auto v = derouler(s, 1000, 20000, [](uint32_t) { return Lien::HORS; });
        VERIFIER(v.size() == 4, "%zu demandes en 20 s, attendu 4", v.size());
        for (const auto &e : v)
            VERIFIER(e.a == Action::REJOINDRE, "un depart sans lien");
    }
    { /* bloqué « en cours », comme après la mort du point d'accès : partir à
       * 8 s, redemander après la pause, recommencer */
        association::Suivi s(5000);
        s.changer();
        const auto v = derouler(s, 0, 20000, [](uint32_t t) { return t ? Lien::EN_COURS : Lien::HORS; });
        VERIFIER(v.size() == 5, "%zu actions", v.size());
        if (v.size() == 5) {
            VERIFIER(v[1].a == Action::QUITTER && v[1].t >= 8000 && v[1].t < 8100, "depart a %u", v[1].t);
            VERIFIER(v[2].a == Action::REJOINDRE && v[2].t - v[1].t >= association::PAUSE_MS,
                     "demande %u ms apres le depart", v[2].t - v[1].t);
        }
    }
    { /* associé une heure : rien à faire ; puis le lien tombe */
        association::Suivi s(5000);
        s.changer();
        auto v = derouler(s, 0, 3'600'000, [](uint32_t t) { return t < 10 ? Lien::HORS : t < 900 ? Lien::EN_COURS : Lien::PRET; });
        VERIFIER(v.size() == 1, "%zu actions sur un lien sain", v.size());
        v = derouler(s, 3'600'000, 1000, [](uint32_t) { return Lien::HORS; });
        VERIFIER(v.size() == 1 && v[0].t == 3'600'000, "pas de demande des la perte");
    }
    { /* changer de réseau : partir, pause, demander, une seule fois */
        association::Suivi s(1000);
        s.changer();
        derouler(s, 0, 100, [](uint32_t t) { return t ? Lien::PRET : Lien::HORS; });
        s.changer();
        const auto v = derouler(s, 100, 5000, [](uint32_t t) { return t < 110 ? Lien::PRET : t < 400 ? Lien::HORS : t < 1500 ? Lien::EN_COURS : Lien::PRET; });
        VERIFIER(v.size() == 2 && v[0].a == Action::QUITTER && v[1].a == Action::REJOINDRE,
                 "%zu actions pour un changement", v.size());
    }
    { /* associé, mais DHCP muet : on repart après 15 s, pas 8 */
        association::Suivi s(1000);
        s.changer();
        const auto v = derouler(s, 0, 15'000, [](uint32_t t) { return t ? Lien::SANS_IP : Lien::HORS; });
        VERIFIER(v.size() == 1, "%zu actions en attendant DHCP", v.size());
    }
    { /* l'horloge en ms fait le tour après 49 jours */
        association::Suivi s(5000);
        s.changer();
        const auto v = derouler(s, 0xFFFFF000u, 4000, [](uint32_t) { return Lien::HORS; });
        VERIFIER(v.size() == 1, "%zu demandes avant le tour", v.size());
        VERIFIER(s.suivre(0xFFFFF000u + 5000u, Lien::HORS) == Action::REJOINDRE, "apres le tour");
    }
}

void ordres() {
    const pai1_id a{{1, 2, 3, 4, 5, 6, 7, 8}}, b{{1, 2, 3, 4, 5, 6, 7, 9}};
    const auto o = [](uint32_t n, const pai1_id &c) {
        pai1_ordre x{};
        x.numero = n;
        x.console = c;
        return x;
    };
    const ordre::Paire p{a, 7};
    VERIFIER(ordre::decider(p, o(8, b)) == ordre::Suite::APPLIQUER, "le suivant");
    VERIFIER(ordre::decider(p, o(7, a)) == ordre::Suite::REPETER, "le meme, repete");
    VERIFIER(ordre::decider(p, o(7, b)) == ordre::Suite::PERIME, "le meme numero, une autre paire");
    VERIFIER(ordre::decider(p, o(6, b)) == ordre::Suite::PERIME, "un ordre en retard");
    VERIFIER(ordre::decider(ordre::Paire{}, o(1, a)) == ordre::Suite::APPLIQUER, "le premier");
}

} // namespace

int main() {
    capture_a_l_heure();
    capture_bloquee();
    ecran();
    associations();
    ordres();
    if (echecs) {
        std::printf("ECHEC : %d verification(s) en defaut\n", echecs);
        return 1;
    }
    std::printf("OK : fausse capture, images recues, associations, ordres\n");
    return 0;
}
