"""Accès réel à Google Sheets et Google Drive.

Deux modes, détectés d'après le fichier JSON indiqué dans GOOGLE_CREDENTIALS_FILE :
  - compte de service ("type": "service_account") : classeur et dossier créés à la main et partagés ;
  - ID client OAuth ("installed") : connexion unique avec google_connexion.py ; l'application crée
    elle-même le classeur et le dossier de photos dans le Drive de ce compte (accès limité à ces fichiers).
"""
import io
import json
import logging
import time
from pathlib import Path

import gspread
from google.auth.exceptions import GoogleAuthError
from google.oauth2.credentials import Credentials as UserCredentials
from google.oauth2.service_account import Credentials as ServiceCredentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseUpload

from .store import ONGLETS, StoreError

SCOPES_COMPTE_SERVICE = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
]
SCOPES_OAUTH = ["https://www.googleapis.com/auth/drive.file"]  # uniquement les fichiers créés par l'appli

NOM_CLASSEUR = "Registre des visiteurs"
NOM_DOSSIER = "Pieces-identite (registre des visiteurs)"
_ONGLETS_PAR_DEFAUT = {"Sheet1", "Feuille 1", "Feuil1", "Hoja 1", "Foglio1"}


def _lettre(index):
    """0 -> A, 1 -> B ... (au plus 26 colonnes ici)."""
    return chr(ord("A") + index)


def _statut(e):
    if isinstance(e, gspread.exceptions.APIError):
        return getattr(e.response, "status_code", 0)
    if isinstance(e, HttpError):
        return getattr(e.resp, "status", 0)
    return 0


_log = logging.getLogger("registre.google")


def _journal(fonction, debut):
    """Signale dans les journaux tout appel Google qui dépasse 1 s (journalctl -u visiteurs)."""
    duree = time.monotonic() - debut
    if duree > 1.0:
        nom = getattr(fonction, "__name__", None) or getattr(getattr(fonction, "__func__", None), "__name__", "appel")
        _log.warning("Appel Google lent : %s (%.1f s)", nom, duree)


def _appel(fonction, *args, **kwargs):
    """Appelle Google avec 3 essais en cas de quota dépassé (429) ou d'erreur serveur."""
    derniere = None
    for essai in range(3):
        debut = time.monotonic()
        try:
            res = fonction(*args, **kwargs)
            _journal(fonction, debut)
            return res
        except (gspread.exceptions.APIError, HttpError) as e:
            derniere = e
            _journal(fonction, debut)
            if _statut(e) in (429, 500, 502, 503, 504) and essai < 2:
                time.sleep(2 * (essai + 1))
                continue
            break
        except GoogleAuthError as e:
            raise StoreError(
                "Connexion Google expirée ou refusée. Relancez google_connexion.py "
                f"et recopiez le fichier de jeton ({e})."
            ) from e
        except (gspread.exceptions.GSpreadException, OSError) as e:
            derniere = e
            break
    raise StoreError(f"Google injoignable : {derniere}") from derniere


