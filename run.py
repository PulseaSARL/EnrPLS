import os

from dotenv import load_dotenv
from waitress import serve

load_dotenv()

from app import create_app  # noqa: E402

app = create_app()

if __name__ == "__main__":
    derriere_proxy = os.environ.get("TRUST_PROXY") == "1"

    if derriere_proxy:
        # Production : écoute locale uniquement, et seul Caddy (127.0.0.1) est de confiance
        print("Serveur sur 127.0.0.1:8000 (derrière Caddy)")
        serve(
            app,
            host="127.0.0.1",
            port=8000,
            threads=4,
            trusted_proxy="127.0.0.1",
            trusted_proxy_headers={
                "x-forwarded-for",
                "x-forwarded-proto",
                "x-forwarded-host",
            },
            clear_untrusted_proxy_headers=True,
        )
    else:
        # Test : accessible depuis le réseau, en HTTP
        print("Serveur sur 0.0.0.0:8000 (mode test)")
        serve(app, host="0.0.0.0", port=8000, threads=4)