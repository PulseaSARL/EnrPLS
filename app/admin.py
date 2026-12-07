import csv
import io
import re
import secrets
from functools import wraps

from flask import (Blueprint, Response, abort, flash, redirect,
                   render_template, request, url_for)
from flask_login import current_user
from . import db, login_manager
from .models import AuditLog, User, log_action
from .security import hash_password, mot_de_passe_valide, verify_password
from .store import get_store

bp = Blueprint("admin", __name__, url_prefix="/admin")

SUPPRIME_PREFIX = "supprime_"


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return login_manager.unauthorized()
        if current_user.role != "admin":
            abort(403)
        return f(*args, **kwargs)

    return wrapper


def _est_supprime(user):
    return user.username.startswith(SUPPRIME_PREFIX)


def _a_historique(user):
    """Vrai si le compte apparaît déjà dans des visites, visiteurs ou le journal."""
    return bool(
        get_store().utilisateur_a_historique(user.id)
        or AuditLog.query.filter_by(user_id=user.id).first()
    )


@bp.route("/utilisateurs", methods=["GET", "POST"])
@admin_required
def utilisateurs():
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        full_name = request.form.get("full_name", "").strip()
        pwd = request.form.get("password", "")
        role = request.form.get("role", "cadre")

        if not re.fullmatch(r"[a-z0-9._-]{3,30}", username):
            flash("Identifiant : 3 à 30 caractères (a-z, 0-9, . _ -).", "error")
        elif username.startswith(SUPPRIME_PREFIX):
            flash("Cet identifiant est réservé.", "error")
        elif not full_name:
            flash("Nom complet obligatoire.", "error")
        elif role not in ("cadre", "admin"):
            flash("Rôle invalide.", "error")
        elif not mot_de_passe_valide(pwd):
            flash("Mot de passe trop faible (10 car., lettres, chiffres, symbole).", "error")
        elif User.query.filter_by(username=username).first():
            flash("Cet identifiant existe déjà.", "error")
        else:
            db.session.add(
                User(username=username, full_name=full_name,
                     password_hash=hash_password(pwd), role=role)
            )
            log_action("utilisateur_cree", username)
            db.session.commit()
            flash("Compte créé.", "ok")
        return redirect(url_for("admin.utilisateurs"))

    users = [u for u in User.query.order_by(User.full_name).all() if not _est_supprime(u)]
    return render_template("admin_users.html", users=users)


@bp.route("/utilisateurs/<int:uid>/basculer", methods=["POST"])
@admin_required
def basculer(uid):
    user = db.get_or_404(User, uid)
    if _est_supprime(user):
        abort(404)
    if user.id == current_user.id:
        flash("Vous ne pouvez pas désactiver votre propre compte.", "error")
    else:
        user.actif = not user.actif
        log_action("utilisateur_actif" if user.actif else "utilisateur_desactive", user.username)
        db.session.commit()
        flash("Compte mis à jour.", "ok")
    return redirect(url_for("admin.utilisateurs"))


@bp.route("/utilisateurs/<int:uid>/supprimer", methods=["GET", "POST"])
@admin_required
def supprimer(uid):
    user = db.get_or_404(User, uid)
    if _est_supprime(user):
        abort(404)
    if user.id == current_user.id:
        flash("Vous ne pouvez pas supprimer votre propre compte.", "error")
        return redirect(url_for("admin.utilisateurs"))

    historique = _a_historique(user)

    if request.method == "POST":
        if not verify_password(current_user.password_hash, request.form.get("password", "")):
            flash("Votre mot de passe est incorrect.", "error")
            return render_template("admin_confirm_delete.html", user=user, historique=historique)

        ancien = f"{user.username} ({user.full_name})"
        if historique:
            # On retire le login mais on garde le nom pour la traçabilité
            user.username = f"{SUPPRIME_PREFIX}{user.id}"
            user.password_hash = hash_password(secrets.token_urlsafe(32))
            user.actif = False
            user.role = "cadre"
            user.failed_attempts = 0
            user.locked_until = None
            message = "Login supprimé. Le nom reste visible dans l'historique."
        else:
            db.session.delete(user)
            message = "Compte supprimé définitivement."

        log_action("utilisateur_supprime", ancien)
        db.session.commit()
        flash(message, "ok")
        return redirect(url_for("admin.utilisateurs"))

    return render_template("admin_confirm_delete.html", user=user, historique=historique)


@bp.route("/audit")
@admin_required
def audit():
    lignes = AuditLog.query.order_by(AuditLog.at.desc()).limit(300).all()
    return render_template("admin_audit.html", lignes=lignes)


def _cellule(valeur):
    """Protège contre l'injection de formules dans Excel."""
    s = "" if valeur is None else str(valeur)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s


@bp.route("/export.csv")
@admin_required
def export_csv():
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow(["Visiteur", "Arrivée", "Sortie", "Motif", "Nombre de visiteurs", "Entreprise",
                "Enregistré par", "Clôturé par"])
    _, visites = get_store().snapshot()
    visites = sorted(visites, key=lambda x: x.arrivee, reverse=True)
    for v in visites:
        w.writerow([
            _cellule(v.visitor.nom_complet),
            v.arrivee.strftime("%d/%m/%Y %H:%M"),
            v.sortie.strftime("%d/%m/%Y %H:%M") if v.sortie else "",
            _cellule(v.motif_brut),
            v.nb_visiteurs or "",
            _cellule(v.entreprise),
            _cellule(v.enregistre_par.full_name),
            _cellule(v.cloture_par.full_name) if v.cloture_par else "",
        ])
    log_action("export_csv", f"{len(visites)} lignes")
    db.session.commit()
    return Response(
        "\ufeff" + out.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=visites.csv"},
    )
