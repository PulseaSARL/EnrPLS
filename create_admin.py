from getpass import getpass

from app import create_app, db
from app.models import User
from app.security import hash_password, mot_de_passe_valide

app = create_app()

with app.app_context():
    username = input("Identifiant : ").strip().lower()
    full_name = input("Nom complet : ").strip()
    pwd = getpass("Mot de passe (10 car. min, lettres+chiffres+symbole) : ")
    pwd2 = getpass("Confirmer : ")

    if pwd != pwd2:
        raise SystemExit("Les mots de passe ne correspondent pas.")
    if not mot_de_passe_valide(pwd):
        raise SystemExit("Mot de passe trop faible.")
    if User.query.filter_by(username=username).first():
        raise SystemExit("Cet identifiant existe déjà.")

    db.session.add(
        User(
            username=username,
            full_name=full_name,
            password_hash=hash_password(pwd),
            role="admin",
        )
    )
    db.session.commit()
    print("Administrateur créé.")