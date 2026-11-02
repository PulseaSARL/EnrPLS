"""Lecture automatique des pièces d'identité avec RapidOCR.

Types gérés : carte nationale d'identité (Madagascar, France), carte de résident,
titre de séjour, passeport, permis de conduire, et toute autre pièce (saisie manuelle).
La lecture est une aide : elle ne bloque jamais l'enregistrement.
"""
import difflib
import re
import threading
import unicodedata

from PIL import Image, ImageOps, UnidentifiedImageError

TYPES_PIECE = [
    "Carte nationale d'identité",
    "Passeport",
    "Carte de résident",
    "Titre de séjour",
    "Permis de conduire",
    "Autre pièce",
]

_moteur = None
_verrou = threading.Lock()


def _norm(s):
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


# =====================================================================
# 1) Lecture de l'image (RapidOCR) et choix de l'orientation
# =====================================================================

def _ouvrir(fichier):
    try:
        img = Image.open(fichier.stream)
        return ImageOps.exif_transpose(img).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ValueError("Fichier image invalide.")


def _detecter(img):
    """Lance RapidOCR. Renvoie (éléments, nombre de textes verticaux)."""
    global _moteur
    try:
        import numpy as np
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        raise RuntimeError("RapidOCR n'est pas installé (pip install rapidocr-onnxruntime).")

    with _verrou:  # le serveur traite plusieurs requêtes à la fois
        if _moteur is None:
            _moteur = RapidOCR()
        resultat, _ = _moteur(np.array(img))

    elements, verticaux = [], 0
    for boite, texte, _conf in (resultat or []):
        xs = [p[0] for p in boite]
        ys = [p[1] for p in boite]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        if h > 1.5 * w and len(texte.strip()) >= 4:
            verticaux += 1
        elements.append({"cx": (min(xs) + max(xs)) / 2, "cy": (min(ys) + max(ys)) / 2,
                         "w": w, "h": h, "t": texte})
    return elements, verticaux


def _position(e, orient, W, H):
    """Position du texte une fois la pièce remise à l'endroit.
    Renvoie (x, y, hauteur de ligne). orient : rotation à appliquer (sens inverse des aiguilles)."""
    if orient == 0:
        return e["cx"], e["cy"], e["h"]
    if orient == 180:
        return W - e["cx"], H - e["cy"], e["h"]
    if orient == 90:
        return e["cy"], W - e["cx"], e["w"]
    return H - e["cy"], e["cx"], e["w"]  # 270


def _en_texte(elements, orient, W, H):
    """Regroupe les mots en lignes, de haut en bas puis de gauche à droite."""
    items = []
    for e in elements:
        x, y, h = _position(e, orient, W, H)
        items.append((x, y, max(h, 1), e["t"].strip()))
    items.sort(key=lambda i: i[1])

    lignes, groupe = [], []
    for it in items:
        if groupe and abs(it[1] - groupe[-1][1]) > 0.6 * max(it[2], groupe[-1][2]):
            lignes.append(groupe)
            groupe = []
        groupe.append(it)
    if groupe:
        lignes.append(groupe)

    sortie = []
    for g in lignes:
        g.sort(key=lambda i: i[0])
        sortie.append(" ".join(i[3] for i in g))
    return "\n".join(sortie)


_DEBUTS_EXACTS = {"nom", "noms", "ne(e)", "nee", "tao", "sexe", "date", "lieu", "type", "code", "pays", "ref", "no", "n°"}
_DEBUTS_LONGS = ("anarana", "fanampin", "prenom", "nationalit", "validit", "district", "statut",
                 "signature", "teraka", "laharana", "famantarana", "surname", "given", "n°",
                 "passeport", "passport", "expir", "delivr", "taille", "autorit", "republi",
                 "carte", "document")


