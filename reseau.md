# Le réseau de la Game Boy Pocket déstructurée

*Document transversal : comment les modules se parlent, et ce que chacun en attend.*
Version 1 — 11/10/2026 : un réseau par type de périphérique, chacun émis par la console.
Version 2 - 28/12/2026 : un central, son panneau, et des paires qui se changent à distance (§8).

Chaque module décrit son protocole et son matériel dans sa propre documentation. Ce document
ne fixe que ce qu'ils partagent : qui émet quel réseau, sur quel canal, à quelles adresses, et
comment les Pico de la console se parlent entre eux.

---

## 0. Décisions

| Sujet | Décision ou proposition | Tranchée par |
|---|---|---|
| **Qui parle à qui** | les périphériques ne parlent qu'à la console ; la console parle à chacun | toi, 11/10/2026 |
| **Liaisons directes** | un seul saut radio entre la console et chaque périphérique : aucun routeur, aucun relais. **Seule exception**, depuis le 28/12/2026 : les petits messages du central (§8), jamais l'image ni le son | toi, 11/10 et 28/12/2026 |
| **Un microcontrôleur par type** | sur la console, un microcontrôleur par type de périphérique externe : image, son, manettes, cartouche. **Chacun émet son propre réseau**, dont il est le point d'accès | toi, 11/10/2026 |
| **Plusieurs périphériques par type** | jusqu'à 4 par réseau, la limite d'un Pico 2 W en point d'accès : 4 écrans qui montrent la même partie, 4 manettes qui jouent ensemble… Les conflits entre manettes se régleront plus tard | toi, 11/10/2026 |
| **Plusieurs écrans** | une copie de chaque paquet par écran, pas de vraie diffusion (§2.2) | R2 |
| **Les canaux** | trois canaux, ou un seul pour toute la console : le banc de coexistence tranche (§3) | R1 |
| **Les adresses** | fixes pour les périphériques ; un serveur DHCP sur chaque point d'accès, pour le PC (§4) | — |
| **Entre les Pico de la console** | un bus filaire I²C, l'injecteur en maître (§5) | R3 |
| **Qui va avec qui** | chaque périphérique retient sa console ; un central montre les appareils et change les paires (§8). On commence par l'image seule | toi, 28/12/2026 ; R4 |
| **Où tourne le central** | sur ton PC pour commencer | toi, 28/12/2026 |

---

## 1. Le principe

```
                          CONSOLE PRINCIPALE
   ┌──────────────────────────────────────────────────────────────┐
   │  sniffer           source de son      injecteur      doublure │
   │  (capture)         (son)              (manette)     (cartouche)│
   │     │                  │                  │               │    │
   │     └──────────────────┴──── bus I²C ─────┴───────────────┘    │
   └─────┼──────────────────┼──────────────────┼───────────────┼────┘
    réseau « image »   réseau « son »   réseau « manettes »  réseau « cartouche »
         │                  │                  │               │
   1 à 4 écrans     1 à 4 haut-parleurs   1 à 4 manettes    le lecteur
```

**Pourquoi des liaisons directes.** Deux sauts radio ont été mesurés, et ils gèlent : en
passant par une box, une image a mis jusqu'à 122 ms à traverser la radio, dans 33 tranches de
10 s sur 57 ([module écran](ecran/docs/plan-firmware.md), §2.7). En direct, le sniffer mesure
1,85 ms d'aller-retour moyen. Un flux relayé occupe aussi l'air deux fois.

**Pourquoi un réseau par type.** Un Pico 2 W en point d'accès n'accepte que 4 clients
(datasheet, §3.8). Un seul réseau pour toute l'installation serait plein dès le premier
exemplaire de chaque périphérique. Un réseau par type laisse 4 places à chacun, et chaque
module garde son réseau à lui : il s'éprouve seul, sans dépendre des autres.

**Le prix** : quatre radios dans la console, à quelques centimètres les unes des autres. C'est
le premier risque, et le banc R1 le mesure avant tout changement dans les modules.

---

## 2. Les quatre réseaux

### 2.1 Vue d'ensemble

