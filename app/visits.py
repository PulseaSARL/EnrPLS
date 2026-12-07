import re
from datetime import datetime

from flask import (Blueprint, Response, abort, current_app, flash, jsonify,
                   redirect, render_template, request, url_for)
from flask_login import current_user, login_required

from . import db
from .models import log_action
from .ocr import TYPES_PIECE, lire_cin
from .security import chiffrer_photo, dechiffrer_photo
from .store import Page, cle_nom, est_groupe, get_store, nettoyer_entreprise, valider_id

bp = Blueprint("visits", __name__)


def nettoyer_nom(valeur):
    return " ".join((valeur or "").split())[:120]


def normaliser_cin(valeur):
    """N° de pièce : lettres et chiffres, 5 à 20 caractères (CIN, passeport, titre de séjour…)."""
    brut = re.sub(r"[^A-Za-z0-9]", "", valeur or "").upper()
    return brut if 5 <= len(brut) <= 20 else ""


def normaliser_type(valeur):
    return valeur if valeur in TYPES_PIECE else "Autre pièce"


def _correspond(visiteur, texte):
    """Recherche par nom (tous les mots) ou par numéro de pièce (au moins 4 caractères dont un chiffre)."""
    compact = re.sub(r"[\s.\-]", "", texte or "").upper()
    if len(compact) >= 4 and compact.isalnum() and any(c.isdigit() for c in compact):
        return compact in (visiteur.cin or "").upper()
    return all(mot in visiteur.nom_cle for mot in cle_nom(texte).split())


def _resume(v):
    arrivees = [x.arrivee for x in v.visits]
    return {
        "id": v.id,
        "nom": v.nom_complet,
        "visites": len(arrivees),
        "derniere": max(arrivees).strftime("%d/%m/%Y") if arrivees else "",
        "present": any(x.sortie is None for x in v.visits),
    }


@bp.route("/")
@login_required
def index():
    now = datetime.now()
    _, visites = get_store().snapshot()
    presents = sorted((x for x in visites if x.sortie is None), key=lambda x: x.arrivee, reverse=True)
    debut_jour = now.replace(hour=0, minute=0, second=0, microsecond=0)
    total_jour = sum(1 for x in visites if x.arrivee >= debut_jour)
    return render_template("index.html", presents=presents, now=now, total_jour=total_jour)


@bp.route("/api/visiteurs")
@login_required
def api_visiteurs():
    q = request.args.get("q", "")
    if len(cle_nom(q)) < 2:
        return jsonify([])
    visiteurs, _ = get_store().snapshot()
    trouves = sorted((v for v in visiteurs.values() if _correspond(v, q)), key=lambda v: v.nom_cle)[:8]
    return jsonify([_resume(v) for v in trouves])


@bp.route("/api/motifs", methods=["POST"])
@login_required
def api_motifs():
    donnees = request.get_json(silent=True) or {}
    try:
        motif, cree = get_store().ajouter_motif(donnees.get("motif", ""), current_user)
    except ValueError as e:
        return jsonify({"erreur": str(e)}), 400
    if cree:
        log_action("motif_ajoute", motif)
        db.session.commit()
    return jsonify({"motif": motif, "cree": cree, "motifs": get_store().motifs_actifs()})


@bp.route("/api/ocr", methods=["POST"])
@login_required
def api_ocr():
    photo = request.files.get("photo")
    if not photo or not photo.filename:
        return jsonify({"erreur": "Aucune photo reçue."}), 400
    try:
        res = lire_cin(photo)
    except ValueError as e:
        return jsonify({"erreur": str(e)}), 400
    except RuntimeError as e:
        return jsonify({"erreur": str(e)}), 503
    except Exception:  # la lecture est une aide : une panne ne doit jamais bloquer l'agent
        current_app.logger.exception("Erreur OCR")
        return jsonify({"erreur": "Lecture automatique indisponible. Saisissez les informations."}), 503

    existant = None
    if res["cin"]:
        try:  # la reconnaissance d'un visiteur connu ne doit jamais empêcher d'afficher le nom lu
            v = get_store().visiteur_par_cin(res["cin"])
            if v:
                existant = _resume(v)
        except Exception:
            current_app.logger.exception("Recherche du visiteur connu impossible (Google)")

    log_action("ocr", f'{res["type_piece"]} : ' + ("n° lu" if res["cin"] else "n° non lu"))
    db.session.commit()

    sortie = {"nom": res["nom_complet"], "cin": res["cin"], "type_piece": res["type_piece"],
              "existant": existant, "incertain": res["incertain"], "rotation": res["rotation"]}
    if current_app.config["OCR_DEBUG"]:
        sortie["texte"] = res["texte"]
    return jsonify(sortie)


