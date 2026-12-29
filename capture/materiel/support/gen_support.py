#!/usr/bin/env python3
"""
Support du sniffer : tient le Pico 2 W et ses connecteurs Dupont a la place de l'ecran de la Pocket.

Quatre pieces : le corps, pose dans le logement de la vitre ; quatre taquets, qui le serrent par
l'interieur de la coque ; le peigne, qui bloque les connecteurs contre le Pico ; le couvercle.
S'y ajoute un gabarit, a imprimer d'abord : la semelle du corps, en 1 mm d'epaisseur.

Repere : console vue de face, x vers la droite, y vers le haut, z vers le joueur.
z = 0 au fond du logement de la vitre ; x = y = 0 au centre de ce logement. Cotes en mm.

Sorties (dans ce dossier) :
  stl/*.stl                 pieces dans leur orientation d'impression, sans support
  ../docs/support_*.png     vues

    python3 gen_support.py                      (controle tout avant d'exporter)
    python3 gen_support.py OUV_L=52 OUV_H=47    (essaie d'autres cotes, sans rien ecrire)

Dependances : numpy, trimesh, manifold3d, shapely, mapbox_earcut, matplotlib.
"""
import os
import sys

import numpy as np
import trimesh
from shapely.geometry import Point, box
from shapely.ops import unary_union

ICI = os.path.dirname(os.path.abspath(__file__))
STL = os.path.join(ICI, 'stl')
DOCS = os.path.normpath(os.path.join(ICI, '..', 'docs'))

# ===================================================================================== COTES
# 1. VERIFIEES : datasheet du Pico 2 W, section 2, figures 3 et 5. Ne pas toucher.
V = dict(
    PICO_L=51.0, PICO_W=21.0, PICO_E=1.0,
    PAS=2.54, RANGEES=17.78,            # pas des broches ; ecart entre les deux rangees
    TROU_X=2.0, TROU_Y=11.4 / 2,        # trous de fixation : distance au bout ; a l'axe
    USB_W=8.0, USB_DEPASSE=1.3,
)

# 2. MESUREES par Yoann sur sa console et son cablage, le 29/12/2026 (README.md, section 2).
M = dict(
    VITRE_L=66.0, VITRE_H=56.0,         # logement de la vitre
    OUV_L=50.0, OUV_H=45.0,             # ouverture de la coque
    COQUE_E=1.2,                        # epaisseur de la coque au fond du logement
    BARRETTE_H=2.5,                     # epaisseur du plastique de la barrette, sous le Pico
    SOUDURE_H=2.0,                      # ce qui depasse au-dessus du Pico, hors prise USB
)

# 3. SUPPOSEES, ou lues dans une reponse ambigue : la piece est faite pour tolerer une erreur.
S = dict(
    VITRE_R=5.0, VITRE_R_BD=15.0,       # rayon des coins, et de celui en bas a droite, different :
                                        # tout coin moins arrondi que ca convient
    VITRE_P=1.0,                        # profondeur du logement (ne sert qu'aux vues)
    OUV_DX=0.0, OUV_DY=0.0,             # decalage du centre de l'ouverture / centre du logement
    INTERIEUR=4.0,                      # du dessous de la coque a la carte ; reponse "412" lue 4 et 12
    DUPONT_H=12.0,                      # longueur d'un connecteur femelle ; meme reponse
    DUPONT_MAX=14.0,                    # le corps accepte jusque-la ; le peigne rattrape la difference
    FIL_D=1.5,                          # diametre du fil avec son isolant
    FICHE_W=12.0, FICHE_H=8.5,          # surmoulage de la fiche micro-USB
)

