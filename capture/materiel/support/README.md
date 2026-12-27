# Support du sniffer, à la place de l'écran

Un boîtier imprimé en 3D qui tient le Pico 2 W et ses connecteurs Dupont sur la façade de la
Pocket, là où était l'écran. Le câblage ne change pas : fils soudés sur la console, connecteurs
femelles sur les barrettes du Pico.

![Le support monté sur la façade](../docs/support_monte.png)

**État : dessiné et contrôlé par calcul le 27/12/2026, jamais imprimé.** Les cotes de la console sont
supposées : faire les mesures du §2 avant d'imprimer le corps.

## 1. Comment ça tient

![Vue éclatée](../docs/support_eclate.png)

- **Le corps** se pose dans le logement de la vitre. Il suppose donc que la vitre est retirée.
- **Quatre taquets**, vissés depuis l'intérieur de la coque, le serrent contre la façade. Rien
  n'est percé ni collé, et aucune pointe de vis n'est tournée vers la carte de la console.
- **Le peigne** se glisse entre les fils, sous les connecteurs. Un connecteur ne peut plus
  descendre de sa broche : c'est lui qui règle les déconnexions. Un fil qu'on tire tire sur le peigne.
- **Le couvercle** plaque le Pico par ses quatre coins. Il laisse libres la prise USB, le bouton
  BOOTSEL, la LED et l'antenne. On sort le Pico par là, sans rouvrir la console.

**Il dépasse d'environ 24 mm devant la façade.** Un connecteur Dupont de 14 mm, sa barrette et le
Pico font déjà 17,5 mm, et le Pico, long de 51 mm, ne passe sans doute pas dans l'ouverture. Pour un montage plat,
il faudrait souder les fils directement sur le Pico, sans barrettes.

![Coupe](../docs/support_coupe.png)

## 2. À mesurer avant d'imprimer

| # | Mesure | Cote du script | Supposée |
|---|---|---|---|
| 1 | Logement de la vitre : largeur, hauteur, rayon des coins | `VITRE_L`, `VITRE_H`, `VITRE_R` | 66 × 56, coins de 3 |
| 2 | Ouverture de la coque, au fond de ce logement : largeur, hauteur ; son décalage si elle n'est pas centrée | `OUV_L`, `OUV_H`, `OUV_DX`, `OUV_DY` | 50 × 45, centrée |
| 3 | Épaisseur de la coque au bord de l'ouverture | `COQUE_E` | 1,2 |
| 4 | Hauteur libre entre le dessous de la coque et la carte de la console : une boulette de pâte à modeler, coque refermée | `INTERIEUR` | 5 |
| 5 | Un connecteur femelle : sa longueur ; le diamètre du fil | `DUPONT_H`, `FIL_D` | 14 ; 1,4 |
| 6 | Le Pico : barrettes soudées **côté opposé aux composants** ; plastique de la barrette ; ce qui dépasse des soudures au-dessus | `BARRETTE_H`, `SOUDURE_H` | oui ; 2,54 ; 1,5 |

À regarder aussi : pas de nervure de la coque à moins de 4 mm au-dessus et au-dessous de
l'ouverture, là où prennent les taquets ; et assez de longueur de fil pour sortir de 30 mm environ
devant la façade, le temps de brancher.

## 3. D'où viennent les cotes

| Cote | Valeur | Source |
|---|---|---|
| Pico 2 W : carte, broches, trous de fixation, prise USB | 51 × 21 × 1 mm ; pas de 2,54, rangées à 17,78 ; trous à 2 mm du bout, écartés de 11,4 ; prise de 8 mm, qui dépasse de 1,3 | **vérifié** : [datasheet](https://datasheets.raspberrypi.com/picow/pico-2-w-datasheet.pdf), §2, figure 3 |
| Image de l'écran d'origine | 48,5 × 43,5 mm | [Bulbapedia](https://bulbapedia.bulbagarden.net/wiki/Game_Boy_Pocket) ; ne donne que l'ordre de grandeur de l'ouverture |
| Vitre | environ 66 × 56 mm | un vendeur de vitres, [eXtremeRate](https://www.extremerate.com/products/grey-plastic-protective-lens-screen-for-gameboy-pocket-gbp-gpaj0011gc) : **à mesurer** |
| Tout le reste du §2 | | **supposé**, ou dimension courante des connecteurs Dupont |

Dans [`gen_support.py`](gen_support.py), les cotes vérifiées (`V`), supposées (`S`) et les choix
de conception (`C`) sont dans trois blocs séparés, en tête.

## 4. Régénérer avec tes mesures

```bash
pip install numpy trimesh manifold3d shapely mapbox_earcut matplotlib
python3 gen_support.py OUV_L=52 OUV_H=47     # essaie des cotes, sans rien écrire
python3 gen_support.py                       # après les avoir reportées dans le bloc S
```

Le script refuse d'exporter si deux pièces se traversent, si le Pico ne peut plus sortir, si les
taquets ne prennent plus sous la coque ou si les fils n'ont plus de passage.
`USB_A_DROITE = 0` met la prise à gauche.

## 5. Imprimer

PLA ou PETG, couches de 0,2 mm, 3 périmètres, **sans support** : chaque STL est déjà posé à plat.

| Ordre | Pièce | Quantité | Ce qu'on vérifie |
|---|---|---|---|
| 1 | `gabarit.stl`, 1 mm d'épaisseur | 1 | il tombe dans le logement de la vitre ; ses quatre trous et son passage de fils sont dans l'ouverture |
| 2 | `peigne.stl` | 1 | ses fentes acceptent les fils, connecteurs branchés sur le Pico |
| 3 | `taquet.stl` | 4 | la marche entre dans l'ouverture, l'aile passe sous la coque |
| 4 | `corps.stl`, `couvercle.stl` | 1 | |

Visserie : 4 vis M3 × 8 à tête fraisée pour les taquets, 4 vis M3 × 8 à tête cylindrique pour le
couvercle. Elles se vissent directement dans le plastique, sans forcer.

## 6. Monter

1. Console éteinte, piles retirées, coque ouverte. Poser le corps sur la façade, passage de la
   prise USB à droite, puis visser les quatre taquets depuis l'intérieur : la marche dans
   l'ouverture, l'aile sous la coque. La tête de vis doit être noyée dans le taquet.
2. Faire sortir les fils par le corps, entre les taquets, et refermer la console sans les pincer.
3. Brancher les connecteurs sur le Pico, composants vers toi. Prise USB à droite, GP0 à GP5 sont
   en haut à droite.
4. Présenter le peigne sous les connecteurs et faire entrer chaque fil dans sa fente.
5. Descendre le tout dans le corps, en repoussant le mou des fils dans la console. Le Pico
   doit reposer sur ses quatre plots.
6. Visser le couvercle, brancher l'USB, puis vérifier l'image avant de jouer.
