import logging
import os
import socket
import threading
from pathlib import Path

from dotenv import load_dotenv

from ftp_server import make_ftp_server
from smb_server import make_smb_server
from discovery import start_mdns, start_netbios_broadcast, start_nbns_server

load_dotenv()

DATA_DIR          = Path(os.environ.get("NAS_DATA_DIR",         "./data"))
SMB_HOST          = os.environ.get("NAS_SMB_HOST",              "0.0.0.0")
SMB_PORT          = int(os.environ.get("NAS_SMB_PORT",          "445"))
SMB_SHARE         = os.environ.get("NAS_SMB_SHARE",             "NAS")
SMB_LOG           = os.environ.get("NAS_SMB_LOG",               "/tmp/nas_smb.log")
FTP_HOST          = os.environ.get("NAS_FTP_HOST",              "0.0.0.0")
FTP_PORT          = int(os.environ.get("NAS_FTP_PORT",          "2121"))
FTP_PASSIVE_START = int(os.environ.get("NAS_FTP_PASSIVE_START", "60000"))
FTP_PASSIVE_END   = int(os.environ.get("NAS_FTP_PASSIVE_END",   "60050"))
USER              = os.environ.get("NAS_USER",                  "camera")
PASS              = os.environ.get("NAS_PASS",                  "xiaomi123")


def _local_ip() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]


def _print_info(ip: str) -> None:
    sep = "─" * 50
    print(f"\n{sep}")
    print("  NAS Server  —  Xiaomi / Mijia")
    print(sep)
    print(f"  IP local : {ip}")
    print()
    print("  [SMB]  auto-descubrimiento desde la app")
    print(f"    Ruta    :  \\\\{ip}\\{SMB_SHARE}")
    print(f"    Puerto  :  {SMB_PORT}  (requiere sudo)")
    print()
    print("  [FTP]  backup / configuracion manual")
    print(f"    Servidor:  {ip}:{FTP_PORT}")
    print(f"    Usuario :  {USER}")
    print(f"    Clave   :  {PASS}")
    print()
    print(f"  Carpeta  :  {DATA_DIR.resolve()}")
    print(sep)
    print("  Ctrl+C para detener\n")


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s  %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    ip = _local_ip()

    ftp = make_ftp_server(DATA_DIR, FTP_HOST, FTP_PORT, USER, PASS,
                          FTP_PASSIVE_START, FTP_PASSIVE_END)
    smb = make_smb_server(DATA_DIR, SMB_HOST, SMB_PORT, SMB_SHARE, USER, PASS,
                          smb_log=SMB_LOG)

    threading.Thread(target=ftp.serve_forever, daemon=True, name="ftp").start()
    threading.Thread(target=smb.start,         daemon=True, name="smb").start()
    zc        = start_mdns(SMB_SHARE, ip, SMB_PORT)
    nb_stop   = start_netbios_broadcast(SMB_SHARE, ip)
    nbns_stop = start_nbns_server(SMB_SHARE, ip)

    _print_info(ip)

    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        print("\nDeteniendo...")
        nb_stop.set()
        nbns_stop.set()
        ftp.close_all()
        smb.stop()
        zc.close()


if __name__ == "__main__":
    main()
