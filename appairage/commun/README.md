# La logique d'appairage commune aux Pico

Ce que l'écran et la Game Boy décident pour se trouver, se quitter et parler au central
([`reseau.md`](../../reseau.md) §8), en C++20 portable, sans pico-sdk. Les firmwares incluront ces
fichiers tels quels, en leur branchant la radio et la flash. Pas d'allocation, pas d'exception :
256 octets de RAM pour l'écran, 304 pour la Game Boy, moins de 7 Ko de code pour les deux.

**Éprouvé en simulation sur PC. Rien n'a encore tourné sur une carte.**

| Fichier | Contenu |
|---|---|
| `pai1.h` | le format des messages. Fait foi |
| `ecran.hpp` | l'automate de l'écran |
| `game_boy.hpp` | l'automate de la Game Boy, donc du sniffer |
| `liaison.hpp` | rejoindre, quitter, chercher un réseau : les pièges du pilote cyw43, communs aux deux |
| `memoire_sure.hpp` | une petite valeur en flash, qui survit à une coupure pendant l'écriture |

## Les brancher

**Une règle : tout s'appelle depuis la même boucle.** Aucun automate n'a de verrou, et `tic()` peut
écrire en flash. Un rappel de lwIP ou du balayage range ce qu'il reçoit dans une petite file ; la
boucle la vide dans l'automate.

| Appel | Écran | Game Boy |
|---|---|---|
| au démarrage | `demarrer(t)`, la radio prête | `demarrer(t)`, son réseau émis |
| à chaque tour | `tic(t)` | `tic(t)` |
| paquet reçu sur 4246 | `sur_message(...)` | `sur_message_ecran(...)` s'il vient du réseau qu'elle émet, `sur_message_central(...)` sinon |
| réseau entendu en balayant | `sur_reseau_vu(...)` | `sur_reseau_vu(...)` |
| image | `sur_image(t)`, `sur_pertes(n)` | `sur_image()`, `sur_pertes(n)` |
| accusé d'image | | `sur_accuse(t, adresse)` ; `false` : pleine, ne rien lui envoyer |
| à qui envoyer l'image | | `ecrans()`, ceux qui sont `actif` |

`t` est en millisecondes, sur 32 bits ; son retour à zéro tous les 49 jours est prévu.

