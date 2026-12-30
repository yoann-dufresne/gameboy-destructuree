/**
 * L'automate d'appairage de la Game Boy : du Pico qui émet le réseau image
 * (reseau.md §8.2, §8.3 et §8.5).
 *
 * Il ne décide d'aucune paire. Il tient la liste des écrans qui l'ont rejoint,
 * leur répond, et relaie leurs messages vers le central et les ordres vers eux,
 * une seule fois. Il cherche le central, sous une règle : tant qu'un écran est
 * relié, jamais de balayage, seulement l'adresse radio et le canal connus.
 *
 * Mêmes conventions que ecran.hpp : pas d'entrée-sortie réelle, et tout
 * s'appelle depuis la même boucle.
 */
#pragma once

#include "liaison.hpp"
#include "memoire_sure.hpp"
#include "pai1.h"

namespace appairage {

struct RadioGameBoyES : RadioES {
    /* Vers un écran, sur le réseau que la carte émet, port PAI1_PORT. */
    virtual void envoyer_ecran(Adresse a, const uint8_t *d, size_t n) = 0;
};

/* L'adresse du central, gardée en flash. */
struct CentralConnu {
    Bssid bssid;
    uint8_t canal; /* 0 : inconnu */
    uint8_t reserve;
};

struct ParametresGameBoy {
    pai1_id moi{};
    uint8_t canal = 11;            /* celui de l'image */
    const char *nom_central = "gb-central";
    const char *firmware = "";     /* 15 caractères ASCII au plus */
};

struct EcranRelie {
    bool actif = false;
    Adresse adresse = 0;
    pai1_id id{};                  /* personne tant qu'il n'a rien dit en PAI1 */
    uint32_t vu = 0;
};

class GameBoy {
public:
    static constexpr int PLACES = 4;                 /* reseau.md §2.3 */
    static constexpr uint32_t OUBLI_MS = 2000;       /* idem           */
    /* Un écran dont nous n'entendons plus rien reçoit encore ses images pendant
     * OUBLI_MS, puis se croit relié PAI1_PERDU_MS : d'ici là, pas de balayage. */
    static constexpr uint32_t PRUDENCE_MS = OUBLI_MS + PAI1_PERDU_MS;
    static constexpr uint32_t ESSAI_MS = 5000;       /* entre deux demandes par adresse  */
    static constexpr uint32_t BALAYAGE_MS = 5000;    /* entre deux balayages, puis deux  */
    static constexpr uint32_t BALAYAGE_MAX_MS = 30000; /* fois plus, jusqu'à ceci        */
    static constexpr uint32_t SILENCE_MAX_MS = 30000; /* réseau là, central muet         */
    static constexpr uint32_t USAGE_FLASH = 0x314E4543u; /* 'C','E','N','1' */

    GameBoy(RadioGameBoyES &r, FlashES &f, const ParametresGameBoy &p)
        : radio_(r), liaison_(r), memoire_(f, USAGE_FLASH), p_(p) {}

    /* Le réseau image est émis ; le central vient ensuite (§8.2). */
    void demarrer(uint32_t t) {
        central_ = CentralConnu{};
        memoire_.charger(central_);
        if (central_.canal != p_.canal)
            central_ = CentralConnu{}; /* l'image a changé de canal depuis */
        t_debut_ = t;
        t_essai_ = t - ESSAI_MS; /* aussitôt */
    }

    /* À chaque tour de boucle, 10 fois par seconde au moins. */
    void tic(uint32_t t) {
        for (auto &e : ecrans_)
            if (e.actif && t - e.vu >= OUBLI_MS)
                e = EcranRelie{};
        if (recent_ && t - t_ecran_ >= PRUDENCE_MS)
            recent_ = false;

        /* Un écran a pu arriver entre la décision de balayer et le balayage. */
        if (liaison_.recherche_en_attente() && !balayage_permis()) {
            liaison_.abandonner_recherche();
            occupe_ = false;
        }
        suivre(t, liaison_.tic(t));
        if (!occupe_)
            chercher_le_central(t);
        else if (liaison_.reliee())
            entretenir(t);

        if (a_garder_ && balayage_permis()) { /* écrire en flash gèle la carte aussi */
            a_garder_ = false;
            memoire_.ecrire(central_); /* un échec ne coûte qu'un balayage au démarrage */
        }
    }

