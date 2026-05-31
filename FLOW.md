# Funcionamiento de la aplicación

## Visión general

El servidor NAS actúa como intermediario entre las cámaras Xiaomi/Mijia y la red local, recibiendo las grabaciones automáticamente y sirviéndolas a clientes Windows u otros dispositivos.

---

## Diagrama de flujo principal

```mermaid
flowchart TD
    A([Inicio]) --> B[Cargar .env]
    B --> C[Iniciar Servidor SMB2\npuerto 445]
    B --> D[Iniciar Servidor FTP\npuerto 2121]
    B --> E[Iniciar mDNS + NetBIOS\nDescubrimiento en red]
    C & D & E --> F[[Servidores activos\nEsperando conexiones]]

    F --> G{Tipo de cliente}

    G -->|Cámara Xiaomi| H[Descubre NAS\nvía mDNS / NBNS]
    H --> I[Conecta por SMB2\nAutenticación NTLM]
    I --> J[Crea estructura de carpetas\nxiaomi_camera_videos/MAC/YYYYMMDDHH/]
    J --> K[Termina de grabar el vídeo]
    K --> L[Sube archivo .mp4\nvía SMB2 Write]
    L --> F

    G -->|Windows / PC| M[Abre \\\\IP\\NAS\nen Explorador de archivos]
    M --> N[Autenticación NTLM\ncamera / password]
    N --> O[Consulta descriptor\nde seguridad]
    O --> P[Servidor devuelve\nNULL DACL — acceso total]
    P --> Q[Navega y copia archivos]
    Q --> F

    F -->|Ctrl+C| R([Detener servidores])
```

---

## Flujo de descubrimiento de la cámara

```mermaid
sequenceDiagram
    participant C as Cámara Xiaomi
    participant N as NAS Server

    C->>N: NBNS Query UDP 137 (wildcard "*")
    N-->>C: NBNS Response (IP del servidor)
    C->>N: NBNS NodeStatus UDP 137
    N-->>C: Nombre del servidor = "NAS"
    C->>N: TCP SYN puerto 445
    N-->>C: TCP SYN-ACK
    C->>N: SMB2 Negotiate
    N-->>C: SMB2 NegotiateResponse (dialectos)
    C->>N: SMB2 SessionSetup (NTLM Auth)
    N-->>C: SessionSetup OK
    C->>N: SMB2 TreeConnect \\IP\NAS
    N-->>C: TreeConnect OK
```

---

## Flujo de subida de un vídeo

```mermaid
sequenceDiagram
    participant C as Cámara
    participant N as NAS Server
    participant FS as Sistema de archivos

    C->>N: SMB2 Create xiaomi_camera_videos/
    N->>FS: mkdir xiaomi_camera_videos/
    N-->>C: OK (FILE_OPENED)

    C->>N: SMB2 Create xiaomi_camera_videos/607ea4a31b60/
    N->>FS: mkdir 607ea4a31b60/
    N-->>C: OK

    C->>N: SMB2 Create .../2026053103/
    N->>FS: mkdir 2026053103/
    N-->>C: OK

    Note over C,N: La cámara usa FILE_OPEN (abrir existente).<br/>El servidor lo convierte a FILE_OPEN_IF<br/>(crear si no existe).

    C->>N: SMB2 Create 13M15S_1780215195.mp4 (FILE_OPEN)
    N->>N: Parche: FILE_OPEN → FILE_OPEN_IF
    N->>FS: open(ruta, O_CREAT|O_WRONLY)
    N-->>C: OK (CreateAction=FILE_CREATED)

    loop Chunks de datos
        C->>N: SMB2 Write (chunk)
        N->>FS: write(fd, datos)
        N-->>C: WriteResponse OK
    end

    C->>N: SMB2 Close
    N->>FS: close(fd)
    N-->>C: CloseResponse OK
```

---

## Flujo de copia desde Windows

```mermaid
sequenceDiagram
    participant W as Windows 11
    participant N as NAS Server
    participant FS as Sistema de archivos

    W->>N: SMB2 TreeConnect \\IP\NAS
    N-->>W: OK

    W->>N: SMB2 QueryInfo (InfoType=SECURITY)
    Note over N: impacket devolvería ACCESS_DENIED.<br/>El parche devuelve NULL DACL.
    N-->>W: SecurityDescriptor (NULL DACL = acceso total)

    W->>N: SMB2 Create video.mp4 (FILE_OPEN + GENERIC_READ)
    N->>FS: open(ruta, O_RDONLY)
    N-->>W: OK + FileHandle

    loop Lectura en bloques
        W->>N: SMB2 Read (offset, length)
        N->>FS: read(fd, length)
        N-->>W: datos
    end

    W->>N: SMB2 Close
    N-->>W: OK
```

---

## Componentes del servidor

| Módulo | Responsabilidad |
|---|---|
| `main.py` | Carga `.env`, arranca todos los servicios y gestiona el ciclo de vida |
| `smb_server.py` | Servidor SMB2 basado en impacket con tres parches de compatibilidad |
| `ftp_server.py` | Servidor FTP con notificaciones de archivo recibido/incompleto |
| `discovery.py` | mDNS (zeroconf), broadcast NetBIOS (UDP 138) y servidor NBNS (UDP 137) |

### Parches SMB2 en `smb_server.py`

| Parche | Problema resuelto |
|---|---|
| `FILE_OPEN → FILE_OPEN_IF` | La cámara usa `FILE_OPEN` para archivos nuevos; impacket devolvería `STATUS_NO_SUCH_FILE` |
| `CreateAction` corregido | impacket devuelve `createDisposition` en lugar de `FILE_CREATED`/`FILE_OPENED` |
| `NULL DACL` en security query | impacket devuelve `STATUS_ACCESS_DENIED`; Windows lo interpreta como "sin permiso para copiar" |

---

## Estructura de directorios de vídeos

```
data/
└── xiaomi_camera_videos/
    └── <MAC de la cámara>/          e.g. 607ea4a31b60
        └── <YYYYMMDDHH>/            e.g. 2026053103  (2026-05-31 hora 3)
            ├── 13M15S_1780215195.mp4
            ├── 14M15S_1780215255.mp4
            └── ...
```

El nombre del archivo codifica **duración** (`DDmMSs`) y **timestamp Unix** del inicio de grabación.