| Réseau | Point d'accès | Clients | Protocole, port | Trafic au plus | Canal proposé | Adresses |
|---|---|---|---|---|---|---|
| **image** | le sniffer ([capture](capture/)) | 1 à 4 écrans ([ecran](ecran/)) | `PXL1`, `PXL2` ; 4242 | 4 × 2,8 = **11,2 Mbit/s** | 11 | 192.168.4.0/24 |
| **son** | la source de son ([son](son/)) | 1 à 4 haut-parleurs | `SON1` ; 4243 | 4 × 1,6 = **6,2 Mbit/s** | 1 | 192.168.5.0/24 |
| **manettes** | l'injecteur ([manette](manette/)) | 1 à 4 manettes | `MAN1` ; 4244 | négligeable | 6 | 192.168.6.0/24 |
| **cartouche** | la doublure ([cartouche](cartouche/)) | le lecteur | `CAR1` ; 4245 | 8 Mbit/s pendant 1 s à l'insertion, presque rien sinon | 6 | 192.168.7.0/24 |

Les exigences de chaque flux sont dans le plan de son module ; en bref : l'image veut quelques
millisecondes et aucun gel ; le son, moins de 0,1 % de pertes dans un budget de 30 à 60 ms ; la
manette, 10 ms en médiane et 99 % sous 30 ms, et une connexion en moins de 3 s au réveil ; la
cartouche supporte des secondes, sauf le vibreur.

### 2.2 Une copie par périphérique

Le point d'accès envoie **une copie de chaque paquet à chaque client**. Une vraie diffusion, un
seul paquet pour tous, part en WiFi au débit le plus lent du réseau, sans accusé ni
réémission ; un client en économie d'énergie la retarde jusqu'à sa prochaine balise. Le module
son l'a écartée pour ces raisons.

Quatre copies coûtent quatre fois l'air, mais chacune est fiable. Le réseau image est le plus
chargé : 11,2 Mbit/s, quand le module écran a mesuré qu'un Pico en reçoit 17,7 en continu. Reste
à savoir si le sniffer en **émet** autant pendant qu'il capture : c'est R2. Si l'air manque, on
essaiera la vraie diffusion, à un débit imposé.

### 2.3 Comment le point d'accès connaît ses clients

Même règle partout : **le client se signale, le point d'accès répond à ceux qui se sont
signalés.** Chaque client envoie un premier paquet dès qu'il est connecté, puis un battement ;
le point d'accès tient une table de 4 clients au plus, et oublie celui qu'il n'entend plus
depuis 2 s. Les protocoles existants s'y prêtent déjà : les accusés de `PXL1` et `MAN1`,
l'annonce de `CAR1`. `SON1` gagne un battement du haut-parleur.

### 2.4 Les modules restent autonomes

Chaque réseau appartient à un module, et chaque module s'éprouve sans les autres : on remplace
le point d'accès par un PC, ou un client par un PC. Hors de la Game Boy, la tête de l'écran
garde son mode point d'accès, pour qu'un PC lui envoie des images directement ; dans
l'installation, elle devient cliente du réseau image.

---

## 3. Les canaux

Le Pico 2 W ne connaît que le 2,4 GHz, qui n'a que **trois canaux sans recouvrement** : 1, 6 et
11. Quatre réseaux dans la console, à quelques centimètres les uns des autres : deux plans
possibles.

| Plan | Comment | Le risque |
|---|---|---|
| **Trois canaux** | l'image seule sur le 11 ; le son sur le 1 ; les manettes et la cartouche, peu chargées, ensemble sur le 6 | à quelques centimètres, une antenne qui émet sur le 1 peut assourdir sa voisine qui écoute sur le 6 : les canaux ne se recouvrent pas, mais la puissance reçue d'une voisine si proche dépasse ce que le filtre du récepteur rejette |
| **Un seul canal** | les quatre points d'accès sur le même canal | ils s'entendent et parlent à tour de rôle, sans s'assourdir ; mais tout doit tenir dans un canal : environ 18 Mbit/s, près de ce qu'un Pico a montré |

**Proposition : trois canaux**, et le banc R1 les met à l'épreuve d'abord. Sur le lieu
d'exposition, les canaux se choisissent d'après un relevé des réseaux voisins : ils sont
réglables dans le firmware de chaque point d'accès.

