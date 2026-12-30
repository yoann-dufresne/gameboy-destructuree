/**
 * Les automates d'appairage dans un monde en panne, sur PC - aucune carte.
 *
 *     g++ -std=c++20 -O2 -Wall -Wextra -Icommun test/simulation.cpp -o /tmp/simulation
 *     /tmp/simulation                        # les scénarios, et 1000 tirages
 *     /tmp/simulation --tirages 10000
 *     /tmp/simulation --premier 10000 --tirages 5000   # la suite, sans les scénarios
 *     /tmp/simulation --graine N             # rejouer un tirage, avec son récit
 *     /tmp/simulation --verbeux              # le récit des scénarios
 *     /tmp/simulation --scenario 8           # un seul scénario, dans l'ordre affiché
 *     /tmp/simulation --central test/central_tube.py   # avec le vrai central
 *
 * Le monde : des écrans et des Game Boy qui font tourner ecran.hpp et
 * game_boy.hpp tels qu'ils iront dans les Pico, un central, une radio qui perd,
 * double et retarde, et le pilote WiFi avec ses défauts connus (reseau.md
 * §8.5) : un lien mort annoncé vivant, une association qui n'aboutit jamais, un
 * balayage qui ne finit pas.
 *
 * Vérifié à chaque instant :
 *   R1  la paire tient : l'écran n'a jamais que la paire du dernier ordre qu'il
 *       a appliqué ; son numéro ne recule jamais, même après une coupure au
 *       milieu de l'écriture ; ce qu'il a confirmé est en flash ;
 *   R2  aucun balayage lancé par une Game Boy, et aucune écriture en flash,
 *       pendant qu'un écran lui est relié ; elle ne rejoint le central que par
 *       son adresse radio, sur le canal de l'image ;
 *   R3  un message n'est relayé qu'une fois, et seulement pour ses écrans ;
 *   R4  le pilote est traité comme il l'exige (pauses, recherches) ;
 * et à la fin, tout rallumé :
 *   R5  chaque écran est relié à la Game Boy de sa paire, chaque appareil est au
 *       panneau, le central et l'écran sont d'accord, aucun ordre n'attend.
 */
#include "ecran.hpp"
#include "fausse_flash.hpp"
#include "game_boy.hpp"

#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <map>
#include <memory>
#include <optional>
#include <queue>
#include <set>
#include <sstream>
#include <string>
#include <unistd.h>

using namespace appairage;

namespace {

constexpr uint32_t PAS = 10; /* ms */
constexpr uint8_t CANAL = 11;
constexpr const char *NOM_CENTRAL = "gb-central";
constexpr pai1_id CENTRAL{{0xC0, 0xC1, 0xC2, 0xC3, 0xC4, 0xC5, 0xC6, 0xC7}};
constexpr pai1_id PERSONNE{};
constexpr Adresse GB_IP = 0xC0A80401;
using Octets = std::vector<uint8_t>;

struct Moins {
    bool operator()(const pai1_id &a, const pai1_id &b) const {
        return std::memcmp(a.o, b.o, 8) < 0;
    }
};
std::string court(const pai1_id &i) {
    char s[8];
    std::snprintf(s, sizeof(s), "%02X%02X", i.o[6], i.o[7]);
    return pai1_personne(i) ? "personne" : s;
}
std::string hexa(const uint8_t *d, size_t n) {
    std::string s(2 * n, '0');
    for (size_t i = 0; i < n; ++i)
        std::snprintf(s.data() + 2 * i, 3, "%02x", d[i]);
    s.resize(2 * n);
    return s;
}
Octets deshexa(const std::string &s) {
    Octets d(s.size() / 2);
    for (size_t i = 0; i < d.size(); ++i)
        d[i] = (uint8_t)std::stoi(s.substr(2 * i, 2), nullptr, 16);
    return d;
}
pai1_entete entete(const Octets &d) {
    pai1_entete e;
    std::memcpy(&e, d.data(), sizeof(e));
    return e;
}

/* ======================================================================== */
/* Le central                                                                */
/* ======================================================================== */

struct VueEcran {
    bool present = false, lie = false, ordre = false;
    pai1_id console{};
};
struct Envoi {
    Adresse a;
    Octets d;
};
struct CentralES {
    virtual ~CentralES() = default;
    virtual std::vector<Envoi> recevoir(uint64_t t, Adresse a, const Octets &d) = 0;
    virtual std::vector<Envoi> tic(uint64_t t) = 0;
    virtual bool choisir(uint64_t t, const pai1_id &ecran, const pai1_id &console) = 0;
    virtual VueEcran vue(uint64_t t, const pai1_id &ecran) = 0;
    virtual void redemarrer(bool sans_memoire) = 0;
};

/* Les règles de central/registre.py pour les ordres, sans le reste. Il ne compte
 * pas les places : on peut ainsi envoyer un 5e écran. */
struct CentralSimple : CentralES {
    struct A {
        uint64_t vu = 0, envoi = 0;
        bool vivant = false, connu = false, lie = false, ordre = false;
        Adresse adresse = 0;
        pai1_id console{}, visee{};
        uint32_t dernier = 0, donne = 0, numero = 0;
    };
    std::map<pai1_id, A, Moins> tous;

    std::vector<Envoi> recevoir(uint64_t t, Adresse ad, const Octets &d) override {
        std::vector<Envoi> r;
        if (!pai1_valide(d.data(), d.size()))
            return r;
        const pai1_entete e = entete(d);
        if (e.type == PAI1_ACCUEIL || e.type == PAI1_ORDRE)
            return r;
        A &a = tous[e.emetteur];
        a.vu = t;
        a.vivant = true;
        a.adresse = ad;
        if (e.type == PAI1_PRESENCE && pai1_personne(e.relais)) {
            const pai1_accueil c{PAI1_CENTRAL_JOINT, {}};
            r.push_back(Envoi{ad, Octets(PAI1_TAILLE_MAX)});
            r[0].d.resize(pai1_ecrire(r[0].d.data(), PAI1_ACCUEIL, CENTRAL, e.emetteur, &c));
        } else if (e.type == PAI1_ETAT) {
            const auto s = pai1_lire<pai1_etat>(d.data());
            if (s.phase != PAI1_EMET) {
                a.connu = true;
                a.lie = s.phase == PAI1_LIE;
                a.console = s.console;
                a.dernier = s.dernier_ordre;
                if (a.ordre && s.dernier_ordre >= a.numero)
                    a.ordre = false;
            }
        } else if (e.type == PAI1_CONFIRMATION) {
            const auto c = pai1_lire<pai1_confirmation>(d.data());
            if (a.ordre && c.numero == a.numero) {
                a.ordre = false;
                if (c.resultat == PAI1_APPLIQUE) {
                    a.console = c.console;
                    a.dernier = c.numero;
                }
            }
        }
        return r;
    }
    std::vector<Envoi> tic(uint64_t t) override {
        std::vector<Envoi> r;
        for (auto &[id, a] : tous)
            if (a.ordre && a.vivant && t - a.vu <= PAI1_ABSENT_MS && t >= a.envoi) {
                a.envoi = t + PAI1_ORDRE_MS;
                const pai1_ordre o{a.numero, (uint8_t)(pai1_personne(a.visee) ? PAI1_OUBLIER : PAI1_APPAIRER), {}, a.visee};
                Octets d(PAI1_TAILLE_MAX);
                d.resize(pai1_ecrire(d.data(), PAI1_ORDRE, CENTRAL, id, &o));
                r.push_back(Envoi{a.adresse, d});
            }
        return r;
    }
    bool choisir(uint64_t t, const pai1_id &ecran, const pai1_id &console) override {
        A &a = tous[ecran];
        if (!a.connu)
            return false;
        a.numero = a.donne = std::max(a.dernier, a.donne) + 1;
        a.visee = console;
        a.ordre = true;
        a.envoi = t;
        return true;
    }
    VueEcran vue(uint64_t t, const pai1_id &ecran) override {
        const A &a = tous[ecran];
        return VueEcran{a.vivant && t - a.vu <= PAI1_ABSENT_MS, a.lie, a.ordre, a.console};
    }
    void redemarrer(bool sans_memoire) override {
        if (sans_memoire)
            tous.clear();
        for (auto &[id, a] : tous)
            a.vivant = false;
    }
};

/* Le vrai, central/registre.py, au bout de deux tubes (central_tube.py). */
struct CentralVrai : CentralES {
    FILE *vers = nullptr, *de = nullptr;