@bp.route("/visite/nouvelle", methods=["GET", "POST"])
@login_required
def nouvelle_visite():
    s = get_store()
    motifs = s.motifs_actifs()
    if request.method == "GET":
        return render_template("nouvelle_visite.html", types=TYPES_PIECE, motifs=motifs)

    nom = nettoyer_nom(request.form.get("nom"))
    cin = normaliser_cin(request.form.get("cin"))
    motif_saisi = request.form.get("motif", "").strip()
    vid = valider_id(request.form.get("visitor_id", ""))
    type_piece = normaliser_type(request.form.get("type_piece"))
    entreprise = nettoyer_entreprise(request.form.get("entreprise"))
    nb_saisi = (request.form.get("nb_visiteurs") or "").strip()
    form = {"nom": nom, "cin": cin, "motif": motif_saisi, "type_piece": type_piece,
            "entreprise": entreprise, "nb_visiteurs": nb_saisi}

    def reafficher(conflit=False):
        return render_template("nouvelle_visite.html", form=form, conflit=conflit,
                               types=TYPES_PIECE, motifs=motifs, groupe=est_groupe(motif_saisi))

    # Le motif doit venir de la liste (le bouton « + » permet d'en ajouter)
    motif = next((m for m in motifs if cle_nom(m) == cle_nom(motif_saisi)), None)
    if not motif:
        flash("Choisissez un motif dans la liste, ou ajoutez-en un avec le bouton +.", "error")
        return reafficher()

    # Visite groupée : le nombre de visiteurs et l'entreprise sont obligatoires
    nb_visiteurs = None
    if est_groupe(motif):
        try:
            nb_visiteurs = int(nb_saisi)
        except ValueError:
            nb_visiteurs = 0
        if not 2 <= nb_visiteurs <= 500:
            flash("Visite groupée : indiquez le nombre de visiteurs (entre 2 et 500).", "error")
            return reafficher()
        if len(entreprise) < 2:
            flash("Visite groupée : indiquez le nom de l'entreprise.", "error")
            return reafficher()
    else:
        entreprise = ""

    visiteurs, _ = s.snapshot()

    # 1) Visiteur choisi dans la liste, ou reconnu par son numéro de pièce
    visiteur = visiteurs.get(vid) if vid else None
    if visiteur and cle_nom(visiteur.nom_complet) != cle_nom(nom):
        visiteur = None  # le nom a été modifié après la sélection
    if not visiteur and cin:
        visiteur = next((v for v in visiteurs.values() if v.cin and v.cin.upper() == cin), None)

    if visiteur:
        if any(x.sortie is None for x in visiteur.visits):
            flash("Ce visiteur est déjà enregistré comme présent.", "error")
            return redirect(url_for("visits.index"))
    else:
        # 2) Nouveau visiteur : photo obligatoire, nom lu ou saisi
        photo = request.files.get("photo")
        if not photo or not photo.filename:
            flash("Choisissez un visiteur déjà enregistré, ou photographiez sa pièce d'identité.", "error")
            return reafficher()
        if len(nom) < 3:
            flash("Saisissez le nom du visiteur (la photo doit être remise).", "error")
            return reafficher()

        existants = [v for v in visiteurs.values() if v.nom_cle == cle_nom(nom)]
        if any((not cin) or (not e.cin) for e in existants) and request.form.get("homonyme") != "1":
            flash("Un visiteur portant exactement ce nom existe déjà. "
                  "Sélectionnez-le dans la liste, ou cochez « Autre personne ».", "error")
            return reafficher(conflit=True)

        try:
            try:
                rotation = int(request.form.get("rotation") or 0)
            except ValueError:
                rotation = 0
            donnees = chiffrer_photo(photo, rotation)
        except ValueError as e:
            flash(str(e), "error")
            return reafficher()

        photo_id = s.deposer_photo(donnees)
        visiteur = s.creer_visiteur(nom, cin, type_piece, photo_id, current_user)

    if s.creer_visite(visiteur, motif, current_user, nb_visiteurs, entreprise) is None:
        flash("Ce visiteur est déjà enregistré comme présent.", "error")
        return redirect(url_for("visits.index"))

    log_action("visite_creee", f"visiteur {visiteur.id}" + (f" (groupe de {nb_visiteurs})" if nb_visiteurs else ""))
    db.session.commit()
    flash(f"{visiteur.nom_complet} enregistré(e).", "ok")
    return redirect(url_for("visits.index"))


@bp.route("/visite/<visit_id>/sortie", methods=["POST"])
@login_required
def sortie(visit_id):
    if not valider_id(visit_id):
        abort(404)
    etat = get_store().cloturer_visite(visit_id, current_user)
    if etat == "introuvable":
        abort(404)
    if etat == "deja":
        flash("Cette visite est déjà clôturée.", "error")
    else:
        log_action("sortie", f"visite {visit_id}")
        db.session.commit()
        flash("Sortie enregistrée.", "ok")
    return redirect(url_for("visits.index"))


@bp.route("/historique")
@login_required
def historique():
    q = request.args.get("q", "").strip()
    date = request.args.get("date", "").strip()
    page = request.args.get("page", 1, type=int)

    _, visites = get_store().snapshot()
    if q:
        visites = [x for x in visites if _correspond(x.visitor, q)]
    if date:
        try:
            jour = datetime.strptime(date, "%Y-%m-%d").date()
            visites = [x for x in visites if x.arrivee.date() == jour]
        except ValueError:
            flash("Date invalide.", "error")

    visites = sorted(visites, key=lambda x: x.arrivee, reverse=True)
    return render_template("historique.html", pagination=Page(visites, page, 30), q=q, date=date)


@bp.route("/visiteur/<vid>")
@login_required
def visiteur(vid):
    visiteurs, _ = get_store().snapshot()
    v = visiteurs.get(vid)
    if not v:
        abort(404)
    visites = sorted(v.visits, key=lambda x: x.arrivee, reverse=True)
    return render_template("visiteur.html", v=v, visites=visites)


@bp.route("/photo/<vid>")
@login_required
def photo(vid):
    visiteurs, _ = get_store().snapshot()
    v = visiteurs.get(vid)
    if not v or not v.photo_id:
        abort(404)
    try:
        data = dechiffrer_photo(get_store().lire_photo(v.photo_id))
    except Exception as e:
        from .store import StoreError
        if isinstance(e, StoreError):
            raise
        abort(404)
    log_action("photo_vue", f"visiteur {vid}")
    db.session.commit()
    return Response(data, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})