def _score_orientation(texte):
    """Une pièce bien orientée a ses étiquettes (Nom, Prénoms…) au début des lignes."""
    score = 0.0
    i_nom = i_pre = None
    for k, ligne in enumerate(texte.splitlines()):
        toks = ligne.split()
        if not toks:
            continue
        typ = _peler(ligne)[0]
        if typ == "nom" and i_nom is None:
            i_nom = k
        if typ == "prenoms" and i_pre is None:
            i_pre = k
        n = re.sub(r"[^a-z0-9()°]", "", _norm(toks[0]))
        if typ or n in _DEBUTS_EXACTS or n.startswith(_DEBUTS_LONGS) or _CHAMP_NUM.match(ligne):
            score += 2
    # En-tête (République / Carte / Permis…) en haut, signature et numéro en bas : signal fort et
    # qui ne dépend pas de la qualité de lecture des étiquettes.
    lignes = [l for l in texte.splitlines() if l.strip()]
    n = len(lignes)
    if n >= 4:
        for k, ligne in enumerate(lignes):
            m = _norm(re.sub(r"\s+", "", ligne))
            if re.search(r"republi|repoblik|madagasikara|madagascar|permisde|karapanondrom|cartenationale|passeport|passport", m):
                score += 4 if k < 0.35 * n else (-4 if k >= 0.65 * n else 0)
            elif re.search(r"signature|famantarana|signeparticulier", m):
                score += 2 if k >= 0.5 * n else -2
    # Étiquette en fin de ligne (« RABE Nom: ») : signe d'un ordre de lecture inversé.
    for ligne in lignes:
        if re.search(r"(?:nom|prenoms?|ne\(e\)\s*le|district|validite|statut|n\W?carte)\s*[:/]?\s*$", _norm(ligne)) and len(ligne.split()) >= 2:
            score -= 1.5
    if i_nom is not None and i_pre is not None:
        score += 3 if i_nom < i_pre else -3  # le nom précède toujours les prénoms
    res = analyser(texte)
    score += (0 if res["incertain"] else 3) * bool(res["nom_complet"]) + 3 * bool(res["cin"]) + 4 * bool(res["mrz"])
    return score


def _lire_texte(img):
    """Une seule lecture, puis on teste les 4 orientations sur les positions des mots."""
    img = img.copy()
    img.thumbnail((1800, 1800))
    W, H = img.size

    elements, verticaux = _detecter(img)
    if not elements:
        return "", None, 0
    vertical = verticaux > 0.4 * len(elements)

    meilleur = None
    for orient in (0, 90, 270, 180):
        t = _en_texte(elements, orient, W, H)
        s = _score_orientation(t) + (0.5 if (orient in (90, 270)) == vertical else 0)
        if meilleur is None or s > meilleur[0]:
            meilleur = (s, t, orient)

    # Pièce photographiée de travers : on la redresse vraiment et on relit, MAIS la relecture ne
    # fait que compléter la première lecture (elle ne la remplace jamais, voir lire_cin).
    relu = None
    if meilleur[2] in (90, 270):
        try:
            elements2, _v = _detecter(img.rotate(meilleur[2], expand=True))
            if elements2:
                relu = _en_texte(elements2, 0, H, W)
        except Exception:
            relu = None
    return meilleur[1], relu, meilleur[2]


# =====================================================================
# 2) Zone MRZ (passeports, cartes récentes, titres de séjour)
# =====================================================================

def _valeur_mrz(c):
    if c.isdigit():
        return int(c)
    if "A" <= c <= "Z":
        return ord(c) - 55
    return 0


def _controle(champ):
    return sum(_valeur_mrz(c) * (7, 3, 1)[i % 3] for i, c in enumerate(champ)) % 10


def _controle_ok(champ, chiffre):
    return chiffre.isdigit() and _controle(champ) == int(chiffre)


def _noms_mrz(zone):
    zone = zone.strip("<")
    parties = re.split(r"<<", zone, maxsplit=1)
    nom = parties[0].replace("<", " ").strip()
    prenoms = parties[1].replace("<", " ").strip() if len(parties) > 1 else ""
    return nom, prenoms


def _ajuster(l, n):
    return l.ljust(n, "<")[:n]