# 4. CHOIX de conception.
C = dict(
    USB_A_DROITE=1,                     # 0 : prise USB a gauche
    JEU=0.3,                            # jeu par bord autour du Pico
    JEU_VITRE=0.3,                      # jeu par bord dans le logement de la vitre
    JEU_OUV=0.4,                        # jeu des taquets contre le bord de l'ouverture
    JEU_PEIGNE=0.3,                     # jeu entre le peigne et le bas des connecteurs
    SERRAGE=0.2,                        # le couvercle touche le Pico avant les parois
    SEMELLE=2.0, PAROI=2.0, PEIGNE=2.0, COUVERCLE=1.8,
    COL_W=9.0,                          # largeur des colonnes de vis, et des taquets
    COL_X=17.0,                         # leur position
    VIS_AVANT=2.6, VIS_PASSAGE=3.4, VIS_L=8.0,     # vis M3 x 8 dans le plastique
    FRAISURE=6.4,                       # tete fraisee M3
    TAQUET_E=2.0, TAQUET_DEBORD=3.0,    # epaisseur ; prise sous la coque
)

essais = [a for a in sys.argv[1:] if '=' in a]
for a in essais:
    cle, val = a.split('=')
    d = next((d for d in (M, S, C) if cle in d), None)
    if d is None:
        sys.exit('cote inconnue, ou verifiee donc fixe : ' + cle)
    d[cle] = float(val)
globals().update(V), globals().update(M), globals().update(S), globals().update(C)

# ------------------------------------------------------------------------------ cotes deduites
CAV_X, CAV_Y = PICO_L / 2 + JEU, PICO_W / 2 + JEU           # demi-cavite
EXT_X, EXT_Y = CAV_X + PAROI, CAV_Y + PAROI
Z_PEIGNE = SEMELLE
Z_PICO = Z_PEIGNE + PEIGNE + JEU_PEIGNE + DUPONT_MAX + BARRETTE_H       # dessous du Pico
Z_DESSUS = Z_PICO + PICO_E
Z_PAROI = Z_DESSUS - SERRAGE                                # haut des parois
H_PATIN = SOUDURE_H + 0.3
Z_COUV = Z_DESSUS + H_PATIN                                 # dessous du couvercle
Z_HAUT = Z_COUV + COUVERCLE
Y_VIS = OUV_H / 2 - JEU_OUV - 3.5                           # vis : au bord de l'ouverture
FEN_X, FEN_Y = CAV_X - 0.8, CAV_Y + 1.2                     # passage des fils dans la semelle
X_BROCHES = [(i - 9.5) * PAS for i in range(20)]            # broche 1 cote USB, a droite
VIS = [(sx * COL_X + OUV_DX, sy * Y_VIS + OUV_DY) for sx in (-1, 1) for sy in (-1, 1)]
LONGUEURS = sorted({DUPONT_H, DUPONT_MAX})                    # un peigne pour chacune
PROF_VIS = VIS_L - TAQUET_E - (COQUE_E - 0.2) + 1.0         # avant-trou sous le corps


# ===================================================================================== OUTILS
def prisme(poly, z0, z1):
    polys = getattr(poly, 'geoms', [poly])
    ms = [trimesh.creation.extrude_polygon(p, z1 - z0) for p in polys]
    m = ms[0] if len(ms) == 1 else trimesh.boolean.union(ms, engine='manifold')
    m.apply_translation([0, 0, z0])
    return m


def pave(x0, y0, z0, x1, y1, z1):
    return prisme(box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), z0, z1)


def cyl(x, y, d, z0, z1):
    return prisme(Point(x, y).buffer(d / 2, 24), z0, z1)


def cone(x, y, d0, d1, z0, z1):
    a = np.linspace(0, 2 * np.pi, 48, endpoint=False)
    pts = [(x + d / 2 * np.cos(t), y + d / 2 * np.sin(t), z)
           for d, z in ((d0, z0), (d1, z1)) for t in a]
    return trimesh.convex.convex_hull(np.array(pts))


def union(*ms):
    return trimesh.boolean.union(list(ms), engine='manifold')


def moins(a, *bs):
    return trimesh.boolean.difference([a] + list(bs), engine='manifold')


def commun(a, b):
    """Volume commun, en mm3."""
    m = trimesh.boolean.intersection([a, b], engine='manifold')
    return 0.0 if m.is_empty else abs(m.volume)


