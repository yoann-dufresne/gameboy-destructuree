/**
 * Banc de coexistence - une fausse Game Boy, reliée au central (test R4)
 *
 * La question (reseau.md §8.5) : un Pico 2 W peut-il émettre l'image vers un
 * écran tout en restant relié au central, sans geler l'image ?
 *
 * Elle tient le rôle du sniffer, sans console : elle émet le réseau image, et
 * une copie de chaque tranche PXL1 par écran, à la taille et au rythme de R2
 * (cadence.hpp). En même temps, elle rejoint le central, lui envoie PRESENCE
 * et ETAT, et relaie les messages de ses écrans (PAI1, reseau.md §8.3).
 *
 * La recherche du central est réglable, pour comparer :
 *   central 0   jamais : la référence
 *   central 1   sur le seul canal du central, par son adresse radio
 *   central 2   en balayant tous les canaux
 *
 * Une ligne `BNC role=fausse_gb ...` par seconde sur la console USB, que
 * tools/banc.py lit. Les commandes : « h ».
 */
#include <cstdio>
#include <cstring>

#include "pico/cyw43_arch.h"
#include "hardware/watchdog.h"
#include "lwip/ip.h"
#include "pico/stdlib.h"

#include "cadence.hpp"
#include "memoire.hpp"
#include "outils.hpp"
#include "pai1_radio.hpp"
#include "pxl1.h"
#include "radio.hpp"
#include "reseaux.hpp"
#include "secrets.hpp"
#include "station.hpp"

#if !defined(CENTRAL_SSID) || !defined(CENTRAL_MOT_DE_PASSE)
#error "R4 : definir CENTRAL_SSID et CENTRAL_MOT_DE_PASSE dans secrets.h (voir secrets.h.example)"
#endif

#define PXL1_FLAG_SIGNAL 0x80 /* « je suis là » d'un écran : voir faux_ecran.cpp */

