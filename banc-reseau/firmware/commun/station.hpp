/**
 * Banc R4 - rejoindre un réseau en DHCP, et en changer
 *
 * Sert à la fausse Game Boy, qui émet déjà le sien, et à l'écran qui passe
 * d'une Game Boy à l'autre. radio::client(), à adresse fixe et réseau unique,
 * reste celui de R1 et R2.
 */
#pragma once

#include <cstdint>

#include "association.hpp"
#include "lwip/ip_addr.h"
#include "lwip/udp.h"

namespace station {

struct Cible {
    char ssid[33];
    const char *mot_de_passe;
    /* Avec l'adresse radio et le canal, le pilote ne cherche que sur ce canal ;
     * sans eux, il les balaie tous. */
    bool par_adresse;
    uint8_t bssid[6];
    uint8_t canal;
};

struct Comptes {
    uint32_t essais;       /* demandes d'association                          */
    uint32_t reussites, pertes;
    uint32_t bloque_max_us;/* le plus long blocage du Pico par une demande ou
                            * un départ, depuis la remise à zéro              */
};

/* Active le mode station. La puce doit être initialisée. `periode_ms` : entre
 * deux demandes quand le réseau est introuvable. `itinerance` : laisser la
 * puce chercher d'elle-même un meilleur point d'accès. */
void demarrer(uint32_t periode_ms, bool itinerance);

void viser(const Cible &c); /* quitte le réseau en cours et cherche celui-ci  */
void relancer();            /* le lien est jugé mort : partir et redemander   */
void entretenir();          /* en boucle ; bloque le temps d'une demande      */

association::Lien lien();
bool pret();
const char *etat();
ip4_addr_t ip();
int8_t rssi();              /* interroge la puce ; 0 si inconnu */
int itinerance();           /* ce que la puce en dit : 0 non, 1 oui, -1 ne sait pas */
Comptes comptes();
void zero();

/* Le canal réel d'une interface (CYW43_ITF_STA ou CYW43_ITF_AP), lu dans la
 * puce ; 0 si elle ne répond pas. */
int canal(int interface);

/* Diffuse sur le réseau rejoint. Sous le verrou de lwIP. */
bool diffuser(udp_pcb *pcb, uint16_t port, const void *d, uint16_t n);

} // namespace station
