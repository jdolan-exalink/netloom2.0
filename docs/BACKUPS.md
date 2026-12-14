# Copias de seguridad

NetLoom guarda todo su estado (claves de WireGuard, peers, usuarios, reglas) en la base de datos. Con **SQLite** (la opción por defecto) NetLoom hace copias automáticas diarias; con **PostgreSQL** las copias se hacen con `pg_dump` (ver más abajo).

## Copias automáticas (SQLite)

Una vez por día, a la hora configurada, el nodo líder:

1. Copia la base con la **API de backup online de SQLite** (consistente aunque la base esté en modo WAL y NetLoom siga escribiendo; nunca es una copia del archivo) a `data/backups/auto-AAAAMMDD-HHMMSS.db`.
2. Verifica la copia con `PRAGMA integrity_check`. Si falla, la descarta y lo registra como error.
3. Empaqueta el directorio de configuración de WireGuard (`NETLOOM_WG_CONFIG_PATH`, `/etc/wireguard` en el contenedor = `./config` en el host) en `auto-AAAAMMDD-HHMMSS-wg.tar.gz`.
4. Rota: conserva las `NETLOOM_BACKUP_KEEP` copias automáticas más nuevas y borra las demás. **Sólo** toca archivos `auto-*`: las copias manuales (`netloom_*.db`), las previas a una actualización (`pre-deploy-*`) y las de seguridad de una restauración (`before_restore_*`) nunca se borran.

Los archivos quedan con permisos `600` (contienen claves privadas). El resultado (último éxito, último error, último archivo) se guarda en `data/backups/.auto_backup.json` y se ve en **Ajustes › Sistema › Respaldo**, junto con la próxima ejecución y la lista de copias que hay en el servidor. La API es `GET /api/system/backup/info` (campos `auto` y `backups`).

Si NetLoom estuvo apagado a la hora programada, o la última copia buena tiene más de 25 h, hace la copia apenas arranca (con un reintento por hora como máximo mientras falle).

### Configuración

| Variable | Por defecto | |
|---|---|---|
| `NETLOOM_BACKUP_ENABLED` | `true` | `false` desactiva las copias automáticas |
| `NETLOOM_BACKUP_SCHEDULE_HOUR` | `3` | hora local del contenedor (0–23). El contenedor usa UTC salvo que definas `TZ` (p. ej. `TZ=America/Argentina/Buenos_Aires` en el `.env` / `environment:`) |
| `NETLOOM_BACKUP_KEEP` | `14` | cantidad de copias automáticas que se conservan |

### Alertas

- **«Falló la copia automática»** (`backup_failed`): la última copia automática falló (disco lleno, permisos, base dañada…). Pasa a crítica si además no hubo ninguna copia buena en 48 h.
- La misma alerta se abre si no hubo ninguna copia automática exitosa en **48 h** (contando desde que se activaron).
- Sigue existiendo «Copia de seguridad vieja» (`backup_stale`, más de 7 días sin ninguna copia de ningún tipo).

Las alertas también salen por el webhook (`NETLOOM_ALERT_WEBHOOK_URL`) si está configurado.

### Sacar las copias del servidor

Una copia que vive en el mismo disco no te salva si se pierde el disco. Sincronizá `data/backups/` a otro lugar, por ejemplo con cron en el host:

```bash
# todos los días a las 4:00, después de la copia de las 3:00
0 4 * * * rsync -a --delete /opt/netloom/data/backups/ backup@otro-host:/backups/netloom/
```

Guardá también el `.env` (sobre todo `NETLOOM_SECRET_KEY`, que cifra credenciales guardadas en la base) en un lugar seguro: no va dentro de las copias automáticas.

## Copias manuales

- Desde el panel: **Descargar respaldo** baja un `.zip` con la base (consistente) y el `.env`.
- Desde el host: `scripts/backup.sh` (en el directorio de instalación) escribe `data/backups/netloom_<fecha>.db` con la API de backup y verifica la copia, más un `.tar.gz` de `./config`.

