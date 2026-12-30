/**
 * L'automate d'appairage de l'écran (reseau.md §8.2 et §8.3).
 *
 * À l'allumage :
 *   1. il a une paire : il cherche sa Game Boy, et la rejoint si elle est là ;
 *   2. sinon, il rejoint le central ; toutes les 5 s, il cherche à nouveau sa
 *      Game Boy, sans quitter le central, et la rejoint dès qu'elle revient ;
 *   3. ni l'une ni l'autre : il recommence en 1.
 *
 * Aucune entrée-sortie réelle ici : la radio et la flash sont des interfaces que
 * le firmware branche sur le matériel, et que la simulation branche sur un faux
 * monde (test/simulation.cpp).
 *
 * Tout s'appelle depuis la même boucle, jamais depuis un rappel de lwIP ou une
 * interruption : tic() peut écrire en flash. Le mode d'emploi est dans README.md.
 */
#pragma once

#include "liaison.hpp"
#include "memoire_sure.hpp"
#include "pai1.h"

namespace appairage {

struct Paire {
    pai1_id console;        /* personne : pas de paire     */
    uint32_t dernier_ordre; /* le dernier appliqué ; 0 : aucun */
};

struct ParametresEcran {
    pai1_id moi{};
    const char *nom_central = "gb-central";
    const char *firmware = "";     /* 15 caractères ASCII au plus */
};

class Ecran {
public:
    static constexpr uint32_t RECHERCHE_MS = 5000;  /* sur le central, entre deux recherches  */
    static constexpr uint32_t REFUS_MAX_MS = 30000; /* entre deux essais, si elle nous refuse */
    static constexpr uint32_t CYCLE_MS = 1000;      /* au plus un tour de 1 à 3 par seconde   */
    static constexpr uint32_t DEPART_MS = 50;       /* laisser partir la confirmation         */
    static constexpr uint32_t USAGE_FLASH = 0x31524150u; /* 'P','A','R','1' */

    Ecran(RadioES &r, FlashES &f, const ParametresEcran &p)
        : radio_(r), liaison_(r), memoire_(f, USAGE_FLASH), p_(p) {}

    /* La radio est prête. */
    void demarrer(uint32_t t) {
        paire_ = Paire{};
        memoire_.charger(paire_);
        t_debut_ = t;
        commencer(t);
    }

    /* À chaque tour de boucle, 10 fois par seconde au moins. */
    void tic(uint32_t t) {
        suivre(t, liaison_.tic(t));
        if (a_ordre_) {
            a_ordre_ = false;
            obeir(t, ordre_);
        }
        if (bascule_ && t - t_bascule_ >= DEPART_MS) {
            bascule_ = false;
            commencer(t);
        }
        if (etape_ == Etape::ATTENTE && t - t_cycle_ >= CYCLE_MS)
            commencer(t);
        if (sur_un_reseau())
            entretenir(t);
    }

    /* Un paquet reçu sur PAI1_PORT, valide ou non. */
    void sur_message(uint32_t t, Adresse source, const uint8_t *d, size_t n) {
        if (!sur_un_reseau() || !pai1_valide(d, n))
            return;
        pai1_entete e;
        std::memcpy(&e, d, sizeof(e));
        if (!pai1_meme(e.destinataire, p_.moi))
            return;
        if (e.type == PAI1_ORDRE) {
            t_signe_ = t;
            const auto o = pai1_lire<pai1_ordre>(d);
            /* La flash attend tic() ; de deux ordres, le plus récent. */
            if (!a_ordre_ || o.numero >= ordre_.numero)
                ordre_ = o;
            a_ordre_ = true;
        } else if (e.type == PAI1_ACCUEIL) {
            const bool joint = pai1_lire<pai1_accueil>(d).drapeaux & PAI1_CENTRAL_JOINT;
            accueillir(t, source, e.emetteur, joint);
        }
    }

    /* Chaque réseau entendu pendant un balayage. */
    void sur_reseau_vu(const char *nom, size_t lg, const Bssid &b, uint8_t canal, int16_t rssi) {
        liaison_.reseau_vu(nom, lg, b, canal, rssi);
    }

    /* Une image complète est arrivée ; `n` ont manqué. */
    void sur_image(uint32_t t) {
        if (etape_ != Etape::SUR_CONSOLE)
            return;
        t_signe_ = t;
        ++recues_;
    }
    void sur_pertes(uint32_t n) { perdues_ += n; }