**La radio** (`RadioES`, et `RadioGameBoyES` pour le côté point d'accès) :

- `rejoindre()` : `cyw43_wifi_join`, avec l'adresse radio et le canal quand la cible les donne. Le
  mot de passe dépend de `cible.reseau` ; il reste dans `secrets.h` ;
- `quitter()` : arrêter DHCP, `cyw43_wifi_leave`, **et vider la table ARP**, toutes les Game Boy
  étant en 192.168.4.1. `quitter()` de
  [`station.cpp`](../../banc-reseau/firmware/commun/station.cpp) fait les trois ;
- `lien()` : comme `lien()` du même fichier ;
- `chercher()` et `recherche_en_cours()` : `cyw43_wifi_scan` et `cyw43_wifi_scan_active`. Le
  balayage entend tous les réseaux ; l'automate trie ;
- `envoyer()` à l'adresse `DIFFUSION` (0) : une diffusion sur le réseau rejoint, avec
  `udp_sendto_if`, pas sur celui qu'on émet ;
- à l'initialisation : pas d'économie d'énergie, et `roam_off` (§8.5).

**La flash** (`FlashES`) : deux secteurs de 4 Ko réservés, que rien d'autre n'utilise.
`flash_safe_execute` autour de l'effacement et de l'écriture. La Game Boy n'écrit jamais pendant
qu'un écran est relié ; l'écran, seulement en appliquant un ordre, et il se fige alors un instant.

## Ce que `reseau.md` ne disait pas, et le choix retenu

Ni l'architecture ni le format des messages n'ont changé. Chaque ligne se change en un endroit.

| Cas | Choix |
|---|---|
| Comment l'écran cherche sa Game Boy | il balaie les canaux, sans quitter le central, et ne le quitte que s'il l'a vue. Il la rejoint par son adresse radio |
| La Game Boy pleine : aucun message ne le dit | elle ne répond pas ; l'écran repart après 6 s, attend sur le central et réessaie après 5, 10, 20, puis toutes les 30 s. Il disparaît du panneau quelques secondes à chaque essai |
| Une autre Game Boy au même nom | après deux `ACCUEIL` de la mauvaise identité, l'écran écarte son adresse radio jusqu'au prochain allumage ou changement de paire |
| « Lié », dans l'`ETAT` | seulement après un `ACCUEIL` de la bonne Game Boy ; avant, « cherche » |
| L'écran est sur le central quand sa paire change | il y reste, et cherche aussitôt la nouvelle |
| La confirmation peut se perdre au départ | un `ETAT` la suit aussitôt ; il vaut confirmation |
| « Aucun écran relié » : à partir de quand ? | 8 s sans rien entendre d'eux. Leur place, elle, se libère après 2 s (§2.3), mais l'écran peut se croire relié plus longtemps |
| Un écran arrive pendant un balayage de la Game Boy | le balayage finit, 2 s environ : le pilote ne sait pas l'interrompre. Aucun autre ne commence |
| La Game Boy ne trouve pas le central | par son adresse toutes les 5 s ; et si aucun écran n'est relié, un balayage après 5, 10, 20, puis toutes les 30 s : pendant ce temps, l'écran la voit mal |
| Le réseau du central est là, mais il ne répond pas (programme arrêté) | la Game Boy se réassocie après 6 s, puis toutes les 30 s seulement |
| Le central est sur un autre canal que l'image | la Game Boy ne le rejoint pas (§8.4) ; `central_autre_canal()` donne ce canal, à afficher |

**Une conséquence à connaître.** Quand la box est remplacée, son adresse radio change. Une Game Boy
qui sert un écran n'a pas le droit de balayer : elle ne trouve pas la nouvelle, et disparaît du
panneau avec ses écrans. L'image continue. Le remède : éteindre ses écrans une minute, Game Boy
allumée, puis les rallumer.

**Une limite de la flash.** Si le courant tombe juste avant la fin de l'écriture, un bloc mal marqué
peut se lire juste une fois et faux plus tard : l'écran reviendrait alors à la paire précédente. La
simulation ne reproduit pas ces lectures changeantes.

## Tester sur PC

Depuis `appairage/` :

```sh
g++ -std=c++20 -O2 -Wall -Wextra -Icommun test/test_memoire.cpp -o /tmp/test_memoire && /tmp/test_memoire
g++ -std=c++20 -O2 -Wall -Wextra -Icommun test/simulation.cpp -o /tmp/simulation && /tmp/simulation
/tmp/simulation --central test/central_tube.py --tirages 0     # avec le vrai central
```

- **`test_memoire`** coupe le courant à chacun de 300 instants d'une écriture : la carte relit
  l'ancienne valeur ou la nouvelle, jamais autre chose.
- **`simulation`** fait vivre jusqu'à cinq écrans et trois Game Boy, un central, une radio qui perd,
  double et retarde, et un pilote WiFi avec ses défauts connus. 16 scénarios écrits, 12 fois chacun,
  puis des tirages au hasard. Ce qu'elle vérifie est en tête du fichier.
  `--scenario N --verbeux` et `--graine N` donnent le récit.

**Résultats au 28/12/2026.** Tous les scénarios tenus, avec le central simplifié et avec le vrai (sauf
celui des cinq écrans, que le vrai central refuse) ; 26 000 tirages au hasard, plus de 100 000
ordres d'appairage, sans aucun constat ; 60 tirages avec le vrai central. AddressSanitizer et UBSan
ne trouvent rien. Pour vérifier la simulation elle-même, 18 défauts ont été introduits un par un dans
les automates : elle les voit tous. L'un d'eux était dans la première version : un écran arrivait
entre la décision de balayer et le balayage.

**Ce qu'elle ne prouve pas.** Les durées de la radio et les défauts du pilote y sont des
hypothèses, tirées du banc R4 et de la lecture du pilote. Les vrais délais se mesureront sur les
cartes.