def _lire_mrz(lignes):
    cands = []
    for i, l in enumerate(lignes):
        brut = l.upper().replace("«", "<")
        if len(re.sub(r"[A-Z0-9<\s]", "", brut)) > 2:
            continue
        c = re.sub(r"[^A-Z0-9<]", "", brut)
        if len(c) >= 26 and "<" in c:
            cands.append((i, c))

    for k in range(len(cands)):
        i, a = cands[k]
        suite = [cands[k]]
        for j in range(k + 1, min(k + 3, len(cands))):
            if cands[j][0] == suite[-1][0] + 1:
                suite.append(cands[j])

        # TD3 : passeport, 2 lignes de 44
        if len(suite) >= 2 and len(a) >= 42 and len(suite[1][1]) >= 42:
            l1, l2 = _ajuster(a, 44), _ajuster(suite[1][1], 44)
            nom, prenoms = _noms_mrz(l1[5:])
            doc = l2[0:9]
            return {"code": l1[0], "numero": doc.replace("<", ""), "nom": nom, "prenoms": prenoms,
                    "valide": _controle_ok(doc, l2[9])}

        # TD1 : carte, 3 lignes de 30
        if len(suite) >= 3 and all(26 <= len(s[1]) <= 32 for s in suite[:3]):
            l1, l3 = _ajuster(suite[0][1], 30), _ajuster(suite[2][1], 30)
            doc = l1[5:14]
            nom, prenoms = _noms_mrz(l3)
            return {"code": l1[0], "numero": doc.replace("<", ""), "nom": nom, "prenoms": prenoms,
                    "valide": _controle_ok(doc, l1[14])}

        # TD2 : 2 lignes de 36 (cartes d'identité françaises, titres de séjour)
        if len(suite) >= 2 and 33 <= len(a) <= 38 and 33 <= len(suite[1][1]) <= 38:
            l1, l2 = _ajuster(a, 36), _ajuster(suite[1][1], 36)
            if l1.startswith("IDFRA") and _controle_ok(l2[:12], l2[12]):
                nom, _ = _noms_mrz(l1[5:30])
                prenoms = l2[13:27].replace("<<", " ").replace("<", " ").strip()
                return {"code": "I", "numero": l2[:12], "nom": nom, "prenoms": prenoms, "valide": True}
            nom, prenoms = _noms_mrz(l1[5:])
            doc = l2[0:9]
            return {"code": l1[0], "numero": doc.replace("<", ""), "nom": nom, "prenoms": prenoms,
                    "valide": _controle_ok(doc, l2[9])}
    return None


# =====================================================================
# 3) Noms et prénoms par étiquettes (malgache et français)
# =====================================================================

# Mots qui terminent une valeur (étiquette voisine lue sur la même ligne)
_COUPURE = {
    "teraka", "tamin", "tamin'ny", "tao", "laharana", "famantarana", "sexe", "sex", "genre",
    "date", "naissance", "lieu", "nationalite", "nationality", "taille", "height", "signature",
    "ne", "nee", "fanampin", "prenom", "prenoms", "expire", "valable", "validite", "adresse",
}
# Mots qui ne sont jamais un nom ou un prénom (utilisé pour les valeurs sur la ligne suivante)
_STOP = _COUPURE | {
    "ny", "kara", "panondrom", "pirenena", "kara-panondrom-pirenena", "tanindrazana", "fandrosoana",
    "fitiavana", "finiavana", "madagasikara", "anarana", "nom", "identite", "nationale", "carte",
    "manokana", "particulier", "d'identite", "of", "republique", "francaise", "french", "passeport",
    "passport", "type", "code", "pays", "authority", "autorite", "delivre", "document", "titulaire",
    "statut", "district", "residence", "resident", "permis", "conduire", "surname", "given", "names",
    "valid", "sur", "address", "signe", "delivrance", "place", "birth", "expiry", "expiration",
}

_MG = r"an[ao]r[ao]n[ao]?"
_FANAMPIN = r"fanampin\w*(?:['’]\s*)?(?:" + _MG + r")?"
_PRENOM = r"(?:prenoms?(?:\(s\))?|given\s*names?|first\s*names?|forenames?)"
_NOM = r"(?:noms?|surnames?|last\s*names?|family\s*names?)"
_MOT_ETIQUETTE = re.compile(rf"(?:{_FANAMPIN}|{_PRENOM}|{_MG}|{_NOM})")
_EST_PRENOM = re.compile(r"fanampin|prenom|given|first|forename")
_EST_MALGACHE = re.compile(r"fanampin|an[ao]r")


def _norm1(texte):
    """Minuscules sans accents, en gardant EXACTEMENT la même longueur (positions conservées)."""
    sortie = []
    for c in texte:
        d = "".join(x for x in unicodedata.normalize("NFKD", c) if not unicodedata.combining(x))
        sortie.append((d[:1] or c).lower())
    return "".join(sortie)


