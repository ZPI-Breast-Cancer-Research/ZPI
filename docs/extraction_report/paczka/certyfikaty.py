"""Zapisuje certyfikaty zaufane w tym systemie do pliku dla pip. Potrzebne, gdy antywirus sprawdza
ruch HTTPS własnym certyfikatem, którego pip nie zna."""

import ssl
import sys
from pathlib import Path

certificates = ssl.create_default_context().get_ca_certs(binary_form=True)
Path(sys.argv[1]).write_text("".join(map(ssl.DER_cert_to_PEM_cert, certificates)), encoding="ascii")