## Comprobar que una copia se puede restaurar

`scripts/verify_backup.py` prueba una copia **sin tocarla**: la copia a un directorio temporal, corre `PRAGMA integrity_check`, la migra con `alembic upgrade head` (lo mismo que hace una restauración) y muestra cuántas filas tiene cada tabla.

```bash
# dentro del contenedor (montando el script)
docker run --rm -v "$PWD/data/backups:/b:ro" -v "$PWD/scripts:/scripts:ro" --entrypoint python \
  <imagen-netloom> /scripts/verify_backup.py /b/auto-20261213-030000.db

# o desde un checkout con las dependencias del backend
python scripts/verify_backup.py data/backups/auto-20261213-030000.db
```

Termina con `RESTORABLE: N rows in M tables` (código 0) o `NOT RESTORABLE: <motivo>` (código 2). Conviene correrlo de vez en cuando sobre la copia más reciente (o en el host de destino del `rsync`).

## Restaurar

- **Desde el panel**: Ajustes › Sistema › Respaldo › Restaurar copia (acepta el `.zip` descargado). Valida la copia, guarda la base actual en `before_restore_*.db` y migra.
- **A mano** con un `.db` de `data/backups/`:

  ```bash
  docker compose stop netloom
  cp data/netloom.db data/netloom.db.antes-de-restaurar
  rm -f data/netloom.db-wal data/netloom.db-shm
  cp data/backups/auto-20261213-030000.db data/netloom.db
  tar -xzf data/backups/auto-20261213-030000-wg.tar.gz -C /tmp && cp -a /tmp/wireguard/. config/   # si hace falta
  docker compose start netloom   # el entrypoint migra la base si la copia es de una versión anterior
  ```

## PostgreSQL

Con `NETLOOM_DATABASE_URL` apuntando a PostgreSQL, NetLoom **no** hace copias automáticas (el panel muestra «No disponible» y explica por qué): la base no es un archivo local y puede estar compartida por dos nodos. Usá `pg_dump`.

### Ejemplo con cron en el host

```bash
# /etc/cron.d/netloom-pgdump — todos los días a las 3:00, conserva 14 días
0 3 * * * root docker exec netloom-postgres pg_dump -U netloom -Fc netloom > /opt/netloom/pgdump/netloom_$(date +\%F).dump && find /opt/netloom/pgdump -name 'netloom_*.dump' -mtime +14 -delete
```

### Ejemplo con un contenedor sidecar

Agregalo al override de PostgreSQL (`docker-compose.postgres.yml`) o a un archivo propio:

```yaml
services:
  pg-backup:
    image: postgres:16-alpine
    restart: unless-stopped
    network_mode: host            # igual que NetLoom: PostgreSQL escucha en 127.0.0.1
    environment:
      PGHOST: 127.0.0.1
      PGUSER: netloom
      PGPASSWORD: ${NETLOOM_PG_PASSWORD}
      PGDATABASE: netloom
    volumes:
      - ./data/pgdump:/dump
    entrypoint: ["/bin/sh", "-c"]
    command:
      - |
        while true; do
          f=/dump/netloom_$$(date +%F_%H%M).dump
          pg_dump -Fc -f "$$f.tmp" && mv "$$f.tmp" "$$f" && echo "ok $$f" || echo "pg_dump FAILED"
          find /dump -name 'netloom_*.dump' -mtime +14 -delete
          sleep 86400
        done
```

Para comprobar un dump: restauralo en una base vacía de prueba (`createdb netloom_check && pg_restore -d netloom_check archivo.dump`) y contá filas. Restaurar sobre la base real: con NetLoom detenido, `pg_restore -U netloom -d netloom --clean --if-exists archivo.dump` (ver [POSTGRES-HA.md](POSTGRES-HA.md)).