def logement(jeu):
    """Contour du logement de la vitre, vu de face : le coin en bas a droite a son propre rayon."""
    x, y = VITRE_L / 2 - jeu, VITRE_H / 2 - jeu
    out = []
    for sx, sy, r in ((1, 1, VITRE_R), (-1, 1, VITRE_R), (-1, -1, VITRE_R), (1, -1, VITRE_R_BD)):
        out.append(Point(sx * (x - r), sy * (y - r)).buffer(r, 32))
    return unary_union(out).convex_hull


def z_dupont(h):
    """Bas d'un connecteur de longueur h, branche a fond."""
    return Z_PICO - BARRETTE_H - h


def oriente(m):
    """Le bloc du Pico est dessine USB a droite ; un demi-tour le met a gauche."""
    m = m.copy()
    if not USB_A_DROITE:
        m.apply_transform(trimesh.transformations.rotation_matrix(np.pi, [0, 0, 1]))
    return m


# ===================================================================================== PIECES
def colonnes_2d():
    """Quatre colonnes, de la paroi jusqu'un peu au-dela de la vis."""
    out = []
    for x, y in VIS:
        s = 1 if y > OUV_DY else -1
        out.append(box(x - COL_W / 2, min(s * CAV_Y + s * 1.0, y + s * 4.0),
                       x + COL_W / 2, max(s * CAV_Y + s * 1.0, y + s * 4.0)))
    return out


def semelle_2d():
    contour = logement(JEU_VITRE)
    # le passage des fils ; aux deux bouts, une languette porte le peigne et les plots du Pico
    fen = box(-FEN_X, -FEN_Y, FEN_X, FEN_Y)
    for s in (-1, 1):
        fen = fen.difference(box(s * (CAV_X - 4.5), -7.0, s * (CAV_X + 1), 7.0))
    # sous les colonnes, la semelle reste pleine
    return contour.difference(fen.difference(unary_union(colonnes_2d())))


def corps():
    tour = box(-EXT_X, -EXT_Y, EXT_X, EXT_Y).difference(box(-CAV_X, -CAV_Y, CAV_X, CAV_Y))
    m = union(prisme(semelle_2d(), 0, SEMELLE),
              prisme(unary_union([tour] + colonnes_2d()), 0, Z_PAROI))
    # quatre plots sous les trous de fixation du Pico, contre les parois des bouts
    plots = [oriente(pave(s * (CAV_X - 2.4), t * 4.4, 0, s * (CAV_X + 0.5), t * 7.0, Z_PICO))
             for s in (-1, 1) for t in (-1, 1)]
    m = union(m, *plots)
    z_usb = Z_DESSUS + 1.3
    enc = [oriente(pave(CAV_X, -FICHE_W / 2, z_usb - FICHE_H / 2, EXT_X + 1, FICHE_W / 2, Z_HAUT + 5))]
    trous = []
    for x, y in VIS:
        trous += [cyl(x, y, VIS_AVANT, -1, PROF_VIS), cyl(x, y, VIS_AVANT, Z_PAROI - 8, Z_PAROI + 1)]
    return moins(m, *(enc + trous))


def peigne(h):
    """Pour des connecteurs de longueur h : plus ils sont courts, plus il est epais."""
    p = box(-CAV_X + 0.2, -CAV_Y + 0.2, CAV_X - 0.2, CAV_Y - 0.2)
    for s in (-1, 1):                   # degage les plots du Pico
        p = p.difference(box(s * (CAV_X - 2.7), -7.3, s * (CAV_X + 1), 7.3))
    f = FIL_D + 0.1
    y0 = RANGEES / 2 - f / 2
    for x in X_BROCHES:
        for s in (-1, 1):
            p = p.difference(box(x - f / 2, min(s * y0, s * 15), x + f / 2, max(s * y0, s * 15)))
    return oriente(prisme(p, Z_PEIGNE, z_dupont(h) - JEU_PEIGNE))


