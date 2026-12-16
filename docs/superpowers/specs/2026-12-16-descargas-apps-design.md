# Descargas de las apps desde el servidor

## Para qué
Que quien se da de alta pueda bajar la app de NetLoom (Android, Windows, Linux) desde el propio servidor, por ejemplo abriendo un link desde el teléfono, sin pedirle el archivo al admin ni pasar por GitHub.

## Decisiones (aprobadas)
- **Pública:** la página de descargas y los archivos no piden sesión. Las apps ya son públicas en GitHub, así que no se expone nada nuevo.
- **Origen de los archivos:**
  - un botón del admin, "Traer la última versión de GitHub", baja los instaladores del último release del repo de las apps;
  - también se puede subir un archivo a mano.
- **Se guarda solo la última versión de cada plataforma**, en `data/downloads/` (volumen persistente).

## Alcance
- **Página pública `/descargas`:**
  - una tarjeta por plataforma con versión, tamaño, fecha y botón "Descargar";
  - el SHA-256 de cada archivo;
  - aviso de que el APK puede pedir "orígenes desconocidos".
- **Página de admin "Descargas"** (menú Gestión):
  - el mismo listado y el botón de GitHub, con opción de incluir pre-releases;
  - subir y borrar archivos;
  - el link público con su QR.
- **El link a `/descargas`** aparece en la invitación por email y en la página de alta.
- **Plataformas:** android (`.apk`), windows (`*-setup.exe` o `.msi`), linux (`.deb`). Un archivo por plataforma.

## Reglas
- **Descarga desde GitHub:**
  - de a una por vez, a un archivo temporal, con renombrado atómico;
  - verifica el `digest` sha256 del asset si GitHub lo da;
  - tamaño máximo configurable (por defecto 400 MB).
- **Espacio en disco:** antes de bajar o subir, comprueba que el archivo entre dejando un margen (por defecto 500 MB). Si no, error claro en el panel.
- **Nombres:** los define el servidor; nunca se usa el nombre que viene del usuario o de GitHub como ruta.
- **Auditoría:** las acciones de admin quedan en el log.
- **Alta disponibilidad (HA):** los archivos son locales a cada nodo. Se documenta.
- **Configuración:**
  - repo, por defecto `jdolan-exalink/netloom2.0-client`, configurable;
  - token de GitHub opcional, para evitar el límite de consultas.

## Fuera de alcance
- Firma del APK.
- Compilar las apps en el servidor.
- Historial de versiones.
