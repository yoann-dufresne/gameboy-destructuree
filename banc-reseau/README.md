# Banc de coexistence — le réseau éprouvé avant les modules

Le [plan réseau](../reseau.md) met quatre radios dans la console, chacune point d'accès
de son propre réseau. Avant de toucher au firmware d'un seul module, ce banc répond à quatre
questions, avec des Pico 2 W de rechange qui imitent le vrai trafic :

| Test | La question |
|---|---|
| **R1** | Quatre radios à quelques centimètres les unes des autres tiennent-elles chacune les exigences de son module, sur trois canaux ou sur un seul ? |
| **R2** | Le sniffer, devenu point d'accès, envoie-t-il une copie de l'image à quatre écrans sans que sa capture décroche ? |
| **R4** | Un Pico 2 W émet-il l'image vers un écran tout en restant relié au central, sans geler l'image ? |
| **R3** | Le bus filaire de la console, en I²C, passe-t-il une heure sans perdre ni abîmer un message ? |

Ce n'est pas un module : rien ici ne finira dans l'installation, sauf deux formats qui
font foi, [`bus_console.h`](firmware/commun/bus_console.h), le bus de la console, que
les modules copieront, et [`banc.h`](firmware/commun/banc.h), le format des paquets du banc.

**État : compilé, jamais flashé** (R1 à R3 le 11/10/2026, R4 le 28/12/2026). **Pour l'image
seule, commencer par [R4](#r4---deux-liaisons-à-la-fois) : 2 Pico 2 W suffisent.** Ce qui est vérifié sans carte est en fin
de document.

## Ce qu'il faut

| Pour | Pièces |
|---|---|
| R1 | 8 Pico 2 W ; un hub USB alimenté, 2 A au moins : un Pico qui émet tire jusqu'à 250 mA ; 4 chargeurs USB pour les clients posés à 3 m |
| R2 | le sniffer dans la console principale ; 3 des Pico de R1, en faux écrans ; la tête de l'écran, si tu veux un quatrième écran réel |
| R4 | 2 Pico 2 W, un 3e pour la deuxième partie ; ta box en 2,4 GHz ; Python 3 installé **dans Windows** |
| R3 | 4 des Pico de R1 ; 2 résistances de 4,7 kΩ ; des fils de 10 à 20 cm, la longueur qu'ils auront dans la console |
| Le PC | Python 3 et pyserial |

## Construire et flasher

```sh
cd banc-reseau/firmware
cp include/secrets.h.example include/secrets.h      # puis le remplir : le mot de passe des
                                                    # réseaux du banc, et pour R4 celui du central
cmake -S . -B build -DPICO_SDK_PATH=~/pico/pico-sdk
cmake --build build -j8
```

Quinze fichiers sortent dans `build/` :

| Fichier | Rôle |
|---|---|
| `banc_ap_image.uf2`, `_son`, `_manettes`, `_cartouche` | les quatre points d'accès de R1 : ils émettent le réseau et son trafic |
| `banc_client_image.uf2`, `_son`, `_manettes`, `_cartouche` | les quatre clients de R1 : un écran, un haut-parleur, quatre manettes, le lecteur |
| `banc_faux_ecran.uf2` | un écran sans dalle, pour R2 et R4 |
| `banc_fausse_gb.uf2` | R4 : une Game Boy sans console, qui émet l'image et rejoint le central |
| `banc_ecran_paires.uf2` | R4, deuxième partie : un écran sans dalle qui change de Game Boy sur ordre |
| `banc_bus_maitre.uf2` | R3 : l'injecteur |
| `banc_bus_esclave_sniffer.uf2`, `_son`, `_doublure` | R3 : les trois esclaves |

**Un seul Pico branché pendant le flashage** : `flash.sh` vise le premier port.

```sh
./tools/flash.sh firmware/build/banc_ap_image.uf2
```

Une étiquette sur chaque carte, avec son rôle : huit Pico identiques se confondent vite.

## R1 — quatre radios côte à côte

**Poser.** Les quatre points d'accès côte à côte, antennes à 2 à 5 cm les unes des autres,
comme elles le seront dans la console, tous sur le hub, le hub sur le PC. Les quatre clients
à 3 m, chacun sur un chargeur : ils envoient leur bilan à leur point d'accès, qui l'imprime.

```sh
./tools/banc.py ports                          # quatre points d'accès, et qui ils sont
./tools/banc.py plan 3                         # image 11, son 1, manettes et cartouche 6
./tools/banc.py mesure --duree 600 --sortie r1-plan3.log
./tools/banc.py verdict r1-plan3.log
./tools/banc.py plan 1                         # les quatre sur le 11
./tools/banc.py mesure --duree 600 --sortie r1-plan1.log
./tools/banc.py verdict r1-plan1.log
./tools/banc.py comparer r1-plan3.log r1-plan1.log
```

Un changement de plan fait redémarrer les points d'accès ; les clients retrouvent seuls leur
réseau sur son nouveau canal. Le réglage est gardé en flash.

Ce que le banc imite, au plus fort : l'image en quatre copies, 11,2 Mbit/s ; le son en
quatre copies, 6,2 Mbit/s ; quatre manettes ; une copie de cartouche de 1 Mo toutes les
20 s, la rafale qui tombe pendant que les autres jouent. Le verdict dit, réseau par réseau,
si les exigences de son module sont tenues, et ce que les rafales de la cartouche font aux
autres.

**Si aucun plan ne tient** : écarter les antennes, les orienter, et recommencer. Baisser la
puissance d'émission demanderait un ajout au firmware.

**La manette en économie d'énergie** : `./tools/banc.py eco <port> 2`, le client manettes
relié au PC le temps du réglage, puis une mesure de plus.

## R2 — le sniffer et ses quatre écrans

1. **Le sniffer en point d'accès.** Dans `capture/firmware/sniffer/include/secrets.h`,
   ajouter `IMAGE_SSID` et `IMAGE_MOT_DE_PASSE`, le même mot de passe que celui du banc
   ([`secrets.h.example`](../capture/firmware/sniffer/include/secrets.h.example)). Puis :

   ```sh
   cd capture/firmware/sniffer
   cmake -S . -B build-ap -DPICO_SDK_PATH=~/pico/pico-sdk -DPOINT_ACCES=ON
   cmake --build build-ap -j8
   ```

   Flasher `build-ap/sniffer.uf2` ; pour revenir au sniffer d'origine, reflasher celui de
   `build/`. Option décrite dans le [README du sniffer](../capture/firmware/sniffer/README.md).
2. **Les faux écrans.** `banc_faux_ecran.uf2` sur trois Pico, puis un numéro chacun :
   `./tools/banc.py num <port> 1`, `2`, `3`, adresses .2 à .4.
3. **La tête, en quatrième écran**, si tu veux : compilée avec `-DWIFI_STATION=ON`,
   `gb-image` et son mot de passe dans son `secrets.h`. Le sniffer la trouve par son bail.
4. La console allumée sur un jeu qui bouge, le sniffer et les faux écrans reliés au PC :

   ```sh
   ./tools/banc.py mesure --duree 600 --sortie r2.log
   ./tools/banc.py verdict r2.log
   ```

Le verdict regarde surtout la capture : aucune tranche perdue faute de temps, et le temps
d'émettre une tranche et ses copies, à comparer aux 3,8 ms qui séparent deux tranches.

**Avec deux Pico seulement** : deux faux écrans, et la tête en troisième. Trois copies au lieu de
quatre : assez pour l'image seule et un ou deux écrans par console ; à refaire à quatre avant d'en
brancher quatre. Le verdict s'adapte au nombre d'écrans.

## R4 - deux liaisons à la fois

La question de [`reseau.md`](../reseau.md) §8.5. Une fausse Game Boy émet son réseau et l'image, à
la taille et au rythme du vrai sniffer, et rejoint en même temps le central, joué par ton PC. Un
faux écran compte les images perdues et les gels.

### Une fois pour toutes

1. **Le réseau du central** : le 2,4 GHz de ta box, en WPA2 (ou WPA2/WPA3), **sur un canal fixé**
   dans sa page de réglages, le 11 de préférence. Le PC est sur la même box, en câble ou en WiFi,
   pas sur le réseau « invités ». Mettre son nom et son mot de passe dans
   `firmware/include/secrets.h` (`CENTRAL_SSID`, `CENTRAL_MOT_DE_PASSE`), puis compiler.

   Sans la box : le point d'accès mobile de Windows, réglé sur 2,4 GHz, son économie d'énergie
   coupée. Moins bien : Windows choisit le canal, et peut en changer quand on le rallume.
2. **Le pare-feu**, dans un PowerShell administrateur :

   ```powershell
   New-NetFirewallRule -DisplayName "Central Game Boy" -Direction Inbound -Protocol UDP -LocalPort 4246 -Action Allow
   ```

   Si Windows demande au premier lancement d'autoriser Python, accepter : un refus l'emporterait
   sur cette règle. À la fin du banc : `Remove-NetFirewallRule -DisplayName "Central Game Boy"`.
3. **Flasher**, un seul Pico branché à la fois : `banc_fausse_gb.uf2` sur l'un,
   `banc_faux_ecran.uf2` sur l'autre. Puis les deux reliés au PC en USB, à un ou deux mètres l'un
   de l'autre. Sous WSL2, les deux attachés par `usbipd` (une fenêtre chacun, voir la fin de
   [`installer.sh`](../installer.sh)).