Si les antennes se gênent : les écarter et les orienter, baisser la puissance d'émission
(les périphériques sont à quelques mètres, pas à cinquante), ou passer au plan à un canal.

---

## 4. Les adresses

Sur chaque réseau :

| Adresse | Qui |
|---|---|
| .1 | le point d'accès, dans la console |
| .2 à .5 | les périphériques, **adresses fixes** : le numéro du périphérique, de 1 à 4, réglé dans son firmware |
| .16 à .23 | DHCP : le PC de mise au point, les outils |

Fixes, parce que la manette doit se connecter en moins de 3 s au réveil, et que le point
d'accès reconnaît ainsi chaque périphérique à son adresse. Le serveur DHCP minimal du module
écran (`ecran/firmware/vendor/dhcpserver/`) sert aux quatre réseaux.

**Le PC de mise au point prend une place** : au banc, trois périphériques et le PC.

Noms des réseaux : `gb-image`, `gb-son`, `gb-manettes`, `gb-cartouche`, en WPA2. Les mots de
passe restent dans les `secrets.h`, jamais versionnés.

**Avec le central** (§8), deux choses changent : le nom porte la fin de l'identité de la console,
`gb-image-1A2B`, et les écrans prennent leur adresse en DHCP. Un numéro fixe par écran ne tient
plus quand un écran passe d'une console à l'autre. Les bancs R1 et R2 gardent `gb-image`.

---

## 5. Le bus de la console

Les quatre microcontrôleurs de la console ne partagent plus de réseau : ils se parlent par fil.

| De | Vers | Quoi |
|---|---|---|
| injecteur | tous | marche, arrêt |
| injecteur | sniffer | la luminosité, que le sniffer transmet aux écrans ; le message « aucune manette », qu'il incruste |
| injecteur | source de son | le volume, que la source transmet aux haut-parleurs |
| doublure | injecteur | le feu vert : la copie de la cartouche est prête, la console peut s'allumer |

**Proposition : un bus I²C**, deux fils et la masse, l'injecteur en maître : c'est lui qui
reçoit les manettes et allume la console. Il interroge chacun 50 fois par seconde, ce qui suffit
largement à des ordres que personne ne remarque à 20 ms près. Le SDK du Pico gère le RP2350 en
esclave I²C. Deux broches par microcontrôleur : sur le sniffer, GP6 et GP7 (I2C1) sont libres
d'après le brochage du module capture ; la doublure monte à 34 broches sur 41.

**Le format est fixé** dans [`bus_console.h`](banc-reseau/firmware/commun/bus_console.h),
qui fait foi et que les quatre firmwares copieront. En bref :

| | |
|---|---|
| Vitesse, cadence | 400 kHz ; 50 interrogations par seconde et par esclave, 7 % du bus |
| Broches | I2C1, GP6 (SDA) et GP7 (SCL) ; une seule paire de tirages de 4,7 kΩ vers 3,3 V pour tout le bus |
| Adresses | sniffer 0x41, source de son 0x42, doublure 0x43 |
| L'ordre, 10 octets | version, numéro, drapeaux (marche ; « aucune manette »), luminosité, volume, secondes d'absence de la manette, secondes avant l'extinction, CRC |
| L'état, 5 octets | version, numéro du dernier ordre compris, drapeaux (prêt ; copie de cartouche prête), ordres refusés, CRC |
| L'intégrité | CRC-8 du SMBus, initialisé à l'adresse de l'esclave : un message à la mauvaise adresse est refusé comme un message abîmé |

L'injecteur écrit le même ordre aux trois esclaves ; chacun y prend ce qui le concerne.

---

## 6. Ce que ça change dans les modules

