# Appairage - qui est là, et qui va avec qui

Les appareils se présentent à un central ; son panneau montre qui est allumé et décide quel écran
va avec quelle Game Boy. L'architecture et les règles sont dans [`reseau.md`](../reseau.md), §8.

**État au 28/12/2026 :** le format des messages, `PAI1`, est écrit et éprouvé sur PC, et le
[banc R4](../banc-reseau/README.md#r4---deux-liaisons-à-la-fois) s'en sert. Le central et la
logique des Pico restent à faire.

| Chemin | Contenu |
|---|---|
| `commun/pai1.h` | le format, octet par octet, pour les Pico. **Fait foi** |
| `tools/pai1.py` | le même en Python, pour le central et les outils du PC ; bibliothèque standard seulement |
| `test/vecteurs.txt` | 9 paquets justes et 28 mal formés, avec leur verdict, lus par les deux tests |
| `test/test_pai1.py`, `test/test_pai1.cpp` | les tests |

## Tester sur PC

```sh
cd appairage
python3 test/test_pai1.py
g++ -std=c++20 -O2 -Wall -Wextra -Icommun test/test_pai1.cpp -o /tmp/test_pai1
/tmp/test_pai1 test/vecteurs.txt
```

Vérifié : les deux langages fabriquent les mêmes octets, et acceptent ou refusent les mêmes
paquets ; un paquet tronqué ou trop long est refusé ; un message ne se relaie qu'une fois.

Pour les confronter sur des paquets abîmés au hasard :

```sh
python3 test/test_pai1.py --melange 200000 /tmp/melange.txt
/tmp/test_pai1 /tmp/melange.txt
```

200 000 paquets, même verdict des deux côtés (28/12/2026).