### Première partie : une Game Boy, un écran

**Régler.** La fausse Game Boy cherche le central une fois, et garde son adresse radio et son canal :

```sh
./tools/banc.py ports              # une fausse_gb, un faux_ecran
./tools/banc.py gb chercher        # « central trouvé : canal 11, -48 dBm... »
./tools/banc.py gb canal 11        # l'image sur le canal trouvé
```

Chaque réglage est gardé en flash et redémarre la carte ; l'écran la retrouve en 10 à 15 s.
`./tools/banc.py gb h` montre les réglages en cours.

**Lancer le central**, dans une autre fenêtre WSL2, et le laisser tourner. C'est `python.exe`, le
Python de Windows ; `python3` serait celui de WSL2, que les Pico n'atteignent pas :

```sh
python.exe "$(wslpath -w tools/faux_central.py)"
```

**Mesurer.** Dix minutes par cas, 15 s d'attente après chaque réglage. L'affichage doit montrer
`1 écran(s)`, et `central joint` sauf pour la référence.

| Cas | Réglage | Pendant la mesure |
|---|---|---|
| **sans central**, la référence | `gb central 0` | rien |
| **central allumé** | `gb central 1` | rien ; le central affiche `Game Boy XXXX` toutes les 5 s |
| **central éteint puis rallumé** | `gb central 1` | vers 200 s, **couper le WiFi 2,4 GHz de la box** ; vers 400 s, le rallumer. Fermer le programme ne suffit pas : c'est l'absence du réseau qui fait chercher |
| **central sur un autre canal** | `gb central 1`, puis `gb canal 1` | rien ; ensuite, remettre `gb canal 11` |
| **en balayant** | `gb central 2` | la même coupure que plus haut |