def couvercle():
    p = unary_union([box(-EXT_X, -EXT_Y, EXT_X, EXT_Y)] + colonnes_2d())
    plaque = prisme(p, Z_COUV, Z_HAUT)
    vides = [pave(4.0, -6.8, Z_COUV - 1, 19.0, 6.8, Z_HAUT + 1),              # BOOTSEL et LED
             pave(18.0, -4.2, Z_COUV - 1, EXT_X + 1, 4.2, Z_HAUT + 1),        # la prise USB
             pave(CAV_X, -FICHE_W / 2, Z_COUV - 1, EXT_X + 1, FICHE_W / 2, Z_HAUT + 1),
             pave(-CAV_X, -4.2, Z_COUV - 1, -4.0, 4.2, Z_HAUT + 1)]           # antenne, module radio
    m = moins(plaque, *[oriente(v) for v in vides])
    # quatre patins appuient sur le Pico, autour de ses trous de fixation
    patins = [oriente(pave(s * (PICO_L / 2 - 3.2), t * 4.5, Z_DESSUS, s * (PICO_L / 2 - 0.1), t * 7.0,
                           Z_COUV + 0.5)) for s in (-1, 1) for t in (-1, 1)]
    # et quatre entretoises, sur les colonnes, laissent SERRAGE avant de toucher
    entre = [cyl(x, y, 7.0, Z_PAROI + SERRAGE, Z_COUV + 0.5) for x, y in VIS]
    return moins(union(m, *(patins + entre)),
                 *[cyl(x, y, VIS_PASSAGE, Z_PAROI - 1, Z_HAUT + 1) for x, y in VIS])


def taquet(x=0.0, y=None, sens=1):
    """Une marche dans l'ouverture, une aile sous la coque. La tete de vis est noyee dans l'aile."""
    y = Y_VIS if y is None else y
    ep = COQUE_E - 0.2                  # 0,2 mm de moins que la coque : c'est elle qu'on serre
    bas = -ep - TAQUET_E
    marche = pave(x - COL_W / 2, y - 3.5, bas, x + COL_W / 2, y + 3.5, 0)
    a, b = y - sens * 3.5, y + sens * (3.5 + JEU_OUV + TAQUET_DEBORD)
    aile = pave(x - COL_W / 2, a, bas, x + COL_W / 2, b, -ep)
    return moins(union(marche, aile), cyl(x, y, VIS_PASSAGE, bas - 1, 1),
                 cone(x, y, FRAISURE + 0.2, 0.2, bas - 0.1, bas - 0.1 + FRAISURE / 2))


def taquets():
    """Les quatre, en place : l'aile plaquee sous la coque, 0,2 mm de vide sous le corps."""
    out = [taquet(x, y, 1 if y > OUV_DY else -1) for x, y in VIS]
    for t in out:
        t.apply_translation([0, 0, -0.2])
    return out


def nom_peigne(h):
    return 'peigne_%g' % h


def gabarit():
    """Les 1 mm du bas du corps : verifie le logement, l'ouverture et la place des vis."""
    return moins(prisme(semelle_2d(), 0, 1.0), *[cyl(x, y, VIS_PASSAGE, -1, 2) for x, y in VIS])


# ===================================================================================== MAQUETTES
def pico():
    m = [pave(-PICO_L / 2, -PICO_W / 2, Z_PICO, PICO_L / 2, PICO_W / 2, Z_DESSUS),
         pave(PICO_L / 2 - 5.0, -USB_W / 2, Z_DESSUS - 0.01, PICO_L / 2 + USB_DEPASSE, USB_W / 2,
              Z_DESSUS + 2.7)]
    for s in (-1, 1):
        y = s * RANGEES / 2
        m.append(pave(-25.4, y - 1.27, Z_PICO - BARRETTE_H, 25.4, y + 1.27, Z_PICO + 0.01))
        for x in X_BROCHES:             # les pointes soudees, au-dessus
            m.append(pave(x - 0.32, y - 0.32, Z_DESSUS - 0.01, x + 0.32, y + 0.32, Z_DESSUS + SOUDURE_H))
    return oriente(union(*m))


