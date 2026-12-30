"""La mémoire du central : un fichier JSON, remplacé d'un bloc à chaque écriture.

Il vit dans le dossier de l'utilisateur, pas dans le dépôt :
    Windows : %LOCALAPPDATA%\\gameboy-destructuree\\central.json
    Linux   : ~/.local/share/gameboy-destructuree/central.json
"""
import json
import os
import pathlib
import sys
import time


def dossier_par_defaut():
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or pathlib.Path.home() / "AppData" / "Local"
    else:
        base = os.environ.get("XDG_DATA_HOME") or pathlib.Path.home() / ".local" / "share"
    return pathlib.Path(base) / "gameboy-destructuree"


def lire(chemin):
    """Le contenu, ou None si le fichier n'existe pas. ValueError s'il n'est pas
    du JSON ; OSError s'il est là mais illisible : ne rien écraser alors."""
    try:
        texte = pathlib.Path(chemin).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    return json.loads(texte)


def ecrire(chemin, donnees):
    chemin = pathlib.Path(chemin)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    neuf = chemin.with_name(chemin.name + ".neuf")
    with open(neuf, "w", encoding="utf-8") as f:
        json.dump(donnees, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    # Sous Windows, un antivirus ou un éditeur peut tenir le fichier un instant.
    for essai in range(5):
        try:
            os.replace(neuf, chemin)
            return
        except PermissionError:
            if essai == 4:
                raise
            time.sleep(0.05)


def mettre_de_cote(chemin):
    """Renomme un fichier illisible, pour ne pas le perdre. Rend son nouveau nom."""
    chemin = pathlib.Path(chemin)
    cote = chemin.with_name(f"{chemin.name}.abime-{time.strftime('%Y%m%d-%H%M%S')}")
    os.replace(chemin, cote)
    return cote
