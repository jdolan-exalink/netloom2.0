# Descargas de las apps

Quien se da de alta puede bajar la app de NetLoom (Android, Windows, Linux) desde el propio
servidor, abriendo `https://<panel>/descargas` en el teléfono o en la computadora. No hace falta
pedirle el archivo al administrador ni pasar por GitHub.

## Cómo funciona
- **Página pública `/descargas`**: no pide sesión. Muestra una tarjeta por plataforma con la
  versión, el tamaño, la fecha, el botón **Descargar** y el SHA-256 del archivo. La tarjeta del
  sistema del visitante (según el navegador) aparece primero y resaltada. En Android avisa que el
  teléfono puede pedir permiso para instalar desde "orígenes desconocidos" (y que las versiones de
  prueba pueden mostrar un aviso de Play Protect).
- **Gestión → Descargas** (superadministradores; los archivos son del servidor, no de una
  organización):
  - el mismo listado, con el origen de cada archivo (GitHub o subido a mano) y su nombre original;
  - **Traer la última versión de GitHub**, con **Incluir versiones de prueba (pre-release)**
    (marcado por defecto);
  - **Subir archivo** por plataforma (con una versión opcional) y **Borrar**;
  - el **link público** para copiar y su **QR**;
  - el espacio libre en disco y los límites.
- **Link en la invitación y en el alta**: el email de invitación (docs/INVITACIONES.md), la
  pantalla final de una invitación aceptada por un usuario de VPN y la página **Equipos → Claves
  de alta** dicen "Bajá la app desde `<link>`", cuando hay al menos una app para descargar. El
  link usa la **URL pública del panel** (Ajustes → Servidor → Email) si está configurada; si no,
  la dirección con la que se abrió el panel, igual que los enlaces de invitación.

Se guarda solo la última versión de cada plataforma: un archivo por plataforma, con nombre fijo
que pone el servidor (`android.apk`, `windows.exe` o `windows.msi`, `linux.deb`) y al lado
`<plataforma>.json` con la versión, el nombre original (solo para mostrar), tamaño, SHA-256, origen
y fecha. El nombre que viene de GitHub o del archivo subido nunca se usa como ruta. El navegador
lo guarda como `NETLoom-<versión>-<plataforma>.<ext>`.

### Traer de GitHub
1. Lee los releases del repositorio de las apps (`GET /repos/<repo>/releases`) y elige el más
   nuevo publicado: nunca un borrador; un pre-release solo si se marcó la opción.
2. Toma de sus archivos: `.apk` → Android; `*-setup.exe` o `.msi` → Windows (prefiere el
   `-setup.exe`); `.deb` → Linux (prefiere `amd64`/`x86_64`).
3. Por cada plataforma: si el SHA-256 que publica GitHub es el del archivo que ya está, no lo
   vuelve a bajar. Si no, comprueba el tamaño máximo y el espacio libre, lo baja a un archivo
   temporal en la misma carpeta, verifica el `digest` sha256 de GitHub (si lo da) y que el
   archivo parezca del tipo correcto, y recién ahí reemplaza el anterior (renombrado atómico). Si
   algo falla, el archivo anterior queda como estaba. Solo se conecta a hosts de GitHub
   (`api.github.com`, `github.com`, `*.githubusercontent.com`), también al seguir redirecciones, y
   cada archivo tiene 30 minutos como máximo.

Corre en segundo plano y de a una por vez (otra solicitud mientras tanto: `409`). El panel
muestra el resultado de cada plataforma: actualizado, sin cambios, no está en el release o error.

Errores que se explican en el panel: GitHub limitó las consultas (sin token, GitHub permite 60 por
hora por IP), no hay release publicado, el release no tiene instaladores, no hay espacio en
disco, el archivo supera el máximo, el SHA-256 no coincide, GitHub no responde.

### Subir a mano
La extensión tiene que corresponder a la plataforma (`.apk`; `.exe` o `.msi`; `.deb`) y el
contenido tiene que parecer de ese tipo. Mismos límites de tamaño y espacio. La subida tiene que
declarar su tamaño (`Content-Length`; sin él, `411`): si no entra en el máximo o en el disco se
rechaza antes de leerla, y se escribe a medida que llega directo a la carpeta de descargas (nunca
a `/tmp`). La versión es
opcional (letras, números y `. _ + -`).