| Module | Avant | Maintenant |
|---|---|---|
| [capture](capture/) | le sniffer, client du réseau émis par la tête | le sniffer **émet le réseau image**, et envoie une copie par écran |
| [ecran](ecran/) | la tête émet le réseau, décision du 29/09/2026 | la tête **rejoint le réseau image** (mode station, `WIFI_STATION`, qui existe déjà) ; elle garde le mode point d'accès pour être utilisée seule. La liaison reste directe, ce qui était le but du 29/09 |
| [son](son/) | le son sur le sniffer, peut-être ; deux sauts via la tête (T4.1) | la source a **son propre Pico, qui émet le réseau son**. La question « un seul Pico » tombe ; celle des deux sauts aussi. Le bruit de la radio dans l'ADC (T3.1) compte d'autant plus : ce Pico émet jusqu'à 6,2 Mbit/s |
| [manette](manette/) | topologie non décidée | l'injecteur **émet le réseau manettes**, et devient maître du bus de la console |
| [cartouche](cartouche/) | topologie non décidée | la doublure **émet le réseau cartouche**. Le risque T3.5, le WiFi et la ROM dans la même flash, reste entier ; le plan B à deux puces aussi |

Ce que le central ajoute au sniffer et à la tête de l'écran est au §8.2.

---

## 7. Le banc de coexistence — avant tout changement dans les modules

Huit Pico 2 W de rechange : quatre points d'accès posés à l'écart qu'ils auront dans la
console, quatre clients à 3 m. Un firmware de banc qui émet le trafic réel de chaque réseau,
et un outil qui donne le verdict, sur le modèle des outils des modules. Tout est écrit, dans
[`banc-reseau/`](banc-reseau/README.md) : firmwares, déroulé pas à pas, et
`tools/banc.py`, qui règle les cartes, enregistre et donne le verdict. Compilé, éprouvé sur
PC, jamais flashé.

| Test | Ce que tu fais | Ce que tu dois trouver |
|---|---|---|
| **R1** 🔬 Quatre radios côte à côte | Les quatre réseaux émettent leur trafic au plus : 11,2 Mbit/s d'image, 6,2 de son, des manettes, des rafales de cartouche ; 10 minutes en trois canaux, puis 10 minutes sur un seul | pour chaque réseau, les pertes et les retards, à comparer aux exigences du module. Le plan de canaux qui les tient, ou aucun : alors, écarter les antennes, baisser la puissance, et recommencer |
| **R2** 🔬 Le sniffer et ses quatre écrans | Le vrai sniffer, compilé avec l'option `POINT_ACCES`, capture la console et envoie quatre copies : à la tête, et à trois Pico qui jouent les écrans | aucune tranche perdue en 10 minutes ; la capture ne décroche pas ; la marge de temps du cœur réseau |
| **R4** 🔬 Deux liaisons à la fois (§8.5) | Une fausse Game Boy émet l'image vers un faux écran en restant reliée au central, qui est ton PC. 2 Pico 2 W ; un 3e pour le changement de paire | aucun gel de plus que sans central, le central allumé, éteint, puis rallumé. Écrit, [déroulé](banc-reseau/README.md#r4---deux-liaisons-à-la-fois) |
| **R3** Le bus de la console | Quatre Pico reliés en I²C, l'injecteur en maître ; une heure | aucun message perdu ni corrompu |

✅ **Critère de sortie :** R1 et R2 tenus. Alors seulement, les modules passent à cette
topologie ; d'ici là, chacun garde son réseau de banc.

**Pour l'image seule**, par où l'on commence (28/12/2026), R2 et R4 suffisent : R1 éprouve les
quatre réseaux ensemble, et ne servira qu'à l'arrivée du son, de la manette ou de la cartouche.

---

## 8. Le central et les paires

Aujourd'hui, le réseau à rejoindre est écrit dans chaque firmware. Demain, chaque appareil dit
qui il est à un **central**, dont le panneau montre qui est allumé et décide qui va avec qui. Les
images continuent de passer en direct.

