# Appairage - qui est là, et qui va avec qui

Les appareils se présentent à un central ; son panneau montre qui est allumé et décide quel écran
va avec quelle Game Boy. L'architecture et les règles sont dans [`reseau.md`](../reseau.md), §8.

**État au 28/12/2026 :** le format des messages, `PAI1`, et le central avec sa page sont écrits.
La logique d'appairage de l'écran et de la Game Boy aussi, en C++ ; les firmwares ne l'incluent pas
encore. Tout a été éprouvé en simulation, jamais avec un Pico.

| Chemin | Contenu |
|---|---|
| `commun/pai1.h` | le format, octet par octet, pour les Pico. **Fait foi** |
| `commun/*.hpp` | **la logique des Pico**, écran et Game Boy, à inclure telle quelle : [mode d'emploi et choix](commun/README.md) |
| `tools/pai1.py` | le même en Python |
| `central/central.py` | **le central** : UDP 4246 et page web. `registre.py` a la logique, `serveur.py` les ports, `stockage.py` la mémoire, `page.html` le panneau |
| `simulation/simuler.py` | **le central avec des appareils simulés**, à piloter dans le navigateur. `appareils.py` suit les règles de `reseau.md` §8.2 |
| `test/vecteurs.txt` | 9 paquets justes et 28 mal formés, avec leur verdict, lus par les deux tests du format |
| `test/test_*.py`, `test/test_pai1.cpp` | les tests du format et du central |
| `test/simulation.cpp`, `test/test_memoire.cpp` | les tests de la logique des Pico, [décrits à part](commun/README.md#tester-sur-pc) |

Il faut Python 3.9 ou plus récent, et rien d'autre.

## Essayer : un écran, deux Game Boy simulés

Depuis PowerShell, dans ce dossier :

```powershell
py simulation\simuler.py
```

Si le dépôt est dans WSL2, depuis son terminal : `python.exe "$(wslpath -w simulation/simuler.py)"`
avec le Python de Windows, ou simplement `python3 simulation/simuler.py` (la simulation reste sur
la machine, WSL2 lui convient). La page est à <http://127.0.0.1:8246> ; Ctrl-C arrête tout.

| Geste | Ce que la page doit montrer |
|---|---|
| Ouvrir la page | l'écran « En attente : sans Game Boy », deux Game Boy « Allumée » |
| Dans le menu de l'écran, choisir `Game Boy 1A2B` | « Allumé, relié à Game Boy 1A2B » |
| En bas, éteindre puis rallumer l'écran | « Éteint (appairé à...) » après 5 s, puis relié à la même |
| Éteindre la Game Boy 1 | l'écran disparaît (« Éteint » : il passait par elle), puis, au bout d'une dizaine de secondes, « En attente : cherche Game Boy 1A2B » |
| La rallumer | relié de nouveau, en moins de 10 s |
| Éteindre et rallumer la Game Boy 2 | rien ne change pour l'écran |
| Éteindre le central, puis le rallumer | un bandeau ; les appareils continuent ; tout réapparaît |
| Choisir `Game Boy 3C4D` | l'écran passe à la 2 ; la 1 affiche « écrans 0/4 » |
| Écran éteint, choisir une autre Game Boy | « Ordre en attente », avec « Annuler l'ordre » ; il part au rallumage |

En bas de page, on peut aussi mettre un appareil hors de portée d'un autre et perdre des paquets.
Pour le refus du 5e écran : `py simulation\simuler.py --ecrans 5 --neuf`, appairer quatre écrans à la
même Game Boy, puis essayer le cinquième.

La simulation garde ses paires et ses noms d'un lancement à l'autre ; `--neuf` les oublie.

## Le vrai central

```powershell
py central\central.py --navigateur
```

- **Sous Windows, le Python de Windows** : derrière le NAT de WSL2, les diffusions des Pico
  n'arriveraient pas (`reseau.md` §8.4).
- Le pare-feu doit laisser entrer l'UDP 4246. Dans un PowerShell administrateur, une fois :
  `New-NetFirewallRule -DisplayName "Game Boy central" -Direction Inbound -Protocol UDP -LocalPort 4246 -Action Allow`
- Sur un Raspberry Pi : `python3 central/central.py --web-adresse 0.0.0.0`. **La page n'a pas de
  mot de passe** : quiconque est sur ce réseau peut changer les paires. Sans cette option, elle
  n'est ouverte qu'à la machine du central.
- Les noms et les ordres en attente sont dans
  `%LOCALAPPDATA%\gameboy-destructuree\central.json` (Linux : `~/.local/share/gameboy-destructuree/`).

### Ce que le central décide, là où `reseau.md` ne disait rien

- Un ordre porte un numéro plus grand que le dernier appliqué **et** que tous ceux déjà donnés :
  remplacer un ordre non confirmé ne réutilise pas son numéro.
- Un ordre que l'écran dit périmé, ou qu'il n'a pas pu écrire en flash, est abandonné et la page
  le dit. Il n'est jamais renuméroté tout seul.
- Les 4 places d'une Game Boy comptent les écrans éteints qui y sont appairés et les ordres en
  attente. Un écran qui doit en partir la compte jusqu'à sa confirmation.
- Un appareil éteint et abandonné se retire de la liste ; sa propre paire n'en est pas changée.

## Tester sur PC

```sh
cd appairage
python3 -m unittest discover -s test      # tout le Python, 15 s ; Windows : py -m ...
g++ -std=c++20 -O2 -Wall -Wextra -Icommun test/test_pai1.cpp -o /tmp/test_pai1
/tmp/test_pai1 test/vecteurs.txt
```

`test/test_exemple.py` déroule l'exemple complet (un écran, deux Game Boy, chaque appareil et le
central éteints et rallumés, passage de la 1 à la 2), sans pertes puis avec 20 % de paquets perdus.

Vérifié pour le format : les deux langages fabriquent les mêmes octets, et acceptent ou refusent les mêmes
paquets ; un paquet tronqué ou trop long est refusé ; un message ne se relaie qu'une fois.

Pour les confronter sur des paquets abîmés au hasard :

```sh
python3 test/test_pai1.py --melange 200000 /tmp/melange.txt
/tmp/test_pai1 /tmp/melange.txt
```

200 000 paquets, même verdict des deux côtés (28/12/2026).