```sh
./tools/banc.py gb central 0
./tools/banc.py mesure --duree 600 --sortie r4-sans.log
./tools/banc.py gb central 1
./tools/banc.py mesure --duree 600 --sortie r4-allume.log
./tools/banc.py mesure --duree 600 --sortie r4-coupure.log        # couper, puis rallumer
./tools/banc.py gb canal 1
./tools/banc.py mesure --duree 600 --sortie r4-canal.log
./tools/banc.py gb canal 11
./tools/banc.py gb central 2
./tools/banc.py mesure --duree 600 --sortie r4-balayage.log       # couper, puis rallumer
```

**Le verdict** :

```sh
./tools/banc.py verdict r4-allume.log       # un cas en détail
./tools/banc.py comparer r4-*.log           # tous, contre la référence
```

L'outil reconnaît chaque cas à ce que la carte a vécu, pas au nom du fichier. Trois issues :

- **TENU** : central allumé, puis éteint et rallumé, l'écran ne gèle pas plus que sans central ;
- **NON TENU** : passer à la solution de repli de `reseau.md` §8.5 ;
- **NON CONCLUANT** : un cas manque ou n'a pas eu lieu (❔ dit lequel et pourquoi), ou la référence
  gèle déjà. À refaire.

Seuls ces trois premiers cas décident. L'autre canal et le balayage disent si les deux règles du
§8.5, même canal et jamais de balayage, sont vraiment nécessaires.