namespace {

using association::Lien;

constexpr const banc::Reseau &R = banc::RESEAUX[BANC_IMAGE];
constexpr uint32_t PERIODE_RECHERCHE_MS = 5000; /* entre deux recherches du central  */
constexpr uint32_t SILENCE_MS = 30000;          /* associé, mais le central ne répond
                                                 * plus : on se réassocie            */
/* Une tranche toutes les 3,8 ms : l'émettre doit prendre moins (R2). */
constexpr uint32_t BUDGET_US = 3805;

enum : uint8_t { SANS = 0, PAR_ADRESSE = 1, BALAYAGE = 2 };

struct Reglages {
    uint8_t canal;       /* celui de l'image                                  */
    uint8_t central;     /* SANS, PAR_ADRESSE, BALAYAGE                       */
    uint8_t nom_propre;  /* 0 : gb-image, comme R2 ; 1 : gb-image-1A2B (§4)   */
    uint8_t itinerance;  /* 1 : laisser la puce chercher un meilleur central  */
    uint8_t adresse_connue;
    uint8_t bssid[6];
    uint8_t canal_central;
};
Reglages reg{11, SANS, 0, 0, 0, {}, 0};

pai1_id moi{};
char nom_reseau[PAI1_NOM_MAX] = "gb-image";
udp_pcb *pcb_image = nullptr, *pcb_pai1 = nullptr;

uint32_t maintenant_ms() { return to_ms_since_boot(get_absolute_time()); }

/* ──────────────────────────────────────────────────────────── les écrans */

struct Ecran {
    bool actif;
    ip_addr_t ip;
    uint32_t vu_ms;
    pai1_id id; /* personne tant qu'il n'a pas dit PRESENCE */
};
Ecran ecrans[BANC_CLIENTS_MAX];

/* Celui qui vient de parler, ajouté s'il est nouveau et qu'il reste une place. */
Ecran *noter_ecran(const ip_addr_t *ip) {
    Ecran *libre = nullptr;
    for (auto &e : ecrans) {
        if (e.actif && ip_addr_cmp(&e.ip, ip)) {
            e.vu_ms = maintenant_ms();
            return &e;
        }
        if (!e.actif && libre == nullptr)
            libre = &e;
    }
    if (libre != nullptr) {
        *libre = Ecran{};
        libre->actif = true;
        ip_addr_copy(libre->ip, *ip);
        libre->vu_ms = maintenant_ms();
    }
    return libre;
}

int nb_ecrans() {
    int n = 0;
    for (const auto &e : ecrans)
        n += e.actif;
    return n;
}

/* ───────────────────────────────────────────────────────────── les comptes */

struct Comptes {
    uint32_t images, tranches, echecs, accuses, hors_budget;
    uint32_t emission_max_us, boucle_max_us; /* sur la dernière seconde */
    outils::Histo rtt;
    uint32_t presences, accueils, relayes_haut, relayes_bas;
};
Comptes cpt{};
cadence::Capture capture;
uint32_t t_emission_us[256];

/* ──────────────────────────────────────────────────────────────── l'image */

void sur_image(void *, udp_pcb *, pbuf *p, const ip_addr_t *source, u16_t) {
    if (p == nullptr)
        return;
    pxl1_entete e;
    if (p->tot_len >= PXL1_ENTETE && pbuf_copy_partial(p, &e, PXL1_ENTETE, 0) == PXL1_ENTETE &&
        e.magic == PXL1_MAGIC && e.type == PXL1_TYPE_PING &&
        ip_current_input_netif() == &cyw43_state.netif[CYW43_ITF_AP]) {
        noter_ecran(source);
        if (!(e.flags & PXL1_FLAG_SIGNAL)) {
            const uint32_t dt = time_us_32() - t_emission_us[e.frame_id & 0xFF];
            /* Le créneau se recycle toutes les 256 images : 4,3 s. */
            if (dt < 2'000'000u) {
                cpt.accuses++;
                cpt.rtt.noter(dt);
            }
        }
    }
    pbuf_free(p);
}

void emettre(const cadence::Tranche &tr) {
    const bool derniere = tr.rang == BANC_IMAGE_TRANCHES - 1;
    pxl1_entete e{};
    e.magic = PXL1_MAGIC;
    e.type = PXL1_TYPE_FRAME;
    e.frame_id = (uint16_t)tr.image;
    e.format = PXL1_FMT_IDX2;
    e.offset = (uint16_t)(tr.rang * PXL1_CHARGE_MAX);
    e.flags = derniere ? PXL1_FLAG_DERNIERE : 0;
    const uint16_t taille = derniere ? BANC_IMAGE_OCTETS_DERNIERE : BANC_IMAGE_OCTETS_TRANCHE;

    const uint32_t t0 = time_us_32();
    if (derniere)
        t_emission_us[e.frame_id & 0xFF] = t0;
    cyw43_arch_lwip_begin();
    for (const auto &ec : ecrans) {
        if (!ec.actif)
            continue;
        if (radio::envoyer(pcb_image, ec.ip, PXL1_PORT, &e, PXL1_ENTETE, nullptr, 0, taille))
            cpt.tranches++;
        else
            cpt.echecs++;
    }
    cyw43_arch_lwip_end();
    const uint32_t dt = time_us_32() - t0;
    if (dt > cpt.emission_max_us)
        cpt.emission_max_us = dt;
    if (dt > BUDGET_US)
        cpt.hors_budget++;
    if (derniere)
        cpt.images++;
}

/* ───────────────────────────────────────────────────────────── le central */

bool central_connu = false;
bool conflit = false; /* le réseau du central prend les adresses de l'image */
ip_addr_t central{};
uint32_t t_accueil_ms = 0; /* le dernier ACCUEIL, ou l'association */

bool central_joint() {
    return central_connu && maintenant_ms() - t_accueil_ms < PAI1_PERDU_MS;
}

/* Sous le verrou de lwIP. Diffuse tant que le central n'a pas répondu. */
bool vers_central(const uint8_t *d, uint16_t n) {
    return central_joint()
               ? radio::envoyer(pcb_pai1, central, PAI1_PORT, d, n, nullptr, 0, n)
               : station::diffuser(pcb_pai1, PAI1_PORT, d, n);
}

void du_central(uint8_t *d, uint16_t n, const ip_addr_t *source) {
    const pai1_entete e = pai1_radio::entete(d);
    if (e.type == PAI1_ACCUEIL && pai1_meme(e.destinataire, moi)) {
        ip_addr_copy(central, *source);
        central_connu = true;
        t_accueil_ms = maintenant_ms();
        cpt.accueils++;
    } else if (e.type == PAI1_ORDRE && pai1_relayer(d, moi)) {
        for (const auto &ec : ecrans)
            if (ec.actif && pai1_meme(ec.id, e.destinataire)) {
                radio::envoyer(pcb_pai1, ec.ip, PAI1_PORT, d, n, nullptr, 0, n);
                cpt.relayes_bas++;
            }
    }
    /* Le reste vient d'un autre appareil qui diffuse : pas pour nous. */
}

void d_un_ecran(uint8_t *d, uint16_t n, const ip_addr_t *source) {
    const pai1_entete e = pai1_radio::entete(d);
    if (e.type == PAI1_ACCUEIL || e.type == PAI1_ORDRE)
        return;
    Ecran *ec = noter_ecran(source);
    if (ec != nullptr)
        ec->id = e.emetteur;
    if (e.type == PAI1_PRESENCE) {
        const pai1_accueil a{(uint8_t)(central_joint() ? PAI1_CENTRAL_JOINT : 0), {}};
        uint8_t r[PAI1_TAILLE_MAX];
        const uint16_t m = (uint16_t)pai1_ecrire(r, PAI1_ACCUEIL, moi, e.emetteur, &a);
        radio::envoyer(pcb_pai1, *source, PAI1_PORT, r, m, nullptr, 0, m);
    }
    if (station::pret() && pai1_relayer(d, moi) && vers_central(d, n))
        cpt.relayes_haut++;
}

void sur_pai1(void *, udp_pcb *, pbuf *p, const ip_addr_t *source, u16_t) {
    uint8_t d[PAI1_TAILLE_MAX];
    const uint16_t n = pai1_radio::lire(p, d);
    if (n) {
        if (ip_current_input_netif() == &cyw43_state.netif[CYW43_ITF_AP])
            d_un_ecran(d, n, source);
        else
            du_central(d, n, source);
    }
    if (p != nullptr)
        pbuf_free(p);
}

void dire_presence() {
    pai1_presence c{PAI1_IMAGE, PAI1_CONSOLE, reg.canal, BANC_CLIENTS_MAX, "banc R4"};
    uint8_t d[PAI1_TAILLE_MAX];
    const uint16_t n = (uint16_t)pai1_ecrire(d, PAI1_PRESENCE, moi, pai1_id{}, &c);
    cyw43_arch_lwip_begin();
    if (vers_central(d, n))
        cpt.presences++;
    cyw43_arch_lwip_end();
}

void dire_etat(int8_t rssi, uint16_t cadence_image) {
    pai1_etat c{};
    c.duree_s = maintenant_ms() / 1000;
    c.phase = PAI1_EMET;
    c.relies = (uint8_t)nb_ecrans();
    c.rssi = rssi;
    c.cadence = cadence_image;
    uint8_t d[PAI1_TAILLE_MAX];
    const uint16_t n = (uint16_t)pai1_ecrire(d, PAI1_ETAT, moi, pai1_id{}, &c);
    cyw43_arch_lwip_begin();
    vers_central(d, n);
    cyw43_arch_lwip_end();
}

void viser_central() {
    station::Cible c{};
    std::snprintf(c.ssid, sizeof(c.ssid), "%s", CENTRAL_SSID);
    c.mot_de_passe = CENTRAL_MOT_DE_PASSE;
    c.par_adresse = reg.central == PAR_ADRESSE;
    std::memcpy(c.bssid, reg.bssid, 6);
    c.canal = reg.canal_central;
    station::viser(c);
}

void servir_central() {
    station::entretenir();
    static bool avant = false;
    static uint32_t t_presence = 0;
    const uint32_t t = maintenant_ms();
    if (station::pret() != avant) {
        avant = !avant;
        central_connu = false;
        t_accueil_ms = t;
        if (avant) {
            const ip4_addr_t a = station::ip();
            printf("\n  reseau du central rejoint, en %s\n", ip4addr_ntoa(&a));
            conflit = ip4_addr1(&a) == 192 && ip4_addr2(&a) == 168 && ip4_addr3(&a) == R.octet3;
            if (conflit)
                printf("  ATTENTION : c'est aussi le sous-reseau de l'image (reseau.md 8.4)\n");
            t_presence = t - PAI1_PRESENCE_MS;
        } else {
            printf("\n  reseau du central PERDU\n");
        }
    }
    if (!avant)
        return;
    if (t - t_presence >= PAI1_PRESENCE_MS) {
        t_presence = t;
        dire_presence();
    }
    if (t - t_accueil_ms > SILENCE_MS) {
        t_accueil_ms = t;
        printf("\n  le central ne repond plus : nouvelle association\n");
        station::relancer();
    }
}

/* ─────────────────────────────────────────────────────── chercher le central */

struct Trouve {
    int16_t rssi;
    uint8_t bssid[6], canal;
};
Trouve trouve{};

int sur_resultat(void *, const cyw43_ev_scan_result_t *r) {
    if (r != nullptr && r->ssid_len == std::strlen(CENTRAL_SSID) &&
        std::memcmp(r->ssid, CENTRAL_SSID, r->ssid_len) == 0 &&
        (!trouve.canal || r->rssi > trouve.rssi)) {
        trouve.rssi = r->rssi;
        trouve.canal = (uint8_t)(r->channel & 0xFF);
        std::memcpy(trouve.bssid, r->bssid, 6);
    }
    return 0;
}

[[noreturn]] void garder_et_redemarrer() {
    printf("\n  reglages %s, redemarrage\n",
           memoire::ecrire(memoire::R4, &reg, sizeof(reg)) ? "gardes" : "NON GARDES (flash)");
    sleep_ms(100);
    watchdog_reboot(0, 0, 10);
    while (true)
        tight_loop_contents();
}

/* Balaie tous les canaux : l'image gèle, c'est voulu, avant la mesure. */
void chercher() {
    if (reg.central == SANS)
        cyw43_arch_enable_sta_mode();
    trouve = Trouve{};
    cyw43_wifi_scan_options_t options{};
    if (cyw43_wifi_scan(&cyw43_state, &options, nullptr, sur_resultat)) {
        printf("BNC role=fausse_gb res=image evenement=central_introuvable\n");
        return;
    }
    const uint32_t t0 = maintenant_ms();
    while (cyw43_wifi_scan_active(&cyw43_state) && maintenant_ms() - t0 < 15000)
        sleep_ms(50);
    if (!trouve.canal) {
        printf("\n  « %s » introuvable en 2,4 GHz\n", CENTRAL_SSID);
        printf("BNC role=fausse_gb res=image evenement=central_introuvable\n");
        return;
    }
    std::memcpy(reg.bssid, trouve.bssid, 6);
    reg.canal_central = trouve.canal;
    reg.adresse_connue = 1;
    printf("BNC role=fausse_gb res=image evenement=central_trouve canal_central=%u rssi=%d "
           "bssid=%02X:%02X:%02X:%02X:%02X:%02X\n",
           trouve.canal, trouve.rssi, trouve.bssid[0], trouve.bssid[1], trouve.bssid[2],
           trouve.bssid[3], trouve.bssid[4], trouve.bssid[5]);
    garder_et_redemarrer();
}

/* ─────────────────────────────────────────────────────────────── console */

void imprimer() {
    static char l[1024];
    static uint32_t images_avant = 0;
    const bool relie = station::pret();
    const int8_t rssi = station::rssi();
    /* La puce n'a qu'une radio : si elle a changé de canal seule, ça se voit ici. */
    const int canal_ap = station::canal(CYW43_ITF_AP);
    const int canal_sta = relie ? station::canal(CYW43_ITF_STA) : 0;
    const station::Comptes s = station::comptes();

    cyw43_arch_lwip_begin();
    const Comptes c = cpt;
    cpt.emission_max_us = cpt.boucle_max_us = 0;
    const int n_ecrans = nb_ecrans();
    const bool joint = central_joint();
    cyw43_arch_lwip_end();
    if (relie)
        dire_etat(rssi, (uint16_t)(c.images - images_avant));
    images_avant = c.images;

    const size_t n = (size_t)std::snprintf(
        l, sizeof(l),
        "BNC role=fausse_gb res=image t=%lu id=%s nom=%s canal=%u canal_ap=%d sta=%d ecrans=%d "
        "images=%lu tranches=%lu echecs=%lu tranches_perdues=%lu hors_budget=%lu "
        "emission_max_us=%lu boucle_max_us=%lu acc=%lu central=%u canal_central=%u "
        "itinerance=%d lien=%s relie=%d joint=%d conflit=%d canal_sta=%d rssi=%d essais=%lu reussites=%lu "
        "pertes=%lu bloque_max_us=%lu presences=%lu accueils=%lu relayes_haut=%lu "
        "relayes_bas=%lu",
        (unsigned long)maintenant_ms(), pai1_radio::hexa(moi).t, nom_reseau, reg.canal, canal_ap,
        radio::stations(), n_ecrans, (unsigned long)c.images, (unsigned long)c.tranches,
        (unsigned long)c.echecs, (unsigned long)capture.perdues, (unsigned long)c.hors_budget,
        (unsigned long)c.emission_max_us, (unsigned long)c.boucle_max_us,
        (unsigned long)c.accuses, reg.central, reg.canal_central,
        reg.central == SANS ? 0 : station::itinerance(),
        reg.central == SANS ? "SANS" : station::etat(), relie ? 1 : 0, joint ? 1 : 0, conflit ? 1 : 0,
        canal_sta, rssi, (unsigned long)s.essais, (unsigned long)s.reussites, (unsigned long)s.pertes,
        (unsigned long)s.bloque_max_us, (unsigned long)c.presences, (unsigned long)c.accueils,
        (unsigned long)c.relayes_haut, (unsigned long)c.relayes_bas);
    outils::ecrire_histo(l + n, sizeof(l) - n, "rtt", c.rtt.n);
    printf("%s\n", l);
}

void expirer_ecrans() {
    cyw43_arch_lwip_begin();
    for (auto &e : ecrans)
        if (e.actif && maintenant_ms() - e.vu_ms > BANC_OUBLI_MS)
            e.actif = false;
    cyw43_arch_lwip_end();
}

void aide() {
    static const char *const modes[] = {"sans central", "par adresse et canal connus",
                                        "en balayant tous les canaux"};
    printf("\n  fausse Game Boy %s : reseau « %s », canal %u\n"
           "  central : %s ; adresse %s, canal %u\n"
           "  central 0|1|2    jamais / par adresse et canal / en balayant\n"
           "  chercher         trouve « %s », garde son adresse et son canal\n"
           "  canal N          canal de l'image, 1 a 13\n"
           "  nom 0|1          « gb-image » / « gb-image-XXXX » (deux Game Boy)\n"
           "  itinerance 0|1   la puce cherche seule un meilleur central : non / oui\n"
           "  (chaque reglage est garde en flash, puis la carte redemarre)\n"
           "  r = remise a zero    s = etat    h = cette aide\n\n",
           pai1_radio::hexa(moi).t, nom_reseau, reg.canal, modes[reg.central],
           reg.adresse_connue ? "connue" : "INCONNUE : taper « chercher »", reg.canal_central,
           CENTRAL_SSID);
}

void commandes() {
    char l[64];
    if (!outils::ligne(l, sizeof(l)))
        return;
    int v = 0;
    if (outils::commande(l, "canal", v) && v >= 1 && v <= 13) {
        reg.canal = (uint8_t)v;
        garder_et_redemarrer();
    } else if (outils::commande(l, "central", v) && v >= SANS && v <= BALAYAGE) {
        reg.central = (uint8_t)v;
        garder_et_redemarrer();
    } else if (outils::commande(l, "nom", v) && (v == 0 || v == 1)) {
        reg.nom_propre = (uint8_t)v;
        garder_et_redemarrer();
    } else if (outils::commande(l, "itinerance", v) && (v == 0 || v == 1)) {
        reg.itinerance = (uint8_t)v;
        garder_et_redemarrer();
    } else if (!std::strcmp(l, "chercher")) {
        chercher();
    } else if (!std::strcmp(l, "r")) {
        cyw43_arch_lwip_begin();
        cpt = Comptes{};
        capture.perdues = 0;
        cyw43_arch_lwip_end();
        station::zero();
        printf("BNC role=fausse_gb res=image evenement=remise_a_zero\n");
    } else if (!std::strcmp(l, "s")) {
        imprimer();
    } else {
        aide();
    }
}

} // namespace