**État au 28/12/2026 :** le format des messages et le central, avec sa page, sont écrits et
éprouvés sur PC avec des appareils simulés ([`appairage/`](appairage/)). La logique de l'écran et
de la Game Boy l'est aussi, en C++ prêt à inclure ; les cas que ce §8 ne tranche pas y ont reçu un
choix, [listé à part](appairage/commun/README.md#ce-que-reseaumd-ne-disait-pas-et-le-choix-retenu).
Les firmwares restent à écrire, et rien n'a tourné sur une carte.

### 8.1 Qui émet, qui rejoint

```
                       central (ton PC), réseau gb-central
                         ▲                         ▲
                         │ messages                │ messages
                  Game Boy 1                 Game Boy 2
               émet gb-image-1A2B         émet gb-image-3C4D
                         │
                         │ images, et messages relayés
                         ▼
                       écran
```

| Appareil | Émet | Rejoint | Retient en flash |
|---|---|---|---|
| **central** | `gb-central`, ou passe par une box (§8.4) | rien | les noms que tu donnes aux appareils, les ordres en attente |
| **Game Boy** (le sniffer) | son réseau, au nom unique | le central, en même temps | l'adresse radio et le canal du central |
| **écran** | rien | sa Game Boy ; à défaut, le central | l'identité de sa Game Boy, le numéro du dernier ordre |

- **L'identité** d'un appareil est celle de sa carte : 8 octets, les mêmes que son numéro de
  série USB. Le nom du réseau d'une Game Boy s'en déduit.
- **La paire appartient à l'écran.** La Game Boy ne retient rien : elle sert ceux qui la
  rejoignent. Si le central et l'écran ne sont pas d'accord, sans ordre en attente, c'est l'écran
  qui a raison : restaurer une vieille sauvegarde du central ne défait aucune paire.
- **Un même mot de passe** pour tous les réseaux image, un autre pour le central, dans les
  `secrets.h`. Aucun ne voyage dans les messages.

### 8.2 Ce que fait chacun

**L'écran**, à l'allumage :
1. il a une paire : il cherche sa Game Boy, et la rejoint si elle est là ;
2. sinon, il rejoint le central et y apparaît « en attente ». Toutes les 5 s, il cherche à
   nouveau sa Game Boy, et la rejoint dès qu'elle revient ;
3. ni l'une ni l'autre : il recommence en 1.

Tout cela marche sans le central. Un lien est déclaré mort après 6 s sans réponse **ni image** :
le pilote WiFi, lui, peut croire vivant un lien qui ne l'est plus (constaté le 26/10/2026 sur le
sniffer).

**La Game Boy** émet son réseau d'abord, puis rejoint le central. Elle relaie vers lui les
messages de ses écrans, et vers eux ceux qui leur sont destinés. Un message ne se relaie qu'une
fois.

**Changer de paire :**
1. tu choisis la Game Boy 2 dans le panneau. L'ordre part vers l'écran, à travers la Game Boy 1,
   et se répète chaque seconde jusqu'à sa confirmation ;
2. l'écran écrit la nouvelle paire en flash, confirme, quitte la 1 et cherche la 2 ;
3. la Game Boy 1 n'a plus personne à servir. À chaque allumage suivant, l'écran va vers la 2.

Si l'écran est éteint, l'ordre attend dans le central ; le panneau le montre, et permet de
l'annuler.

### 8.3 Les messages : `PAI1`, port 4246

Le format fait foi dans [`pai1.h`](appairage/commun/pai1.h). Un en-tête de 32 octets porte
l'auteur, le destinataire et le relais éventuel.

| Message | Sens | Quand | Contenu |
|---|---|---|---|
| `PRESENCE` | appareil → central | toutes les 2 s | image, son… ; console ou périphérique ; canal ; places ; version du firmware |
| `ETAT` | appareil → central | chaque seconde | la paire en mémoire, le dernier ordre appliqué, sans paire / cherche / lié, force du signal, images reçues et perdues |
| `ACCUEIL` | central ou Game Boy → appareil | en réponse à chaque `PRESENCE` reçue en direct | « je t'entends », et si le central est joignable |
| `ORDRE` | central → écran | au changement de paire, puis chaque seconde | un numéro ; appairer à telle console, ou oublier |
| `CONFIRMATION` | écran → central | une par ordre reçu | le numéro ; appliqué, périmé ou échec ; la paire en mémoire |

- **Trouver le central** : l'appareil envoie ses messages en diffusion sur le réseau qu'il a
  rejoint, puis à la seule adresse qui lui a répondu `ACCUEIL`. Aucune adresse n'est à régler.