**Si ça coince** :

| Ce que tu vois | Cause probable |
|---|---|
| `central NONET` | box éteinte, ou son canal a changé : refaire `gb chercher` |
| `central BADAUTH` | mot de passe de `secrets.h`, ou box en WPA3 seul |
| `central relié`, jamais `joint` | le programme ne répond pas : `python.exe` ? pare-feu ? réseau « invités » ? |
| `ATTENTION : c'est aussi le sous-reseau de l'image` | la box distribue des adresses en 192.168.4.x : en changer |

### Deuxième partie : changer de Game Boy

Avec un 3e Pico : `banc_fausse_gb.uf2` sur deux Pico, `banc_ecran_paires.uf2` sur le troisième. Les
deux Game Boy portent alors un nom propre, `gb-image-XXXX`. La commande `gb` parle aux deux à la
fois :

```sh
./tools/banc.py gb chercher
./tools/banc.py gb canal 11
./tools/banc.py gb nom 1
./tools/banc.py gb central 1
```

Lancer le central en mode alterné : dès qu'il voit l'écran et les deux Game Boy, il fait passer
l'écran de l'une à l'autre toutes les 20 s, 20 fois.

```sh
python.exe "$(wslpath -w tools/faux_central.py)" --alterner 20 --fois 20
```

Aussitôt, dans l'autre fenêtre :

```sh
./tools/banc.py mesure --duree 480 --sortie r4-paires.log
./tools/banc.py verdict r4-paires.log
```

Le verdict donne le temps sans image, de la dernière de l'ancienne Game Boy à la première de la
nouvelle, et ce que prend chaque étape. Pour revenir à la première partie : `gb nom 0`.

### Ce que ce banc ne montre pas

- **Le vrai sniffer** capture en même temps : à vérifier ensuite sur la console.
- **Le pilote peut balayer de lui-même.** Après un échange de clés interrompu ou un refus de
  sécurité, il relance une recherche sur tous les canaux
  (`cyw43_ll_wifi_rejoin`), que le firmware ne peut pas empêcher. Un gel isolé pendant une
  association peut venir de là.
- **L'itinérance** : reliée, la puce peut chercher seule un meilleur point d'accès. Le banc le lui
  interdit (`roam_off`) et relit le réglage ; ⚠️ si elle ne le confirme pas.
  `gb itinerance 1` la rétablit, pour comparer.

## R3 — le bus de la console

**Câbler.** GP6 de toutes les cartes ensemble (SDA), GP7 ensemble (SCL), les masses
ensemble ; une seule paire de 4,7 kΩ, de SDA et de SCL vers le 3V3 d'une des cartes.
`banc_bus_maitre.uf2` sur l'une, les trois esclaves sur les autres.

```sh
./tools/banc.py mesure --duree 3600 --sortie r3.log
./tools/banc.py verdict r3.log
```

