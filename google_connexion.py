"""Connexion unique à Google (à lancer UNE fois, sur un ordinateur avec navigateur).

    python google_connexion.py

Un navigateur s'ouvre : connectez-vous avec le compte Google qui possédera le registre
et acceptez l'accès. Le fichier de jeton créé est ensuite à copier sur le serveur.
"""
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from google_auth_oauthlib.flow import InstalledAppFlow

BASE = Path(__file__).resolve().parent
load_dotenv(BASE / ".env")

SCOPES = ["https://www.googleapis.com/auth/drive.file"]

cles = os.environ.get("GOOGLE_CREDENTIALS_FILE", "")
jeton = os.environ.get("GOOGLE_TOKEN_FILE", "") or str(BASE / "data" / "google_token.json")

if not cles or not Path(cles).exists():
    sys.exit("GOOGLE_CREDENTIALS_FILE est vide ou le fichier est introuvable (voir .env).")

flux = InstalledAppFlow.from_client_secrets_file(cles, SCOPES)
creds = flux.run_local_server(port=0, access_type="offline", prompt="consent")

if not creds.refresh_token:
    sys.exit("Google n'a pas renvoyé de jeton durable. Retirez l'accès de l'application dans "
             "https://myaccount.google.com/permissions puis relancez.")

Path(jeton).parent.mkdir(parents=True, exist_ok=True)
Path(jeton).write_text(creds.to_json(), encoding="utf-8")
print("Connexion enregistrée dans :", jeton)
print("Gardez ce fichier secret : il donne accès au registre.")