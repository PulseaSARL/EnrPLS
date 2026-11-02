"""ÉTAPE 1 de la lecture des pièces : déduction des mots.

Entrée : le texte brut sorti du moteur OCR (RapidOCR), avec ses erreurs :
« TERAKATAMINNYINE()le: », « ANARANA/Nom:RABE », « PCHOmS », « MbolaniainaRora »…
Sortie : le même texte, remis au propre (étiquettes réécrites, mots recollés/séparés).

Aucune donnée n'est extraite ici : l'ÉTAPE 2 (ocr.analyser) s'en charge. Cette étape ne touche
qu'aux ÉTIQUETTES imprimées sur la pièce (liste fermée ci-dessous) et aux mots collés ; elle ne
« corrige » jamais un nom ou un numéro, pour ne pas inventer une identité.
"""
import difflib
import re
import unicodedata

# Étiquette imprimée sur les pièces -> forme propre. Seules les étiquettes assez longues sont
# retrouvées ainsi (les courtes, « Nom », « Tao », sont gérées par l'étape 2).
ETIQUETTES = [
    "ANARANA / Nom :",
    "FANAMPIN'ANARANA / Prénoms :",
    "TERAKA TAMIN'NY / Né(e) le :",
    "LAHARANA / N° :",
    "FAMANTARANA MANOKANA / Signe particulier :",
    "Prénoms :",
    "Nationalité :",
    "Validité :",
    "District :",
    "Statut :",
    "Réf. du Visa :",
    "N° Carte :",
    "Surname :",
    "Given names :",
    "Signature du Titulaire",
    "Signature de l'Autorité",
]
SEUIL = 0.80
_ENTETE = re.compile(r"cartenational|republi|repoblik|karapanondrom|pirenena|identit|madagas|fitiavana|tanindrazana|fandrosoana")


def _lettres(s):
    """Lettres minuscules sans accents + position de chaque lettre dans la chaîne d'origine."""
    out, pos = [], []
    for i, c in enumerate(s):
        d = unicodedata.normalize("NFD", c)
        d = "".join(x for x in d if unicodedata.category(x) != "Mn").lower()
        if d.isalpha():
            out.append(d[0])
            pos.append(i)
    return "".join(out), pos


_CIBLES = [(e, _lettres(e)[0]) for e in ETIQUETTES]


def _candidats(ligne, brut, pos, propre, cible):
    """Meilleures fenêtres de lettres de la ligne qui ressemblent à l'étiquette."""
    n, m = len(brut), len(cible)
    seuil = SEUIL if m >= 10 else 0.88
    meilleur = None
    for taille in range(max(3, m - 5), m + 3):
        for i in range(0, n - taille + 1):
            r = difflib.SequenceMatcher(None, brut[i:i + taille], cible).ratio()
            if r < seuil:
                continue
            debut, fin = pos[i], pos[i + taille - 1] + 1
            borne = (debut == 0 or not ligne[debut - 1].isalpha()) + (fin >= len(ligne) or not ligne[fin].isalpha())
            note = r + 0.03 * borne  # on préfère couper entre deux mots plutôt qu'au milieu d'un nom
            if meilleur is None or note > meilleur[0]:
                meilleur = (note, m, debut, fin, propre)
    return meilleur


def _etiquettes_de_la_ligne(ligne):
    """Remplace dans la ligne chaque étiquette reconnue (même abîmée ou collée) par sa forme propre."""
    if "<" in ligne:  # zone MRZ : ne pas toucher
        return ligne
    brut, pos = _lettres(ligne)
    if _ENTETE.search(brut):  # lignes d'en-tête : « (Carte Nationale d'Identité) » n'est pas une étiquette
        return ligne
    cands = [c for c in (_candidats(ligne, brut, pos, p, c) for p, c in _CIBLES) if c]
    cands.sort(key=lambda c: (-c[0], -c[1]))
    retenus = []
    for c in cands:
        if all(c[3] <= r[2] or c[2] >= r[3] for r in retenus):  # pas de chevauchement
            retenus.append(c)
    for _note, _m, debut, fin, propre in sorted(retenus, key=lambda c: -c[2]):
        # on avale les signes d'étiquette autour (« / », « : », « () ») mais jamais un mot voisin
        while debut > 0 and ligne[debut - 1] in "/:|()'’ -":
            debut -= 1
        while fin < len(ligne) and ligne[fin] in "/:|()'’. -":
            fin += 1
        ligne = (ligne[:debut].rstrip() + " " + propre + " " + ligne[fin:].lstrip()).strip()
    return ligne


_COLLE = re.compile(r"^([A-ZÀ-Þ][a-zà-ÿ]{2,})([A-ZÀ-Þ][a-zà-ÿ]{2,})$")


def _mots_colles(ligne):
    """« MbolaniainaRora » -> « Mbolaniaina Rora » (minuscule suivie d'une majuscule)."""
    if "<" in ligne:
        return ligne
    sortie = []
    for t in ligne.split(" "):
        m = _COLLE.match(t)
        if m:
            t = m.group(1) + " " + m.group(2)
        sortie.append(t)
    return " ".join(sortie)


def deduire(texte):
    lignes = []
    for ligne in texte.splitlines():
        if ligne.strip():
            ligne = _mots_colles(_etiquettes_de_la_ligne(ligne.strip()))
        lignes.append(ligne)
    return "\n".join(lignes)
