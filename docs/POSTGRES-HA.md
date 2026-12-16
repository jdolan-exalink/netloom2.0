# PostgreSQL y alta disponibilidad (HA)

NetLoom usa SQLite por defecto y así sigue funcionando sin cambios. Opcionalmente puede usar **PostgreSQL**, que es la base para montar dos hubs en **activo/pasivo**.

## Cambiar a PostgreSQL

NetLoom lee `NETLOOM_DATABASE_URL`. Si está vacía usa `sqlite:///<NETLOOM_DB_PATH>` como siempre; si tiene una URL de SQLAlchemy, usa esa base:

```
NETLOOM_DATABASE_URL=postgresql+psycopg://netloom:CLAVE@127.0.0.1:5432/netloom
```

El driver (`psycopg` 3) ya viene en la imagen. Las migraciones (`alembic upgrade head`, que corre el entrypoint al arrancar) crean el esquema en una base vacía.

Con Docker Compose hay un override que agrega un PostgreSQL 16 publicado **sólo en 127.0.0.1** (NetLoom usa `network_mode: host`, así que lo alcanza por loopback; la base nunca queda expuesta en la LAN):

```bash
# en .env
NETLOOM_PG_PASSWORD=$(openssl rand -hex 24)

docker compose -f docker-compose.yml -f docker-compose.postgres.yml up -d --build
```

Los datos de PostgreSQL quedan en `./data/postgres`.

## Migrar los datos desde SQLite

`scripts/sqlite_to_postgres.py` copia una instalación SQLite a una base PostgreSQL **vacía**. **No necesita superusuario**: alcanza con un usuario dueño de la base (o con `CREATE` sobre ella). Pasos que hace:

1. Toma una copia consistente del `netloom.db` en un directorio temporal y, si es de una versión anterior, la migra a la versión actual (el archivo original no se modifica). Si la copia tiene filas que apuntan a filas inexistentes (`PRAGMA foreign_key_check`) lo informa y no sigue.
2. Si PostgreSQL no tiene esquema, lo crea con `alembic upgrade head` (las mismas migraciones que una instalación nueva: mismas claves foráneas, restricciones únicas e índices).
3. Construye un esquema de referencia con las migraciones en un *schema* temporal de la misma base y lo compara con el de destino (tablas, columnas, PK, FK, únicos, índices). **Cualquier diferencia es un error** y no copia nada.
4. Copia las tablas en orden de dependencias, en una sola transacción. Las claves foráneas cíclicas (redes ↔ peers, …) se resuelven sin desactivar triggers: esas columnas (todas admiten NULL) se insertan vacías y se completan con `UPDATE` cuando ya existen todas las filas.
5. Mueve las secuencias de ids, compara la cantidad de filas de cada tabla con el origen y vuelve a comparar el esquema.

**Se niega a correr si la base destino ya tiene datos** (salvo el grupo «All» y la organización Default que crean las propias migraciones).

1. Hacé un respaldo de la instalación actual (Sistema › Respaldo, o `scripts/backup.sh`).
2. Detené NetLoom para que SQLite no cambie durante la copia: `docker compose stop netloom`.
3. Levantá PostgreSQL: `docker compose -f docker-compose.yml -f docker-compose.postgres.yml up -d postgres`. Con un PostgreSQL propio o gestionado, creá un usuario común y una base suya:

   ```sql
   CREATE ROLE netloom LOGIN PASSWORD '...';
   CREATE DATABASE netloom OWNER netloom;
   ```

4. Copiá los datos con la **misma versión** de NetLoom que vas a usar (el script está en el repo; se monta en el contenedor):

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.postgres.yml run --rm --no-deps \
     -v "$PWD/scripts:/scripts:ro" --entrypoint python netloom \
     /scripts/sqlite_to_postgres.py /app/data/netloom.db \
     "postgresql+psycopg://netloom:$NETLOOM_PG_PASSWORD@127.0.0.1:5432/netloom"
   ```

   Termina con `Done: N rows in M tables, row counts verified, no schema drift`. Si la base destino ya tenía un esquema creado de otra forma (p. ej. una versión vieja del script o `create_all`), lo informa como *schema drift*: borrá la base y volvé a crearla vacía. `--skip-schema-check` omite la comparación (sólo si el usuario no puede crear un *schema* temporal).

5. Arrancá todo con el override: `docker compose -f docker-compose.yml -f docker-compose.postgres.yml up -d`.

El archivo `netloom.db` queda intacto: para volver atrás alcanza con quitar `NETLOOM_DATABASE_URL` y arrancar sin el override.

## Respaldos con PostgreSQL

Los respaldos del panel (Sistema › Respaldo) y las copias automáticas diarias son copias del archivo SQLite, así que **con PostgreSQL no están disponibles**: la pantalla lo indica, la API responde `409` y las alertas de copias y el ítem de la lista de inicio dejan de exigirlos. Usá las herramientas de PostgreSQL (ejemplos de cron y de contenedor *sidecar* en [BACKUPS.md](BACKUPS.md#postgresql)):

```bash
# respaldo (formato custom, comprimido)
docker exec netloom-postgres pg_dump -U netloom -Fc netloom > netloom_$(date +%F).dump