    explicit CentralVrai(const std::string &programme) {
        int a[2], b[2];
        if (pipe(a) || pipe(b))
            std::abort();
        if (fork() == 0) {
            dup2(a[0], 0);
            dup2(b[1], 1);
            for (int f : {a[0], a[1], b[0], b[1]})
                close(f);
            execlp("python3", "python3", "-B", programme.c_str(), (char *)nullptr);
            _exit(1);
        }
        close(a[0]);
        close(b[1]);
        vers = fdopen(a[1], "w");
        de = fdopen(b[0], "r");
    }
    ~CentralVrai() override {
        std::fclose(vers);
        std::fclose(de);
    }
    std::string demander(const std::string &l) {
        std::fprintf(vers, "%s\n", l.c_str());
        std::fflush(vers);
        std::string r;
        for (int c; (c = std::fgetc(de)) != '\n';) {
            if (c == EOF) {
                std::printf("le central Python s'est arrete sur : %s\n", l.c_str());
                std::exit(1);
            }
            r += (char)c;
        }
        return r;
    }
    static std::vector<Envoi> lire(const std::string &l) {
        std::vector<Envoi> r;
        std::istringstream s(l);
        for (std::string m; s >> m;) {
            const size_t p = m.find(':');
            r.push_back(Envoi{(Adresse)std::stoul(m.substr(0, p)), deshexa(m.substr(p + 1))});
        }
        return r;
    }
    std::vector<Envoi> recevoir(uint64_t t, Adresse a, const Octets &d) override {
        return lire(demander("R " + std::to_string(t) + " " + std::to_string(a) + " " + hexa(d.data(), d.size())));
    }
    uint64_t t_tic = 0;
    std::vector<Envoi> tic(uint64_t t) override {
        if (t - t_tic < 50) /* un tube coûte cher */
            return {};
        t_tic = t;
        return lire(demander("T " + std::to_string(t)));
    }
    bool choisir(uint64_t t, const pai1_id &e, const pai1_id &c) override {
        return demander("C " + std::to_string(t) + " " + hexa(e.o, 8) + " " + hexa(c.o, 8)) == "ok";
    }
    VueEcran vue(uint64_t t, const pai1_id &e) override {
        std::istringstream s(demander("V " + std::to_string(t) + " " + hexa(e.o, 8)));
        VueEcran v;
        std::string situation, console;
        s >> v.present >> situation >> console >> v.ordre;
        v.lie = situation == "lie";
        std::memcpy(v.console.o, deshexa(console).data(), 8);
        return v;
    }
    void redemarrer(bool sans_memoire) override { demander(sans_memoire ? "N" : "M"); }
};

/* ======================================================================== */
/* Le monde                                                                  */
/* ======================================================================== */

struct Monde;

/* Un Pico : sa radio telle que la montre le pilote, sa flash, son automate. */
struct Carte : RadioGameBoyES {
    Monde &w;
    const int n;            /* son rang ; -1 est le réseau du central */
    const bool est_gb;
    const pai1_id id;
    const std::string nom;
    FausseFlash flash;
    std::optional<Ecran> ecran;
    std::optional<GameBoy> gb;
    bool allume = false;
    uint32_t t_libre = 0;   /* bloquée par une écriture en flash jusque-là */
    int vues = 0;           /* écritures déjà comptées                     */

    /* Station */
    Lien dit = Lien::HORS;  /* ce qu'annonce le pilote */
    int ap = -2;            /* associée à : -1 le central, n une Game Boy, -2 rien */
    uint32_t session_ap = 0;
    Adresse ip = 0;
    Cible cible{};
    bool demande = false, parti = true;
    uint32_t t_etape = 0, t_quitte = 0;
    uint32_t t_chute = 0;   /* le pilote s'aperçoit de la perte ; 0 : pas encore perdue */
    bool balaye = false;    /* ce qu'annonce le pilote : parfois pour toujours */
    bool ailleurs() const;  /* la radio est vraiment sur d'autres canaux       */
    uint32_t t_balayage = 0, t_fin_balayage = 0;
    int balayages = 0;

    /* Point d'accès (Game Boy) */
    bool emet = false;
    uint32_t session = 0;   /* change à chaque allumage */
    struct Sta {
        int carte;
        Adresse ip;
        uint32_t vu;
    };
    std::vector<Sta> stations;

    /* Mesures et vérité (écran) */
    Paire connue{};         /* la dernière paire constatée */
    std::set<std::pair<uint32_t, std::string>> ordres; /* tous ceux qu'un central a émis */
    uint32_t confirme = 0;
    uint32_t t_image = 0, trou_max = 0;
    bool image_vue = false;
    bool fluide() const;    /* pas de gel, aux paquets perdus près */
    int essais = 0;         /* demandes d'association */
    bool dans_relais = false;
    int ordres_relayes = 0; /* pour le message en cours */
    pai1_id relaye{};

    Carte(Monde &m, int rang, bool g, const pai1_id &i, const std::string &x, uint32_t graine);

    void rejoindre(const Cible &c) override;
    void quitter() override;
    Lien lien() override { return dit; }
    int8_t rssi() override { return -50; }
    bool chercher(const char *) override;
    bool recherche_en_cours() override { return balaye; }
    void envoyer(Adresse a, const uint8_t *d, size_t n) override;
    void envoyer_ecran(Adresse a, const uint8_t *d, size_t n) override;

    void allumer();
    void eteindre();
    void tic();
    void tic_radio();
    bool vivant() const;    /* le lien existe vraiment */
    bool relie_a(const Carte &g) const { return allume && ap == g.n && dit == Lien::PRET && vivant(); }
    bool lie() const;       /* relié à la Game Boy de sa paire, et sûr de l'être */
    Bssid bssid() const { return Bssid{{0x28, 0xCD, 0xC1, id.o[5], id.o[6], (uint8_t)n}}; }
};

struct Evenement {
    uint64_t t, rang;
    std::function<void()> quoi;
    bool operator>(const Evenement &o) const { return t != o.t ? t > o.t : rang > o.rang; }
};

std::string g_central; /* chemin de central_tube.py, vide : le central simple */

struct Monde {
    std::mt19937 h;
    bool verbeux;
    uint64_t t64;           /* le temps vrai ; les Pico n'en voient que 32 bits */
    uint64_t debut;
    std::vector<std::unique_ptr<Carte>> cartes;
    std::vector<Carte *> ecrans, gbs;
    std::unique_ptr<CentralES> central;
    std::priority_queue<Evenement, std::vector<Evenement>, std::greater<Evenement>> file;
    uint64_t rang = 0;
    std::vector<std::string> violations, recit;

    /* La radio */
    double perte = 0, doublon = 0;
    uint32_t retard_min = 2, retard_max = 15;
    double defaut_pilote = 0.15;  /* une association ratée reste « en cours » */
    double zombie = 0.3;          /* un lien mort annoncé vivant              */
    int wifi_max = 8;             /* stations que le WiFi d'une Game Boy accepte ;
                                   * au-delà de 4, c'est la table qui refuse  */
    std::set<std::pair<int, int>> coupures;
    std::function<bool(const Octets &)> filtre = [](const Octets &) { return true; };
    /* Le central */
    bool reseau = true, programme = true;
    uint32_t session_box = 0;     /* change quand son réseau tombe */
    Bssid bssid_central{{2, 0, 0, 0, 0, 1}};
    uint8_t canal_central = CANAL;
    Adresse ip_central = 0xC0A80A64;
    bool jeu = true;              /* les Game Boy émettent des images */
    int relais_haut = 0;

    Monde(uint32_t graine, int n_ecrans, int n_gb, bool v = false, uint64_t t0 = 1000)
        : h(graine), verbeux(v), t64(t0), debut(t0) {
        if (g_central.empty())
            central = std::make_unique<CentralSimple>();
        else
            central = std::make_unique<CentralVrai>(g_central);
        for (int i = 0; i < n_gb; ++i) {
            const uint8_t k = (uint8_t)(i + 1);
            ajouter(true, pai1_id{{0xE6, 0x61, 0x41, 4, 3, k, (uint8_t)(0x1A + 0x22 * i), (uint8_t)(0x2B + 0x22 * i)}},
                    "gb" + std::to_string(i + 1));
        }
        for (int i = 0; i < n_ecrans; ++i)
            ajouter(false, pai1_id{{0xE6, 0x61, 0x41, 4, 3, 0xF0, 0xF0, (uint8_t)(i + 1)}},
                    "ecran" + std::to_string(i + 1));
    }
    Carte &ajouter(bool g, const pai1_id &id, const std::string &nom) {
        cartes.push_back(std::make_unique<Carte>(*this, (int)cartes.size(), g, id, nom, (uint32_t)h()));
        (g ? gbs : ecrans).push_back(cartes.back().get());
        return *cartes.back();
    }

