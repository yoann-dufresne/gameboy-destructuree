/**
 * Banc de coexistence - un faux écran qui change de Game Boy sur ordre (R4,
 * deuxième partie)
 *
 * Comme banc_faux_ecran, il compte les images complètes, les pertes et les
 * gels. En plus, il a une identité et une paire (reseau.md §8) : jamais
 * appairé, il attend sur le central ; un ORDRE lui donne sa Game Boy, il
 * l'écrit en flash, confirme, quitte l'ancienne et cherche la nouvelle. Il
 * chronomètre chaque étape, jusqu'à la première image complète.
 *
 * C'est un banc : la recherche de sa Game Boy y est plus simple que ce que
 * prévoit §8.2. S'il ne la trouve pas en ATTENTE_CONSOLE_MS, il va sur le
 * central, puis réessaie après ATTENTE_CENTRAL_MS.
 *
 * Une ligne `BNC role=ecran_paires ...` par seconde. Commandes : « oublier »,
 * « r », « s », « h ».
 */
#include <cstdio>
#include <cstring>

#include "pico/cyw43_arch.h"
#include "pico/stdlib.h"

#include "images.hpp"
#include "memoire.hpp"
#include "ordre.hpp"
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

#define PXL1_FLAG_SIGNAL 0x80 /* « je suis là » : voir faux_ecran.cpp */