def _peler(ligne):
    """Retire les étiquettes au début d'une ligne.
    Renvoie (type, valeur) avec type = 'nom', 'prenoms' ou None. Gère « Anarana/Nom RABE »,
    « ANARANA-NOM RABE », « Nom : RABE » et les étiquettes collées à la valeur (« Anarana/NomRABE »)."""
    n = _norm1(ligne)
    pos = re.match(r"[\W_]*", n).end()
    mots = []
    while True:
        m = _MOT_ETIQUETTE.match(n, pos)
        if not m:
            break
        mot = m.group(0)
        fin = m.end()
        colle = fin < len(n) and n[fin].isalpha()
        if colle:
            # collé à la valeur : accepté seulement pour une paire bilingue de même sens
            # (malgache + français : « Anarana/NomRABE »), jamais pour un prénom comme « Nomena »
            if not mots:
                break
            prec = mots[-1]
            meme_sens = bool(_EST_PRENOM.match(prec)) == bool(_EST_PRENOM.match(mot))
            langue_differente = bool(_EST_MALGACHE.match(prec)) != bool(_EST_MALGACHE.match(mot))
            if meme_sens and langue_differente:
                mots.append(mot)
                pos = fin
            break
        mots.append(mot)
        pos = fin + re.match(r"[\W_]*", n[fin:]).end()
    if not mots:
        return None, ligne
    typ = "prenoms" if any(_EST_PRENOM.match(x) for x in mots) else "nom"
    return typ, ligne[pos:]


def _tokens(ligne):
    return [t for t in re.split(r"[\s/:|]+", ligne) if t]


def _n(tok):
    return re.sub(r"[()]", "", _norm(tok))


def _lettres(t):
    return re.sub(r"[^A-Za-zÀ-ÿ'’\-]", "", t).strip("-'’")


def _recoller(toks):
    """« L E L O U P » (lettres espacées de la carte) -> « LELOUP »."""
    sortie, serie = [], []
    for t in toks + [""]:
        if len(t) == 1 and t.isalpha():
            serie.append(t)
            continue
        if len(serie) >= 3:
            sortie.append("".join(serie))
        else:
            sortie.extend(serie)
        serie = []
        if t:
            sortie.append(t)
    return sortie


def _valeur_propre(texte):
    """Garde les mots de la valeur jusqu'à la prochaine étiquette (« RABE Sexe M » -> « RABE »)."""
    mots = []
    for t in _recoller(_tokens(texte)):
        if _n(t).strip(",.;") in _COUPURE or re.search(r"\d", t):
            break
        w = _lettres(t)
        if len(w) >= 2:
            mots.append(w)
    return " ".join(mots)


def _etiquette_nom(tokens):
    return _peler(" ".join(tokens))[0] == "nom"


def _etiquette_prenom(tokens):
    return _peler(" ".join(tokens))[0] == "prenoms"


def _ligne_de_valeur(ligne):
    """Vrai si la ligne peut être un nom ou un prénom (ni chiffre, ni étiquette, ni zone de lecture)."""
    if re.search(r"\d", ligne) or "<" in ligne or _peler(ligne)[0] is not None:
        return False
    if ":" in ligne or "()" in ligne:
        return False
    if re.search(r"teraka|tamin|laharan|famantaran|signepart|neele|nele\b|\btao", _norm(re.sub(r"\s+", "", ligne)) + " " + _norm(ligne)):
        return False  # étiquettes collées (« TERAKATAMINNYINE()le: »)
    toks = _tokens(ligne)
    if not toks or len(toks) > 5:
        return False
    for t in toks:
        n = _n(t).strip(",.")
        if n in _STOP or n.startswith(("republik", "repoblik")):
            return False
    return True