Cinquante fois par seconde, le maître écrit un ordre à chaque esclave et lit son état. Chaque
esclave recalcule le contenu attendu d'après le numéro de l'ordre : un message intact au CRC
mais faux serait vu aussi.

## Lire le verdict

✅ tenu, ⚠️ à surveiller, ❌ non tenu, ❔ pas éprouvé (R4) ; puis `R1 TENU` ou `R1 NON TENU`. Les seuils sont en
tête de [`tools/banc.py`](tools/banc.py), avec ce qui les justifie : ce sont des
propositions, écrites avant la mesure. Les résultats vont dans [`reseau.md`](../reseau.md),
et le plan de canaux retenu avec eux.

## Contenu

| Chemin | Contenu |
|---|---|
| `firmware/commun/banc.h` | le format `BNC1` : en-tête, profils de trafic, seaux des retards, bilan d'un client |
| `firmware/commun/bus_console.h` | le bus de la console : adresses, ordre, état, CRC. **Fait foi** |
| `firmware/commun/` | la radio (point d'accès, client à adresse fixe), les réglages en flash, la console |
| `firmware/radio/` | point d'accès, client, faux écran ; fausse Game Boy et écran à paires de R4 |
| `firmware/bus/` | maître et esclave du bus |
| `firmware/test/` | les tests sur PC du bus, du banc et de R4 |
| `tools/banc.py` | réglages, enregistrement, verdict, comparaison ; enregistrements fabriqués |
| `tools/faux_central.py` | R4 : le central, sur le PC. Lit le format de [`appairage/`](../appairage/) |
| `tools/test_banc.py`, `tools/test_faux_central.py` | les tests des outils |
| `tools/console.py`, `tools/flash.sh` | copiés du module son |

## Vérifié sans carte

```sh
cd firmware/test
g++ -std=c++20 -O2 -Wall -Wextra -I../commun -I../bus test_bus_console.cpp -o /tmp/test_bus_console && /tmp/test_bus_console
g++ -std=c++20 -O2 -Wall -Wextra -I../commun test_banc.cpp -o /tmp/test_banc && /tmp/test_banc
g++ -std=c++20 -O2 -Wall -Wextra -I../commun -I../../../appairage/commun test_r4.cpp -o /tmp/test_r4 && /tmp/test_r4
cd ../.. && python3 tools/test_banc.py && python3 tools/test_faux_central.py
```

- **Le bus** : le CRC est celui du SMBus (« 123456789 » → 0xF4) ; sur les 256 numéros et
  les trois adresses, chaque bit retourné et chaque adresse croisée fait refuser le message.
- **Le banc** : tailles des formats, seaux des retards, suivi de numérotation, cadence des
  tranches, débits de 11,2 et 6,2 Mbit/s.
- **L'outil** : les seaux sont ceux de `banc.h` ; chaque champ qu'il lit est bien imprimé par
  les firmwares, sniffer compris ; sur des enregistrements fabriqués, les scénarios « bon »
  sont tenus et chaque défaut des scénarios « mauvais » est vu.
- **R4** : la fausse capture tient l'heure de la console et perd ce que le vrai sniffer
  perdrait ; l'écran compte juste images, pertes et gels ; une association bloquée est
  relancée ; un ordre répété ou en retard ne défait rien. Les cas fabriqués sont tous
  reconnus, et un cas qui n'a pas eu lieu n'est jamais dit tenu.
- **Le faux central** répond, répète un ordre sans confirmation et alterne deux Game Boy,
  contre de faux appareils et par une vraie socket. Sous Linux : pas essayé sous Windows.
- **Les quinze firmwares** se compilent sans avertissement (pico-sdk 2.3.1) ; le sniffer aussi, avec et sans
  `POINT_ACCES`. Sans l'option, son binaire est **identique octet pour octet** à celui
  d'avant la modification.

Rien de ce qui touche la radio n'a tourné : c'est le travail du banc lui-même.
