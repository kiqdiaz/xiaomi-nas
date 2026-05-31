# NAS Server — Xiaomi / Mijia

Servidor NAS liviano que expone un share **SMB2** y un servidor **FTP** para que cámaras Xiaomi/Mijia guarden sus grabaciones automáticamente, y para acceder a ellas desde cualquier dispositivo en la red local.

---

## Características

- **SMB2** en puerto 445 con auto-descubrimiento vía mDNS y NetBIOS (puerto 137/138).
- **FTP** en puerto 2121 como canal de acceso alternativo.
- Compatible con cámaras Xiaomi/Mijia (protocolo FILE_OPEN parcheado).
- Acceso completo de lectura/escritura desde Windows 11.
- Toda la configuración mediante archivo `.env`.

---

## Requisitos

| Requisito | Versión mínima |
|---|---|
| Python | 3.10 |
| macOS / Linux | cualquier versión reciente |
| Permisos `sudo` | necesario para el puerto 445 |

---

## Instalación

### 1. Clonar el repositorio

```bash
git clone <url-del-repositorio>
cd nasv1.0
```

### 2. Crear el entorno virtual

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Instalar dependencias

```bash
pip install -r requirements.txt
```

### 4. Configurar variables de entorno

```bash
cp .env.example .env
```

Edita `.env` con los valores deseados (especialmente `NAS_USER` y `NAS_PASS`):

```env
NAS_DATA_DIR=./data          # carpeta donde se guardan los vídeos
NAS_SMB_PORT=445             # requiere sudo
NAS_SMB_SHARE=NAS            # nombre del share SMB
NAS_FTP_PORT=2121
NAS_USER=camera
NAS_PASS=xiaomi123           # cambia esto
```

---

## Ejecución

El puerto 445 (SMB) requiere privilegios de administrador:

```bash
sudo .venv/bin/python main.py
```

Al arrancar verás algo como:

```
──────────────────────────────────────────────────
  NAS Server  —  Xiaomi / Mijia
──────────────────────────────────────────────────
  IP local : 192.168.1.10

  [SMB]  auto-descubrimiento desde la app
    Ruta    :  \\192.168.1.10\NAS
    Puerto  :  445  (requiere sudo)

  [FTP]  backup / configuracion manual
    Servidor:  192.168.1.10:2121
    Usuario :  camera
    Clave   :  xiaomi123

  Carpeta  :  /ruta/absoluta/data
──────────────────────────────────────────────────
  Ctrl+C para detener
```

---

## Conexión desde Windows 11

1. Abre el Explorador de archivos.
2. En la barra de dirección escribe: `\\192.168.1.10\NAS`
3. Introduce las credenciales: usuario `camera`, contraseña según `.env`.
4. Los vídeos aparecen en: `xiaomi_camera_videos\<MAC-cámara>\<YYYYMMDDHH>\`

---

## Configuración de la cámara Xiaomi/Mijia

1. Abre la app **Mihome** o **Mi Home**.
2. En los ajustes de la cámara busca **"Almacenamiento NAS"** o **"NAS Storage"**.
3. La cámara descubre el servidor automáticamente via mDNS/NetBIOS.
4. Si pide credenciales: usuario `camera`, contraseña según `.env`.

---

## Estructura del proyecto

```
nasv1.0/
├── main.py            # Punto de entrada: carga config e inicia servicios
├── smb_server.py      # Servidor SMB2 (impacket) con parches de compatibilidad
├── ftp_server.py      # Servidor FTP (pyftpdlib)
├── discovery.py       # mDNS, NetBIOS broadcast y servidor NBNS
├── requirements.txt   # Dependencias Python
├── .env               # Variables de entorno (NO incluido en git)
├── .env.example       # Plantilla de configuración
└── data/              # Almacenamiento de vídeos (NO incluido en git)
```

---

## Dependencias

| Paquete | Uso |
|---|---|
| `impacket` | Servidor SMB2 |
| `pyftpdlib` | Servidor FTP |
| `zeroconf` | Anuncio mDNS |
| `python-dotenv` | Carga de `.env` |

---

## Notas

- El servidor SMB corre como `root` (requerido por el puerto 445). Los archivos se guardan con permisos del sistema.
- El log SMB se guarda en la ruta definida por `NAS_SMB_LOG` (por defecto `/tmp/nas_smb.log`).
- Para detener: `Ctrl+C`.
