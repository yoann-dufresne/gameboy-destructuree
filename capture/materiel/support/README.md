# Support du sniffer, à la place de l'écran

Un boîtier imprimé en 3D qui tient le Pico 2 W et ses connecteurs Dupont sur la façade de la
Pocket, là où était l'écran. Le câblage ne change pas : fils soudés sur la console, connecteurs
femelles sur les barrettes du Pico.

![Le support monté sur la façade](../docs/support_monte.png)

**État : dessiné le 27/12/2026, repris le 30/12/2026 sur les mesures de Yoann ; prototype à
imprimer.** Les pièces sont contrôlées par calcul, pas encore à l'impression.

## 1. Comment ça tient

![Vue éclatée](../docs/support_eclate.png)

- **Le corps** se pose dans le logement de la vitre. Il suppose donc que la vitre est retirée.
- **Quatre taquets**, vissés depuis l'intérieur de la coque, le serrent contre la façade. Rien
  n'est percé ni collé, et aucune pointe de vis n'est tournée vers la carte de la console.
- **Le peigne** se glisse entre les fils, sous les connecteurs. Un connecteur ne peut plus
  descendre de sa broche : c'est lui qui règle les déconnexions. Un fil qu'on tire tire sur le peigne.
- **Le couvercle** plaque le Pico par ses quatre coins. Il laisse libres la prise USB, le bouton
  BOOTSEL, la LED et l'antenne. On sort le Pico par là, sans rouvrir la console.

**Il dépasse d'environ 25 mm devant la façade.** Un connecteur Dupont de 14 mm, sa barrette et le
Pico font déjà 17,5 mm, et le Pico, long de 51 mm, ne passe sans doute pas dans l'ouverture. Pour un montage plat,
il faudrait souder les fils directement sur le Pico, sans barrettes.

![Coupe](../docs/support_coupe.png)

## 2. Les cotes de la console et du câblage

| Cote | Valeur | D'où elle vient |
|---|---|---|
| Logement de la vitre | 66 × 56 mm | mesuré, 29/12/2026 |
| Ouverture de la coque | 50 × 45 mm | mesuré |
| Épaisseur de la coque | 1,2 mm | mesuré |
| Barrettes du Pico, côté opposé aux composants | 2,5 mm de plastique dessous, 2 mm de soudure dessus | mesuré |
| Vitre retirée, pas de nervure autour de l'ouverture | | vérifié |
| Hauteur libre sous la coque ; longueur d'un connecteur | 4 mm ; 12 mm | **à confirmer** : la réponse, « 412, 2,5 », est lue « 4 », puis « 12 ; 2,5 » |
| Rayon des coins du logement | 5 mm ; 15 mm en bas à droite, vu de face | **supposé**, large exprès : tout coin moins arrondi convient, avec un petit jour |
| Ouverture centrée dans le logement | oui | **supposé** ; le gabarit le montre ; un décalage se corrige par `OUV_DX` et `OUV_DY` |
| Fil avec son isolant | 1,5 mm | **supposé** : un fil de 2,5 mm n'entrerait pas dans un connecteur au pas de 2,54 mm |

**La longueur du connecteur ne bloque rien.** Le corps accepte 12 comme 14 mm, la longueur
courante ; seul le peigne change, et il y en a un pour chacune : `peigne_12.stl` et `peigne_14.stl`.

## 3. Les cotes de référence

| Cote | Valeur | Source |
|---|---|---|
| Pico 2 W : carte, broches, trous de fixation, prise USB | 51 × 21 × 1 mm ; pas de 2,54, rangées à 17,78 ; trous à 2 mm du bout, écartés de 11,4 ; prise de 8 mm, qui dépasse de 1,3 | **vérifié** : [datasheet](https://datasheets.raspberrypi.com/picow/pico-2-w-datasheet.pdf), §2, figure 3 |
| Image de l'écran d'origine | 48,5 × 43,5 mm | [Bulbapedia](https://bulbapedia.bulbagarden.net/wiki/Game_Boy_Pocket) ; ne donne que l'ordre de grandeur de l'ouverture |
| Vitre | environ 66 × 56 mm | un vendeur, [eXtremeRate](https://www.extremerate.com/products/grey-plastic-protective-lens-screen-for-gameboy-pocket-gbp-gpaj0011gc) ; confirmé par la mesure du §2 |

Dans [`gen_support.py`](gen_support.py), les cotes de la datasheet (`V`), mesurées (`M`),
supposées (`S`) et les choix de conception (`C`) sont dans quatre blocs séparés, en tête.

## 4. Régénérer avec d'autres cotes

```bash
pip install numpy trimesh manifold3d shapely mapbox_earcut matplotlib
python3 gen_support.py OUV_L=52 OUV_H=47     # essaie des cotes, sans rien écrire
python3 gen_support.py                       # après les avoir reportées en tête du script
```

Le script refuse d'exporter si deux pièces se traversent, si le Pico ne peut plus sortir, si les
taquets ne prennent plus sous la coque ou si les fils n'ont plus de passage.
`USB_A_DROITE = 0` met la prise à gauche.

## 5. Imprimer

PLA ou PETG, couches de 0,2 mm, 3 périmètres, **sans support** : chaque STL est déjà posé à plat.

| Ordre | Pièce | Quantité | Ce qu'on vérifie |
|---|---|---|---|
| 1 | `gabarit.stl`, 1 mm d'épaisseur | 1 | il tombe dans le logement de la vitre ; ses quatre trous et son passage de fils sont dans l'ouverture |
| 2 | `peigne_12.stl`, ou `peigne_14.stl` si tes connecteurs font 14 mm | 1 | ses fentes acceptent les fils, connecteurs branchés sur le Pico |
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