int main() {
    stdio_init_all();
    for (int i = 0; i < 30 && !stdio_usb_connected(); ++i)
        sleep_ms(100);

    memoire::lire(memoire::R4, &reg, sizeof(reg));
    moi = pai1_radio::mon_identite();
    if (reg.nom_propre)
        pai1_nom_reseau(nom_reseau, PAI1_IMAGE, moi);
    printf("\n=== Banc de coexistence - fausse Game Boy %s ===\n", pai1_radio::hexa(moi).t);
    printf("BNC role=fausse_gb res=image evenement=demarrage canal=%u\n", reg.canal);

    /* Son réseau d'abord, le central ensuite (reseau.md §8.2). */
    if (!radio::point_acces(nom_reseau, BANC_MOT_DE_PASSE, reg.canal, R.octet3)) {
        printf("  la radio ne demarre pas : rien a mesurer\n");
        while (true)
            sleep_ms(1000);
    }
    /* Dans tous les cas, sans central compris : la référence ne doit différer
     * que par le central. */
    cyw43_wifi_pm(&cyw43_state, CYW43_NONE_PM);
    pcb_image = radio::ouvrir(PXL1_PORT, sur_image);
    pcb_pai1 = radio::ouvrir(PAI1_PORT, sur_pai1);

    const bool avec_central =
        reg.central == BALAYAGE || (reg.central == PAR_ADRESSE && reg.adresse_connue);
    if (avec_central) {
        station::demarrer(PERIODE_RECHERCHE_MS, reg.itinerance);
        viser_central();
    }
    aide();

    capture.demarrer(time_us_64());
    uint64_t t_ligne = time_us_64();
    uint32_t t_tour = time_us_32();
    while (true) {
        const uint32_t t = time_us_32();
        if (t - t_tour > cpt.boucle_max_us)
            cpt.boucle_max_us = t - t_tour;
        t_tour = t;

        cadence::Tranche tr;
        while (capture.suivante(time_us_64(), tr))
            emettre(tr);
        if (avec_central)
            servir_central();
        radio::entretenir();
        commandes();
        if (time_us_64() - t_ligne >= 1'000'000) {
            t_ligne += 1'000'000;
            expirer_ecrans();
            imprimer();
        }
    }
}