def duponts(h):
    m = [pave(-25.4, s * RANGEES / 2 - 1.27, z_dupont(h), 25.4, s * RANGEES / 2 + 1.27,
              Z_PICO - BARRETTE_H) for s in (-1, 1)]
    return oriente(union(*m))


def fils(z0, z1, broches=range(20), rangees=(-1, 1)):
    """broche i = 19 cote USB ; rangee +1 = broches 1 a 20 (GP0 cote USB, prise a droite)."""
    return oriente(union(*[cyl(X_BROCHES[i], s * RANGEES / 2, FIL_D, z0, z1)
                           for i in broches for s in rangees]))


def ouverture_2d():
    return box(OUV_DX - OUV_L / 2, OUV_DY - OUV_H / 2, OUV_DX + OUV_L / 2, OUV_DY + OUV_H / 2)


def coque():
    """La facade autour de l'ecran, simplifiee."""
    ext = box(-38.8, -34, 38.8, 36)
    creux = logement(0)
    return union(prisme(ext.difference(ouverture_2d()), -COQUE_E, 0),
                 prisme(ext.difference(creux), -0.01, VITRE_P))


# ===================================================================================== CONTROLES
def traversees(solides):
    """Les paires de pieces qui se traversent."""
    noms, genes = list(solides), []
    for i, a in enumerate(noms):
        for b in noms[i + 1:]:
            if {a, b} == {'coque', 'fils'}:         # un fil peut se courber : controle a part
                continue
            v = commun(solides[a], solides[b])
            if v > 0.05:
                genes.append('%s / %s : %.1f mm3' % (a, b, v))
    return genes


def controles(p):
    ok = True

    def dit(bon, texte):
        nonlocal ok
        ok &= bool(bon)
        print(('  ok      ' if bon else '  ERREUR  ') + texte)

    for nom, m in p.items():
        n = len(m.split(only_watertight=False))
        dit(m.is_watertight and m.volume > 0 and n == 1, '%s : maillage ferme, en un seul bloc' % nom)

    tqs = taquets()
    genes = []
    for h in LONGUEURS:
        solides = dict(corps=p['corps'], peigne=p[nom_peigne(h)], couvercle=p['couvercle'],
                       pico=pico(), connecteurs=duponts(h), coque=coque(),
                       fils=fils(-COQUE_E, z_dupont(h)))
        solides.update({'taquet%d' % i: t for i, t in enumerate(tqs)})
        genes += traversees(solides)
    dit(not genes, 'aucune piece n\'en traverse une autre' + ''.join('\n            ' + g for g in genes))

    # le bloc Pico + connecteurs + peigne entre et sort par le dessus, console fermee
    bloc = box(-CAV_X + 0.2, -CAV_Y + 0.2, CAV_X - 0.2, CAV_Y - 0.2)
    dit(commun(prisme(bloc, Z_PICO, Z_HAUT + 30), p['corps']) < 0.05
        and commun(oriente(prisme(bloc.difference(unary_union(
            [box(s * (CAV_X - 2.7), -7.3, s * CAV_X, 7.3) for s in (-1, 1)])), Z_PEIGNE, Z_PICO)),
            p['corps']) < 0.05, 'le bloc du Pico entre et sort par le dessus')

    f = unary_union([Point(x if USB_A_DROITE else -x, s * RANGEES / 2).buffer(FIL_D / 2)
                     for x in X_BROCHES for s in (-1, 1)])
    if f.within(ouverture_2d()):
        dit(True, 'chaque fil tombe droit dans l\'ouverture de la coque')
    else:                               # la semelle laisse SEMELLE de haut pour les ramener
        dit(f.within(ouverture_2d().buffer(1.5)) and SEMELLE >= FIL_D,
            'les fils des bouts se courbent de 1,5 mm au plus pour entrer dans l\'ouverture')
    ailes = min(y + 3.5 + JEU_OUV + TAQUET_DEBORD for _, y in VIS if y > OUV_DY)
    dit(ailes - (OUV_DY + OUV_H / 2) >= 2.0, 'les taquets prennent au moins 2 mm sous la coque')
    sem = logement(JEU_VITRE)
    dit(sem.contains(unary_union(colonnes_2d() + [box(-EXT_X, -EXT_Y, EXT_X, EXT_Y)])),
        'parois et colonnes tiennent dans le logement de la vitre')
    appui = sem.difference(ouverture_2d()).area
    dit(sem.contains(ouverture_2d().buffer(1.5)),
        'la semelle porte sur tout le tour de l\'ouverture (%.0f mm2)' % appui)
    dit(Y_VIS - VIS_AVANT / 2 >= CAV_Y + 1.5, 'les vis passent a cote de la cavite')
    prise = VIS_L - TAQUET_E - (COQUE_E - 0.2)
    dit(prise >= 3.5, 'vis M3 x %g : %.1f mm de prise dans le corps' % (VIS_L, prise))
    reste = INTERIEUR + 0.2 - TAQUET_E
    dit(reste >= FIL_D + 0.5, 'il reste %.1f mm entre les taquets et la carte pour les fils' % reste)
    dit(FIL_D + 0.1 <= PAS - 0.9, 'dents du peigne : %.2f mm' % (PAS - FIL_D - 0.1))
    print('  Epaisseur ajoutee devant la facade : %.1f mm' % (Z_HAUT - VITRE_P))
    return ok


