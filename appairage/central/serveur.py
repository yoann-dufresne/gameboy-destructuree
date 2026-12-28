"""Le central en marche : le port UDP de PAI1, la page web, et la mémoire.

La logique est dans registre.py. Un verrou la protège : la boucle UDP et les
requêtes du navigateur s'y succèdent. La page interroge /api/etat chaque seconde.
"""
import collections
import http.server
import ipaddress
import json
import pathlib
import socket
import sys
import threading
import time
import traceback

import registre
import stockage

pai1 = registre.pai1
PAGE = pathlib.Path(__file__).resolve().parent / "page.html"
CORPS_MAX = 4096
POLITIQUE = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; "
             "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class _Web(http.server.ThreadingHTTPServer):
    daemon_threads = True
    # Sous Windows, réutiliser une adresse laisserait deux centraux sur le même port.
    allow_reuse_address = sys.platform != "win32"


class Panneau:
    def __init__(self, chemin, udp=("0.0.0.0", pai1.PORT), web=("127.0.0.1", 8246),
                 horloge=time.monotonic, simulation=None, afficher=print):
        """Ouvre les deux ports (OSError s'ils sont pris), puis lit la mémoire.
        `simulation` : de quoi ajouter le banc d'essai à la page (voir
        ../simulation/simuler.py)."""
        self.chemin = pathlib.Path(chemin)
        self.horloge = horloge
        self.simulation = simulation
        self.afficher = afficher
        self.verrou = threading.RLock()
        self.journal = collections.deque(maxlen=100)
        self.arret = threading.Event()
        self.registre = None
        self.fils = []
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.udp.bind(udp)
            self.web = _Web(web, _Requete)
        except OSError:
            self.udp.close()
            raise
        self.udp.settimeout(0.05)
        self.web.panneau = self
        self.port_udp = self.udp.getsockname()[1]
        self.port_web = self.web.server_address[1]
        try:
            self.rallumer()
        except OSError:
            self.fermer()
            raise

    def dire(self, texte):
        heure = time.strftime("%H:%M:%S")
        self.journal.append({"heure": heure, "texte": texte})
        self.afficher(f"{heure} {texte}")

    # ------------------------------------------------------------ marche/arrêt

    def rallumer(self):
        """(Re)lit la mémoire et repart, comme un programme qu'on relance."""
        with self.verrou:
            def nouveau(memoire):
                return registre.Registre(
                    memoire, sauver=lambda m: stockage.ecrire(self.chemin, m), dire=self.dire)
            try:
                self.registre = nouveau(stockage.lire(self.chemin))
            except ValueError as e:
                cote = stockage.mettre_de_cote(self.chemin)
                self.dire(f"! mémoire illisible ({e}) : gardée dans {cote}, je repars de zéro")
                self.registre = nouveau(None)

    def eteindre(self):
        """Pour la simulation : le central ne répond plus et oublie tout ce qui
        n'est pas sur le disque."""
        with self.verrou:
            self.registre = None

    def demarrer(self):
        for cible in (self._ecouter, self.web.serve_forever):
            f = threading.Thread(target=cible, daemon=True)
            f.start()
            self.fils.append(f)

    def fermer(self):
        self.arret.set()
        if self.fils:
            self.web.shutdown()
            for f in self.fils:
                f.join(timeout=2)
        self.web.server_close()
        self.udp.close()

    # ------------------------------------------------------------------- UDP

    def _envoyer(self, envois):
        for octets, adresse in envois:
            try:
                self.udp.sendto(octets, adresse)
            except OSError as e:  # le réseau vient de tomber : on répétera
                self.dire(f"! envoi impossible vers {adresse[0]} : {e}")

    def _ecouter(self):
        while not self.arret.is_set():
            d = adresse = None
            try:
                d, adresse = self.udp.recvfrom(2048)
            except socket.timeout:
                pass
            except ConnectionResetError:
                # Windows rapporte ainsi qu'un envoi PRÉCÉDENT n'a trouvé
                # personne : un appareil qui vient de partir. Sans gravité.
                pass
            except OSError:
                if self.arret.is_set():
                    break
                time.sleep(0.05)
            try:
                with self.verrou:
                    envois = []
                    if self.registre is not None:
                        if d is not None:
                            envois += self.registre.recevoir(d, adresse, self.horloge())
                        envois += self.registre.tic(self.horloge())
                self._envoyer(envois)
            except Exception:  # un défaut ne doit pas rendre le central sourd
                traceback.print_exc()
                time.sleep(0.5)

    # ------------------------------------------------------------------- web

    def etat(self):
        with self.verrou:
            r = {"journal": list(self.journal), "central_eteint": self.registre is None,
                 "port_udp": self.port_udp}
            r["vue"] = None if self.registre is None else self.registre.vue(self.horloge())
            if self.simulation is not None:
                r["simulation"] = self.simulation.vue()
            return r

    def demande(self, chemin, corps):
        """Une requête POST. Rend (code HTTP, réponse)."""
        with self.verrou:
            envois = []
            try:
                if chemin == "/api/simulation" and self.simulation is not None:
                    self.simulation.commander(corps)
                elif chemin not in ("/api/nom", "/api/choix", "/api/annuler", "/api/retirer"):
                    return 404, {"erreur": "inconnu"}
                elif self.registre is None:
                    return 503, {"erreur": "le central est éteint"}
                elif chemin == "/api/nom":
                    nom = corps["nom"]
                    if not isinstance(nom, str):
                        raise ValueError("nom")
                    self.registre.nommer(_identite(corps["id"]), nom)
                elif chemin == "/api/choix":
                    console = corps["console"]
                    console = pai1.PERSONNE if console is None else _identite(console)
                    envois = self.registre.choisir(_identite(corps["ecran"]), console,
                                                   self.horloge())
                elif chemin == "/api/annuler":
                    envois = self.registre.annuler(_identite(corps["ecran"]), self.horloge())
                else:
                    self.registre.retirer(_identite(corps["id"]), self.horloge())
            except registre.Refus as e:
                return 409, {"erreur": str(e)}
            except (KeyError, TypeError, ValueError):
                return 400, {"erreur": "demande illisible"}
        self._envoyer(envois)
        return 200, {}