    /* Un paquet reçu sur PAI1_PORT, par le réseau qu'on émet. */
    void sur_message_ecran(uint32_t t, Adresse source, const uint8_t *d, size_t n) {
        if (!pai1_valide(d, n))
            return;
        pai1_entete e;
        std::memcpy(&e, d, sizeof(e));
        if (!vient_d_un_ecran(e, d))
            return;
        if (!noter(t, source, &e.emetteur))
            return; /* pleine : le silence le renvoie au central */
        if (e.type == PAI1_PRESENCE) {
            const pai1_accueil a{(uint8_t)(central_joint(t) ? PAI1_CENTRAL_JOINT : 0), {}};
            uint8_t r[PAI1_TAILLE_MAX];
            const size_t m = pai1_ecrire(r, PAI1_ACCUEIL, p_.moi, e.emetteur, &a);
            radio_.envoyer_ecran(source, r, m);
        }
        uint8_t r[PAI1_TAILLE_MAX];
        std::memcpy(r, d, n);
        if (liaison_.reliee() && pai1_relayer(r, p_.moi))
            radio_.envoyer(voisin_, r, n);
    }

    /* Un paquet reçu sur PAI1_PORT, par le réseau du central. Rien que l'ACCUEIL
     * et les ordres : le reste est la diffusion d'un autre appareil. */
    void sur_message_central(uint32_t t, Adresse source, const uint8_t *d, size_t n) {
        if (!liaison_.reliee() || !pai1_valide(d, n))
            return;
        pai1_entete e;
        std::memcpy(&e, d, sizeof(e));
        if (e.type == PAI1_ACCUEIL) {
            if (!pai1_meme(e.destinataire, p_.moi) ||
                !(pai1_lire<pai1_accueil>(d).drapeaux & PAI1_CENTRAL_JOINT))
                return;
            voisin_ = source;
            entendu_ = true;
            t_signe_ = t;
            silence_ = PAI1_PERDU_MS;
        } else if (e.type == PAI1_ORDRE) {
            uint8_t r[PAI1_TAILLE_MAX];
            std::memcpy(r, d, n);
            for (const auto &ec : ecrans_)
                if (ec.actif && pai1_meme(ec.id, e.destinataire) && pai1_relayer(r, p_.moi))
                    radio_.envoyer_ecran(ec.adresse, r, n);
        }
    }

    /* Un accusé d'image, ou le « je suis là » de PXL1. Rend false si la Game Boy
     * est pleine : ne rien lui envoyer. */
    bool sur_accuse(uint32_t t, Adresse source) { return noter(t, source, nullptr); }

    void sur_reseau_vu(const char *nom, size_t lg, const Bssid &b, uint8_t canal, int16_t rssi) {
        liaison_.reseau_vu(nom, lg, b, canal, rssi);
    }

    /* Une image émise ; `n` ont manqué à la capture. */
    void sur_image() { ++images_; }
    void sur_pertes(uint32_t n) { perdues_ += n; }

    /* Ceux à qui envoyer une copie de l'image. */
    const EcranRelie (&ecrans() const)[PLACES] { return ecrans_; }
    int relies() const {
        int n = 0;
        for (const auto &e : ecrans_)
            n += e.actif;
        return n;
    }
    bool central_joint(uint32_t t) const {
        return liaison_.reliee() && entendu_ && t - t_signe_ < PAI1_PERDU_MS;
    }
    const CentralConnu &central() const { return central_; }
    /* Le canal où le central a été vu, s'il n'est pas celui de l'image : on ne le
     * rejoint pas (§8.4), et il faut changer l'un des deux. 0 : rien à signaler. */
    uint8_t central_autre_canal() const { return autre_canal_; }

private:
    bool balayage_permis() const { return !recent_; }

    bool vient_d_un_ecran(const pai1_entete &e, const uint8_t *d) const {
        if (!pai1_personne(e.relais) || pai1_meme(e.emetteur, p_.moi))
            return false;
        switch (e.type) {
        case PAI1_PRESENCE: {
            const auto s = pai1_lire<pai1_presence>(d);
            return s.role == PAI1_PERIPHERIQUE && s.media == PAI1_IMAGE;
        }
        case PAI1_ETAT:
            return pai1_lire<pai1_etat>(d).phase != PAI1_EMET;
        default:
            return e.type == PAI1_CONFIRMATION;
        }
    }

    bool noter(uint32_t t, Adresse source, const pai1_id *id) {
        EcranRelie *place = nullptr;
        for (auto &e : ecrans_) {
            if (e.actif && e.adresse == source) {
                place = &e;
            } else if (e.actif && id && pai1_meme(e.id, *id)) {
                e = EcranRelie{}; /* le même, revenu avec une autre adresse */
            }
        }
        for (auto &e : ecrans_)
            if (!place && !e.actif)
                place = &e;
        if (!place)
            return false;
        place->actif = true;
        place->adresse = source;
        if (id)
            place->id = *id;
        place->vu = t_ecran_ = t;
        recent_ = true;
        return true;
    }

    /* ---- Le central -------------------------------------------------------- */

    void viser(uint32_t t) {
        Cible c;
        nommer(c, p_.nom_central);
        c.par_adresse = true; /* toujours : jamais de balayage caché dans une demande */
        c.bssid = central_.bssid;
        c.canal = central_.canal;
        occupe_ = true;
        t_essai_ = t;
        liaison_.viser(c);
    }

