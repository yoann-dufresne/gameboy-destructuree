/**
 * Éprouve le format PAI1 sur PC - aucune carte nécessaire.
 *
 *     g++ -std=c++20 -O2 -Wall -Wextra -Icommun test/test_pai1.cpp -o /tmp/test_pai1
 *     /tmp/test_pai1 test/vecteurs.txt
 *
 * Ce qu'on vérifie : les Pico fabriquent les mêmes octets que le Python du
 * central, et rendent le même verdict sur les mêmes paquets (vecteurs.txt, ou
 * un fichier tiré au hasard par test_pai1.py --melange) ; un paquet tronqué
 * est refusé ; un message ne se relaie qu'une fois ; les noms de réseau.
 */
#include "pai1.h"

#include <cstdio>
#include <fstream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

namespace {

int echecs = 0;

#define VERIFIER(cond, ...)                                         \
    do {                                                            \
        if (!(cond)) {                                              \
            if (++echecs <= 20) {                                   \
                std::printf("  ECHEC %s:%d  ", __FILE__, __LINE__); \
                std::printf(__VA_ARGS__);                           \
                std::printf("\n");                                  \
            }                                                       \
        }                                                           \
    } while (0)

using Octets = std::vector<uint8_t>;

constexpr pai1_id PERSONNE{};
constexpr pai1_id CENTRAL{{0xC0, 0xC1, 0xC2, 0xC3, 0xC4, 0xC5, 0xC6, 0xC7}};
constexpr pai1_id GB1{{0xE6, 0x61, 0x41, 0x04, 0x03, 0x1A, 0x1A, 0x2B}};
constexpr pai1_id GB2{{0xE6, 0x61, 0x41, 0x04, 0x03, 0x2B, 0x3C, 0x4D}};
constexpr pai1_id ECRAN{{0xE6, 0x61, 0x41, 0x04, 0x03, 0xF0, 0xF1, 0xF2}};

template <class T>
Octets message(uint8_t type, const pai1_id &de, const pai1_id &a, const T &charge,
               const pai1_id &relais = PERSONNE) {
    Octets d(PAI1_TAILLE_MAX);
    d.resize(pai1_ecrire(d.data(), type, de, a, &charge));
    if (!pai1_personne(relais))
        VERIFIER(pai1_relayer(d.data(), relais), "relais refuse, type %d", type);
    return d;
}

/* Les mêmes messages, avec les mêmes valeurs, que dans test_pai1.py. */
std::map<std::string, Octets> messages() {
    std::map<std::string, Octets> m;
    m["presence_console"] = message(PAI1_PRESENCE, GB1, PERSONNE,
                                    pai1_presence{PAI1_IMAGE, PAI1_CONSOLE, 11, 4, "sniffer 1.0"});
    m["presence_ecran"] = message(PAI1_PRESENCE, ECRAN, PERSONNE,
                                  pai1_presence{PAI1_IMAGE, PAI1_PERIPHERIQUE, 0, 0, "tete 1.0"});
    m["etat_console"] = message(PAI1_ETAT, GB1, PERSONNE,
                                pai1_etat{PERSONNE, 0, 3600, PAI1_EMET, 1, -48, 0, 60, 0});
    m["etat_ecran_relaye"] = message(PAI1_ETAT, ECRAN, PERSONNE,
                                     pai1_etat{GB1, 7, 86400, PAI1_LIE, 0, -61, 0, 59, 1}, GB1);
    m["accueil_central"] =
        message(PAI1_ACCUEIL, CENTRAL, GB1, pai1_accueil{PAI1_CENTRAL_JOINT, {}});
    m["accueil_console_seule"] = message(PAI1_ACCUEIL, GB1, ECRAN, pai1_accueil{0, {}});
    m["ordre_appairer"] =
        message(PAI1_ORDRE, CENTRAL, ECRAN, pai1_ordre{8, PAI1_APPAIRER, {}, GB2});
    m["ordre_oublier"] =
        message(PAI1_ORDRE, CENTRAL, ECRAN, pai1_ordre{0x01020304, PAI1_OUBLIER, {}, PERSONNE});
    m["confirmation"] = message(PAI1_CONFIRMATION, ECRAN, PERSONNE,
                                pai1_confirmation{8, PAI1_APPLIQUE, {}, GB2}, GB1);
    return m;
}

Octets depuis_hexa(const std::string &h) {
    Octets d;
    for (size_t i = 0; i + 1 < h.size(); i += 2)
        d.push_back((uint8_t)std::stoi(h.substr(i, 2), nullptr, 16));
    return d;
}

int vecteurs(const char *chemin, const std::map<std::string, Octets> &connus) {
    std::ifstream f(chemin);
    VERIFIER(f.good(), "%s illisible", chemin);
    std::string ligne;
    int n = 0;
    size_t compares = 0;
    while (std::getline(f, ligne)) {
        if (ligne.empty() || ligne[0] == '#')
            continue;
        std::istringstream mots(ligne);
        std::string verdict, nom, hexa;
        mots >> verdict >> nom >> hexa;
        const Octets d = depuis_hexa(hexa);
        const bool accepte = pai1_valide(d.data(), d.size());
        VERIFIER(accepte == (verdict == "accepte"), "%s : attendu %s", nom.c_str(), verdict.c_str());
        const auto connu = connus.find(nom);
        if (connu != connus.end()) {
            VERIFIER(connu->second == d, "%s : octets differents de ceux du Python", nom.c_str());
            ++compares;
        }
        ++n;
    }
    VERIFIER(n > 0, "aucun vecteur dans %s", chemin);
    VERIFIER(compares == 0 || compares == connus.size(), "%zu messages compares sur %zu", compares,
             connus.size());
    return n;
}

void tronques(const std::map<std::string, Octets> &connus) {
    for (const auto &[nom, d] : connus) {
        Octets plus = d;
        plus.push_back(0);
        VERIFIER(!pai1_valide(plus.data(), plus.size()), "%s allonge, accepte", nom.c_str());
        for (size_t n = 0; n < d.size(); ++n)
            VERIFIER(!pai1_valide(d.data(), n), "%s coupe a %zu, accepte", nom.c_str(), n);
    }
}

void relais() {
    Octets o = message(PAI1_ORDRE, CENTRAL, ECRAN, pai1_ordre{8, PAI1_APPAIRER, {}, GB2});
    VERIFIER(pai1_relayer(o.data(), GB1), "premier relais refuse");
    VERIFIER(pai1_valide(o.data(), o.size()), "message relaye refuse");
    pai1_entete e;
    std::memcpy(&e, o.data(), PAI1_ENTETE);
    VERIFIER(pai1_meme(e.relais, GB1) && pai1_meme(e.emetteur, CENTRAL), "en-tete apres relais");
    const Octets avant = o;
    VERIFIER(!pai1_relayer(o.data(), GB2) && o == avant, "relaye deux fois");
    Octets a = message(PAI1_ACCUEIL, CENTRAL, GB1, pai1_accueil{});
    VERIFIER(!pai1_relayer(a.data(), GB1), "ACCUEIL relaye");
}

void noms() {
    char nom[PAI1_NOM_MAX];
    VERIFIER(pai1_nom_reseau(nom, PAI1_IMAGE, GB1) && std::string(nom) == "gb-image-1A2B", "%s", nom);
    VERIFIER(pai1_nom_reseau(nom, PAI1_CARTOUCHE, GB2) && std::string(nom) == "gb-cartouche-3C4D",
             "%s", nom);
    VERIFIER(!pai1_nom_reseau(nom, 4, GB1), "media inconnu accepte");
}

} // namespace

int main(int argc, char **argv) {
    if (argc != 2) {
        std::printf("usage : %s vecteurs.txt\n", argv[0]);
        return 2;
    }
    const auto connus = messages();
    const int n = vecteurs(argv[1], connus);
    tronques(connus);
    relais();
    noms();
    if (echecs) {
        std::printf("ECHEC : %d verification(s) en defaut\n", echecs);
        return 1;
    }
    std::printf("OK : %d paquets, meme verdict que le Python ; tronques refuses ; un seul relais\n", n);
    return 0;
}
