from io import BytesIO

from argon2 import PasswordHasher
from cryptography.fernet import Fernet
from flask import current_app
from PIL import Image, ImageOps, UnidentifiedImageError

_ph = PasswordHasher()


def hash_password(pwd):
    return _ph.hash(pwd)


def verify_password(pwd_hash, pwd):
    try:
        return _ph.verify(pwd_hash, pwd)
    except Exception:
        return False


def mot_de_passe_valide(pwd):
    return (
        len(pwd) >= 10
        and any(c.isalpha() for c in pwd)
        and any(c.isdigit() for c in pwd)
        and any(not c.isalnum() for c in pwd)
    )


def _fernet():
    return Fernet(current_app.config["FERNET_KEY"].encode())


def chiffrer_photo(file_storage, rotation=0):
    """Valide l'image, la réduit, la chiffre et renvoie les octets chiffrés (déposés ensuite sur Drive)."""
    try:
        img = Image.open(file_storage.stream)
        img = ImageOps.exif_transpose(img).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ValueError("Fichier image invalide.")

    if rotation in (90, 180, 270):  # pièce remise à l'endroit (angle donné par la lecture OCR)
        img = img.rotate(rotation, expand=True)
    img.thumbnail((1600, 1600))
    buf = BytesIO()
    img.save(buf, "JPEG", quality=80)
    return _fernet().encrypt(buf.getvalue())


def dechiffrer_photo(octets):
    return _fernet().decrypt(octets)
