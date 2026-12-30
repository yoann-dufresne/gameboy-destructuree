#include "station.hpp"

#include <cstdio>
#include <cstring>

#include "pico/cyw43_arch.h"
#include "lwip/dhcp.h"
#include "lwip/etharp.h"
#include "lwip/netif.h"
#include "pico/stdlib.h"

namespace station {
namespace {

using association::Action;
using association::Lien;

association::Suivi suivi(5000);
Cible cible{};
bool a_cible = false, associe = false;
int itin = -1;
Comptes cpt{};

netif *interface() { return &cyw43_state.netif[CYW43_ITF_STA]; }

int etat_pilote() {
    cyw43_arch_lwip_begin();
    const int e = cyw43_tcpip_link_status(&cyw43_state, CYW43_ITF_STA);
    cyw43_arch_lwip_end();
    return e;
}

/* Une variable de la puce, comme le fait le pilote : son nom, puis 32 bits. */
void ecrire_itinerance(bool active) {
    static const char nom[] = "roam_off";
    uint8_t b[sizeof(nom) + 4];
    std::memcpy(b, nom, sizeof(nom));
    const uint32_t v = active ? 0 : 1;
    std::memcpy(b + sizeof(nom), &v, 4);
    cyw43_ioctl(&cyw43_state, CYW43_IOCTL_SET_VAR, sizeof(b), b, CYW43_ITF_STA);
    /* Le pilote ne rend pas les refus de la puce : on relit. */
    std::memcpy(b, nom, sizeof(nom));
    std::memset(b + sizeof(nom), 0xFF, 4);
    uint32_t lu = ~0u;
    if (cyw43_ioctl(&cyw43_state, CYW43_IOCTL_GET_VAR, sizeof(b), b, CYW43_ITF_STA) == 0)
        std::memcpy(&lu, b, 4);
    itin = lu == 0 ? 1 : lu == 1 ? 0 : -1;
}

void quitter() {
    netif *n = interface();
    cyw43_arch_lwip_begin();
    dhcp_release_and_stop(n);
    cyw43_wifi_leave(&cyw43_state, CYW43_ITF_STA);
    /* ⚠️ lwIP garde ses adresses radio quand le lien tombe. Deux Game Boy sont
     * toutes deux en 192.168.4.1 : sans ceci, l'écran continuerait d'écrire à
     * l'ancienne. */
    etharp_cleanup_netif(n);
    cyw43_arch_lwip_end();
}

void rejoindre() {
    netif *n = interface();
    cyw43_arch_lwip_begin();
    dhcp_start(n); /* attend le lien pour demander une adresse */
    const int r = cyw43_wifi_join(
        &cyw43_state, std::strlen(cible.ssid), reinterpret_cast<const uint8_t *>(cible.ssid),
        std::strlen(cible.mot_de_passe), reinterpret_cast<const uint8_t *>(cible.mot_de_passe),
        CYW43_AUTH_WPA2_AES_PSK, cible.par_adresse ? cible.bssid : nullptr,
        cible.par_adresse ? cible.canal : CYW43_CHANNEL_NONE);
    cyw43_arch_lwip_end();
    cpt.essais++;
    if (r)
        printf("\n  demande d'association refusee par le pilote (%d)\n", r);
}

} // namespace

void demarrer(uint32_t periode_ms, bool itinerance) {
    suivi = association::Suivi(periode_ms);
    cyw43_arch_enable_sta_mode();
    cyw43_wifi_pm(&cyw43_state, CYW43_NONE_PM);
    ecrire_itinerance(itinerance);
}

void viser(const Cible &c) {
    cible = c;
    a_cible = true;
    suivi.changer();
}

void relancer() { suivi.changer(); }

Lien lien() {
    switch (etat_pilote()) {
    case CYW43_LINK_UP:   return Lien::PRET;
    case CYW43_LINK_NOIP: return Lien::SANS_IP;
    case CYW43_LINK_JOIN: return Lien::EN_COURS;
    default:              return Lien::HORS;
    }
}

void entretenir() {
    if (!a_cible)
        return;
    const Lien l = lien();
    if ((l == Lien::PRET) != associe) {
        associe = !associe;
        (associe ? cpt.reussites : cpt.pertes)++;
    }
    const Action a = suivi.suivre(to_ms_since_boot(get_absolute_time()), l);
    if (a == Action::RIEN)
        return;
    const uint32_t t0 = time_us_32();
    if (a == Action::QUITTER)
        quitter();
    else
        rejoindre();
    const uint32_t dt = time_us_32() - t0;
    if (dt > cpt.bloque_max_us)
        cpt.bloque_max_us = dt;
}

bool pret() { return associe; }

const char *etat() {
    switch (etat_pilote()) {
    case CYW43_LINK_UP:      return "UP";
    case CYW43_LINK_NOIP:    return "NOIP";
    case CYW43_LINK_JOIN:    return "JOIN";
    case CYW43_LINK_FAIL:    return "FAIL";
    case CYW43_LINK_NONET:   return "NONET";
    case CYW43_LINK_BADAUTH: return "BADAUTH";
    default:                 return "DOWN";
    }
}

ip4_addr_t ip() {
    cyw43_arch_lwip_begin();
    const ip4_addr_t a = *netif_ip4_addr(interface());
    cyw43_arch_lwip_end();
    return a;
}

int8_t rssi() {
    int32_t r = 0;
    return associe && cyw43_wifi_get_rssi(&cyw43_state, &r) == 0 ? (int8_t)r : (int8_t)0;
}

int itinerance() { return itin; }
Comptes comptes() { return cpt; }
void zero() { cpt = Comptes{}; }

int canal(int itf) {
    uint32_t c = 0;
    uint8_t b[4] = {};
    if (cyw43_ioctl(&cyw43_state, CYW43_IOCTL_GET_CHANNEL, sizeof(b), b, (uint32_t)itf) == 0)
        std::memcpy(&c, b, 4);
    return c <= 14 ? (int)c : 0;
}

bool diffuser(udp_pcb *pcb, uint16_t port, const void *d, uint16_t n) {
    pbuf *p = pbuf_alloc(PBUF_TRANSPORT, n, PBUF_RAM);
    if (p == nullptr)
        return false;
    std::memcpy(p->payload, d, n);
    const err_t r = udp_sendto_if(pcb, p, IP_ADDR_BROADCAST, port, interface());
    pbuf_free(p);
    return r == ERR_OK;
}

} // namespace station