def _charger_identifiants(fichier_cles, fichier_jeton):
    """Renvoie (identifiants, mode) avec mode = 'compte_service' ou 'oauth'."""
    try:
        contenu = json.loads(Path(fichier_cles).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SystemExit(f"Fichier Google illisible ({fichier_cles}) : {e}")

    if contenu.get("type") == "service_account":
        return ServiceCredentials.from_service_account_file(fichier_cles, scopes=SCOPES_COMPTE_SERVICE), "compte_service"

    if "installed" in contenu or "web" in contenu:
        if not fichier_jeton or not Path(fichier_jeton).exists():
            raise SystemExit(
                "Connexion Google non faite : lancez  python google_connexion.py  sur un ordinateur "
                f"avec navigateur, puis copiez le fichier créé vers {fichier_jeton or 'GOOGLE_TOKEN_FILE'}."
            )
        try:
            creds = UserCredentials.from_authorized_user_file(fichier_jeton, SCOPES_OAUTH)
        except (OSError, ValueError) as e:
            raise SystemExit(f"Fichier de jeton Google illisible ({fichier_jeton}) : {e}")
        return creds, "oauth"

    raise SystemExit("GOOGLE_CREDENTIALS_FILE : format inconnu (ni compte de service, ni ID client OAuth).")


class GoogleBackend:
    def __init__(self, fichier_cles, fichier_jeton, sheet_id, dossier_id, fichier_etat):
        self._creds, self._mode = _charger_identifiants(fichier_cles, fichier_jeton)
        self._gc = gspread.authorize(self._creds)
        self._drive = build("drive", "v3", credentials=self._creds, cache_discovery=False)
        self._etat_fichier = Path(fichier_etat)
        self._classeur_obj = None
        self._onglets = {}

        etat = {}
        if self._etat_fichier.exists():
            try:
                etat = json.loads(self._etat_fichier.read_text(encoding="utf-8"))
            except ValueError:
                etat = {}
        self._sheet_id = sheet_id or etat.get("sheet_id", "")
        self._dossier = dossier_id or etat.get("folder_id", "")

        if self._mode == "compte_service" and not (self._sheet_id and self._dossier):
            raise SystemExit("Avec un compte de service, GOOGLE_SHEET_ID et GOOGLE_DRIVE_FOLDER_ID sont obligatoires.")

    # ------------------------------------------------------------ identifiants des fichiers
    def _sauver_etat(self):
        self._etat_fichier.parent.mkdir(parents=True, exist_ok=True)
        self._etat_fichier.write_text(
            json.dumps({"sheet_id": self._sheet_id, "folder_id": self._dossier}), encoding="utf-8")

    def _classeur(self):
        if self._classeur_obj is None:
            if not self._sheet_id:  # premier lancement (mode OAuth) : l'appli crée son classeur
                sh = _appel(self._gc.create, NOM_CLASSEUR)
                self._sheet_id = sh.id
                self._sauver_etat()
                self._classeur_obj = sh
            else:
                self._classeur_obj = _appel(self._gc.open_by_key, self._sheet_id)
        return self._classeur_obj

    def _dossier_photos(self):
        if not self._dossier:
            meta = {"name": NOM_DOSSIER, "mimeType": "application/vnd.google-apps.folder"}
            d = _appel(lambda: self._drive.files().create(body=meta, fields="id").execute())
            self._dossier = d["id"]
            self._sauver_etat()
        return self._dossier

    def _ws(self, onglet):
        if onglet not in self._onglets:
            self._onglets[onglet] = _appel(self._classeur().worksheet, onglet)
        return self._onglets[onglet]

    # ------------------------------------------------------------ Sheets
    def onglets_existants(self):
        return [w.title for w in _appel(self._classeur().worksheets)]

    def creer_onglet(self, nom, entetes):
        classeur = self._classeur()
        ws = None
        for w in _appel(classeur.worksheets):  # réutilise la feuille vide créée par défaut
            if w.title in _ONGLETS_PAR_DEFAUT and not any(any(l) for l in _appel(w.get_all_values)):
                _appel(w.update_title, nom)
                _appel(w.resize, rows=1000, cols=len(entetes))
                ws = w
                break
        if ws is None:
            ws = _appel(classeur.add_worksheet, title=nom, rows=1000, cols=len(entetes))
        _appel(ws.update, range_name="A1", values=[entetes], raw=True)
        _appel(ws.freeze, rows=1)
        self._onglets[nom] = ws

    def entetes(self, onglet):
        return _appel(self._ws(onglet).row_values, 1)

    def completer_entetes(self, onglet, entetes):
        ws = self._ws(onglet)
        if getattr(ws, "col_count", 0) < len(entetes):
            _appel(ws.resize, cols=len(entetes))  # la feuille doit avoir assez de colonnes
        _appel(ws.update, range_name="A1", values=[entetes], raw=True)

    def lire(self, onglet):
        return _appel(self._ws(onglet).get_all_values)

    def colonne_ids(self, onglet):
        return _appel(self._ws(onglet).col_values, 1)

    def lire_ligne(self, onglet, numero):
        return _appel(self._ws(onglet).row_values, numero)

    def ajouter(self, onglet, ligne):
        # RAW : un texte comme "=1+1" reste du texte, il n'est jamais interprété comme une formule
        _appel(self._ws(onglet).append_row, ligne, value_input_option="RAW", table_range="A1")

    def modifier(self, onglet, numero, valeurs):
        ws = self._ws(onglet)
        entetes = ONGLETS[onglet]
        donnees = [{"range": f"{_lettre(entetes.index(nom))}{numero}", "values": [[v]]}
                   for nom, v in valeurs.items()]
        _appel(ws.batch_update, donnees, raw=True)  # un seul appel pour toutes les cellules

    # ------------------------------------------------------------ Drive
    def deposer(self, nom, octets):
        dossier = self._dossier_photos()
        media = MediaIoBaseUpload(io.BytesIO(octets), mimetype="application/octet-stream")
        meta = {"name": nom, "parents": [dossier]}
        f = _appel(lambda: self._drive.files().create(
            body=meta, media_body=media, fields="id", supportsAllDrives=True).execute())
        return f["id"]

    def telecharger(self, ident):
        return _appel(lambda: self._drive.files().get_media(
            fileId=ident, supportsAllDrives=True).execute())