def _identite(hexa):
    i = bytes.fromhex(hexa)
    if len(i) != 8 or i == pai1.PERSONNE:
        raise ValueError(hexa)
    return i


def hote_admis(hote):
    """Le nom sous lequel le navigateur demande la page : une adresse, localhost
    ou le nom de cette machine. Tout autre nom peut être un site qui se fait
    passer pour elle (« DNS rebinding »)."""
    nom = hote.strip().lower()
    if nom.startswith("["):
        nom = nom[1:].split("]")[0]
    elif nom.count(":") == 1:
        nom = nom.split(":")[0]
    ici = socket.gethostname().lower()
    if nom in ("localhost", ici, ici + ".local"):
        return True
    try:
        ipaddress.ip_address(nom)
    except ValueError:
        return False
    return True


class _Requete(http.server.BaseHTTPRequestHandler):
    server_version = "central"
    sys_version = ""
    timeout = 10

    def log_message(self, *args):  # la page interroge chaque seconde : silence
        pass

    def _repondre(self, code, corps, genre="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", genre)
        self.send_header("Content-Length", str(len(corps)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", POLITIQUE)
        self.end_headers()
        self.wfile.write(corps)

    def _json(self, code, objet):
        self._repondre(code, json.dumps(objet).encode("utf-8"))

    def do_GET(self):
        if not hote_admis(self.headers.get("Host", "")):
            return self._json(403, {"erreur": "nom d'hôte refusé"})
        chemin = self.path.split("?")[0]
        if chemin == "/":
            return self._repondre(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        if chemin == "/api/etat":
            return self._json(200, self.server.panneau.etat())
        return self._json(404, {"erreur": "inconnu"})

    def do_POST(self):
        # Une autre page ouverte dans le même navigateur ne doit rien pouvoir
        # demander : du JSON exige son accord préalable, qu'on ne donne pas.
        hote = self.headers.get("Host", "")
        origine = self.headers.get("Origin")
        genre = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if (not hote_admis(hote) or genre != "application/json"
                or (origine is not None and origine != f"http://{hote}")):
            return self._json(403, {"erreur": "demande refusée"})
        try:
            n = int(self.headers.get("Content-Length", ""))
            if not 0 <= n <= CORPS_MAX:
                raise ValueError(n)
            corps = json.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(corps, dict):
                raise ValueError("un objet")
        except (ValueError, RecursionError):
            return self._json(400, {"erreur": "demande illisible"})
        self._json(*self.server.panneau.demande(self.path.split("?")[0], corps))