def _noms_par_etiquettes(lignes):
    nom = prenoms = ""
    for i, ligne in enumerate(lignes):
        typ, reste = _peler(ligne)

        if typ == "nom" and not nom:
            v = _valeur_propre(reste)
            if len(v) < 2 and i + 1 < len(lignes) and _ligne_de_valeur(lignes[i + 1]):
                v = _valeur_propre(lignes[i + 1])
            nom = v

        elif typ == "prenoms" and not prenoms:
            v = _valeur_propre(reste)
            mots = v.split()
            if mots and difflib.SequenceMatcher(None, mots[0].lower(), "prenoms").ratio() >= 0.55:
                v = " ".join(mots[1:])  # « PCHOmS », « PrS » = étiquette « Prénoms » mal lue
            suivantes = lignes[i + 1:i + 3]
            if len(v) < 2 and suivantes and _ligne_de_valeur(suivantes[0]):
                v = _valeur_propre(suivantes[0])
                suivantes = suivantes[1:]
            for s in suivantes:  # les prénoms peuvent continuer sur la ligne suivante
                if _ligne_de_valeur(s):
                    v = (v + " " + _valeur_propre(s)).strip()
                else:
                    break
            prenoms = v
    return nom, prenoms


# ---------------------------------------------------------------------
# Pièces sans étiquettes « Nom / Prénoms » : permis de conduire européen (champs numérotés
# 1. NOM  2. Prénoms  3. Naissance  4a. Délivrance  4b. Expiration  5. N° du permis)
# ---------------------------------------------------------------------

_CHAMP_NUM = re.compile(r"^\s*([1Il|]|[2Z]|3|4\s?[abcABC]|4|5|6|7|8|9|10)\s*[.):]\s*(.*)$")


def _cle_champ(brut):
    brut = brut.replace(" ", "").lower()
    return {"i": "1", "l": "1", "|": "1", "z": "2"}.get(brut, brut)


def _champs_numerotes(lignes):
    """Lit les champs 1 (nom), 2 (prénoms) et 5 (n° du permis). Renvoie None si la pièce n'a pas
    cette présentation (il faut les champs 1 et 2 et au moins un autre champ numéroté)."""
    champs, ordre = {}, {}
    for i, ligne in enumerate(lignes):
        m = _CHAMP_NUM.match(ligne)
        if not m:
            continue
        cle = _cle_champ(m.group(1))
        if cle not in champs:
            champs[cle] = m.group(2)
            ordre[cle] = i
    if "1" not in champs or "2" not in champs or not ({"3", "4", "4a", "4b", "4c", "5", "6", "7"} & set(champs)):
        return None

    def valeur(cle):
        v = champs[cle]
        if len(_valeur_propre(v)) < 2:  # valeur sur la ligne suivante
            k = ordre[cle] + 1
            if k < len(lignes) and _ligne_de_valeur(lignes[k]) and not _CHAMP_NUM.match(lignes[k]):
                v = lignes[k]
        return _valeur_propre(v.replace(",", " "))

    numero = ""
    # permis malgache : n° au champ 7 (le 5 est l'adresse) ; permis européen : n° au champ 5
    for cle in ("7", "5"):
        if not numero and cle in champs:
            numero = _jeton_numero(champs[cle]) or ""
    if not numero:  # champ 7 collé à la fin d'une autre ligne (« 6. 07/06/2016 7. N° 0564665T »)
        for ligne in lignes:
            m = re.search(r"\s7\s*[.)]\s*(?:n\W{0,2}\s*)?(.*)$", ligne, re.I)
            if m:
                numero = _jeton_numero(m.group(1))
                if numero:
                    break
    return {"nom": valeur("1"), "prenoms": valeur("2"), "numero": numero}


_ENTETES = {
    "driving", "licence", "license", "permis", "conduire", "card", "carte", "identity", "union",
    "europeenne", "european", "europe", "republique", "francaise", "madagasikara", "repoblika",
    "repoblikan'i", "passeport", "passport", "titre", "sejour", "residence", "resident",
}


def _nom_avant_prenoms(lignes):
    """Étiquette « Nom » illisible mais « Prénoms » trouvée : le nom est la ligne juste au-dessus."""
    for i, ligne in enumerate(lignes):
        if _peler(ligne)[0] == "prenoms":
            if i > 0 and _ligne_de_valeur(lignes[i - 1]):
                v = _valeur_propre(lignes[i - 1])
                if len(v) >= 3 and not any(_n(t).strip(",.") in _ENTETES for t in _tokens(v)):
                    return v
            return ""
    return ""


