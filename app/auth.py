from datetime import datetime, timedelta

from flask import (Blueprint, flash, redirect, render_template, request,
                   session, url_for)
from flask_login import current_user, login_required, login_user, logout_user

from . import db
from .models import User, log_action
from .security import hash_password, mot_de_passe_valide, verify_password

bp = Blueprint("auth", __name__)

MAX_ECHECS = 5
BLOCAGE_MIN = 15


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("visits.index"))

    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        pwd = request.form.get("password", "")
        user = User.query.filter_by(username=username).first()

        if user and user.locked_until and user.locked_until > datetime.now():
            flash("Compte temporairement bloqué. Réessayez plus tard.", "error")
            return render_template("login.html")

        if user and user.actif and verify_password(user.password_hash, pwd):
            user.failed_attempts = 0
            user.locked_until = None
            login_user(user)
            session.permanent = True
            log_action("connexion")
            db.session.commit()
            return redirect(url_for("visits.index"))

        if user:
            user.failed_attempts += 1
            if user.failed_attempts >= MAX_ECHECS:
                user.locked_until = datetime.now() + timedelta(minutes=BLOCAGE_MIN)
                user.failed_attempts = 0
        log_action("connexion_echec", f"identifiant: {username[:40]}")
        db.session.commit()
        flash("Identifiants incorrects.", "error")

    return render_template("login.html")


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    log_action("deconnexion")
    db.session.commit()
    logout_user()
    return redirect(url_for("auth.login"))


@bp.route("/mot-de-passe", methods=["GET", "POST"])
@login_required
def mot_de_passe():
    if request.method == "POST":
        ancien = request.form.get("ancien", "")
        nouveau = request.form.get("nouveau", "")
        confirm = request.form.get("confirm", "")
        if not verify_password(current_user.password_hash, ancien):
            flash("Ancien mot de passe incorrect.", "error")
        elif nouveau != confirm:
            flash("Les mots de passe ne correspondent pas.", "error")
        elif not mot_de_passe_valide(nouveau):
            flash("Mot de passe trop faible (10 caractères, lettres, chiffres, symbole).", "error")
        else:
            current_user.password_hash = hash_password(nouveau)
            log_action("changement_mdp")
            db.session.commit()
            flash("Mot de passe modifié.", "ok")
            return redirect(url_for("visits.index"))
    return render_template("mot_de_passe.html")