## Configuración
Variables de entorno:

| Variable | Por defecto | Para qué |
| --- | --- | --- |
| `NETLOOM_CLIENT_RELEASES_REPO` | `jdolan-exalink/netloom2.0-client` | Repositorio de GitHub de las apps (`dueño/repo`). |
| `NETLOOM_GITHUB_TOKEN` | vacío | Token opcional, para no chocar con el límite de consultas o para un repo privado. Solo se manda a `api.github.com`, nunca al servidor al que GitHub redirige la descarga. |
| `NETLOOM_DOWNLOADS_DIR` | `<carpeta de datos>/downloads` | Dónde se guardan los archivos (junto a la base, en el volumen persistente). |
| `NETLOOM_DOWNLOADS_MAX_BYTES` | `419430400` (400 MB) | Tamaño máximo de un archivo. |
| `NETLOOM_DOWNLOADS_MIN_FREE_BYTES` | `524288000` (500 MB) | Espacio que tiene que quedar libre en el disco después de guardar el archivo. |

El servidor necesita salida HTTPS a `api.github.com` y a los servidores de descarga de GitHub
solo para **Traer la última versión**; la página pública y las subidas no.

Si hay un proxy inverso adelante, su límite de tamaño de cuerpo (`client_max_body_size` en nginx)
tiene que permitir el tamaño de los instaladores para poder subirlos desde el panel.

## Alta disponibilidad (HA)
Los archivos y sus datos son **locales a cada nodo** (no están en la base de datos). Con dos
nodos activo/pasivo, cada uno sirve lo que tiene en su propia carpeta: después de traer o subir
una versión en uno, hacé lo mismo en el otro (o compartí `NETLOOM_DOWNLOADS_DIR` entre los dos).
Las copias de seguridad de la base no incluyen los instaladores.

## Actualizar
Cuando sale una versión nueva de las apps: Gestión → Descargas → **Traer la última versión de
GitHub**. Si no hay salida a internet, bajá los instaladores del release en otra máquina y
subilos con **Subir archivo**.

## Seguridad
- La página y los archivos son públicos (las apps ya lo son en GitHub). Solo `GET`/`HEAD`.
- Administrar es solo para superadministradores, con sesión y CSRF, y queda en la auditoría:
  `downloads.fetch` (quién pidió traer y con qué opciones), `downloads.fetched` (qué se instaló o
  qué falló), `downloads.upload` (plataforma, versión, tamaño, SHA-256) y `downloads.delete`.
- El APK no se firma en el servidor; se sirve tal como viene.

## API
| Método | Ruta | Quién |
| --- | --- | --- |
| GET | `/api/downloads` | público: `{page_url, items: [{platform, available, version, filename, size, sha256, source, fetched_at, url}]}` |
| GET, HEAD | `/api/downloads/{android\|windows\|linux}` | público: el archivo (admite `Range`) |
| GET | `/api/system/downloads` | superadmin: listado, estado de la descarga, repo, límites y espacio libre |
| POST | `/api/system/downloads/fetch` `{include_prereleases}` | superadmin: `202` y el estado; `409` si ya hay una |
| GET | `/api/system/downloads/fetch` | superadmin: estado (`running`, `result`, `error`) |
| POST | `/api/system/downloads/{platform}` multipart `file`, `version?` | superadmin: `201` |
| DELETE | `/api/system/downloads/{platform}` | superadmin: `204` |

Errores (`detail`): `length_required` (411), `too_large` (413), `multipart_required`, `file_required` (422), `bad_upload` (400), `insufficient_storage` (507), `bad_extension`, `bad_file`,
`bad_version` (422), `fetch_running` (409), `not_found`/`unknown_platform` (404). En el estado de
la descarga: `github_rate_limited`, `github_unreachable`, `github_auth`, `github_repo_not_found`,
`github_error`, `bad_repo`, `no_release`, `no_assets`, y por plataforma `digest_mismatch`,
`download_failed`, `timeout`, `too_large`, `insufficient_storage`.