namespace {

using association::Lien;

constexpr uint32_t PERIODE_RECHERCHE_MS = 1000;
constexpr uint32_t ATTENTE_CONSOLE_MS = 15000;
constexpr uint32_t ATTENTE_CENTRAL_MS = 20000;

pai1_id moi{};
ordre::Paire paire{};
udp_pcb *pcb_image = nullptr, *pcb_pai1 = nullptr;
bool vers_console = false; /* le réseau visé : sa Game Boy, ou le central */
uint32_t t_vise_ms = 0;

/* Écrits par les rappels de lwIP, lus sous son verrou. */
images::Suivi suivi;
uint32_t nb_accuses = 0;
bool ordre_en_attente = false;
pai1_ordre ordre_recu{};
bool voisin_connu = false; /* celui qui répond ACCUEIL sur ce réseau */
ip_addr_t voisin{};
uint32_t t_accueil_ms = 0, t_image_ms = 0;

uint32_t maintenant_ms() { return to_ms_since_boot(get_absolute_time()); }

/* ───────────────────────────────────────────────── le changement de paire */

struct Changement {
    bool en_cours = false;
    uint32_t t0 = 0;       /* réception de l'ordre, us                       */
    uint32_t t_derniere = 0; /* la dernière image de l'ancienne Game Boy, us */
    uint32_t essais = 0;   /* demandes d'association avant l'ordre           */
    uint32_t flash_us = 0, lien_us = 0, ip_us = 0;
};
Changement chg;
struct Bilan {
    uint32_t faits, abandons;
    uint32_t ordre, flash_ms, lien_ms, ip_ms, image_ms, noir_ms; /* le dernier */
};
Bilan bil{};

void viser(bool console) {
    station::Cible c{};
    if (console) {
        pai1_nom_reseau(c.ssid, PAI1_IMAGE, paire.console);
        c.mot_de_passe = BANC_MOT_DE_PASSE;
    } else {
        std::snprintf(c.ssid, sizeof(c.ssid), "%s", CENTRAL_SSID);
        c.mot_de_passe = CENTRAL_MOT_DE_PASSE;
    }
    if (!console && chg.en_cours) { /* la nouvelle Game Boy est introuvable */
        cyw43_arch_lwip_begin();
        chg.en_cours = false;
        bil.abandons++;
        cyw43_arch_lwip_end();
    }
    vers_console = console;
    t_vise_ms = maintenant_ms();
    printf("\n  je cherche « %s »\n", c.ssid);
    station::viser(c);
}

/* ─────────────────────────────────────────────────────────────── l'image */

void sur_image(void *, udp_pcb *, pbuf *p, const ip_addr_t *source, u16_t port) {
    if (p == nullptr)
        return;
    pxl1_entete e;
    /* Tant que l'ancien réseau n'est pas quitté, ses images ne comptent plus. */
    const bool ancienne = chg.en_cours && !chg.ip_us;
    if (!ancienne && p->tot_len >= PXL1_ENTETE &&
        pbuf_copy_partial(p, &e, PXL1_ENTETE, 0) == PXL1_ENTETE && e.magic == PXL1_MAGIC &&
        e.type == PXL1_TYPE_FRAME) {
        t_image_ms = maintenant_ms();
        if (suivi.tranche(e.frame_id, e.offset, p->tot_len - PXL1_ENTETE,
                          e.flags & PXL1_FLAG_DERNIERE, time_us_32())) {
            pxl1_entete a{};
            a.magic = PXL1_MAGIC;
            a.type = PXL1_TYPE_PING;
            a.frame_id = e.frame_id;
            if (radio::envoyer(pcb_image, *source, port, &a, PXL1_ENTETE, nullptr, 0,
                               PXL1_ENTETE))
                nb_accuses++;
        }
    }
    pbuf_free(p);
}

/* Le sniffer découvre un écran par ce signal, ou par son bail. */
void signaler() {
    ip_addr_t gb;
    radio::adresse(gb, banc::RESEAUX[BANC_IMAGE].octet3, banc::OCTET_POINT_ACCES);
    pxl1_entete e{};
    e.magic = PXL1_MAGIC;
    e.type = PXL1_TYPE_PING;
    e.flags = PXL1_FLAG_SIGNAL;
    radio::envoyer(pcb_image, gb, PXL1_PORT, &e, PXL1_ENTETE, nullptr, 0, PXL1_ENTETE);
}

/* ─────────────────────────────────────────────────────────── les messages */

void sur_pai1(void *, udp_pcb *, pbuf *p, const ip_addr_t *source, u16_t) {
    uint8_t d[PAI1_TAILLE_MAX];
    if (pai1_radio::lire(p, d)) {
        const pai1_entete e = pai1_radio::entete(d);
        if (pai1_meme(e.destinataire, moi)) {
            if (e.type == PAI1_ACCUEIL) {
                ip_addr_copy(voisin, *source);
                voisin_connu = true;
                t_accueil_ms = maintenant_ms();
            } else if (e.type == PAI1_ORDRE && !ordre_en_attente) {
                /* La flash ne s'écrit pas depuis un rappel : la boucle s'en charge. */
                ordre_recu = pai1_lire<pai1_ordre>(d);
                ordre_en_attente = true;
            }
        }
    }
    if (p != nullptr)
        pbuf_free(p);
}

void envoyer(uint8_t type, const void *charge) {
    uint8_t d[PAI1_TAILLE_MAX];
    const uint16_t n = (uint16_t)pai1_ecrire(d, type, moi, pai1_id{}, charge);
    cyw43_arch_lwip_begin();
    if (voisin_connu && maintenant_ms() - t_accueil_ms < PAI1_PERDU_MS)
        radio::envoyer(pcb_pai1, voisin, PAI1_PORT, d, n, nullptr, 0, n);
    else
        station::diffuser(pcb_pai1, PAI1_PORT, d, n);
    cyw43_arch_lwip_end();
}

void dire_presence() {
    const pai1_presence c{PAI1_IMAGE, PAI1_PERIPHERIQUE, 0, 0, "banc R4"};
    envoyer(PAI1_PRESENCE, &c);
}

void dire_etat(uint16_t cadence, uint16_t pertes) {
    pai1_etat c{};
    c.console = paire.console;
    c.dernier_ordre = paire.dernier_ordre;
    c.duree_s = maintenant_ms() / 1000;
    c.phase = pai1_personne(paire.console)          ? PAI1_SANS_PAIRE
              : vers_console && station::pret()     ? PAI1_LIE
                                                    : PAI1_CHERCHE;
    c.rssi = station::rssi();
    c.cadence = cadence;
    c.pertes = pertes;
    envoyer(PAI1_ETAT, &c);
}

void servir_ordre() {
    cyw43_arch_lwip_begin();
    const bool a_faire = ordre_en_attente;
    const pai1_ordre o = ordre_recu;
    cyw43_arch_lwip_end();
    if (!a_faire)
        return;

    pai1_confirmation c{};
    c.numero = o.numero;
    const ordre::Suite s = ordre::decider(paire, o);
    bool changer = false;
    if (s == ordre::Suite::PERIME) {
        c.resultat = PAI1_PERIME;
    } else if (s == ordre::Suite::REPETER) {
        c.resultat = PAI1_APPLIQUE;
    } else {
        const uint32_t t0 = time_us_32();
        const ordre::Paire nouvelle{o.console, o.numero};
        if (memoire::ecrire(memoire::PAIRE, &nouvelle, sizeof(nouvelle))) {
            c.resultat = PAI1_APPLIQUE;
            changer = !pai1_meme(paire.console, nouvelle.console);
            paire = nouvelle;
            if (changer) {
                cyw43_arch_lwip_begin();
                if (chg.en_cours)
                    bil.abandons++;
                chg = Changement{};
                chg.en_cours = !pai1_personne(paire.console);
                chg.t0 = t0;
                chg.t_derniere = suivi.vue ? suivi.t_complete : t0;
                chg.essais = station::comptes().essais;
                chg.flash_us = time_us_32() - t0;
                suivi.reprendre();
                cyw43_arch_lwip_end();
            }
        } else {
            c.resultat = PAI1_ECHEC;
        }
    }
    c.console = paire.console;
    envoyer(PAI1_CONFIRMATION, &c);
    cyw43_arch_lwip_begin();
    ordre_en_attente = false;
    cyw43_arch_lwip_end();
    printf("\n  ordre %lu : %s\n", (unsigned long)o.numero,
           c.resultat == PAI1_APPLIQUE ? "applique" : c.resultat == PAI1_PERIME ? "perime"
                                                                               : "ECHEC en flash");
    if (changer) {
        sleep_ms(20); /* laisser partir la confirmation avant de quitter le réseau */
        viser(!pai1_personne(paire.console));
    }
}

/* Chronomètre les étapes du changement en cours. */
void suivre_changement() {
    cyw43_arch_lwip_begin();
    if (chg.en_cours) {
        const uint32_t t = time_us_32();
        const Lien l = station::lien();
        /* Avant la nouvelle demande, le lien vu est encore l'ancien. */
        const bool parti = station::comptes().essais != chg.essais;
        if (parti && !chg.lien_us && (l == Lien::SANS_IP || l == Lien::PRET))
            chg.lien_us = t - chg.t0;
        if (parti && !chg.ip_us && l == Lien::PRET)
            chg.ip_us = t - chg.t0;
        if (chg.ip_us && suivi.vue) {
            bil.faits++;
            bil.ordre = paire.dernier_ordre;
            bil.flash_ms = chg.flash_us / 1000;
            bil.lien_ms = chg.lien_us / 1000;
            bil.ip_ms = chg.ip_us / 1000;
            bil.image_ms = (suivi.t_complete - chg.t0) / 1000;
            bil.noir_ms = (suivi.t_complete - chg.t_derniere) / 1000;
            chg.en_cours = false;
        }
    }
    cyw43_arch_lwip_end();
}

/* Où chercher, quand le réseau visé ne vient pas ou ne répond plus. */
void surveiller() {
    static bool avant = false;
    static uint32_t t_presence = 0, t_signal = 0;
    const uint32_t t = maintenant_ms();
    const bool pret = station::pret();
    if (pret != avant) {
        avant = pret;
        cyw43_arch_lwip_begin();
        voisin_connu = false;
        t_accueil_ms = t_image_ms = t;
        if (!pret && !chg.en_cours)
            suivi.reprendre();
        cyw43_arch_lwip_end();
        t_presence = t - PAI1_PRESENCE_MS; /* se présenter aussitôt */
        t_signal = t - 1000;
        if (!pret)
            t_vise_ms = t;
        printf("\n  reseau %s\n", pret ? "rejoint" : "PERDU");
    }
    const bool appaire = !pai1_personne(paire.console);
    if (!pret) {
        if (vers_console && t - t_vise_ms > ATTENTE_CONSOLE_MS)
            viser(false);
        else if (!vers_console && appaire && t - t_vise_ms > ATTENTE_CENTRAL_MS)
            viser(true);
        return;
    }
    if (!vers_console && appaire && t - t_vise_ms > ATTENTE_CENTRAL_MS) {
        viser(true);
        return;
    }
    if (vers_console && t - t_signal >= 1000) {
        t_signal = t;
        cyw43_arch_lwip_begin();
        signaler();
        cyw43_arch_lwip_end();
    }
    if (t - t_presence >= PAI1_PRESENCE_MS) {
        t_presence = t;
        dire_presence();
    }
    /* Ni réponse ni image depuis 6 s : le lien est mort, quoi qu'en dise le pilote. */
    if (t - t_accueil_ms > PAI1_PERDU_MS && t - t_image_ms > PAI1_PERDU_MS) {
        cyw43_arch_lwip_begin();
        t_accueil_ms = t;
        cyw43_arch_lwip_end();
        printf("\n  plus rien depuis 6 s : nouvelle association\n");
        station::relancer();
    }
}

/* ─────────────────────────────────────────────────────────────── console */

void imprimer() {
    static char l[640];
    static uint32_t completes = 0, incompletes = 0;
    cyw43_arch_lwip_begin();
    const images::Comptes c = suivi.cpt;
    suivi.cpt.trou_max_us = suivi.cpt.ecart_max_us = 0;
    const bool en_cours = chg.en_cours;
    cyw43_arch_lwip_end();
    if (station::pret())
        dire_etat((uint16_t)(c.completes - completes), (uint16_t)(c.incompletes - incompletes));
    completes = c.completes;
    incompletes = c.incompletes;
    std::snprintf(
        l, sizeof(l),
        "BNC role=ecran_paires res=image t=%lu id=%s console=%s ordre=%lu vise=%s lien=%s "
        "rssi=%d completes=%lu incompletes=%lu doublons=%lu trous50=%lu gel_ms=%lu "
        "gel_max_ms=%lu acc=%lu changements=%lu abandons=%lu en_cours=%d chg_ordre=%lu "
        "chg_flash_ms=%lu chg_lien_ms=%lu chg_ip_ms=%lu chg_image_ms=%lu chg_noir_ms=%lu",
        (unsigned long)maintenant_ms(), pai1_radio::hexa(moi).t,
        pai1_radio::hexa(paire.console).t, (unsigned long)paire.dernier_ordre,
        vers_console ? "console" : "central", station::etat(), station::rssi(),
        (unsigned long)c.completes, (unsigned long)c.incompletes, (unsigned long)c.doublons,
        (unsigned long)c.trous50, (unsigned long)c.gel_total_ms, (unsigned long)c.gel_max_ms,
        (unsigned long)nb_accuses, (unsigned long)bil.faits, (unsigned long)bil.abandons,
        en_cours ? 1 : 0, (unsigned long)bil.ordre, (unsigned long)bil.flash_ms,
        (unsigned long)bil.lien_ms, (unsigned long)bil.ip_ms, (unsigned long)bil.image_ms,
        (unsigned long)bil.noir_ms);
    printf("%s\n", l);
}

void commandes() {
    char l[64];
    if (!outils::ligne(l, sizeof(l)))
        return;
    if (!std::strcmp(l, "oublier")) {
        /* Le numéro du dernier ordre reste : le central reprend au suivant. */
        paire.console = pai1_id{};
        printf("\n  paire %s\n", memoire::ecrire(memoire::PAIRE, &paire, sizeof(paire))
                                     ? "effacee" : "NON effacee (flash)");
        viser(false);
    } else if (!std::strcmp(l, "r")) {
        cyw43_arch_lwip_begin();
        suivi.zero();
        nb_accuses = 0;
        bil = Bilan{};
        cyw43_arch_lwip_end();
        printf("BNC role=ecran_paires res=image evenement=remise_a_zero\n");
    } else if (!std::strcmp(l, "s")) {
        imprimer();
    } else {
        printf("\n  faux ecran %s, paire %s\n"
               "  oublier = effacer la paire et attendre sur « %s »\n"
               "  r = remise a zero    s = etat    h = cette aide\n\n",
               pai1_radio::hexa(moi).t,
               pai1_personne(paire.console) ? "aucune" : pai1_radio::hexa(paire.console).t,
               CENTRAL_SSID);
    }
}

} // namespace

int main() {
    stdio_init_all();
    for (int i = 0; i < 30 && !stdio_usb_connected(); ++i)
        sleep_ms(100);

    moi = pai1_radio::mon_identite();
    memoire::lire(memoire::PAIRE, &paire, sizeof(paire));
    printf("\n=== Banc de coexistence - ecran a paires %s ===\n", pai1_radio::hexa(moi).t);
    printf("BNC role=ecran_paires res=image evenement=demarrage\n");

    if (cyw43_arch_init_with_country(WIFI_PAYS)) {
        printf("  la radio ne demarre pas : rien a mesurer\n");
        while (true)
            sleep_ms(1000);
    }
    station::demarrer(PERIODE_RECHERCHE_MS, false);
    pcb_image = radio::ouvrir(PXL1_PORT, sur_image);
    pcb_pai1 = radio::ouvrir(PAI1_PORT, sur_pai1);
    viser(!pai1_personne(paire.console));

    uint64_t t_ligne = time_us_64();
    while (true) {
        station::entretenir();
        suivre_changement();
        surveiller();
        servir_ordre();
        commandes();
        if (time_us_64() - t_ligne >= 1'000'000) {
            t_ligne += 1'000'000;
            imprimer();
        }
    }
}
