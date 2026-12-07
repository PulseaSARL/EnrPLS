"""Registre des visiteurs dans Google Sheets (photos chiffrées dans Google Drive).

Onglets du classeur :
  Visiteurs : un visiteur = une ligne (identité, type et n° de pièce, photo)
  Visites   : une visite = une ligne (arrivée, sortie, motif, qui a enregistré / clôturé)
  Motifs    : la liste déroulante des motifs de visite
Les comptes des cadres et le journal d'audit restent dans la base locale du serveur.
"""
import re
import secrets
import logging
import threading
import time
import unicodedata
from datetime import datetime
from types import SimpleNamespace

from flask import current_app

ONGLETS = {
    "Visiteurs": ["id", "nom_complet", "nom_cle", "type_piece", "numero_piece",
                  "photo_drive_id", "cree_le", "cree_par_id", "cree_par_nom"],
    "Visites": ["id", "visiteur_id", "visiteur_nom", "arrivee", "sortie", "motif",
                "enregistre_par_id", "enregistre_par_nom", "cloture_par_id", "cloture_par_nom",
                "nb_visiteurs", "entreprise"],
    "Motifs": ["motif", "actif", "ajoute_par", "ajoute_le"],
}

MOTIFS_INITIAUX = [
    "Entretien d'embauche",
    "Entretien technique",
    "Livraison",
    "Formation",
    "Prestataire",
    "Divers",
]

FORMAT_DATE = "%Y-%m-%d %H:%M:%S"
_FORMATS_LUS = (FORMAT_DATE, "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M")
_NON = {"non", "no", "0", "false", "faux", "inactif"}
RE_ID = re.compile(r"^[0-9a-f]{12}$")
_RE_DRIVE = re.compile(r"^[A-Za-z0-9_-]{10,120}$")


class StoreError(Exception):
    """Google Sheets / Drive injoignable ou classeur mal configuré."""


def cle_nom(valeur):
    """Minuscules, sans accents, espaces normalisés : sert à la recherche."""
    texte = unicodedata.normalize("NFKD", valeur or "")
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    return " ".join(texte.lower().split())


def est_groupe(motif):
    """Vrai pour le motif « Visites groupés » (écrit au singulier, au féminin… : on cherche « group »)."""
    return "group" in cle_nom(motif)


def nettoyer_entreprise(valeur):
    return " ".join((valeur or "").split())[:80]


def valider_id(valeur):
    return valeur if RE_ID.match(valeur or "") else None


def _fmt(dt):
    return dt.strftime(FORMAT_DATE)


def _lire_date(texte):
    texte = (texte or "").strip()
    for f in _FORMATS_LUS:
        try:
            return datetime.strptime(texte, f)
        except ValueError:
            pass
    return None


def _entier(texte):
    try:
        return int(str(texte).strip())
    except ValueError:
        return None


