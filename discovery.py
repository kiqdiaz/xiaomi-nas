import logging
import socket
import struct
import random
import threading
import time
from zeroconf import Zeroconf, ServiceInfo


# ── mDNS ──────────────────────────────────────────────────────────────────────

def _local_hostname() -> str:
    """Hostname normalizado para el SRV target (nunca duplica '.local.')."""
    h = socket.gethostname()
    h = h.removesuffix(".local.").removesuffix(".local")
    return h + ".local."


def start_mdns(server_name: str, ip: str, port: int = 445) -> Zeroconf:
    """Anuncia el share SMB via mDNS para que la app Xiaomi lo descubra."""
    zc = Zeroconf()
    server = _local_hostname()
    for svc_type in ("_smb._tcp.local.", "_device-info._tcp.local."):
        info = ServiceInfo(
            svc_type,
            f"{server_name}.{svc_type}",
            addresses=[socket.inet_aton(ip)],
            port=port,
            properties={"model": "NAS"},
            server=server,
        )
        zc.register_service(info)
    return zc


# ── NetBIOS broadcast (UDP 138) ───────────────────────────────────────────────
# Permite que la app Xiaomi (y otros clientes Android/SMB) descubran el
# servidor igual que descubren equipos Windows — sin depender de multicast mDNS.

def _nb_encode(name: str, suffix: int = 0x20) -> bytes:
    """First-level NetBIOS name encoding (RFC 1001)."""
    padded = name.upper().ljust(15)[:15] + chr(suffix)
    enc = b""
    for c in padded:
        n = ord(c)
        enc += bytes([0x41 + (n >> 4), 0x41 + (n & 0x0F)])
    return b"\x20" + enc + b"\x00"


def _host_announcement_packet(server_name: str, src_ip: str) -> bytes:
    """Construye un datagrama NBDS con Host Announcement (MS-BRWS §2.2.2.1)."""
    src_name = _nb_encode(server_name, 0x20)
    dst_name = _nb_encode("\x01\x02__MSBROWSE__\x02", 0x01)
    mailslot = b"\\MAILSLOT\\BROWSE\x00"
    name_b   = (server_name.upper() + "\x00" * 16)[:16].encode()
    comment  = b"NAS Storage\x00"

    host_ann = (
        bytes([0x01, 0x00])             # opcode=HostAnnouncement, updateCount
        + struct.pack("<I", 60_000)     # periodicity 60 s
        + name_b                        # server name (16 bytes)
        + bytes([0x05, 0x00])           # OS version 5.0
        + struct.pack("<I", 0x00000003) # serverType: WORKSTATION | SERVER
        + bytes([0x0F, 0x01])           # browser version 15.1
        + struct.pack("<H", 0xAA55)     # signature
        + comment
    )

    # Minimal SMB Trans header wrapping the mailslot write
    smb = (
        b"\xff\x53\x4d\x42\x25"              # SMB signature + Trans cmd
        b"\x00\x00\x00\x00"                  # NT status
        b"\x08\xc0"                          # flags
        + b"\x00" * 18                       # padding
        + b"\x11"                            # WordCount = 17
        + struct.pack("<HHH",
            len(host_ann), len(host_ann),    # TotalDataCount, DataCount
            len(mailslot))                   # NameLength
        + b"\x00" * 18                       # remaining word fields
        + struct.pack("<H", len(host_ann) + len(mailslot))
        + mailslot + host_ann
    )

    payload = src_name + dst_name + smb
    ip_int   = int.from_bytes(socket.inet_aton(src_ip), "big")
    dgram_id = random.randint(1, 0xFFFF)
    header   = struct.pack("!BBHIHHH",
        0x11, 0x02, dgram_id,
        ip_int, 138,
        len(payload), 0,
    )
    return header + payload


def _broadcast_ip(local_ip: str) -> str:
    parts = local_ip.split(".")
    return ".".join(parts[:3]) + ".255"


def _netbios_broadcaster(server_name: str, local_ip: str, stop: threading.Event) -> None:
    """Envía Host Announcement periódicamente (cada 60 s) por UDP broadcast."""
    bcast = _broadcast_ip(local_ip)
    pkt   = _host_announcement_packet(server_name, local_ip)
    sock  = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    try:
        while not stop.is_set():
            sock.sendto(pkt, (bcast, 138))
            stop.wait(60)   # anuncia cada minuto
    finally:
        sock.close()


def start_netbios_broadcast(server_name: str, ip: str) -> threading.Event:
    """Inicia el broadcaster NetBIOS en un hilo daemon. Retorna el Event de stop."""
    stop = threading.Event()
    t = threading.Thread(
        target=_netbios_broadcaster,
        args=(server_name, ip, stop),
        daemon=True,
        name="netbios-broadcast",
    )
    t.start()
    return stop