    uint32_t t() const { return (uint32_t)t64; }
    double u() { return (double)(h() & 0xFFFFFF) / 0x1000000; }
    uint32_t entre(uint32_t a, uint32_t b) { return a + (uint32_t)(h() % (b - a + 1)); }
    void noter(const char *f, ...) {
        if (!verbeux)
            return;
        char s[300];
        va_list v;
        va_start(v, f);
        std::vsnprintf(s, sizeof(s), f, v);
        va_end(v);
        char p[340];
        std::snprintf(p, sizeof(p), "%8.2f  %s", (double)(t64 - debut) / 1000, s);
        recit.push_back(p);
    }
    void constat(const std::string &s) {
        if (violations.size() < 20) {
            char p[32];
            std::snprintf(p, sizeof(p), "[%.2f s] ", (double)(t64 - debut) / 1000);
            violations.push_back(p + s);
        }
        noter("CONSTAT %s", s.c_str());
    }
    bool portee(int a, int b) const { return !coupures.count({std::min(a, b), std::max(a, b)}); }
    void couper(const Carte &a, int b, bool oui) {
        const std::pair<int, int> p{std::min(a.n, b), std::max(a.n, b)};
        if (oui)
            coupures.insert(p);
        else
            coupures.erase(p);
    }

    void apres(uint32_t d, std::function<void()> f) { file.push(Evenement{t64 + d, rang++, std::move(f)}); }
    /* Un paquet sur l'air : perdu, doublé, en retard. */
    void radio(double perte_ici, const Octets &d, const std::function<void()> &arrivee) {
        if (!filtre(d))
            return;
        const int fois = u() < doublon ? 2 : 1;
        for (int i = 0; i < fois; ++i)
            if (u() >= perte_ici)
                apres(entre(retard_min, retard_max), arrivee);
    }
    double perte_de(const Carte &c) const { return c.ailleurs() ? std::max(perte, 0.5) : perte; }

    void du_central(const std::vector<Envoi> &envois) {
        for (const Envoi &e : envois) {
            const pai1_entete en = entete(e.d);
            if (en.type == PAI1_ORDRE)
                for (Carte *c : ecrans)
                    if (pai1_meme(c->id, en.destinataire)) {
                        const auto o = pai1_lire<pai1_ordre>(e.d.data());
                        c->ordres.insert({o.numero, court(o.console)});
                    }
            for (auto &c : cartes)
                if (c->ap == -1 && c->ip == e.a)
                    vers_carte_central(*c, ip_central, e.d);
        }
    }
    void vers_carte_central(Carte &c, Adresse source, const Octets &d) {
        Carte *p = &c;
        radio(perte_de(c), d, [this, p, source, d] {
            if (!p->allume || p->ap != -1 || p->dit != Lien::PRET || !p->vivant())
                return;
            p->ordres_relayes = 0;
            if (p->gb)
                p->gb->sur_message_central(t(), source, d.data(), d.size());
            else
                p->ecran->sur_message(t(), source, d.data(), d.size());
        });
    }

    void pas() {
        t64 += PAS;
        while (!file.empty() && file.top().t <= t64) {
            const auto f = file.top().quoi;
            file.pop();
            f();
        }
        for (auto &c : cartes)
            if (c->allume)
                c->tic();
        if (reseau && programme)
            du_central(central->tic(t64));
        if (jeu && t64 % 50 < PAS)
            images();
        verifier();
    }
    void images() {
        for (Carte *g : gbs) {
            if (!g->emet || !g->allume)
                continue;
            g->gb->sur_image();
            if (g->ailleurs())
                continue;
            for (const EcranRelie &r : g->gb->ecrans()) {
                if (!r.actif)
                    continue;
                for (Carte::Sta &s : g->stations) {
                    Carte &c = *cartes[(size_t)s.carte];
                    if (s.ip != r.adresse || !c.relie_a(*g) || u() < perte)
                        continue;
                    c.ecran->sur_image(t());
                    if (c.image_vue)
                        c.trou_max = std::max(c.trou_max, t() - c.t_image);
                    c.image_vue = true;
                    c.t_image = t();
                    if (u() >= perte) {
                        s.vu = t();
                        g->gb->sur_accuse(t(), s.ip);
                    }
                    break;
                }
            }
        }
    }
    void verifier() {
        for (Carte *c : ecrans) {
            if (!c->allume)
                continue;
            const Paire &p = c->ecran->paire();
            if (p.dernier_ordre == c->connue.dernier_ordre && pai1_meme(p.console, c->connue.console))
                continue;
            if (p.dernier_ordre <= c->connue.dernier_ordre)
                constat("R1 " + c->nom + " : paire changee sans nouvel ordre");
            if (!c->ordres.count({p.dernier_ordre, court(p.console)}))
                constat("R1 " + c->nom + " : paire qu'aucun ordre n'a donnee");
            noter("%s : paire %s, ordre %u", c->nom.c_str(), court(p.console).c_str(), p.dernier_ordre);
            c->connue = p;
        }
    }
    void attendre(uint32_t ms) {
        for (const uint64_t fin = t64 + ms; t64 < fin;)
            pas();
    }
    /* Attend `bon`, `ms` au plus. Rend le temps passé, ou -1. */
    long jusqu_a(uint32_t ms, const std::function<bool()> &bon) {
        const uint64_t d = t64;
        while (t64 - d <= ms) {
            if (bon())
                return (long)(t64 - d);
            pas();
        }
        return -1;
    }

    VueEcran vue(const Carte &e) { return central->vue(t64, e.id); }
    bool choisir(const Carte &e, const pai1_id &g) {
        const bool ok = central->choisir(t64, e.id, g);
        noter("> panneau : %s vers %s%s", e.nom.c_str(), court(g).c_str(), ok ? "" : " (refuse)");
        return ok;
    }
    void allumer_tout() {
        for (auto &c : cartes)
            c->allumer();
    }
    void eteindre_programme() { programme = false; }
    void eteindre_reseau() {
        reseau = false;
        ++session_box;
    }
    void allumer_programme(bool sans_memoire = false) {
        if (programme)
            return;
        central->redemarrer(sans_memoire);
        programme = true;
    }

