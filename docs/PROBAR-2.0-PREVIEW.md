# Cómo probar NetLoom 2.0 preview

Rama: `release/2.0-preview` (todo integrado: HTTPS 7772, arreglos de backend y las 5 fases de la UI).

## Opción A — servidor Linux (recomendada, es como se instala de verdad)

Necesita Debian/Ubuntu con Docker y WireGuard en el kernel (el contenedor usa `network_mode: host` y `NET_ADMIN`). En una VM o servidor de pruebas, **no** sobre una instalación 1.x en producción.

```bash
git clone https://github.com/jdolan-exalink/netloom2.0.git
cd netloom2.0
git checkout release/2.0-preview
cp .env.example .env
# Editá .env: NETLOOM_SECRET_KEY (algo largo y aleatorio), NETLOOM_ADMIN_PASSWORD,
# NETLOOM_SERVER_ENDPOINT (IP o dominio público del servidor)
docker compose up -d --build
docker compose logs -f   # esperá "Starting Dashboard HTTPS on ..."
```

- Panel: `https://<servidor>:7776` (certificado autofirmado: aceptá la advertencia) o `http://<servidor>:7777`.
- API de clientes: `https://<servidor>:7772/api/v1/client/` (7771 HTTP está apagado; para clientes 1.x poné `NETLOOM_CLIENT_API_HTTP_ENABLED=true` mientras migran).
- Huella del certificado para fijarla en los clientes: `openssl x509 -in certs/server.crt -noout -fingerprint -sha256`.

### Probar con una base 1.x (copia)

1. En el 1.x: `docker compose stop` (así SQLite cierra limpio) y copiá `data/netloom.db`.
2. En el 2.0: `docker compose down`, borrá `data/netloom.db`, `data/netloom.db-wal` y `data/netloom.db-shm` si existen, y poné la copia como `data/netloom.db`. **No dejes un `-wal`/`-shm` viejo al lado de otra base: SQLite lo aplica y la corrompe.**
3. `docker compose up -d`: las migraciones nuevas corren solas (probado: los datos, claves y accesos de 1.x se mantienen).
4. Entrás con la contraseña de admin de la 1.x; el sistema pide cambiarla en el primer ingreso.

### Notas del despliegue probado (Proxmox LXC, Debian 13)

- Funciona en un contenedor LXC **no privilegiado** con *nesting* activado (Docker 26 y Compose 2.26 de Debian). WireGuard usa el módulo del kernel del host.
- `net.ipv4.ip_forward` no se puede cambiar desde adentro del LXC: tiene que estar en 1 en el host o en la config del contenedor (en la prueba ya estaba en 1).
- La instalación desde cero de **1.x** con las dependencias actuales falla en las migraciones; 2.0 lo corrige.

## Opción B — solo ver la interfaz en Windows (sin WireGuard)

Sirve para recorrer pantallas; rutas, firewall y estados de túnel no funcionan fuera de Linux.

```powershell
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
$env:NETLOOM_DB_PATH = "$PWD\dev.db"; $env:NETLOOM_ADMIN_PASSWORD = "<elegí una>"; $env:NETLOOM_SECRET_KEY = "<algo largo>"
.venv\Scripts\python -m alembic upgrade head
.venv\Scripts\python -m uvicorn app.main:app --port 7777
```

En otra terminal: `cd frontend; npm ci; npm run dev` y abrí `http://localhost:5173`.

## Qué mirar

1. **Mapa** (inicio): elegí un grupo y mirá qué se ilumina; tocá un equipo o un sitio.
2. **Equipos**: buscador, filtros, detalle con Conectado / Túnel / Configuración, "A qué puede llegar".
3. **Accesos → Matriz**: cambiá celdas, "Revisar y aplicar", y "Probar un acceso".
4. **Temas** (menú de usuario arriba a la derecha): Ristretto, Dracula, Claro; idioma Español/English.
5. **Celular**: barra inferior y paneles a pantalla completa.
6. Reglas, Recursos, Sitios, Personas, Actividad y Ajustes: mismas funciones de 1.x con el estilo nuevo.