# restaurar sobre una base vacía (NetLoom detenido)
docker exec -i netloom-postgres pg_restore -U netloom -d netloom --clean --if-exists < netloom_2026-12-13.dump
```

Programalo con cron y guardá las copias fuera del servidor. El `.env` (clave secreta, que cifra credenciales guardadas) se respalda aparte, igual que con SQLite.

## Alta disponibilidad: activo/pasivo

Lo que habilita PostgreSQL es tener **dos hubs NetLoom que comparten la misma base** (PostgreSQL propio o gestionado, idealmente con su propia réplica). No es activo/activo: WireGuard tiene un único endpoint, así que **sólo un nodo atiende a la vez**.

- Ambos nodos tienen el mismo `.env` (misma `NETLOOM_SECRET_KEY`, mismo `NETLOOM_SERVER_ENDPOINT`), la misma `NETLOOM_DATABASE_URL` y **el mismo certificado TLS** (copiá `./certs`), para que los clientes no vean cambiar la huella.
- Una **IP virtual (VIP)** apunta al nodo activo, por ejemplo con **keepalived** (VRRP). El endpoint WireGuard y la URL del panel/cliente usan esa VIP; los clientes y routers no se enteran del cambio de nodo.
- Como la clave privada de WireGuard y los peers viven en la base, el nodo que toma la VIP tiene todo lo necesario. Al pasar a MASTER, que keepalived (`notify_master`) aplique la configuración actual:

  ```bash
  docker exec netloom python -c "from app.database import SessionLocal; from app.services.wg_service import apply_config; apply_config(SessionLocal())"
  ```

  (o simplemente `docker restart netloom`, que la aplica al arrancar).

### Tareas en segundo plano: un solo líder

NetLoom tiene bucles que **cambian el sistema por su cuenta**: reparar rutas (`watch_routes`), sincronizar routers por SSH (`watch_routers`) y evaluar alertas (`watch_alerts`). Si corrieran en los dos nodos, el pasivo tocaría WireGuard/iptables o empujaría cambios a los routers al mismo tiempo que el activo.

Por eso, con PostgreSQL esos bucles sólo corren en el nodo **líder**: el que tiene el *advisory lock* de PostgreSQL (`pg_try_advisory_lock`) en una conexión dedicada (`app/leader.py`). El otro nodo lo intenta en cada vuelta y queda pasivo. Cada nodo revisa el lock cada `NETLOOM_LEADER_CHECK_INTERVAL` segundos (15 por defecto). Si el líder se cae, PostgreSQL cierra su sesión, libera el lock y el otro nodo lo toma en su próxima revisión. En el log aparece `Leader election: this node is now ACTIVE (leader)` / `PASSIVE`, y `GET /api/system/health` (sin autenticación) incluye `"leader": true|false`, útil para el *health check* de keepalived o de un balanceador. Con SQLite siempre hay un solo nodo, que es siempre el líder.

Las migraciones (`alembic upgrade head`, que corre el entrypoint) toman un *advisory lock* de transacción en PostgreSQL: si los dos nodos arrancan a la vez, uno espera al otro y encuentra el esquema ya actualizado.

### Historial de tráfico por equipo

El historial de tráfico y conexión de cada equipo (tarjeta **Tráfico** del detalle, ver el README, "Per-device traffic history") también lo toma sólo el **líder**: lee los contadores de `wg show` **de su propio WireGuard**. Por eso el líder del *advisory lock* tiene que ser el nodo que tiene la IP virtual (VIP) por la que entran los equipos: si el lock lo tiene un nodo y la VIP el otro, el líder ve a todos sin handshake y el historial los mostraría desconectados. Usá `GET /api/system/health` (`"leader"`) en el *health check* de keepalived para que la VIP siga al líder.

Como resguardo barato, si el WireGuard local del líder no informa ningún peer, NetLoom no escribe muestras de esa vuelta y deja en el log `Peer metrics: WireGuard reports no peers on this node; not sampling` (una vez, hasta que vuelva a ver peers). Al cambiar de líder, el nuevo arranca de cero con los contadores (la primera lectura de cada equipo cuenta 0).

### Prueba de humo de dos nodos

`scripts/ha_smoke.sh` levanta `docker-compose.ha-test.yml` (PostgreSQL + dos nodos NetLoom sin red de host ni WireGuard), comprueba que exactamente uno es líder, que una sesión iniciada en un nodo sirve en el otro, mata al líder, mide cuánto tarda el otro en tomar el lock (límite `HA_TAKEOVER_TIMEOUT`, 30 s) y que el nodo reiniciado vuelve como pasivo. Siempre borra contenedores, red y volúmenes al terminar (`HA_KEEP=1` para dejarlos). En GitHub Actions se puede correr a mano (workflow «HA smoke test»).

Tené en cuenta:

- El lock elige quién corre los **bucles**; la **VIP** elige quién recibe tráfico. Lo normal es que coincidan (el nodo pasivo, sin VIP, no recibe pedidos al API). Si te importa que coincidan siempre, hacé que el `notify_backup` de keepalived reinicie NetLoom en el nodo que pierde la VIP, así suelta el lock.
- Si un nodo queda aislado de la base pero sigue vivo, PostgreSQL puede tardar en notar que su sesión murió (keepalive TCP); mientras tanto ningún nodo nuevo toma el lock. Para HA real conviene ajustar `tcp_keepalives_idle` en el servidor PostgreSQL.
- PostgreSQL pasa a ser el punto único de falla: para HA completa necesita su propia replicación/failover (Patroni, un servicio gestionado, etc.), fuera del alcance de NetLoom.
