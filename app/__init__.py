from cryptography.fernet import Fernet
from flask import Flask, abort, jsonify, render_template, request
from flask.sessions import SecureCookieSessionInterface
from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

db = SQLAlchemy()
login_manager = LoginManager()
csrf = CSRFProtect()


class SessionAutoSecure(SecureCookieSessionInterface):
    """Cookie 'Secure' automatiquement quand la requête arrive en HTTPS."""

    def get_cookie_secure(self, app):
        return request.is_secure


def create_app():
    app = Flask(__name__)
    app.config.from_object("config.Config")

    try:
        Fernet(app.config["FERNET_KEY"].encode())
    except ValueError:
        raise SystemExit("FERNET_KEY invalide dans .env (44 caractères, se termine par =).")

    app.config["DATA_DIR"].mkdir(parents=True, exist_ok=True)

    if app.config["TRUST_PROXY"]:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
    app.session_interface = SessionAutoSecure()

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Veuillez vous connecter."

    from .store import StoreError, init_store

    init_store(app)

    @app.errorhandler(StoreError)
    def registre_indisponible(e):
        app.logger.error("Registre Google indisponible : %s", e)
        if request.path.startswith("/api/"):
            return jsonify({"erreur": "Le registre Google est momentanément indisponible."}), 503
        return render_template("erreur.html", detail=str(e)), 503

    from .admin import bp as admin_bp
    from .auth import bp as auth_bp
    from .pwa import bp as pwa_bp
    from .visits import bp as visits_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(visits_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(pwa_bp)

    with app.app_context():
        from . import models  # noqa: F401

        db.create_all()

    if app.config["REQUIRE_HTTPS"]:
        @app.before_request
        def exiger_https():
            if not request.is_secure:
                abort(400, description="HTTPS obligatoire.")

    @app.after_request
    def en_tetes_securite(resp):
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' blob:; form-action 'self'; frame-ancestors 'none'"
        )
        if request.is_secure:
            resp.headers["Strict-Transport-Security"] = "max-age=2592000"
        return resp

    return app