    Carte *sa_gb(const Carte &e) {
        for (Carte *g : gbs)
            if (pai1_meme(g->id, e.connue.console))
                return g;
        return nullptr;
    }
    /* Tout est-il comme il doit l'être ? Sinon, pourquoi. */
    std::string desordre() {
        std::map<Carte *, std::vector<Carte *>> attendus;
        for (Carte *g : gbs)
            if (!g->gb || !g->gb->central_joint(t()))
                return g->nom + " absente du central";
        for (Carte *e : ecrans) {
            const VueEcran v = vue(*e);
            if (!v.present)
                return e->nom + " absent du panneau";
            if (v.ordre)
                return e->nom + " : un ordre attend";
            if (!pai1_meme(v.console, e->connue.console))
                return e->nom + " : le panneau montre une autre paire";
            if (Carte *g = sa_gb(*e))
                attendus[g].push_back(e);
            else if (!e->ecran->sur_central())
                return e->nom + " sans paire, et pas sur le central";
        }
        for (auto &[g, es] : attendus) {
            size_t lies = 0;
            for (Carte *e : es) {
                lies += e->lie();
                if (e->lie() && !vue(*e).lie)
                    return e->nom + " relie, mais le panneau ne le dit pas";
            }
            if (lies != std::min(es.size(), (size_t)GameBoy::PLACES))
                return g->nom + " : " + std::to_string(lies) + " ecran(s) relie(s) sur " + std::to_string(es.size());
        }
        return "";
    }
    /* Une Game Boy qui sert un écran ne balaie pas : si l'adresse radio du central
     * a changé entre-temps, elle ne peut pas le savoir (§8.5). */
    bool aveugle(const Carte &g) const {
        return !g.gb->central_joint(t()) &&
               !(g.gb->central().canal && g.gb->central().bssid == bssid_central);
    }
    int aveugles = 0;
    /* Fin d'un scénario : plus de panne, et tout doit revenir (R5). */
    void conclure() {
        noter("--- fin des pannes");
        perte = std::min(perte, 0.1);
        retard_max = std::min(retard_max, 100u);
        coupures.clear();
        reseau = true;
        canal_central = CANAL;
        filtre = [](const Octets &) { return true; };
        allumer_programme();
        for (auto &c : cartes) {
            c->flash.coupure = -1;
            c->flash.panne = FausseFlash::AUCUNE;
        }
        allumer_tout();
        attendre(60000);
        for (int fois = 0; fois < 3; ++fois) { /* un balayage peut manquer le central */
            const auto g = std::find_if(gbs.begin(), gbs.end(), [&](Carte *c) { return aveugle(*c); });
            if (g == gbs.end())
                break;
            ++aveugles;
            noter("%s : central deplace, ecrans relies ; on les eteint une fois", (*g)->nom.c_str());
            for (Carte *e : ecrans)
                e->eteindre();
            attendre(60000);
            allumer_tout();
            attendre(30000);
        }
        if (jusqu_a(180000, [&] { return desordre().empty(); }) < 0)
            return constat("R5 " + desordre());
        /* Et cela tient, sans perte, tant qu'on ne touche à rien. */
        perte = 0;
        attendre(3000);
        std::vector<uint32_t> avant;
        for (Carte *e : ecrans) {
            e->trou_max = 0;
            avant.push_back(e->connue.dernier_ordre);
        }
        std::vector<bool> lies;
        for (Carte *e : ecrans)
            lies.push_back(e->lie());
        attendre(20000);
        for (size_t i = 0; i < ecrans.size(); ++i) {
            if (lies[i] && !ecrans[i]->lie())
                constat("R5 " + ecrans[i]->nom + " s'est delie sans raison");
            if (lies[i] && jeu && ecrans[i]->trou_max > 200)
                constat("R5 " + ecrans[i]->nom + " : images interrompues");
            if (avant[i] != ecrans[i]->connue.dernier_ordre)
                constat("R1 " + ecrans[i]->nom + " : un ordre applique sans demande");
        }
    }
};

/* ======================================================================== */
/* Une carte                                                                 */
/* ======================================================================== */

Carte::Carte(Monde &m, int rang, bool g, const pai1_id &i, const std::string &x, uint32_t graine)
    : w(m), n(rang), est_gb(g), id(i), nom(x), flash(graine) {
    flash.observateur = [this] {
        if (est_gb)
            for (Carte *e : w.ecrans)
                if (e->relie_a(*this) && e->lie())
                    w.constat("R2 " + nom + " ecrit en flash, " + e->nom + " relie");
    };
}

bool Carte::vivant() const {
    if (ap == -1)
        return w.reseau && w.session_box == session_ap && w.portee(n, -1);
    if (ap < 0)
        return false;
    const Carte &g = *w.cartes[(size_t)ap];
    return g.allume && g.emet && g.session == session_ap && w.portee(n, ap);
}

bool Carte::lie() const {
    return allume && ecran && ecran->phase() == PAI1_LIE && ap >= 0 && vivant() &&
           pai1_meme(w.cartes[(size_t)ap]->id, ecran->paire().console);
}

bool Carte::ailleurs() const { return balaye && w.t() - t_balayage < 2500; }

bool Carte::fluide() const { return trou_max < (w.perte > 0 ? 1000u : 200u); }

void Carte::rejoindre(const Cible &c) {
    if (balaye && w.t() - t_balayage < GARDE_RECHERCHE_MS)
        w.constat("R4 " + nom + " : demande pendant un balayage");
    if (!parti || w.t() - t_quitte < PAUSE_MS)
        w.constat("R4 " + nom + " : demande sans depart, ou sans pause");
    if (est_gb && (!c.par_adresse || c.canal != CANAL || c.reseau != Reseau::CENTRAL))
        w.constat("R2 " + nom + " : demande qui balaie, ou sur un autre canal");
    cible = c;
    parti = false;
    demande = true;
    ++essais;
    w.noter("    %s demande %s", nom.c_str(), c.nom);
    dit = Lien::EN_COURS;
    t_etape = w.t() + (c.par_adresse ? w.entre(200, 1200) : w.entre(1500, 3000));
}

void Carte::quitter() {
    if (balaye && w.t() - t_balayage < GARDE_RECHERCHE_MS)
        w.constat("R4 " + nom + " : depart pendant un balayage");
    if (ap >= 0 && vivant() && w.u() < 0.9) { /* la Game Boy l'apprend, d'ordinaire */
        auto &s = w.cartes[(size_t)ap]->stations;
        s.erase(std::remove_if(s.begin(), s.end(), [&](const Sta &x) { return x.carte == n; }), s.end());
    }
    ap = -2;
    ip = 0;
    dit = Lien::HORS;
    demande = false;
    parti = true;
    t_chute = 0;
    t_quitte = w.t();
}

bool Carte::chercher(const char *) {
    if (balaye && w.t() - t_balayage < GARDE_RECHERCHE_MS)
        w.constat("R4 " + nom + " : deux balayages a la fois");
    if (demande)
        w.constat("R4 " + nom + " : balayage pendant une association");
    if (est_gb)
        for (Carte *e : w.ecrans)
            if (e->relie_a(*this) && e->lie())
                w.constat("R2 " + nom + " balaie, " + e->nom + " relie");
    ++balayages;
    if (w.u() < 0.01)
        return false;
    balaye = true;
    w.noter("    %s balaie", nom.c_str());
    t_balayage = w.t();
    t_fin_balayage = w.t() + (w.u() < 0.01 ? 3600000 : w.entre(1500, 2500));
    return true;
}

void Carte::envoyer(Adresse a, const uint8_t *p, size_t lg) {
    const Octets d(p, p + lg);
    const pai1_entete e = entete(d);
    if (!pai1_valide(p, lg))
        w.constat("R4 " + nom + " : message mal forme");
    if (est_gb && !pai1_meme(e.emetteur, id)) {
        if (!pai1_meme(e.relais, id) || !dans_relais || !pai1_meme(e.emetteur, relaye))
            w.constat("R3 " + nom + " relaie un message qui n'est pas d'un de ses ecrans");
        dans_relais = false; /* une seule fois */
        ++w.relais_haut;
    }
    if (!est_gb && e.type == PAI1_CONFIRMATION &&
        pai1_lire<pai1_confirmation>(p).resultat == PAI1_APPLIQUE) {
        /* Confirmé : ce doit être en flash. */
        MemoireSure<Paire> m(flash, Ecran::USAGE_FLASH);
        Paire v{};
        const auto c = pai1_lire<pai1_confirmation>(p);
        if (!m.charger(v) || v.dernier_ordre != c.numero || !pai1_meme(v.console, c.console))
            w.constat("R1 " + nom + " confirme ce qui n'est pas en flash");
        confirme = std::max(confirme, c.numero);
    }
    if (dit != Lien::PRET || !vivant())
        return;
    const Adresse source = ip;
    if (ap >= 0) { /* un écran, vers sa Game Boy */
        if (a != DIFFUSION && a != GB_IP)
            return;
        Carte *g = w.cartes[(size_t)ap].get();
        const uint32_t s = session_ap;
        w.radio(w.perte_de(*g), d, [this, g, s, source, d] {
            if (!g->allume || g->session != s)
                return;
            for (Sta &x : g->stations)
                if (x.ip == source)
                    x.vu = w.t();
            g->dans_relais = true;
            g->relaye = entete(d).emetteur;
            g->gb->sur_message_ecran(w.t(), source, d.data(), d.size());
            g->dans_relais = false;
        });
        return;
    }
    if (a == DIFFUSION || a == w.ip_central)
        w.radio(w.perte_de(*this), d, [this, source, d] {
            if (w.reseau && w.programme)
                w.du_central(w.central->recevoir(w.t64, source, d));
        });
    for (auto &c : w.cartes) /* une diffusion parvient à tous */
        if (c.get() != this && c->ap == -1 && (a == DIFFUSION || a == c->ip))
            w.vers_carte_central(*c, source, d);
}

void Carte::envoyer_ecran(Adresse a, const uint8_t *p, size_t lg) {
    const Octets d(p, p + lg);
    const pai1_entete e = entete(d);
    if (!est_gb || !pai1_valide(p, lg) ||
        !(e.type == PAI1_ACCUEIL ? pai1_meme(e.emetteur, id) : pai1_meme(e.relais, id)))
        w.constat("R3 " + nom + " envoie a un ecran ce qu'elle ne devrait pas");
    if (e.type == PAI1_ORDRE && ++ordres_relayes > 1)
        w.constat("R3 " + nom + " donne un ordre a plusieurs ecrans");
    const uint32_t s = session;
    for (const Sta &x : stations) {
        if (x.ip != a)
            continue;
        Carte *c = w.cartes[(size_t)x.carte].get();
        w.radio(w.perte_de(*this), d, [this, c, s, d] {
            if (c->relie_a(*this) && c->session_ap == s)
                c->ecran->sur_message(w.t(), GB_IP, d.data(), d.size());
        });
    }
}

void Carte::allumer() {
    if (allume)
        return;
    w.noter("%s allume", nom.c_str());
    allume = true;
    dit = Lien::HORS;
    ap = -2;
    demande = balaye = false;
    parti = true;
    t_quitte = w.t() - 1000;
    t_libre = w.t() + w.entre(500, 1500); /* le démarrage */
    ++session;
    emet = false;
    stations.clear();
    if (est_gb) {
        ParametresGameBoy p;
        p.moi = id;
        p.canal = CANAL;
        p.nom_central = NOM_CENTRAL;
        p.firmware = "simulation";
        gb.emplace(*this, flash, p);
    } else {
        ParametresEcran p;
        p.moi = id;
        p.nom_central = NOM_CENTRAL;
        p.firmware = "simulation";
        ecran.emplace(*this, flash, p);
        ecran->demarrer(t_libre);
        const Paire &q = ecran->paire();
        if (q.dernier_ordre < confirme || q.dernier_ordre < connue.dernier_ordre)
            w.constat("R1 " + nom + " a oublie un ordre applique");
    }
}

void Carte::eteindre() {
    if (!allume)
        return;
    w.noter("%s eteint", nom.c_str());
    allume = emet = balaye = demande = false;
    dit = Lien::HORS;
    ap = -2;
    ip = 0;
    stations.clear();
}

void Carte::tic() {
    const uint32_t t = w.t();
    tic_radio();
    if ((int32_t)(t - t_libre) < 0)
        return;
    if (est_gb && !emet) {
        emet = true;
        gb->demarrer(t);
    }
    try {
        if (est_gb)
            gb->tic(t);
        else
            ecran->tic(t);
    } catch (const Coupure &) {
        w.noter("%s : courant coupe pendant l'ecriture en flash", nom.c_str());
        eteindre();
        return;
    }
    if (flash.ecritures != vues) {
        vues = flash.ecritures;
        t_libre = t + 60;
    }
}

void Carte::tic_radio() {
    const uint32_t t = w.t();
    if (est_gb) /* le WiFi finit par oublier une station muette */
        stations.erase(std::remove_if(stations.begin(), stations.end(),
                                      [&](const Sta &s) { return t - s.vu > 10000; }), stations.end());
    if (balaye && (int32_t)(t - t_fin_balayage) >= 0) {
        balaye = false;
        auto entendre = [&](const char *ssid, const Bssid &b, uint8_t canal, int de, double p) {
            if (!w.portee(n, de) || w.u() >= p)
                return;
            const int16_t r = (int16_t)(-40 - (int)w.entre(0, 30));
            if (est_gb)
                gb->sur_reseau_vu(ssid, std::strlen(ssid), b, canal, r);
            else
                ecran->sur_reseau_vu(ssid, std::strlen(ssid), b, canal, r);
        };
        entendre("la box du voisin", Bssid{{9, 9, 9, 9, 9, 9}}, 6, -1, 1);
        entendre("gb-image", Bssid{{8, 8, 8, 8, 8, 8}}, 11, -1, 1);
        if (w.reseau)
            entendre(NOM_CENTRAL, w.bssid_central, w.canal_central, -1, 0.95);
        for (Carte *g : w.gbs)
            if (g != this && g->allume && g->emet) {
                char ssid[PAI1_NOM_MAX];
                pai1_nom_reseau(ssid, PAI1_IMAGE, g->id);
                entendre(ssid, g->bssid(), CANAL, g->n, g->ailleurs() ? 0.4 : 0.95);
            }
    }
    if (demande && dit == Lien::EN_COURS && (int32_t)(t - t_etape) >= 0) {
        demande = false;
        ap = -2;
        if (cible.reseau == Reseau::CENTRAL) {
            if (w.reseau && w.portee(n, -1) && !std::strcmp(cible.nom, NOM_CENTRAL) &&
                (!cible.par_adresse || (cible.bssid == w.bssid_central && cible.canal == w.canal_central)))
                ap = -1;
        } else {
            for (Carte *g : w.gbs) {
                char ssid[PAI1_NOM_MAX];
                pai1_nom_reseau(ssid, PAI1_IMAGE, g->id);
                if (g->allume && g->emet && w.portee(n, g->n) && !std::strcmp(cible.nom, ssid) &&
                    (!cible.par_adresse || cible.bssid == g->bssid()))
                    ap = g->n;
            }
            if (ap >= 0) {
                Carte &g = *w.cartes[(size_t)ap];
                auto x = std::find_if(g.stations.begin(), g.stations.end(), [&](const Sta &s) { return s.carte == n; });
                if (x == g.stations.end() && (int)g.stations.size() >= w.wifi_max)
                    ap = -2;
            }
        }
        if (ap != -2 && w.u() < 0.02)
            ap = -2; /* l'échange de clés rate */
        if (ap == -2) {
            if (w.u() >= w.defaut_pilote)
                dit = Lien::HORS; /* sinon « en cours », pour toujours */
        } else {
            dit = Lien::SANS_IP;
            session_ap = ap >= 0 ? w.cartes[(size_t)ap]->session : w.session_box;
            t_etape = t + (w.u() < 0.01 ? 60000 : w.entre(50, 500));
        }
    } else if (dit == Lien::SANS_IP && (int32_t)(t - t_etape) >= 0 && vivant()) {
        if (ap == -1) {
            ip = 0xC0A80A10 + (Adresse)n;
        } else { /* le bail d'une Game Boy, qui oublie les siens en s'éteignant */
            Carte &g = *w.cartes[(size_t)ap];
            auto &s = g.stations;
            auto x = std::find_if(s.begin(), s.end(), [&](const Sta &y) { return y.carte == n; });
            if (x == s.end()) {
                Adresse a;
                do
                    a = 0xC0A80410 + w.entre(0, 15);
                while (std::any_of(s.begin(), s.end(), [&](const Sta &y) { return y.ip == a; }));
                s.push_back(Sta{n, a, t});
                x = s.end() - 1;
            }
            x->vu = t;
            ip = x->ip;
        }
        dit = Lien::PRET;
        w.noter("%s sur %s", nom.c_str(), ap == -1 ? "le central" : w.cartes[(size_t)ap]->nom.c_str());
    }
    /* Le réseau rejoint a disparu : le pilote le dit, tard, mal, ou jamais. */
    if (dit == Lien::PRET && !vivant() && !t_chute) {
        t_chute = w.u() < w.zombie ? 1 : t + w.entre(300, 3000);
        if (!t_chute)
            t_chute = 2;
    }
    if (dit == Lien::PRET && t_chute > 1 && (int32_t)(t - t_chute) >= 0)
        dit = w.u() < 0.5 ? Lien::EN_COURS : Lien::HORS;
}

/* ======================================================================== */
/* Les scénarios                                                             */
/* ======================================================================== */

#define ATTENDU(cond, quoi)                            \
    do {                                               \
        if (!(cond)) {                                 \
            w.constat(std::string("attendu : ") + quoi); \
            return;                                    \
        }                                              \
    } while (0)

/* Tout s'allume, et chaque écran `i` est appairé à la Game Boy `vers[i]`. */
bool etablir(Monde &w, const std::vector<int> &vers) {
    w.allumer_tout();
    if (w.jusqu_a(60000, [&] { return w.desordre().empty(); }) < 0)
        return w.constat("depart : " + w.desordre()), false;
    for (size_t i = 0; i < vers.size(); ++i) /* le panneau attend le premier ETAT de l'écran */
        if (vers[i] >= 0 &&
            w.jusqu_a(20000, [&] { return w.choisir(*w.ecrans[i], w.gbs[(size_t)vers[i]]->id); }) < 0)
            return w.constat("depart : ordre refuse"), false;
    w.attendre(500);
    if (w.jusqu_a(90000, [&] { return w.desordre().empty(); }) < 0)
        return w.constat("depart : " + w.desordre()), false;
    return true;
}

void sc_exemple(Monde &w) {
    if (!etablir(w, {0}))
        return;
    Carte &e = *w.ecrans[0], &g1 = *w.gbs[0], &g2 = *w.gbs[1];
    auto ordre = [&] { return w.desordre().empty(); };
    for (Carte *c : {&e, &g1, &g2}) {
        c->eteindre();
        w.attendre(12000);
        if (c == &g1)
            ATTENDU(w.jusqu_a(60000, [&] { return w.vue(e).present && !w.vue(e).lie; }) >= 0,
                    "l'ecran attend sur le central");
        if (c == &g2)
            ATTENDU(e.lie(), "eteindre l'autre Game Boy ne change rien");
        c->allumer();
        ATTENDU(w.jusqu_a(90000, ordre) >= 0, "tout revient apres " + c->nom + " : " + w.desordre());
    }
    ATTENDU(e.connue.dernier_ordre == 1, "aucun ordre de plus n'a ete necessaire");
    w.choisir(e, g2.id);
    ATTENDU(w.jusqu_a(90000, [&] { return e.lie() && e.ap == g2.n && ordre(); }) >= 0, "passe a la 2");
    ATTENDU(g1.gb->relies() == 0, "la 1 n'a plus personne");
    for (Carte *c : {&e, &g1, &g2}) {
        c->eteindre();
        w.attendre(12000);
        c->allumer();
        ATTENDU(w.jusqu_a(90000, [&] { return e.lie() && e.ap == g2.n && ordre(); }) >= 0, "reste a la 2");
    }
    for (Carte *c : {&e, &g1, &g2})
        c->eteindre();
    w.attendre(5000);
    w.allumer_tout();
    ATTENDU(w.jusqu_a(90000, [&] { return e.lie() && e.ap == g2.n && ordre(); }) >= 0, "tout eteint, tout rallume");
}

void sc_central_eteint(Monde &w) {
    if (!etablir(w, {0}))
        return;
    Carte &e = *w.ecrans[0], &g = *w.gbs[0];
    for (int reseau = 0; reseau < 2; ++reseau) { /* le programme seul, puis tout son réseau */
        e.trou_max = 0;
        const int b = g.balayages, es = g.essais;
        if (reseau)
            w.eteindre_reseau();
        w.eteindre_programme();
        w.attendre(300000);
        ATTENDU(e.lie() && e.fluide(), "les images continuent sans central");
        ATTENDU(g.balayages == b, "aucun balayage en cinq minutes, un ecran relie");
        ATTENDU(reseau || g.essais - es <= 11, "peu de nouvelles associations quand le central est muet");
        /* La paire tient sans central, même après une coupure de chacun. */
        for (Carte *c : {&e, &g}) {
            c->eteindre();
            w.attendre(8000);
            c->allumer();
            ATTENDU(w.jusqu_a(90000, [&] { return e.lie(); }) >= 0, "relie sans central");
        }
        w.reseau = true;
        w.ip_central ^= 0x20; /* il revient avec une autre adresse */
        w.allumer_programme();
        ATTENDU(w.jusqu_a(60000, [&] { return w.desordre().empty(); }) >= 0, "le central revient : " + w.desordre());
    }
}

void sc_console_absente(Monde &w) {
    if (!etablir(w, {0}))
        return;
    Carte &e = *w.ecrans[0], &g2 = *w.gbs[1];
    g2.eteindre();
    w.attendre(6000);
    w.choisir(e, g2.id);
    ATTENDU(w.jusqu_a(20000, [&] { return e.ecran->sur_central() && !w.vue(e).ordre &&
                                          pai1_meme(w.vue(e).console, g2.id); }) >= 0, "paire changee, il attend");
    w.attendre(60000);
    ATTENDU(e.ecran->phase() == PAI1_CHERCHE, "il cherche");
    g2.allumer();
    ATTENDU(w.jusqu_a(90000, [&] { return e.lie() && e.ap == g2.n; }) >= 0, "il la rejoint des qu'elle parait");
    /* Oublier la paire. */
    w.choisir(e, PERSONNE);
    ATTENDU(w.jusqu_a(90000, [&] { return e.ecran->phase() == PAI1_SANS_PAIRE && w.desordre().empty(); }) >= 0, "paire oubliee");
    e.eteindre();
    w.attendre(3000);
    e.allumer();
    ATTENDU(w.jusqu_a(90000, [&] { return e.ecran->sur_central() && w.desordre().empty(); }) >= 0, "toujours sans paire");
}

void sc_ecran_eteint(Monde &w) {
    if (!etablir(w, {0}))
        return;
    Carte &e = *w.ecrans[0];
    e.eteindre();
    w.attendre(8000);
    w.choisir(e, w.gbs[1]->id);
    w.attendre(30000);
    ATTENDU(w.vue(e).ordre, "l'ordre attend dans le central");
    e.allumer();
    ATTENDU(w.jusqu_a(90000, [&] { return e.lie() && e.ap == w.gbs[1]->n && w.desordre().empty(); }) >= 0,
            "l'ordre est applique au retour");
}

void sc_confirmation_perdue(Monde &w) {
    if (!etablir(w, {0}))
        return;
    Carte &e = *w.ecrans[0];
    w.filtre = [](const Octets &d) { return entete(d).type != PAI1_CONFIRMATION; };
    w.choisir(e, w.gbs[1]->id);
    ATTENDU(w.jusqu_a(90000, [&] { return e.lie() && w.desordre().empty(); }) >= 0, "l'ETAT vaut confirmation");
    ATTENDU(e.flash.ecritures == 2, "une seule ecriture par ordre");
}

/* Des ordres doublés, dépassés, contradictoires, remis à la main. */
void sc_ordres_en_retard(Monde &w) {
    if (!etablir(w, {0}))
        return;
    Carte &e = *w.ecrans[0], &g1 = *w.gbs[0], &g2 = *w.gbs[1];
    w.choisir(e, g2.id);
    ATTENDU(w.jusqu_a(90000, [&] { return e.lie() && e.ap == g2.n && w.desordre().empty(); }) >= 0, "passe a la 2");
    std::vector<pai1_confirmation> c;
    w.filtre = [&](const Octets &d) {
        if (entete(d).type == PAI1_CONFIRMATION && pai1_personne(entete(d).relais))
            c.push_back(pai1_lire<pai1_confirmation>(d.data()));
        return true;
    };
    auto remettre = [&](uint32_t numero, const pai1_id &vers) {
        const pai1_ordre o{numero, PAI1_APPAIRER, {}, vers};
        uint8_t d[PAI1_TAILLE_MAX];
        const size_t n = pai1_ecrire(d, PAI1_ORDRE, CENTRAL, e.id, &o);
        c.clear();
        e.ecran->sur_message(w.t(), GB_IP, d, n);
        w.attendre(2 * PAS);
        return c.size() == 1 ? (int)c[0].resultat : -1;
    };
    const int ecritures = e.flash.ecritures;
    ATTENDU(remettre(1, g1.id) == PAI1_PERIME, "un vieil ordre est perime");
    ATTENDU(remettre(2, g2.id) == PAI1_APPLIQUE, "le meme est confirme a nouveau");
    ATTENDU(remettre(2, g1.id) == PAI1_PERIME, "le meme numero, une autre paire : perime");
    ATTENDU(e.flash.ecritures == ecritures && e.lie(), "rien n'a ete reecrit, le lien non plus");
}

void sc_lien_zombie(Monde &w) {
    if (!etablir(w, {0}))
        return;
    Carte &e = *w.ecrans[0], &g = *w.gbs[0];
    w.zombie = 1; /* le pilote ne dit jamais rien */
    g.eteindre();
    const long d = w.jusqu_a(20000, [&] { return e.ap == -2; });
    ATTENDU(d >= 5500 && d <= 6500, "lien declare mort apres 6 s, et non " + std::to_string(d));
    g.allumer();
    ATTENDU(w.jusqu_a(90000, [&] { return e.lie(); }) >= 0, "elle revient");
    /* Une coupure plus courte que les 6 s : la carte a redémarré, l'écran l'ignore. */
    g.eteindre();
    g.allumer();
    ATTENDU(w.jusqu_a(90000, [&] { return e.lie(); }) >= 0, "elle redemarre");
    /* Le jeu ne tourne pas : les réponses suffisent à garder le lien. */
    w.jeu = false;
    w.attendre(60000);
    ATTENDU(e.lie(), "relie sans image");
}

void sc_pleine(Monde &w) {
    for (int wifi : {4, 8}) { /* refusé par le WiFi, puis par la table */
        w.wifi_max = wifi;
        if (wifi == 4) {
            if (!etablir(w, {0, 0, 0, 0, 0}))
                return;
        } else {
            ATTENDU(w.jusqu_a(120000, [&] { return w.desordre().empty(); }) >= 0, w.desordre());
        }
        w.attendre(60000); /* le temps que les essais s'espacent */
        Carte *cinq = nullptr;
        int lies = 0, vu = 0, total = 0;
        for (Carte *e : w.ecrans) {
            lies += e->lie();
            e->trou_max = 0;
            if (!e->lie())
                cinq = e;
        }
        ATTENDU(lies == 4 && cinq, "quatre relies, un en attente");
        for (; total < 180; ++total) {
            w.attendre(1000);
            vu += w.vue(*cinq).present;
        }
        for (Carte *e : w.ecrans)
            ATTENDU(e == cinq || (e->lie() && e->fluide()), "le 5e ne derange pas les 4 autres");
        w.noter("le 5e visible %d s sur %d", vu, total);
        ATTENDU(vu >= total / 2, "le 5e reste au panneau : " + std::to_string(vu) + " s sur " + std::to_string(total));
        Carte *part = w.ecrans[0] == cinq ? w.ecrans[1] : w.ecrans[0];
        part->eteindre();
        ATTENDU(w.jusqu_a(120000, [&] { return cinq->lie(); }) >= 0, "une place se libere, il la prend");
        part->allumer();
        w.attendre(20000);
        ATTENDU(!part->lie() && w.jusqu_a(60000, [&] { return part->ecran->sur_central(); }) >= 0,
                "l'autre attend a son tour");
    }
}

/* Une chance sur 65 536 : deux Game Boy au même nom de réseau (§8.6). */
void sc_meme_nom(Monde &w) {
    pai1_id jumelle = w.gbs[0]->id;
    jumelle.o[0] ^= 0xFF;
    Carte &j = w.ajouter(true, jumelle, "jumelle");
    if (!etablir(w, {0}))
        return;
    Carte &e = *w.ecrans[0], &g = *w.gbs[0];
    for (int i = 0; i < 6; ++i) {
        e.eteindre();
        w.attendre(3000);
        e.allumer();
        ATTENDU(w.jusqu_a(60000, [&] { return e.lie(); }) >= 0, "relie a la bonne, jumelle allumee");
    }
    g.eteindre();
    e.eteindre();
    e.allumer();
    w.attendre(60000);
    ATTENDU(!e.lie() && w.jusqu_a(60000, [&] { return e.ecran->sur_central(); }) >= 0,
            "la jumelle seule : il attend sur le central");
    ATTENDU(e.ecran->phase() == PAI1_CHERCHE, "et ne se dit pas lie");
    g.allumer();
    ATTENDU(w.jusqu_a(60000, [&] { return e.lie(); }) >= 0, "la bonne revient");
    (void)j;
}

void sc_jamais_de_central(Monde &w) {
    if (!etablir(w, {0}))
        return;
    w.eteindre_reseau();
    w.eteindre_programme();
    for (auto &c : w.cartes)
        c->eteindre();
    w.attendre(5000);
    w.allumer_tout();
    Carte &e = *w.ecrans[0];
    ATTENDU(w.jusqu_a(90000, [&] { return e.lie(); }) >= 0, "relie, sans central depuis l'allumage");
    w.attendre(10000); /* un balayage commencé juste avant finit */
    e.trou_max = 0;
    const int b = w.gbs[0]->balayages;
    w.attendre(600000);
    ATTENDU(e.lie() && e.fluide() && w.gbs[0]->balayages == b, "dix minutes sans gel ni balayage");
}

void sc_central_deplace(Monde &w) {
    if (!etablir(w, {0}))
        return;
    Carte &e = *w.ecrans[0], &g = *w.gbs[0];
    w.bssid_central.o[5] = 2; /* une autre box */
    w.eteindre_reseau();
    w.attendre(5000);
    w.reseau = true;
    w.attendre(120000);
    ATTENDU(e.lie() && !g.gb->central_joint(w.t()), "sans balayage, elle ne peut pas le trouver");
    e.eteindre();
    ATTENDU(w.jusqu_a(60000, [&] { return g.gb->central_joint(w.t()); }) >= 0, "l'ecran eteint, elle le trouve");
    ATTENDU(w.jusqu_a(5000, [&] { return g.gb->central().bssid == w.bssid_central; }) >= 0, "et le retient");
    e.allumer();
    ATTENDU(w.jusqu_a(90000, [&] { return w.desordre().empty(); }) >= 0, w.desordre());
    const int b = g.balayages;
    g.eteindre();
    g.allumer();
    ATTENDU(w.jusqu_a(90000, [&] { return w.desordre().empty(); }) >= 0, w.desordre());
    ATTENDU(g.balayages == b || w.perte > 0, "rallumee, elle le rejoint par son adresse, sans balayer");
}

void sc_autre_canal(Monde &w) {
    if (!etablir(w, {0}))
        return;
    Carte &e = *w.ecrans[0], &g = *w.gbs[0];
    w.canal_central = 6;
    w.eteindre_reseau();
    w.attendre(10000);
    w.reseau = true;
    e.eteindre();
    ATTENDU(w.jusqu_a(90000, [&] { return g.gb->central_autre_canal() == 6; }) >= 0, "elle le voit ailleurs, et le dit");
    e.allumer();
    ATTENDU(w.jusqu_a(90000, [&] { return e.lie(); }) >= 0, "l'image d'abord");
    w.attendre(60000);
    ATTENDU(!g.gb->central_joint(w.t()) && e.lie(), "elle ne le rejoint pas");
}

/* Le courant coupé à chaque instant de l'écriture de la paire. */
void sc_coupure_flash(Monde &w) {
    if (!etablir(w, {0}))
        return;
    Carte &e = *w.ecrans[0];
    int anciennes = 0, nouvelles = 0;
    for (long op = 0; op < FausseFlash::OPERATIONS; op += 23) {
        Carte &vers = *w.gbs[e.ap == w.gbs[0]->n ? 1 : 0];
        const Paire avant = e.connue;
        e.flash.coupure = op;
        w.choisir(e, vers.id);
        ATTENDU(w.jusqu_a(20000, [&] { return !e.allume; }) >= 0, "la coupure a lieu");
        w.attendre(1000);
        e.allumer();
        (e.ecran->paire().dernier_ordre == avant.dernier_ordre ? anciennes : nouvelles)++;
        ATTENDU(w.jusqu_a(60000, [&] { return e.lie() && e.ap == vers.n && w.desordre().empty(); }) >= 0,
                "l'ordre finit par passer, coupure a " + std::to_string(op) + " : " + w.desordre());
    }
    w.noter("coupures : %d fois l'ancienne paire, %d fois la nouvelle", anciennes, nouvelles);
}

void sc_flash_morte(Monde &w) {
    if (!etablir(w, {0}))
        return;
    Carte &e = *w.ecrans[0];
    for (auto p : {FausseFlash::REFUSE, FausseFlash::REFUSE_PAGE, FausseFlash::DE_TRAVERS}) {
        e.flash.panne = p;
        w.choisir(e, w.gbs[1]->id);
        w.attendre(10000);
        ATTENDU(e.lie() && e.ap == w.gbs[0]->n && !w.vue(e).ordre, "ECHEC annonce, rien n'a change");
        e.eteindre();
        e.allumer();
        ATTENDU(w.jusqu_a(90000, [&] { return e.lie() && e.ap == w.gbs[0]->n; }) >= 0, "l'ancienne paire tient");
    }
}

void sc_box_neuve_en_marche(Monde &w) { /* un central sans mémoire reprend les numéros */
    if (!etablir(w, {0}))
        return;
    w.eteindre_programme();
    w.attendre(3000);
    w.allumer_programme(true);
    ATTENDU(w.jusqu_a(90000, [&] { return w.desordre().empty(); }) >= 0, w.desordre());
    ATTENDU(w.ecrans[0]->connue.dernier_ordre == 1, "l'ecran a raison : rien n'a bouge");
    ATTENDU(w.jusqu_a(20000, [&] { return w.choisir(*w.ecrans[0], w.gbs[1]->id); }) >= 0, "ordre accepte");
    ATTENDU(w.jusqu_a(90000, [&] { return w.ecrans[0]->lie() && w.ecrans[0]->ap == w.gbs[1]->n; }) >= 0, "ordre 2");
}

/* La Game Boy hors de portée du central, l'écran à portée des deux (§8.6). */
void sc_hors_de_portee(Monde &w) {
    if (!etablir(w, {0}))
        return;
    Carte &e = *w.ecrans[0], &g = *w.gbs[0];
    w.couper(g, -1, true);
    w.attendre(60000);
    ATTENDU(e.lie() && !w.vue(e).present, "relie, mais absent du panneau");
    w.choisir(e, w.gbs[1]->id);
    g.eteindre();
    ATTENDU(w.jusqu_a(90000, [&] { return e.lie() && e.ap == w.gbs[1]->n; }) >= 0, "la Game Boy eteinte, l'ordre passe");
}

struct Scenario {
    const char *nom;
    int ecrans, gbs;
    void (*f)(Monde &);
    bool central_vrai; /* joué aussi avec le vrai central */
};
const Scenario SCENARIOS[] = {
    {"chaque appareil eteint et rallume ; de la Game Boy 1 a la 2", 1, 2, sc_exemple, true},
    {"le central s'eteint et revient : le programme, puis tout son reseau", 1, 1, sc_central_eteint, true},
    {"la nouvelle Game Boy est eteinte ; puis oublier la paire", 1, 2, sc_console_absente, true},
    {"l'ecran eteint au moment de l'ordre", 1, 2, sc_ecran_eteint, true},
    {"toutes les confirmations perdues", 1, 2, sc_confirmation_perdue, true},
    {"ordres doubles, depasses, contradictoires", 1, 2, sc_ordres_en_retard, true},
    {"un lien mort que le pilote croit vivant", 1, 1, sc_lien_zombie, true},
    {"la Game Boy pleine : cinq ecrans", 5, 1, sc_pleine, false},
    {"deux Game Boy au meme nom de reseau", 1, 1, sc_meme_nom, true},
    {"dix minutes sans central", 1, 1, sc_jamais_de_central, true},
    {"le central change d'adresse radio", 1, 1, sc_central_deplace, true},
    {"le central sur un autre canal que l'image", 1, 1, sc_autre_canal, true},
    {"le courant coupe pendant l'ecriture de la paire", 1, 2, sc_coupure_flash, true},
    {"une flash qui n'ecrit plus", 1, 2, sc_flash_morte, true},
    {"un central neuf, sans memoire", 1, 2, sc_box_neuve_en_marche, true},
    {"la Game Boy hors de portee du central", 1, 2, sc_hors_de_portee, true},
};

/* ======================================================================== */
/* Les tirages                                                               */
/* ======================================================================== */

struct Bilan {
    int tirages = 0, reussis = 0, ordres = 0, coupures = 0, aveugles = 0;
    std::map<std::string, int> par_regle;
    std::vector<std::string> exemples;
};

void raconter(const Monde &w) {
    for (const auto &l : w.recit)
        std::printf("      %s\n", l.c_str());
}

void tirage(uint32_t graine, Bilan &b, bool verbeux) {
    std::mt19937 g(graine);
    const int n_ecrans = 1 + (int)(g() % 5), n_gb = 1 + (int)(g() % 3);
    /* Un sur quatre franchit le retour à zéro de l'horloge 32 bits des Pico. */
    const uint64_t t0 = g() % 4 ? 1000 : (1ull << 32) - 30000 - g() % 200000;
    Monde w(graine, n_ecrans, n_gb, verbeux, t0);
    auto &h = w.h;
    w.perte = h() % 3 ? (double)(h() % 30) / 100 : 0;
    w.doublon = (double)(h() % 10) / 100;
    w.retard_max = h() % 3 ? w.entre(10, 60) : w.entre(500, 3000);
    w.wifi_max = h() % 2 ? 4 : 8;
    w.zombie = w.u();
    w.jeu = h() % 5 != 0;
    if (h() % 4)
        w.allumer_tout();

    const uint64_t fin = w.t64 + 120000 + h() % 180000;
    while (w.t64 < fin) {
        w.attendre(h() % 4 ? w.entre(100, 4000) : w.entre(4000, 20000));
        Carte &c = *w.cartes[h() % w.cartes.size()];
        Carte &e = *w.ecrans[h() % w.ecrans.size()];
        const int geste = (int)(h() % 100);
        if (geste < 30) {
            const pai1_id vers = h() % 8 ? w.gbs[h() % w.gbs.size()]->id : PERSONNE;
            if (w.reseau && w.programme && w.choisir(e, vers))
                ++b.ordres;
            if (h() % 6 == 0) { /* le courant part pendant l'écriture */
                e.flash.coupure = (long)(h() % FausseFlash::OPERATIONS);
                ++b.coupures;
            }
        } else if (geste < 42) {
            c.eteindre();
        } else if (geste < 62) {
            c.allumer();
        } else if (geste < 68) {
            w.noter("%s coupe et remis", c.nom.c_str());
            c.eteindre();
            w.attendre(w.entre(0, 1500));
            c.allumer();
        } else if (geste < 74) {
            w.noter("central : programme %s", w.programme ? "arrete" : "relance");
            if (w.programme)
                w.eteindre_programme();
            else
                w.allumer_programme(h() % 4 == 0);
        } else if (geste < 80) {
            if (w.reseau)
                w.eteindre_reseau();
            else
                w.reseau = true;
            w.noter("central : reseau %s", w.reseau ? "present" : "absent");
            if (w.reseau && h() % 8 == 0)
                w.bssid_central.o[5] ^= 3; /* une autre box */
        } else if (geste < 88) {
            const int avec = h() % 2 ? -1 : w.gbs[h() % w.gbs.size()]->n;
            if (avec != c.n) {
                const bool oui = h() % 2;
                w.noter("%s %s de portee de %d", c.nom.c_str(), oui ? "hors" : "a nouveau", avec);
                w.couper(c, avec, oui);
            }
        } else if (geste < 94) {
            w.perte = (double)(h() % 35) / 100;
        } else if (geste < 96) {
            e.flash.panne = e.flash.panne ? FausseFlash::AUCUNE : FausseFlash::DE_TRAVERS;
        } else {
            w.retard_max = w.entre(10, 3000);
        }
    }
    w.conclure();
    b.aveugles += w.aveugles;
    ++b.tirages;
    if (verbeux)
        raconter(w);
    if (w.violations.empty()) {
        ++b.reussis;
        return;
    }
    for (const auto &v : w.violations)
        ++b.par_regle[v.substr(v.find("] ") + 2, 2)];
    if (b.exemples.size() < 5)
        b.exemples.push_back("graine " + std::to_string(graine) + " : " + w.violations[0]);
}

} // namespace