    const Paire &paire() const { return paire_; }
    bool appaire() const { return !pai1_personne(paire_.console); }
    /* PAI1_SANS_PAIRE, PAI1_CHERCHE ou PAI1_LIE. « Lié » veut dire que la Game
     * Boy a répondu, avec la bonne identité. */
    uint8_t phase() const {
        if (!appaire())
            return PAI1_SANS_PAIRE;
        return etape_ == Etape::SUR_CONSOLE && confirmee_ && !bascule_ ? PAI1_LIE : PAI1_CHERCHE;
    }
    bool sur_central() const { return etape_ == Etape::SUR_CENTRAL; }
    bool central_joint() const { return sur_un_reseau() && central_joint_; }

private:
    enum class Etape : uint8_t {
        ATTENTE,      /* entre deux tours                    */
        RECHERCHE,    /* étape 1 : où est ma Game Boy ?       */
        VERS_CONSOLE, /* association demandée                 */
        SUR_CONSOLE,
        VERS_CENTRAL, /* étape 2                              */
        SUR_CENTRAL,
    };

    bool sur_un_reseau() const {
        return (etape_ == Etape::SUR_CONSOLE || etape_ == Etape::SUR_CENTRAL) && liaison_.reliee();
    }

    /* ---- Où aller ------------------------------------------------------- */

    void commencer(uint32_t t) {
        t_cycle_ = t;
        if (!appaire())
            return aller_au_central();
        etape_ = Etape::RECHERCHE;
        liaison_.liberer();
        chercher_ma_console(t);
    }
    void recommencer(uint32_t t) {
        if (t - t_cycle_ >= CYCLE_MS)
            return commencer(t);
        etape_ = Etape::ATTENTE;
        liaison_.liberer();
    }
    void chercher_ma_console(uint32_t t) {
        char nom[PAI1_NOM_MAX];
        pai1_nom_reseau(nom, PAI1_IMAGE, paire_.console);
        t_recherche_ = t;
        liaison_.chercher(nom, 0, a_ecartee_ ? &ecartee_ : nullptr);
    }
    void aller_a_ma_console() {
        const Liaison::Vu &v = liaison_.vu();
        Cible c;
        c.reseau = Reseau::IMAGE;
        char nom[PAI1_NOM_MAX];
        pai1_nom_reseau(nom, PAI1_IMAGE, paire_.console);
        nommer(c, nom);
        c.par_adresse = true;
        c.bssid = visee_ = v.bssid;
        c.canal = v.canal;
        etape_ = Etape::VERS_CONSOLE;
        liaison_.viser(c);
    }
    void aller_au_central() {
        Cible c;
        nommer(c, p_.nom_central);
        etape_ = Etape::VERS_CENTRAL;
        liaison_.viser(c);
    }
    /* Elle est là mais ne veut pas de nous : pleine, sans doute. On attend sur
     * le central, et on réessaie de moins en moins souvent, pour ne pas
     * disparaître du panneau toutes les 5 s. */
    void refuser(uint32_t t) {
        if (refus_ < 8)
            ++refus_;
        t_refus_ = t;
        aller_au_central();
    }
    bool essai_permis(uint32_t t) const {
        if (!refus_)
            return true;
        const uint32_t d = RECHERCHE_MS << (refus_ - 1);
        return t - t_refus_ >= (d < REFUS_MAX_MS ? d : REFUS_MAX_MS);
    }

    void suivre(uint32_t t, Liaison::Fait f) {
        switch (f) {
        case Liaison::Fait::RIEN:
            break;
        case Liaison::Fait::RELIE:
            etape_ = etape_ == Etape::VERS_CONSOLE ? Etape::SUR_CONSOLE : Etape::SUR_CENTRAL;
            voisin_ = DIFFUSION;
            confirmee_ = central_joint_ = false;
            mauvaises_ = 0;
            t_signe_ = t_recherche_ = t;
            t_presence_ = t - PAI1_PRESENCE_MS; /* se présenter aussitôt */
            t_etat_ = t - PAI1_ETAT_MS;
            recues_ = perdues_ = 0;
            break;
        case Liaison::Fait::ECHEC:
            if (etape_ == Etape::VERS_CONSOLE)
                refuser(t);
            else
                recommencer(t);
            break;
        case Liaison::Fait::PERDU:
            perdre(t);
            break;
        case Liaison::Fait::RECHERCHE_FINIE:
            absences_ = liaison_.vu().trouve ? 0 : absences_ + (absences_ < 2);
            if (!liaison_.vu().trouve) {
                if (absences_ >= 2) /* un balayage peut manquer un réseau présent */
                    refus_ = 0;     /* à son retour, elle aura peut-être de la place */
                if (etape_ == Etape::RECHERCHE)
                    aller_au_central();
            } else if (etape_ == Etape::RECHERCHE || essai_permis(t)) {
                aller_a_ma_console();
            }
            break;
        }
    }
    void perdre(uint32_t t) {
        if (etape_ == Etape::SUR_CONSOLE && !confirmee_)
            refuser(t); /* associés, mais elle ne nous a jamais répondu */
        else
            recommencer(t);
    }

    /* ---- Parler ----------------------------------------------------------- */