def _deviner(lignes):
    """Dernier recours pour une pièce sans étiquette : une ligne en MAJUSCULES (le nom) suivie d'une
    ligne en casse normale (les prénoms). Le résultat est toujours signalé comme incertain."""
    def mots(l):
        return [_lettres(t) for t in _tokens(l) if len(_lettres(t)) >= 2]

    def valide(l):
        if not _ligne_de_valeur(l):
            return False
        return not any(_n(t).strip(",.") in _ENTETES for t in _tokens(l))

    for i in range(len(lignes) - 1):
        a, b = lignes[i], lignes[i + 1]
        if not (valide(a) and valide(b)):
            continue
        ma, mb = mots(a), mots(b)
        if not ma or not mb or len(ma) > 4 or len(mb) > 4:
            continue
        if all(w.isupper() and len(w) >= 3 for w in ma) and all(w[0].isupper() and not w.isupper() for w in mb):
            return " ".join(ma), " ".join(mb)
    return "", ""


# =====================================================================
# 4) Numéro de la pièce
# =====================================================================

_CONFUSIONS = {"I": "1", "l": "1", "|": "1", "i": "1", "O": "0", "o": "0",
               "S": "5", "s": "5", "B": "8", "Z": "2", "z": "2"}

_ETIQ_NUMERO = re.compile(
    r"(?:\bn\W{0,2}\s*(?:de\s+|du\s+)?(?:carte|document|passeport|passport|titre|piece)\b"
    r"|\bncarte\b|\b(?:document|passport|card)\s*(?:no|number|n)\b|\bnumero\b)"
)


def extraire_cin(texte):
    """Numéro de 12 chiffres (CIN malgache, cartes de résident, anciennes CNI)."""
    for m in re.finditer(r"(?<!\d)(?:\d[ .\-]?){11}\d(?!\d)", texte):
        chiffres = re.sub(r"\D", "", m.group())
        if len(chiffres) == 12:
            return chiffres
    motif = r"(?<![A-Za-z0-9])[0-9IlOo|SsBZ](?:[ .\-]?[0-9IlOo|SsBZ]){11}(?![A-Za-z0-9])"
    for m in re.finditer(motif, texte):
        brut = re.sub(r"[ .\-]", "", m.group())
        if sum(c.isdigit() for c in brut) >= 6:
            return "".join(_CONFUSIONS.get(c, c) for c in brut)
    # Dernier recours : une ligne seule de 10-11 caractères chiffres/lettres confondues (un chiffre
    # a été perdu par l'OCR). On le propose quand même : le champ reste modifiable.
    for ligne in texte.splitlines():
        brut = re.sub(r"[ .\-]", "", ligne.strip())
        if re.fullmatch(r"[0-9IlOo|SsBZ]{10,11}", brut) and sum(c.isdigit() for c in brut) >= 5:
            return "".join(_CONFUSIONS.get(c, c) for c in brut)
    return ""


def _jeton_numero(texte):
    """Premier numéro plausible dans un morceau de ligne (chiffres éventuellement groupés)."""
    toks = [re.sub(r"[^A-Za-z0-9]", "", t) for t in texte.split()]
    toks = [t for t in toks if t]
    for k, t in enumerate(toks):
        u = t.upper()
        if t.isdigit():
            j = k + 1
            while len(u) < 9 and j < len(toks) and toks[j].isdigit():
                u += toks[j]
                j += 1
        if 6 <= len(u) <= 15 and sum(c.isdigit() for c in u) >= 3:
            return u
    return ""


def _numero_par_etiquette(lignes):
    for i, ligne in enumerate(lignes):
        m = _ETIQ_NUMERO.search(_norm(ligne))
        if not m:
            continue
        v = _jeton_numero(ligne[m.end():])
        if not v and i + 1 < len(lignes):
            v = _jeton_numero(lignes[i + 1])
        if v:
            return v
    return ""


def _numero_passeport(texte):
    m = re.search(r"(?<![A-Z0-9])\d{2}[A-Z]{2}\d{5}(?![A-Z0-9])", texte.upper())
    return m.group() if m else ""


# =====================================================================
# 5) Type de pièce
# =====================================================================