int main(int argc, char **argv) {
    int tirages = 1000, premier = 0, seul = 0;
    long graine = -1;
    bool verbeux = false;
    for (int i = 1; i < argc; ++i) {
        const std::string a = argv[i];
        if (a == "--verbeux")
            verbeux = true;
        else if (a == "--tirages" && i + 1 < argc)
            tirages = std::atoi(argv[++i]);
        else if (a == "--scenario" && i + 1 < argc)
            seul = std::atoi(argv[++i]);
        else if (a == "--premier" && i + 1 < argc)
            premier = std::atoi(argv[++i]);
        else if (a == "--graine" && i + 1 < argc)
            graine = std::atol(argv[++i]);
        else if (a == "--central" && i + 1 < argc)
            g_central = argv[++i];
        else {
            std::printf("option inconnue : %s\n", argv[i]);
            return 2;
        }
    }
    Bilan b;
    int echecs = 0;
    if (graine >= 0) {
        tirage((uint32_t)graine, b, true);
    } else {
        std::printf("central : %s\n", g_central.empty() ? "simple, en C++" : g_central.c_str());
        for (const Scenario &s : SCENARIOS) {
            if (premier || (seul && &s != &SCENARIOS[seul - 1]) || (!g_central.empty() && !s.central_vrai))
                continue;
            /* Sans perte, puis avec des paquets perdus, doublés et en retard ; le
             * dernier passe le retour à zéro de l'horloge 32 bits. */
            int rates = 0;
            std::string pourquoi;
            for (uint32_t k = 0; k < 12; ++k) {
                Monde w(k, s.ecrans, s.gbs, verbeux, k == 11 ? (1ull << 32) - 45000 : 1000);
                if (k >= 6) {
                    w.perte = 0.1;
                    w.doublon = 0.1;
                    w.retard_max = 60;
                }
                s.f(w);
                if (w.violations.empty())
                    w.conclure();
                if (verbeux) {
                    std::printf("    -- %s, graine %u\n", s.nom, k);
                    raconter(w);
                }
                if (!w.violations.empty() && !rates++)
                    pourquoi = "graine " + std::to_string(k) + " " + w.violations[0];
            }
            std::printf("  %s  %s\n", rates ? "ECHEC" : "ok   ", s.nom);
            if (rates)
                std::printf("         %d fois sur 12 ; %s\n", rates, pourquoi.c_str());
            echecs += rates != 0;
        }
        for (int i = 0; i < tirages; ++i)
            tirage(100000 + (uint32_t)(premier + i), b, false);
    }
    std::printf("  tirages : %d, sans constat : %d (%d ordres, %d coupures preparees, %d fois un central deplace)\n",
                b.tirages, b.reussis, b.ordres, b.coupures, b.aveugles);
    for (const auto &[k, v] : b.par_regle)
        std::printf("      constats %s : %d\n", k.c_str(), v);
    for (const auto &e : b.exemples)
        std::printf("      ex. %s\n", e.c_str());
    echecs += b.reussis != b.tirages;
    std::printf("%s\n", echecs ? "simulation : des attentes ne sont pas tenues" : "simulation : toutes les attentes tenues");
    return echecs ? 1 : 0;
}