# ── NBNS server (UDP 137) ─────────────────────────────────────────────────────
# La app Xiaomi hace un broadcast NBNS para el nombre "*" (wildcard) en UDP 137.
# Cualquier máquina que responda es detectada; luego la app hace un query NBSTAT
# directo para obtener el nombre del servidor. Sin esto, solo aparece la laptop
# Windows (que sí tiene NBNS nativo); nuestro servidor es invisible.

def _parse_nbns_query(data: bytes):
    """
    Parsea un paquete NBNS de query (QR=0).
    Retorna (tran_id, name_bytes, qtype, name_str) o None si no es válido.
    name_bytes = los 34 bytes del nombre (length + encoded + null) para eco en respuesta.
    name_str   = nombre decodificado sin relleno (p.ej. "*" o "NAS").
    """
    if len(data) < 12:
        return None
    tran_id, flags, qdcount = struct.unpack_from("!HHH", data, 0)
    if flags & 0x8000 or qdcount == 0:  # descartar respuestas
        return None

    offset = 12
    if offset >= len(data) or data[offset] != 0x20:
        return None

    name_end = offset + 34  # 1 (length) + 32 (encoded) + 1 (null)
    if name_end + 4 > len(data):
        return None

    name_bytes = data[offset:name_end]
    qtype = struct.unpack_from("!H", data, name_end)[0]

    encoded = data[offset + 1: offset + 1 + 32]
    decoded_bytes = bytes(
        ((encoded[i * 2] - 0x41) << 4) | (encoded[i * 2 + 1] - 0x41)
        for i in range(16)
    )
    name_str = decoded_bytes.rstrip(b" \x00").decode("ascii", errors="replace")

    return tran_id, name_bytes, qtype, name_str


def _nb_response(tran_id: int, name_bytes: bytes, ip: str) -> bytes:
    """Respuesta positiva a un NAME QUERY (type=NB) con nuestra IP."""
    rdata = struct.pack("!H", 0x0000) + socket.inet_aton(ip)
    return (
        struct.pack("!HHHHHH", tran_id, 0x8500, 0, 1, 0, 0)
        + name_bytes
        + struct.pack("!HHI", 0x0020, 0x0001, 300)
        + struct.pack("!H", len(rdata)) + rdata
    )


def _nbstat_response(tran_id: int, name_bytes: bytes, server_name: str, mac: bytes) -> bytes:
    """Respuesta a un NODE STATUS REQUEST (type=NBSTAT) con nuestro nombre."""
    def entry(name: str, suffix: int, flags: int) -> bytes:
        return (name.upper() + " " * 15)[:15].encode("ascii") + bytes([suffix]) + struct.pack("!H", flags)

    names = entry(server_name, 0x20, 0x4400) + entry("WORKGROUP", 0x00, 0x8400)
    rdata = bytes([2]) + names + mac + b"\x00" * 46
    return (
        struct.pack("!HHHHHH", tran_id, 0x8400, 0, 1, 0, 0)
        + name_bytes
        + struct.pack("!HHI", 0x0021, 0x0001, 0)
        + struct.pack("!H", len(rdata)) + rdata
    )


def _nbns_handler(server_name: str, ip: str, stop: threading.Event) -> None:
    """Servidor NBNS: responde a broadcast wildcard y queries NBSTAT directos."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(1.0)
        sock.bind(("0.0.0.0", 137))
    except OSError as exc:
        logging.warning("NBNS: no se pudo abrir UDP 137 (%s) — se requiere sudo", exc)
        return

    # MAC derivada de la IP (dirección localmente administrada, válida como identificador)
    mac = b"\x02\x00" + socket.inet_aton(ip)
    our_name = server_name.upper()

    logging.info("NBNS server escuchando en UDP 137")
    try:
        while not stop.is_set():
            try:
                data, addr = sock.recvfrom(576)
            except socket.timeout:
                continue

            parsed = _parse_nbns_query(data)
            if parsed is None:
                continue

            tran_id, name_bytes, qtype, name_str = parsed
            if name_str not in ("*", our_name):
                continue

            if qtype == 0x0020:    # NB — quieren saber si existimos
                sock.sendto(_nb_response(tran_id, name_bytes, ip), addr)
            elif qtype == 0x0021:  # NBSTAT — quieren nuestro nombre
                sock.sendto(_nbstat_response(tran_id, name_bytes, server_name, mac), addr)
    finally:
        sock.close()


def start_nbns_server(server_name: str, ip: str) -> threading.Event:
    """Inicia el servidor NBNS en UDP 137 (requiere sudo). Retorna el Event de stop."""
    stop = threading.Event()
    threading.Thread(
        target=_nbns_handler,
        args=(server_name, ip, stop),
        daemon=True,
        name="nbns-server",
    ).start()
    return stop