class Page:
    """Pagination simple, compatible avec les gabarits existants."""

    def __init__(self, elements, page, par_page):
        self.total = len(elements)
        self.pages = max(1, -(-self.total // par_page))
        self.page = min(max(page, 1), self.pages)
        debut = (self.page - 1) * par_page
        self.items = elements[debut:debut + par_page]
        self.has_prev = self.page > 1
        self.has_next = self.page < self.pages
        self.prev_num = self.page - 1
        self.next_num = self.page + 1


class MemoireBackend:
    """Faux Google pour les essais (STORE_BACKEND=memory). Rien n'est conservé."""

    def __init__(self):
        self.tables = {}
        self.photos = {}

    def onglets_existants(self):
        return list(self.tables)

    def creer_onglet(self, nom, entetes):
        self.tables[nom] = [list(entetes)]

    def lire(self, onglet):
        return [list(l) for l in self.tables[onglet]]

    def entetes(self, onglet):
        return list(self.tables[onglet][0])

    def completer_entetes(self, onglet, entetes):
        self.tables[onglet][0] = list(entetes)

    def colonne_ids(self, onglet):
        return [l[0] if l else "" for l in self.tables[onglet]]

    def lire_ligne(self, onglet, numero):
        return list(self.tables[onglet][numero - 1])

    def ajouter(self, onglet, ligne):
        self.tables[onglet].append(list(ligne))

    def modifier(self, onglet, numero, valeurs):
        entetes = ONGLETS[onglet]
        ligne = self.tables[onglet][numero - 1]
        ligne += [""] * (len(entetes) - len(ligne))
        for nom, v in valeurs.items():
            ligne[entetes.index(nom)] = v

    def deposer(self, nom, octets):
        ident = secrets.token_urlsafe(24)
        self.photos[ident] = octets
        return ident

    def telecharger(self, ident):
        return self.photos[ident]


class Store:
    def __init__(self, backend, ttl=10):
        self.b = backend
        self.ttl = ttl
        self._cache = {}
        self._pret = False
        self._verrou = threading.RLock()  # un seul appel Google à la fois

    # ------------------------------------------------------------ préparation
    def preparer(self):
        """Crée les onglets manquants, vérifie les en-têtes, remplit la liste des motifs."""
        with self._verrou:
            if self._pret:
                return
            existants = set(self.b.onglets_existants())
            for nom, entetes in ONGLETS.items():
                if nom not in existants:
                    self.b.creer_onglet(nom, entetes)
                else:
                    actuels = [c.strip() for c in self.b.entetes(nom)][:len(entetes)]
                    if actuels and len(actuels) < len(entetes) and actuels == entetes[:len(actuels)]:
                        # classeur créé avant l'ajout de colonnes : on complète la ligne d'en-têtes
                        self.b.completer_entetes(nom, entetes)
                    elif actuels != entetes:
                        raise StoreError(
                            f"L'onglet « {nom} » a des en-têtes modifiés. Attendu : {', '.join(entetes)}."
                        )
            self._pret = True
            if not self._records("Motifs", frais=True):
                for m in MOTIFS_INITIAUX:
                    self._ajouter_ligne("Motifs", {"motif": m, "actif": "oui",
                                                   "ajoute_par": "système", "ajoute_le": _fmt(datetime.now())})

    # ------------------------------------------------------------ lecture
    def _records(self, onglet, frais=False):
        c = self._cache.get(onglet)
        if c and not frais and time.monotonic() - c[0] < self.ttl:
            return c[1]  # cache frais : aucune attente (le verrou Google n'est pas pris)
        with self._verrou:
            if not self._pret:
                self.preparer()
            c = self._cache.get(onglet)
            if c and not frais and time.monotonic() - c[0] < self.ttl:
                return c[1]
            entetes = ONGLETS[onglet]
            recs = []
            for i, l in enumerate(self.b.lire(onglet)[1:], start=2):
                if not any(str(x).strip() for x in l):
                    continue
                l = [str(x) for x in l] + [""] * (len(entetes) - len(l))
                d = dict(zip(entetes, l))
                d["_ligne"] = i
                recs.append(d)
            self._cache[onglet] = (time.monotonic(), recs)
            return recs

    def _ajouter_ligne(self, onglet, valeurs):
        entetes = ONGLETS[onglet]
        ligne = [str(valeurs.get(h, "")) for h in entetes]
        self.b.ajouter(onglet, ligne)
        c = self._cache.get(onglet)
        if c:  # on ajoute la ligne au cache (même heure de lecture) : pas de relecture de la feuille
            d = dict(zip(entetes, ligne))
            d["_ligne"] = 0  # numéro inconnu ; les modifications relisent toujours la colonne des identifiants
            self._cache[onglet] = (c[0], c[1] + [d])

    def demarrer_rafraichissement(self):
        """Relit les 3 onglets en arrière-plan : les pages ne attendent jamais une lecture Google."""
        if getattr(self, "_thread", None):
            return

        def boucle():
            while True:
                time.sleep(max(20, self.ttl * 0.5))
                try:
                    with self._verrou:
                        self.preparer()
                        for onglet in ("Visiteurs", "Visites", "Motifs"):
                            self._records(onglet, frais=True)
                except Exception as e:  # une panne passagère ne doit pas arrêter la boucle
                    logging.getLogger("registre.google").warning("Rafraîchissement impossible : %s", e)

        self._thread = threading.Thread(target=boucle, name="rafraichissement-google", daemon=True)
        self._thread.start()

    def snapshot(self):
        """Renvoie (visiteurs par id, visites) sous forme d'objets reliés entre eux."""
        visiteurs = {}
        for r in self._records("Visiteurs"):
            visiteurs[r["id"]] = SimpleNamespace(
                id=r["id"],
                nom_complet=r["nom_complet"],
                nom_cle=r["nom_cle"] or cle_nom(r["nom_complet"]),
                cin=r["numero_piece"].strip() or None,
                type_piece=r["type_piece"].strip() or None,
                photo_id=r["photo_drive_id"].strip(),
                created_at=_lire_date(r["cree_le"]),
                created_by=_entier(r["cree_par_id"]),
                visits=[],
            )
        visites = []
        for r in self._records("Visites"):
            v = visiteurs.get(r["visiteur_id"])
            arrivee = _lire_date(r["arrivee"])
            if v is None or arrivee is None:
                continue  # ligne incomplète ou modifiée à la main
            cloture = r["cloture_par_nom"].strip() or r["cloture_par_id"].strip()
            nb = _entier(r["nb_visiteurs"])
            entreprise = r["entreprise"].strip()
            detail = " · ".join(p for p in (entreprise, f"{nb} visiteurs" if nb else "") if p)
            x = SimpleNamespace(
                id=r["id"],
                visitor=v,
                arrivee=arrivee,
                sortie=_lire_date(r["sortie"]),
                motif_brut=r["motif"],
                nb_visiteurs=nb,
                entreprise=entreprise,
                # texte affiché dans les pages existantes : « Visites groupés — ACME · 12 visiteurs »
                motif=f'{r["motif"]} — {detail}' if detail else r["motif"],
                entered_by=_entier(r["enregistre_par_id"]),
                closed_by=_entier(r["cloture_par_id"]),
                enregistre_par=SimpleNamespace(full_name=r["enregistre_par_nom"] or "—"),
                cloture_par=SimpleNamespace(full_name=r["cloture_par_nom"] or "—") if cloture else None,
            )
            v.visits.append(x)
            visites.append(x)
        return visiteurs, visites

    def visiteur_par_cin(self, cin):
        for v in self.snapshot()[0].values():
            if v.cin and v.cin.upper() == cin.upper():
                return v
        return None

    def utilisateur_a_historique(self, user_id):
        visiteurs, visites = self.snapshot()
        return (any(x.entered_by == user_id or x.closed_by == user_id for x in visites)
                or any(v.created_by == user_id for v in visiteurs.values()))

    # ------------------------------------------------------------ écriture
    def creer_visiteur(self, nom, cin, type_piece, photo_id, user):
        with self._verrou:
            ident = secrets.token_hex(6)
            now = datetime.now()
            self._ajouter_ligne("Visiteurs", {
                "id": ident, "nom_complet": nom, "nom_cle": cle_nom(nom),
                "type_piece": type_piece or "", "numero_piece": cin or "",
                "photo_drive_id": photo_id, "cree_le": _fmt(now),
                "cree_par_id": user.id, "cree_par_nom": user.full_name,
            })
            return SimpleNamespace(id=ident, nom_complet=nom, visits=[])

    def creer_visite(self, visiteur, motif, user, nb_visiteurs=None, entreprise=""):
        """Renvoie l'identifiant de la visite, ou None si le visiteur est déjà présent.
        nb_visiteurs et entreprise ne sont renseignés que pour une visite groupée."""
        with self._verrou:
            for r in self._records("Visites"):  # cache tenu à jour par nos écritures : pas de relecture
                if r["visiteur_id"] == visiteur.id and not r["sortie"].strip():
                    return None
            ident = secrets.token_hex(6)
            self._ajouter_ligne("Visites", {
                "id": ident, "visiteur_id": visiteur.id, "visiteur_nom": visiteur.nom_complet,
                "arrivee": _fmt(datetime.now()), "sortie": "", "motif": motif,
                "enregistre_par_id": user.id, "enregistre_par_nom": user.full_name,
                "nb_visiteurs": nb_visiteurs if (nb_visiteurs and est_groupe(motif)) else "",
                "entreprise": nettoyer_entreprise(entreprise) if est_groupe(motif) else "",
            })
            return ident

    def cloturer_visite(self, visit_id, user):
        """'ok', 'deja' (déjà clôturée) ou 'introuvable'. Deux appels Google : colonne des id + écriture."""
        with self._verrou:
            if not self._pret:
                self.preparer()
            ids = self.b.colonne_ids("Visites")  # lecture fraîche : le tri manuel ne décale rien
            if visit_id not in ids[1:]:
                return "introuvable"
            numero = ids.index(visit_id) + 1
            entetes = ONGLETS["Visites"]
            en_cache = next((r for r in self._records("Visites") if r["id"] == visit_id), None)
            if en_cache is not None:
                deja = bool(en_cache["sortie"].strip())
            else:  # visite créée à la main depuis le dernier chargement : on relit cette ligne
                ligne = [str(x) for x in self.b.lire_ligne("Visites", numero)]
                ligne += [""] * (len(entetes) - len(ligne))
                deja = bool(ligne[entetes.index("sortie")].strip())
            if deja:
                return "deja"
            maj = {"sortie": _fmt(datetime.now()), "cloture_par_id": str(user.id),
                   "cloture_par_nom": user.full_name}
            self.b.modifier("Visites", numero, maj)
            if en_cache is not None:
                en_cache.update(maj)  # le cache reflète déjà la sortie
            else:
                self._cache.pop("Visites", None)
            return "ok"

    # ------------------------------------------------------------ motifs
    def motifs_actifs(self):
        return [r["motif"].strip() for r in self._records("Motifs")
                if r["motif"].strip() and r["actif"].strip().lower() not in _NON]

    def ajouter_motif(self, texte, user):
        """Renvoie (motif, cree). Lève ValueError si le texte est refusé."""
        texte = " ".join((texte or "").split())
        if len(texte) < 3 or len(texte) > 60:
            raise ValueError("Le motif doit faire entre 3 et 60 caractères.")
        with self._verrou:
            for r in self._records("Motifs", frais=True):
                if cle_nom(r["motif"]) == cle_nom(texte):
                    if r["actif"].strip().lower() in _NON:
                        self.b.modifier("Motifs", r["_ligne"], {"actif": "oui"})
                        self._cache.pop("Motifs", None)
                        return r["motif"].strip(), True
                    return r["motif"].strip(), False
            self._ajouter_ligne("Motifs", {"motif": texte, "actif": "oui",
                                           "ajoute_par": user.full_name, "ajoute_le": _fmt(datetime.now())})
            return texte, True

    # ------------------------------------------------------------ photos
    def deposer_photo(self, octets):
        with self._verrou:
            return self.b.deposer(secrets.token_hex(16) + ".enc", octets)

    def lire_photo(self, ident):
        if not _RE_DRIVE.match(ident or ""):
            raise ValueError("Identifiant de photo invalide.")
        with self._verrou:
            return self.b.telecharger(ident)


def init_store(app):
    kind = app.config["STORE_BACKEND"]
    if kind == "memory":
        backend = MemoireBackend()
    else:
        if not app.config.get("GOOGLE_CREDENTIALS_FILE"):
            raise SystemExit("Variable manquante dans .env : GOOGLE_CREDENTIALS_FILE")
        from .gsheets import GoogleBackend
        backend = GoogleBackend(app.config["GOOGLE_CREDENTIALS_FILE"],
                                app.config["GOOGLE_TOKEN_FILE"],
                                app.config["GOOGLE_SHEET_ID"],
                                app.config["GOOGLE_DRIVE_FOLDER_ID"],
                                app.config["GOOGLE_STATE_FILE"])
    ttl = app.config["SHEETS_CACHE_SECONDS"]
    if kind != "memory":
        ttl = max(ttl, 30)  # avec le rafraîchissement en arrière-plan, 30 s à 60 s suffisent et ménagent le quota
    store = Store(backend, ttl=ttl)
    app.extensions["store"] = store
    try:
        store.preparer()
    except StoreError as e:
        app.logger.error("Google Sheets non prêt au démarrage : %s", e)
    except Exception:
        app.logger.exception("Google Sheets non prêt au démarrage")
    if kind != "memory":
        store.demarrer_rafraichissement()


def get_store():
    return current_app.extensions["store"]