    void chercher_le_central(uint32_t t) {
        if (central_.canal && t - t_essai_ >= ESSAI_MS)
            return viser(t);
        /* Sans adresse, tout de suite ; avec, dès qu'elle a échoué une fois. */
        if (balayage_permis() && (!balaye_ || t - t_balayage_ >= balayage_ms_)) {
            if (balaye_)
                balayage_ms_ = balayage_ms_ * 2 < BALAYAGE_MAX_MS ? balayage_ms_ * 2 : BALAYAGE_MAX_MS;
            balaye_ = occupe_ = true;
            t_balayage_ = t;
            liaison_.chercher(p_.nom_central, p_.canal, nullptr);
        }
    }

    void suivre(uint32_t t, Liaison::Fait f) {
        switch (f) {
        case Liaison::Fait::RIEN:
            break;
        case Liaison::Fait::RELIE:
            voisin_ = DIFFUSION;
            entendu_ = false;
            t_signe_ = t;
            t_presence_ = t - PAI1_PRESENCE_MS;
            t_etat_ = t - PAI1_ETAT_MS;
            balaye_ = false;
            balayage_ms_ = BALAYAGE_MS;
            autre_canal_ = 0;
            a_garder_ = a_garder_ || nouveau_;
            nouveau_ = false;
            break;
        case Liaison::Fait::ECHEC:
            occupe_ = false;
            t_essai_ = t;
            break;
        case Liaison::Fait::PERDU:
            viser(t);
            break;
        case Liaison::Fait::RECHERCHE_FINIE: {
            const Liaison::Vu &v = liaison_.vu();
            autre_canal_ = v.trouve ? 0 : v.autre_canal;
            if (!v.trouve) {
                occupe_ = false;
                break;
            }
            if (!(v.bssid == central_.bssid) || v.canal != central_.canal) {
                central_ = CentralConnu{v.bssid, v.canal, 0};
                nouveau_ = true; /* en flash quand il nous aura acceptés */
            }
            viser(t);
            break;
        }
        }
    }

    void entretenir(uint32_t t) {
        if (t - t_signe_ >= silence_) {
            /* Le réseau est là, pas le central : programme arrêté, ou lien mort
             * que le pilote croit vivant. Une nouvelle association, puis de loin
             * en loin seulement : l'image passe avant. */
            silence_ = SILENCE_MAX_MS;
            return viser(t);
        }
        if (voisin_ != DIFFUSION && !central_joint(t))
            voisin_ = DIFFUSION; /* il a peut-être changé d'adresse */
        if (t - t_presence_ >= PAI1_PRESENCE_MS) {
            t_presence_ = t;
            pai1_presence s{PAI1_IMAGE, PAI1_CONSOLE, p_.canal, PLACES, {}};
            remplir_firmware(s.firmware, p_.firmware);
            envoyer(PAI1_PRESENCE, &s);
        }
        if (t - t_etat_ >= PAI1_ETAT_MS) {
            t_etat_ = t;
            pai1_etat s{};
            s.duree_s = (t - t_debut_) / 1000;
            s.phase = PAI1_EMET;
            s.relies = (uint8_t)relies();
            s.rssi = radio_.rssi();
            s.cadence = (uint16_t)(images_ < 0xFFFF ? images_ : 0xFFFF);
            s.pertes = (uint16_t)(perdues_ < 0xFFFF ? perdues_ : 0xFFFF);
            images_ = perdues_ = 0;
            envoyer(PAI1_ETAT, &s);
        }
    }

    void envoyer(uint8_t type, const void *charge) {
        uint8_t d[PAI1_TAILLE_MAX];
        const size_t n = pai1_ecrire(d, type, p_.moi, pai1_id{}, charge);
        radio_.envoyer(voisin_, d, n);
    }

    RadioGameBoyES &radio_;
    Liaison liaison_;
    MemoireSure<CentralConnu> memoire_;
    ParametresGameBoy p_;
    EcranRelie ecrans_[PLACES];
    CentralConnu central_{};
    Adresse voisin_ = DIFFUSION; /* l'adresse du central, dès qu'il a répondu */
    uint32_t t_debut_ = 0, t_ecran_ = 0, t_essai_ = 0, t_balayage_ = 0;
    uint32_t t_signe_ = 0, t_presence_ = 0, t_etat_ = 0;
    uint32_t balayage_ms_ = BALAYAGE_MS, silence_ = PAI1_PERDU_MS;
    uint32_t images_ = 0, perdues_ = 0;
    uint8_t autre_canal_ = 0;
    bool recent_ = false;   /* un écran entendu depuis moins de PRUDENCE_MS */
    bool occupe_ = false;   /* une demande, un balayage, ou relié   */
    bool balaye_ = false, entendu_ = false, nouveau_ = false, a_garder_ = false;
};

} // namespace appairage
