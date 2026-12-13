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

`scripts/sqlite_to_postgres.py` copia todas las tablas de los modelos en orden de dependencias, en una sola transacción, y después mueve las secuencias de ids para que los registros nuevos sigan numerando bien. **Se niega a correr si la base destino ya tiene datos** (la única excepción es el grupo «All» que crean las propias migraciones).

1. Hacé un respaldo de la instalación actual (Sistema › Respaldo, o `scripts/backup.sh`).
2. Detené NetLoom para que SQLite no cambie durante la copia: `docker compose stop netloom`.
3. Levantá PostgreSQL y creá el esquema con la **misma versión** de NetLoom:

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.postgres.yml up -d postgres
   docker compose -f docker-compose.yml -f docker-compose.postgres.yml run --rm --no-deps \
     --entrypoint python netloom -m alembic upgrade head
   ```

4. Copiá los datos (el script está en el repo; se monta en el contenedor):

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.postgres.yml run --rm --no-deps \
     -v "$PWD/scripts:/scripts:ro" --entrypoint python netloom \
     /scripts/sqlite_to_postgres.py /app/data/netloom.db \
     "postgresql+psycopg://netloom:$NETLOOM_PG_PASSWORD@127.0.0.1:5432/netloom"
   ```

   Si las dos bases no están en la misma revisión de Alembic, el script lo dice y no copia nada. El usuario de PostgreSQL tiene que ser superusuario durante la copia (el `POSTGRES_USER` de la imagen oficial lo es): hay claves foráneas cíclicas (redes ↔ peers) que se validan recién con todos los datos cargados.

5. Arrancá todo con el override: `docker compose -f docker-compose.yml -f docker-compose.postgres.yml up -d`.

El archivo `netloom.db` queda intacto: para volver atrás alcanza con quitar `NETLOOM_DATABASE_URL` y arrancar sin el override.

## Respaldos con PostgreSQL

Los respaldos del panel (Sistema › Respaldo) son copias del archivo SQLite, así que **con PostgreSQL no están disponibles**: la pantalla lo indica, la API responde `409` y la alerta «copia de seguridad vieja» y el ítem de la lista de inicio dejan de exigirlos. Usá las herramientas de PostgreSQL:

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

Por eso, con PostgreSQL esos bucles sólo corren en el nodo **líder**: el que tiene el *advisory lock* de PostgreSQL (`pg_try_advisory_lock`) en una conexión dedicada (`app/leader.py`). El otro nodo lo intenta en cada vuelta y queda pasivo. Si el líder se cae, PostgreSQL cierra su sesión, libera el lock y el otro nodo lo toma en su próxima vuelta (15–60 s). En el log aparece `Leader election: this node is now ACTIVE (leader)` / `PASSIVE`. Con SQLite siempre hay un solo nodo, que es siempre el líder.

Tené en cuenta:

- El lock elige quién corre los **bucles**; la **VIP** elige quién recibe tráfico. Lo normal es que coincidan (el nodo pasivo, sin VIP, no recibe pedidos al API). Si te importa que coincidan siempre, hacé que el `notify_backup` de keepalived reinicie NetLoom en el nodo que pierde la VIP, así suelta el lock.
- Si un nodo queda aislado de la base pero sigue vivo, PostgreSQL puede tardar en notar que su sesión murió (keepalive TCP); mientras tanto ningún nodo nuevo toma el lock. Para HA real conviene ajustar `tcp_keepalives_idle` en el servidor PostgreSQL.
- PostgreSQL pasa a ser el punto único de falla: para HA completa necesita su propia replicación/failover (Patroni, un servicio gestionado, etc.), fuera del alcance de NetLoom.