# ===================================================================================== SORTIES
def a_plat(m, retourne=False):
    m = m.copy()
    if retourne:
        m.apply_transform(trimesh.transformations.rotation_matrix(np.pi, [1, 0, 0]))
    m.apply_translation([-m.bounds[:, 0].mean(), -m.bounds[:, 1].mean(), -m.bounds[0][2]])
    return m


def rendu(elems, fichier, elev, azim, titre, taille=(10, 8)):
    """Vue ombree, tampon de profondeur en numpy : pas de faces mal triees."""
    from PIL import Image, ImageDraw, ImageFont
    import matplotlib
    e, a = np.radians(elev), np.radians(azim)
    vers = np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])      # vers l'oeil
    droite = np.array([-np.sin(a), np.cos(a), 0.0])
    haut = np.cross(vers, droite)
    base = np.stack([droite, haut, vers])
    pts = np.concatenate([m.vertices for m, _ in elems]) @ base.T
    lo, hi = pts.min(0), pts.max(0)
    W, H = taille[0] * 220, taille[1] * 220
    k = min((W - 120) / (hi[0] - lo[0]), (H - 260) / (hi[1] - lo[1]))
    ox, oy = W / 2 - k * (lo[0] + hi[0]) / 2, (H + 120) / 2 + k * (lo[1] + hi[1]) / 2
    img, prof = np.ones((H, W, 3)), np.full((H, W), -1e9)
    lum = np.array([-0.35, 0.45, 0.82])
    for m, c in elems:
        rgb = np.array([int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)])
        for t, n in zip(m.triangles @ base.T, m.face_normals @ base.T):
            if n[2] <= 1e-6:
                continue
            x, y = ox + k * t[:, 0], oy - k * t[:, 1]
            x0, x1 = max(int(x.min()), 0), min(int(x.max()) + 2, W)
            y0, y1 = max(int(y.min()), 0), min(int(y.max()) + 2, H)
            d = (x[1] - x[0]) * (y[2] - y[0]) - (x[2] - x[0]) * (y[1] - y[0])
            if abs(d) < 1e-9 or x0 >= x1 or y0 >= y1:
                continue
            X, Y = np.meshgrid(np.arange(x0, x1), np.arange(y0, y1))
            u = ((X - x[0]) * (y[2] - y[0]) - (x[2] - x[0]) * (Y - y[0])) / d
            v = ((x[1] - x[0]) * (Y - y[0]) - (X - x[0]) * (y[1] - y[0])) / d
            z = t[0, 2] + u * (t[1, 2] - t[0, 2]) + v * (t[2, 2] - t[0, 2])
            vu = (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6) & (z > prof[y0:y1, x0:x1])
            prof[y0:y1, x0:x1][vu] = z[vu]
            img[y0:y1, x0:x1][vu] = np.clip(rgb * (0.4 + 0.6 * max(0.0, n @ lum)), 0, 1)
    im = Image.fromarray((img * 255).astype('uint8'))
    pol = ImageFont.truetype(os.path.join(matplotlib.get_data_path(), 'fonts/ttf/DejaVuSans.ttf'), 40)
    ImageDraw.Draw(im).text((60, 40), titre, fill=(30, 30, 30), font=pol)
    im.resize((W // 2, H // 2), Image.LANCZOS).save(fichier, optimize=True)


def vues(p):
    os.makedirs(DOCS, exist_ok=True)
    ROUGE, GRIS, BLEU, VERT, NOIR, JAUNE = '#c8453c', '#8d9299', '#3f7fbf', '#3a8f56', '#33363b', '#e0b040'
    tqs = taquets()
    utiles = (range(12, 20), (1,))      # broches 1 a 8 : GP0 a GP5 et la masse
    tout = [(coque(), ROUGE), (p['corps'], GRIS), (p['couvercle'], BLEU), (pico(), VERT)]
    rendu(tout, os.path.join(DOCS, 'support_monte.png'), 42, -65, 'Monté sur la façade')

    def leve(m, dz):
        m = m.copy()
        m.apply_translation([0, 0, dz])
        return m
    ecl = [(leve(t, -14), JAUNE) for t in tqs] + [
        (coque(), ROUGE), (leve(p['corps'], 12), GRIS), (leve(p[nom_peigne(DUPONT_H)], 42), JAUNE),
        (leve(duponts(DUPONT_H), 50), NOIR), (leve(pico(), 58), VERT), (leve(p['couvercle'], 70), BLEU)]
    rendu(ecl, os.path.join(DOCS, 'support_eclate.png'), 20, -62,
          'Éclaté : taquets, façade, corps, peigne, connecteurs, Pico, couvercle', (10, 11))

    # la coupe passe par la rangee des broches 1 a 20 : on garde ce qui est derriere
    y = RANGEES / 2 * (1 if USB_A_DROITE else -1)
    garde = pave(-60, y, -40, 60, y + 60, 60)
    coupe = [(trimesh.boolean.intersection([m, garde], engine='manifold'), c) for m, c in
             tout + [(p[nom_peigne(DUPONT_H)], JAUNE), (duponts(DUPONT_H), NOIR), (fils(-4, z_dupont(DUPONT_H), *utiles), '#d06fc0')]
             + [(t, JAUNE) for t in tqs]]
    coupe = [(m, c) for m, c in coupe if not m.is_empty]
    rendu(coupe, os.path.join(DOCS, 'support_coupe.png'), 8, -90,
          'Coupe par la rangée des broches 1 à 20', (10, 5))


def main():
    if not 0 < DUPONT_H <= DUPONT_MAX:
        sys.exit('DUPONT_H doit rester sous DUPONT_MAX, que le corps accepte.')
    p = dict(corps=corps(), couvercle=couvercle(), taquet=taquet(), gabarit=gabarit())
    p.update({nom_peigne(h): peigne(h) for h in LONGUEURS})
    bon = controles(p)
    if not bon:
        sys.exit('Rien n\'est exporte.')
    if essais:
        print('Essai de cotes : rien n\'est ecrit. Les reporter en tete du script pour exporter.')
        return
    os.makedirs(STL, exist_ok=True)
    for nom, m in p.items():
        m = a_plat(m, retourne=(nom == 'couvercle'))
        m.export(os.path.join(STL, nom + '.stl'))
        print('  stl/%s.stl : %.1f x %.1f x %.1f mm, %.1f cm3' % ((nom,) + tuple(m.extents) + (m.volume / 1000,)))
    vues(p)


if __name__ == '__main__':
    main()