- **Les numéros d'ordre** sont propres à chaque écran : son dernier ordre appliqué, plus un. Un
  numéro plus petit est périmé et ne défait rien ; le même numéro avec la même paire est confirmé
  à nouveau, sans rien réécrire ; le même avec une autre paire est périmé. Le central relit ce
  numéro dans l'`ETAT` : en changer, du PC au Raspberry Pi, ne demande aucune reprise.
- **Une confirmation perdue** ne bloque rien : l'`ETAT` suivant porte la nouvelle paire et le
  numéro de l'ordre, ce qui vaut confirmation.
- **Un appareil est éteint** pour le panneau après 5 s de silence.
- **Une Game Boy n'écoute** côté central que l'`ACCUEIL` et les ordres. Les diffusions des autres
  appareils lui parviennent aussi : elle ne les relaie pas.

Tout cela pèse un à trois kbit/s par appareil, relais compris, contre 2,8 Mbit/s pour une image.

### 8.4 Le central sur ton PC

Il faut un réseau 2,4 GHz que les Pico et le PC partagent, **sur le même canal que l'image** : le
Pico n'a qu'une radio, et ne sait sans doute pas tenir deux canaux à la fois.

| Moyen | Pour | Contre |
|---|---|---|
| **Ta box, son 2,4 GHz fixé sur le canal 11** (recommandé pour les essais) | le canal est choisi, le PC peut rester en Ethernet | les Pico sont sur le réseau de la maison ; il faut que la box permette de fixer son canal |
| Le point d'accès mobile de Windows, réglé sur 2,4 GHz | rien d'autre que le PC | à ma connaissance, Windows choisit le canal seul : c'est alors l'image qu'il faut régler dessus |

- Le réseau du central ne doit pas utiliser 192.168.4.x à 192.168.7.x, pris par les consoles.
- Le programme se lance avec le Python **de Windows**, pas dans WSL2 : dans son réglage par
  défaut, WSL2 est derrière un NAT, et les diffusions des Pico ne l'atteindraient pas. Le
  pare-feu de Windows doit laisser entrer l'UDP 4246.

Pour l'installation, le même programme ira sur un Raspberry Pi, qui émettra `gb-central` sur le
canal 11.

### 8.5 Le risque à lever : le banc R4

