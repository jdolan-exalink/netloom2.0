# Agentes de NetLoom por sistema operativo

El agente es un único archivo Python (`agent/netloom_mesh_agent.py`, solo biblioteca estándar) que
elige su modo según `sys.platform`. El servidor lo publica sin autenticación (no contiene secretos):

| Ruta | Qué devuelve |
|---|---|
| `GET /api/v1/client/agent/linux` · `/windows` · `/macos` | El mismo `.py` |
| `GET /api/v1/client/agent/install/windows` | `agent/install/install-windows.ps1` |
| `GET /api/v1/client/agent/install/macos` | `agent/install/install-macos.sh` |

La forma recomendada de instalarlo es **Dispositivos → Alta con clave**: al generar la clave, el
diálogo muestra el comando para Linux, Windows y macOS (pestañas), con la URL del servidor, la clave de
alta y la huella del certificado ya puestas. Esos valores se validan antes de armar el comando
(URL `https://host:puerto`, clave `nlek_…`, huella hex de 64 caracteres, pin `sha256//…`) y los
instaladores los vuelven a validar: nada con comillas, espacios, `$` o saltos de línea llega a un shell.

## Qué hace cada plataforma

| | Linux | Windows | macOS |
|---|---|---|---|
| Túnel al hub | `ip` + `wg` directo | WireGuard para Windows (servicio de túnel) | `wg-quick` de Homebrew |
| Malla (enlaces directos), STUN | Sí | No | No |
| Relé TLS (UDP bloqueado) | Sí | No | No |
| Firewall local (nftables) | Sí | No | No |
| Nodo de salida | Sí | No | No |
| DNS | split DNS con `resolvectl` | `DNS =` en el túnel | `DNS =` en el túnel |
| Clave WireGuard propia y rotación | Sí | Sí (`wg.exe genkey`) | Sí (`wg genkey`) |
| Estado (sesión, clave) | `/var/lib/netloom/` | `%ProgramData%\NetLoom\` | `/Library/Application Support/NetLoom/` |

En Windows y macOS el agente funciona en modo **solo hub**: no llama a los endpoints `/mesh`, así que
el servidor nunca ofrece ese equipo a otros para enlaces directos (requiere candidatos reportados) y
todo su tráfico pasa por el hub con las reglas del servidor. Reporta `/status` con `connected` si hubo
handshake con el hub en los últimos 3 minutos y `connecting` si no.

Ante cada revisión nueva arma un `netloom.conf` estilo wg-quick:

```ini
[Interface]
PrivateKey = <clave privada local>
Address = 100.169.0.7/32
DNS = 100.169.0.1

[Peer]
PublicKey = <clave pública del hub>
Endpoint = vpn.ejemplo.com:51820
AllowedIPs = 100.169.0.0/16, 10.10.10.0/24
PersistentKeepalive = 25
```

Todos los valores que vienen del servidor se validan (claves base64 de 32 bytes, IP/CIDR, host,
puerto): no se puede inyectar una línea como `PostUp`. Si el archivo no cambió, no se toca el túnel.

### Windows

- Requisitos: Windows 10/11 o Server 2019+, **Windows PowerShell 5.1 como administrador** (no
  PowerShell 7: el chequeo de huella usa `ServicePointManager`), [WireGuard para Windows](https://www.wireguard.com/install/)
  en `C:\Program Files\WireGuard\` y **Python 3.10+ instalado para todos los usuarios** (python.org;
  el de Microsoft Store no sirve porque SYSTEM no lo puede ejecutar).
- Comando (lo da el panel):

  ```powershell
  [Net.ServicePointManager]::SecurityProtocol = 'Tls12'
  [Net.ServicePointManager]::ServerCertificateValidationCallback = { param($s, $c) (-join ([Security.Cryptography.SHA256]::Create().ComputeHash($c.GetRawCertData()) | ForEach-Object { $_.ToString('x2') })) -eq '<huella>' }
  & ([scriptblock]::Create((irm 'https://vpn.ejemplo.com:7772/api/v1/client/agent/install/windows'))) -Url 'https://vpn.ejemplo.com:7772' -EnrollKey 'nlek_…' -CertSha256 '<huella>'
  ```

- El instalador: verifica WireGuard y Python, crea `%ProgramData%\NetLoom` con permisos solo para
  SYSTEM y Administradores (`icacls`), descarga el agente verificando la huella, guarda
  `agent.env` (URL, clave de alta, huella, `NETLOOM_LOG`) y registra la tarea programada
  **NetLoom Agent** (al iniciar, como SYSTEM, se reinicia si falla).
- El agente escribe `%ProgramData%\NetLoom\netloom.conf` (y le aplica `icacls`) y maneja el túnel con
  `wireguard.exe /installtunnelservice <conf>`; ante un cambio hace `/uninstalltunnelservice netloom` +
  `/installtunnelservice` (reintenta si el servicio anterior todavía se está borrando). Handshakes:
  `wg.exe show netloom latest-handshakes`. El túnel aparece en la app de WireGuard como `netloom`.
- Log: `%ProgramData%\NetLoom\agent.log` (se rota a `.1` a los 5 MB).
- Desinstalar: correr el instalador con `-Uninstall`.

### macOS

- Requisitos: Homebrew con `wireguard-tools` y `bash` ≥ 4 (`brew install wireguard-tools bash`) y
  Python 3.9+ (el de las Command Line Tools o el de brew).
- Comando (lo da el panel):

  ```sh
  curl -fsS --pinnedpubkey 'sha256//…' -k 'https://vpn.ejemplo.com:7772/api/v1/client/agent/install/macos' \
    | sudo bash -s -- --url 'https://vpn.ejemplo.com:7772' --enroll-key 'nlek_…' --cert-sha256 '<huella>' --spki-pin 'sha256//…'
  ```

- El instalador: valida los parámetros, verifica herramientas, descarga el agente con el pin a
  `/Library/Application Support/NetLoom/` (700), escribe `agent.env` (600) y carga
  `/Library/LaunchDaemons/ar.netloom.agent.plist` (`RunAtLoad` + `KeepAlive`, `PATH` con el prefijo de
  Homebrew). Log: `/var/log/netloom-agent.log`. Desinstalar: `sudo bash install-macos.sh --uninstall`.
- El agente escribe `netloom.conf` (600) en `/opt/homebrew/etc/wireguard/` (Apple Silicon) o
  `/usr/local/etc/wireguard/` (Intel), o en `NETLOOM_WG_CONF_DIR`; ante un cambio hace
  `wg-quick down <conf>` + `wg-quick up <conf>`. Handshakes: `wg show <utunN> latest-handshakes`, con el
  nombre de `/var/run/wireguard/netloom.name`.

### Teléfonos

No hay agente para Android/iOS. Se crea el equipo con **Agregar equipo → Usuario remoto**, se abre
**Descargar configuración** y se escanea el QR con la app oficial de WireGuard. En ese caso la clave
privada la genera el servidor.

## Límites conocidos

- Las rutas de Windows y macOS están cubiertas por tests con comandos simulados, **no probadas todavía en
  equipos reales**.
- En Windows y macOS un cambio de configuración reinicia el túnel (corte de uno o dos segundos).
- Windows: si la tarea se detiene, el servicio de túnel de WireGuard queda levantado (y el equipo sigue
  conectado al hub) hasta que se lo quite desde la app o con `-Uninstall`.
- `NETLOOM_SERVER_KEYS=1` (clave generada por el servidor) también funciona en estas plataformas.