def detecter_type(texte, mrz):
    t = _norm(texte)
    t = t + " " + re.sub(r"[^a-z]", "", t)  # lecture sans espaces (« CARTEDERESIDENT »)
    if ("titre de sejour" in t or "titredesejour" in t) or "residence permit" in t:
        return "Titre de séjour"
    if ("carte de resident" in t or "cartederesident" in t):
        return "Carte de résident"
    if ("permis de conduire" in t or "permisdeconduire" in t) or "driving licen" in t:
        return "Permis de conduire"
    if (mrz and mrz["code"] == "P") or "passeport" in t or "passport" in t:
        return "Passeport"
    if mrz and mrz["code"] in ("I", "A", "C"):
        return "Carte nationale d'identité"
    if "carte nationale" in t or "carte d'identite" in t or "identity card" in t or "anarana" in t:
        return "Carte nationale d'identité"
    return "Autre pièce"


# =====================================================================
# 6) Assemblage
# =====================================================================

def analyser(texte):
    lignes = [l.strip() for l in texte.splitlines() if l.strip()]
    mrz = _lire_mrz(lignes)

    nom, prenoms = _noms_par_etiquettes(lignes)
    numerotes = _champs_numerotes(lignes) if not (nom and prenoms) else None
    if numerotes:
        nom = nom or numerotes["nom"]
        prenoms = prenoms or numerotes["prenoms"]
    if mrz:
        nom = nom or mrz["nom"]
        prenoms = prenoms or mrz["prenoms"]

    incertain = False
    if prenoms and not nom:
        nom = _nom_avant_prenoms(lignes)
        incertain = bool(nom)
    if not nom and not prenoms:
        nom, prenoms = _deviner(lignes)
        incertain = bool(nom)

    numero = ""
    if mrz and mrz["valide"] and mrz["numero"]:
        numero = mrz["numero"]
    numero = (numero or (numerotes["numero"] if numerotes else "") or _numero_par_etiquette(lignes)
              or extraire_cin(texte) or _numero_passeport(texte) or (mrz["numero"] if mrz else ""))

    complet = " ".join(p for p in (nom.upper(), prenoms.title()) if p)
    return {
        "nom_complet": complet,
        "cin": numero,
        "type_piece": "Permis de conduire" if numerotes else detecter_type(texte, mrz),
        "mrz": bool(mrz),
        "incertain": incertain,
        "texte": texte,
    }


def _fusion(r1, r2):
    """Combine deux lectures de la même pièce : chaque champ vient de la lecture qui l'a trouvé."""
    if not r2:
        return r1
    def force(r):  # plus c'est grand, plus le nom est fiable
        return (0 if r["incertain"] else 10) + len(r["nom_complet"].split())
    a, b = (r1, r2) if force(r1) >= force(r2) else (r2, r1)
    res = dict(a)
    for cle in ("nom_complet", "cin"):
        if not res[cle] and b[cle]:
            res[cle] = b[cle]
            if cle == "nom_complet":
                res["incertain"] = b["incertain"]
    if res["type_piece"] == "Autre pièce":
        res["type_piece"] = b["type_piece"]
    res["mrz"] = r1["mrz"] or r2["mrz"]
    res["cin"] = r1["cin"] or r2["cin"] or res["cin"]  # le numéro de la 1re lecture prime
    return res


def _deduire(texte):
    try:
        from .ocr_deduction import deduire
    except ImportError:
        from ocr_deduction import deduire
    try:
        return deduire(texte)
    except Exception:  # l'étape 1 est une aide : en cas de souci on garde le texte brut
        return texte


def lire_cin(fichier):
    """ÉTAPE 0 : lecture OCR  ->  ÉTAPE 1 : déduction des mots (ocr_deduction)  ->  ÉTAPE 2 : extraction."""
    texte, relu, angle = _lire_texte(_ouvrir(fichier))
    textes = [texte] + ([relu] if relu else [])
    resultats = []
    for t in textes:                       # le texte brut d'abord : son numéro prime
        resultats.append(analyser(t))
        propre = _deduire(t)
        if propre != t:
            resultats.append(analyser(propre))
    res = resultats[0]
    for r in resultats[1:]:
        res = _fusion(res, r)
    propre = _deduire(texte)
    res["texte"] = texte
    if propre != texte:
        res["texte"] += "\n--- après déduction des mots ---\n" + propre
    if relu:
        res["texte"] += "\n--- relecture redressée ---\n" + relu
    res["rotation"] = angle  # degrés (sens inverse des aiguilles) pour remettre la pièce à l'endroit
    return res
