import logging
from pathlib import Path
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer
from pyftpdlib.authorizers import DummyAuthorizer


def make_ftp_server(
    data_dir: Path,
    host: str,
    port: int,
    user: str,
    password: str,
    passive_start: int = 60000,
    passive_end: int   = 60050,
) -> FTPServer:
    data_dir.mkdir(parents=True, exist_ok=True)

    authorizer = DummyAuthorizer()
    authorizer.add_user(user, password, str(data_dir.resolve()), perm="elradfmwMT")

    class _Handler(FTPHandler):
        def on_file_received(self, file):
            size_mb = Path(file).stat().st_size / 1_048_576
            try:
                rel = Path(file).relative_to(data_dir.resolve())
            except ValueError:
                rel = file
            logging.info("[FTP] guardado   %-55s  %.2f MB", rel, size_mb)

        def on_incomplete_file_received(self, file):
            logging.warning("[FTP] incompleto %s — eliminando", file)
            Path(file).unlink(missing_ok=True)

    _Handler.authorizer    = authorizer
    _Handler.passive_ports = range(passive_start, passive_end)
    _Handler.max_cons      = 10
    _Handler.banner        = "NAS FTP ready"

    return FTPServer((host, port), _Handler)