Le pilote du Pico active bien les deux modes à la fois, émettre et rejoindre
([`cyw43_ll.c`](https://github.com/georgerobotics/cyw43-driver/blob/99c9c20/src/cyw43_ll.c#L2039)).
C'est lu dans le code, jamais essayé. Le danger est la **recherche du central** : balayer tous
les canaux ferait quitter le sien à la Game Boy, et geler l'image.

Le pilote offre une parade : avec l'adresse radio (BSSID) du central et son canal,
`cyw43_wifi_join` limite sa recherche à **ce canal** ; sans l'adresse, le canal demandé est
ignoré. D'où la règle :
- **un écran est relié** : rejoindre seulement par adresse et canal connus, jamais de balayage ;
- **aucun écran** : balayage permis, et l'adresse trouvée est gardée en flash.

Trois autres pièges, lus dans le pilote et lwIP en écrivant le banc ; il les évite, les vrais
firmwares devront le faire aussi :
- **le lien mort qui reste « en cours »** : quand le réseau rejoint disparaît, l'association ne se
  termine jamais. Il faut partir au bout de 8 s, puis attendre un instant avant de redemander
  ([`association.hpp`](banc-reseau/firmware/commun/association.hpp)) ;
- **les adresses radio gardées** : toutes les Game Boy sont en 192.168.4.1. Un écran qui passe de
  l'une à l'autre continue d'écrire à l'ancienne tant qu'il n'a pas vidé sa table ARP
  (`etharp_cleanup_netif`) ;
- **l'itinérance** : une fois reliée, la puce peut chercher d'elle-même un meilleur point d'accès,
  sur tous les canaux. `roam_off` devrait l'en empêcher ; le banc dira si elle l'accepte.

R4 dira si cela suffit. **S'il échoue**, le central fera la tournée : il rejoindra le réseau de
chaque Game Boy à tour de rôle. Les messages et le panneau ne changent pas ; le panneau prend du
retard, et le central occupe par moments une des 4 places.

### 8.6 Les pannes

| Ce qui arrive | Ce que tu vois |
|---|---|
| Le central s'éteint | les images continuent ; les paires tiennent, même après une coupure. Au retour du central, tout réapparaît |
| La Game Boy s'éteint | l'écran passe « en attente » sur le central, puis la rejoint à son retour |
| L'écran s'éteint | il disparaît du panneau après 5 s, et retrouve sa Game Boy au rallumage |
| La nouvelle Game Boy est éteinte ou hors de portée | la paire est changée ; l'écran attend sur le central |
| La Game Boy n'atteint pas le central, l'écran si | l'écran disparaît du panneau tant qu'elle est allumée. Pour lui donner un ordre, l'éteindre : il ira sur le central |
| Un 5e écran pour une Game Boy | elle le refuse, il attend sur le central. Le panneau doit empêcher ce choix |
| Deux Game Boy au même nom de réseau, une chance sur 65 536 | l'`ACCUEIL` donne l'identité complète : l'écran voit l'erreur et repart |

**Deux Game Boy qui émettent partagent le canal 11** : 2,8 Mbit/s par écran servi, toutes
consoles confondues, pour les 17,7 qu'un Pico a su recevoir.

### 8.7 Le son, la manette, la cartouche

Ils n'ont pas de firmware WiFi, et suivront plus tard. Le format les prévoit déjà. À trancher
avant de les ajouter :

- **Les canaux.** Le son et les manettes sont prévus sur les canaux 1 et 6 : leurs Pico ne
  pourraient pas rejoindre un central sur le 11. Soit toute la console passe sur un seul canal, si
  R1 le permet ; soit le sniffer parle au central pour toute la console, et les autres Pico
  passent par lui grâce au bus I²C (§5). Je penche pour la seconde voie : une seule double liaison
  par console, et trois canaux possibles.
- **La manette** doit se connecter en moins de 3 s au réveil : elle ira droit à sa console, et ne
  cherchera le central qu'après.
- **La cartouche** a déjà un numéro d'appairage dans `CAR1`, réglé dans les deux firmwares : il
  pourra se déduire de la paire.

---

## 9. Pour plus tard

- **Plusieurs manettes** : qui gagne quand deux joueurs appuient en même temps. La console
  reste allumée tant qu'une manette la veut, et les molettes font la moyenne (décisions du
  11/10/2026, [module manette](manette/docs/plan.md) §7.2).
- **Plusieurs haut-parleurs** dans une même pièce reçoivent le son à quelques millisecondes
  d'écart, et leurs horloges dérivent : cela peut s'entendre comme un écho.
- **Plusieurs écrans** : chacun sa luminosité, ou la même pour tous.
- **L'alimentation de la console** : quatre Pico qui émettent, c'est jusqu'à 1 A en pointe.
  Câblage en étoile, un filtre à l'entrée du Pico du son : le bruit des radios ne doit pas
  arriver à son ADC par l'alimentation ([module son](son/docs/plan.md), §2.2).

---

## 10. Journal des décisions

| Date | Décision | Raison |
|---|---|---|
| 29/09/2026 | La tête de l'écran émet son propre réseau ; le sniffer s'y connecte en direct | Via une box, l'image gelait jusqu'à 122 ms |
| 11/10/2026 | **Décision de Yoann** : les périphériques ne parlent qu'à la console | Voir le module manette |
| 11/10/2026 | **Décision de Yoann** : des liaisons directes, un microcontrôleur par type de périphérique sur la console, chacun point d'accès de son réseau | Un seul saut radio partout ; jusqu'à 4 écrans, haut-parleurs ou manettes par réseau. Remplace la décision du 29/09 : c'est désormais le sniffer qui émet le réseau image |
| 28/12/2026 | **Décision de Yoann** : un central montre les appareils et change les paires ; un écran appairé lui parle à travers sa Game Boy | Changer de paire sans toucher aux appareils. Un Pico ne rejoint qu'un réseau à la fois : l'écran ne peut pas être sur les deux |
| 28/12/2026 | **Décision de Yoann** : le central tourne d'abord sur le PC, et l'on commence par l'image seule | Le Raspberry Pi viendra pour l'installation |
