import logging
import struct
import threading
from pathlib import Path
from impacket.smbserver import SimpleSMBServer
from impacket.nmb import NetBIOSTimeout

# Descriptor de seguridad mínimo (self-relative, NULL DACL = acceso total).
# Revision=1, Control=SE_SELF_RELATIVE|SE_DACL_PRESENT, todos los offsets en 0.
_NULL_DACL_SD = struct.pack('<BBHIIII', 1, 0, 0x8004, 0, 0, 0, 0)

def _smb_thread_excepthook(args):
    if issubclass(args.exc_type, NetBIOSTimeout):
        return
    if issubclass(args.exc_type, (BrokenPipeError, ConnectionResetError)):
        import traceback as _tb
        frames = "".join(_tb.format_tb(args.exc_tb))
        if "impacket" in frames:
            return
    threading.__excepthook__(args)

threading.excepthook = _smb_thread_excepthook

_LM_EMPTY = "aad3b435b51404eeaad3b435b51404ee"


def _nt_hash(password: str) -> str:
    # hashlib no incluye MD4 en Python 3.13 + OpenSSL 3; usamos pycryptodomex (dep de impacket)
    from Cryptodome.Hash import MD4
    return MD4.new(password.encode("utf-16-le")).hexdigest()


def _patch_server_name(server: SimpleSMBServer, name: str) -> None:
    """Fija el nombre NetBIOS que anuncia impacket (por defecto es aleatorio)."""
    cfg = server._SimpleSMBServer__smbConfig          # name-mangling del atributo privado
    inner = server._SimpleSMBServer__server
    cfg.set("global", "server_name", name.upper())
    cfg.set("global", "server_domain", "WORKGROUP")
    inner.setServerConfig(cfg)
    inner.processConfigFile()


def _patch_smb2_create(server: SimpleSMBServer) -> None:
    """Intercepta smb2Create para:
    1. Logear createDisposition y errorCode (diagnóstico).
    2. Tratar FILE_OPEN sobre archivo inexistente como FILE_OPEN_IF,
       para que la cámara Xiaomi pueda crear archivos nuevos sin error.
    """
    import os
    from impacket.smbserver import smb2, normalize_path

    FILE_OPEN    = smb2.FILE_OPEN     # 0x01 — abrir solo si existe
    FILE_OPEN_IF = smb2.FILE_OPEN_IF  # 0x03 — abrir o crear

    inner = server._SimpleSMBServer__server
    cmds  = inner._SMBSERVER__smb2Commands
    original = cmds[smb2.SMB2_CREATE]

    _log = logging.getLogger("impacket")

    FILE_OPENED  = 1
    FILE_CREATED = 2

    def _create_wrapper(conn_id, smb_server, recv_packet):
        req  = smb2.SMB2Create(recv_packet['Data'])
        disp = req['CreateDisposition']
        name = req['Buffer'][:req['NameLength']].decode('utf-16le', errors='replace')

        patched = False
        existed = None

        # FILE_OPEN sobre archivo inexistente → promover a FILE_OPEN_IF
        if disp == FILE_OPEN:
            try:
                conn_data  = smb_server.getConnectionData(conn_id)
                tid        = recv_packet['TreeID']
                if tid in conn_data['ConnectedShares']:
                    share_path = conn_data['ConnectedShares'][tid].get('path', '')
                    if share_path:
                        full    = os.path.join(share_path, normalize_path(name))
                        existed = os.path.exists(full)
                        if not existed:
                            _log.warning("[NAS] FILE_OPEN→FILE_OPEN_IF: '%s'", name)
                            req['CreateDisposition'] = FILE_OPEN_IF
                            recv_packet['Data'] = req.getData()
                            patched = True
            except Exception as exc:
                _log.debug("[NAS] patch FILE_OPEN error: %s", exc)

        resp_cmds, resp_pkts, error_code = original(conn_id, smb_server, recv_packet)

        # Corregir CreateAction: impacket devuelve createDisposition en vez del valor
        # real (FILE_CREATED/FILE_OPENED), lo que confunde a clientes como la cámara.
        if error_code == 0 and patched and existed is not None and resp_cmds:
            try:
                resp_cmds[0]['CreateAction'] = FILE_OPENED if existed else FILE_CREATED
            except Exception:
                pass

        if error_code != 0:
            _log.warning("[NAS] smb2Create '%s' disp=0x%x → err=0x%x", name, disp, error_code)

        return resp_cmds, resp_pkts, error_code

    cmds[smb2.SMB2_CREATE] = _create_wrapper


def _patch_smb2_query_info(server: SimpleSMBServer) -> None:
    """Devuelve un descriptor de seguridad mínimo para SMB2_0_INFO_SECURITY en vez de
    STATUS_ACCESS_DENIED, que es lo que impide copiar archivos desde Windows."""
    from impacket.smbserver import smb2, STATUS_SUCCESS

    SMB2_0_INFO_SECURITY = smb2.SMB2_0_INFO_SECURITY

    inner    = server._SimpleSMBServer__server
    cmds     = inner._SMBSERVER__smb2Commands
    original = cmds[smb2.SMB2_QUERY_INFO]

    def _query_info_wrapper(conn_id, smb_server, recv_packet):
        from impacket.smbserver import smb2 as _s2
        query = _s2.SMB2QueryInfo(recv_packet['Data'])
        if query['InfoType'] == SMB2_0_INFO_SECURITY:
            resp = _s2.SMB2QueryInfo_Response()
            resp['OutputBufferOffset'] = 0x48
            resp['OutputBufferLength'] = len(_NULL_DACL_SD)
            resp['Buffer'] = _NULL_DACL_SD
            return [resp], None, STATUS_SUCCESS
        return original(conn_id, smb_server, recv_packet)

    cmds[smb2.SMB2_QUERY_INFO] = _query_info_wrapper


def make_smb_server(
    data_dir: Path,
    host: str,
    port: int,
    share_name: str = "NAS",
    user: str = "",
    password: str = "",
    smb_log: str = "/tmp/nas_smb.log",
) -> SimpleSMBServer:
    data_dir.mkdir(parents=True, exist_ok=True)

    server = SimpleSMBServer(listenAddress=host, listenPort=port)
    server.addShare(share_name.upper(), str(data_dir.resolve()), "Camera NAS Storage")
    server.setSMBChallenge("")
    server.setSMB2Support(True)
    server.setNTLMSupport(True)

    _patch_server_name(server, share_name)

    if user and password:
        server.addCredential(user, 0, _LM_EMPTY, _nt_hash(password))

    # Log a fichero y a consola para diagnosticar qué envía la app Xiaomi
    server.setLogFile(smb_log)

    _patch_smb2_create(server)
    _patch_smb2_query_info(server)

    impacket_log = logging.getLogger("impacket")
    impacket_log.setLevel(logging.WARNING)
    if not impacket_log.handlers:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("%(asctime)s [SMB] %(message)s", "%H:%M:%S"))
        impacket_log.addHandler(h)

    return server
