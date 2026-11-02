from datetime import datetime

from flask_login import UserMixin, current_user

from . import db, login_manager


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(40), unique=True, nullable=False, index=True)
    full_name = db.Column(db.String(120), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(10), nullable=False, default="cadre")  # cadre | admin
    actif = db.Column(db.Boolean, nullable=False, default=True)
    failed_attempts = db.Column(db.Integer, nullable=False, default=0)
    locked_until = db.Column(db.DateTime, nullable=True)

    @property
    def is_active(self):
        return self.actif


class AuditLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    at = db.Column(db.DateTime, default=datetime.now, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    action = db.Column(db.String(40), nullable=False)
    detail = db.Column(db.String(300), default="")

    user = db.relationship("User")


def log_action(action, detail=""):
    """Ajoute une ligne au journal d'audit (le commit est fait par l'appelant)."""
    uid = current_user.id if current_user and current_user.is_authenticated else None
    db.session.add(AuditLog(user_id=uid, action=action, detail=detail[:300]))


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))