    void envoyer(uint8_t type, const void *charge) {
        uint8_t d[PAI1_TAILLE_MAX];
        const size_t n = pai1_ecrire(d, type, p_.moi, pai1_id{}, charge);
        radio_.envoyer(voisin_, d, n);
    }
    void dire_etat(uint32_t t) {
        t_etat_ = t;
        pai1_etat s{};
        s.console = paire_.console;
        s.dernier_ordre = paire_.dernier_ordre;
        s.duree_s = (t - t_debut_) / 1000;
        s.phase = phase();
        s.rssi = radio_.rssi();
        s.cadence = (uint16_t)(recues_ < 0xFFFF ? recues_ : 0xFFFF);
        s.pertes = (uint16_t)(perdues_ < 0xFFFF ? perdues_ : 0xFFFF);
        recues_ = perdues_ = 0;
        envoyer(PAI1_ETAT, &s);
    }

    void entretenir(uint32_t t) {
        /* Ni réponse ni image : le lien est mort, quoi qu'en dise le pilote. */
        if (t - t_signe_ >= PAI1_PERDU_MS)
            return perdre(t);
        if (voisin_ != DIFFUSION && t - t_accueil_ >= PAI1_PERDU_MS)
            voisin_ = DIFFUSION; /* il a peut-être changé d'adresse */
        /* Pendant un balayage, la réponse se perdrait : on attend sa fin. */
        if (liaison_.cherche())
            return;
        if (t - t_presence_ >= PAI1_PRESENCE_MS) {
            t_presence_ = t;
            pai1_presence s{PAI1_IMAGE, PAI1_PERIPHERIQUE, 0, 0, {}};
            remplir_firmware(s.firmware, p_.firmware);
            envoyer(PAI1_PRESENCE, &s);
        }
        if (t - t_etat_ >= PAI1_ETAT_MS)
            dire_etat(t);
        if (etape_ == Etape::SUR_CENTRAL && appaire() && t - t_recherche_ >= RECHERCHE_MS)
            chercher_ma_console(t);
    }

    void accueillir(uint32_t t, Adresse source, const pai1_id &de, bool joint) {
        if (etape_ == Etape::SUR_CENTRAL) {
            if (!joint)
                return; /* ce n'est pas le central */
        } else if (!pai1_meme(de, paire_.console)) {
            /* Même nom de réseau, autre Game Boy (§8.6). Deux fois de suite, au
             * cas où la première serait un reste du réseau précédent. */
            if (!bascule_ && ++mauvaises_ >= 2) {
                a_ecartee_ = true;
                ecartee_ = visee_;
                aller_au_central();
            }
            return;
        } else {
            confirmee_ = true;
            refus_ = 0;
        }
        mauvaises_ = 0;
        central_joint_ = joint;
        voisin_ = source;
        t_signe_ = t_accueil_ = t;
    }

    /* ---- Obéir ------------------------------------------------------------- */

    void obeir(uint32_t t, const pai1_ordre &o) {
        pai1_confirmation c{};
        c.numero = o.numero;
        bool change = false;
        if (o.numero > paire_.dernier_ordre) {
            const Paire nouvelle{o.console, o.numero};
            if (memoire_.ecrire(nouvelle)) {
                change = !pai1_meme(paire_.console, nouvelle.console);
                paire_ = nouvelle;
                c.resultat = PAI1_APPLIQUE;
            } else {
                c.resultat = PAI1_ECHEC;
            }
        } else if (o.numero == paire_.dernier_ordre && pai1_meme(o.console, paire_.console)) {
            c.resultat = PAI1_APPLIQUE;
        } else {
            c.resultat = PAI1_PERIME;
        }
        c.console = paire_.console;
        if (change) {
            refus_ = 0;
            a_ecartee_ = false;
            liaison_.abandonner_recherche();
            if (etape_ == Etape::SUR_CENTRAL) {
                t_recherche_ = t - RECHERCHE_MS; /* la chercher sans attendre */
            } else {
                bascule_ = true;
                t_bascule_ = t;
            }
        }
        if (sur_un_reseau()) {
            envoyer(PAI1_CONFIRMATION, &c);
            if (change)
                dire_etat(t); /* vaut confirmation, si la première se perd */
        }
    }

    RadioES &radio_;
    Liaison liaison_;
    MemoireSure<Paire> memoire_;
    ParametresEcran p_;
    Paire paire_{};
    pai1_ordre ordre_{};
    Bssid visee_{}, ecartee_{};
    Adresse voisin_ = DIFFUSION; /* qui répond sur ce réseau */
    uint32_t t_debut_ = 0, t_cycle_ = 0, t_signe_ = 0, t_accueil_ = 0, t_presence_ = 0, t_etat_ = 0;
    uint32_t t_recherche_ = 0, t_refus_ = 0, t_bascule_ = 0;
    uint32_t recues_ = 0, perdues_ = 0;
    Etape etape_ = Etape::ATTENTE;
    uint8_t refus_ = 0, mauvaises_ = 0, absences_ = 0;
    bool a_ordre_ = false, bascule_ = false, confirmee_ = false, central_joint_ = false;
    bool a_ecartee_ = false;
};

} // namespace appairage
