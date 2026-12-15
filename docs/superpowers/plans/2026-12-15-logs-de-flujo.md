# Logs de flujo Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Registrar en el hub cada conexión que abre un equipo de la VPN (vía eventos de conntrack) y mostrarla en Actividad → Flujos, con filtros, CSV, retención y alcance por organización.

**Architecture:** Un servicio puro (`flow_log_service`) parsea líneas de `conntrack -E`, resuelve IP→equipo y escribe en lote en la tabla `flow_logs`. Un bucle `watch_flows` en `main.py` lanza el proceso solo en el líder y con la función prendida. Un router nuevo expone la lista, el CSV y la configuración (superadmin).

**Tech Stack:** FastAPI, SQLAlchemy, Alembic, asyncio subprocess, React + TanStack Query, vitest.

**Spec:** `docs/superpowers/specs/2026-12-15-logs-de-flujo-design.md`

## Global Constraints

- Apagado de fábrica: `flow_logs_enabled=False`, `flow_logs_retention_days=7`, rango 1–90.
- La migración revisa `b31c2d3e4f5a` (head de main).
- Tope de filas abiertas recordadas: 50 000. Lote cada 2 s. Revisión de líder/encendido cada 10 s. Reintento 30 s. Purga cada hora. Resolver se recarga cada 60 s.
- CSV con tope de 50 000 filas. Lista `limit` ≤ 500, por defecto 100.
- Ningún fallo del recolector puede propagarse al resto de la app.
- Textos de UI en es y en (`frontend/src/i18n/sections/<lang>/flows.json`).

## Review Focus

1. Línea ICMP con dos `id=` → el id de conntrack es el último, no el id ICMP.
2. Dos organizaciones con equipos → cada una ve solo sus flujos en lista y CSV.
3. DESTROY sin NEW visto (flujo previo al arranque) → se guarda completo con `started_at` nulo y aparece en la lista.
4. Proceso `conntrack` que termina enseguida → `running=False`, `last_error` con el motivo, la app sigue.
5. Origen dentro de la subred de un sitio y de un /32 a la vez → gana el más específico.

---

### Task 1: Modelo, migración y servicio puro

**Files:**
- Create: `backend/app/models/flow_log.py`, `backend/alembic/versions/a81b2c3d4e5f_flow_logs.py`, `backend/app/services/flow_log_service.py`, `backend/tests/test_flow_logs.py`
- Modify: `backend/app/models/__init__.py`, `backend/app/models/server_config.py`, `backend/app/routers/organizations.py`

**Interfaces:**
- Produces:
  - `FlowLog` (campos del spec, `__tablename__="flow_logs"`).
  - `FlowEvent` dataclass: `kind: str` ("NEW"|"DESTROY"), `ct_id: int`, `protocol: str`, `src: str`, `dst: str`, `sport: int|None`, `dport: int|None`, `packets_out/bytes_out/packets_in/bytes_in: int|None`, `at: datetime|None` (UTC naive).
  - `parse_event(line: str) -> FlowEvent | None`
  - `PeerRef` dataclass `(peer_id, peer_name, org_id, user_id)`; `Resolver(db)` con `.resolve(ip: str) -> PeerRef|None` y `hub_ips: set[str]`.
  - `FlowRecorder(max_open=50_000)` con `.add(ev)`, `.flush(db, resolver) -> int` (filas escritas/actualizadas).
  - `purge(db, retention_days: int, now: datetime|None=None) -> int`

- [ ] **Step 1: Tests que fallan** — en `tests/test_flow_logs.py`:
  - `test_parse_new_tcp`: línea `[1734270000.5]\t    [NEW] tcp      6 120 SYN_SENT src=10.8.0.2 dst=10.10.10.5 sport=5555 dport=22 [UNREPLIED] src=10.10.10.5 dst=10.8.0.2 sport=22 dport=5555 id=3141592` → kind NEW, ct_id 3141592, protocol tcp, src/dst/sport/dport de la tupla original, bytes None, `at == datetime(2024,12,15,13,40,0,500000)`.
  - `test_parse_destroy_counters`: DESTROY con `packets=12 bytes=1500 ... packets=10 bytes=4000` → out 12/1500, in 10/4000.
  - `test_parse_icmp_uses_last_id`: `[DESTROY] icmp 1 src=10.8.0.2 dst=8.8.8.8 type=8 code=0 id=7 packets=1 bytes=84 src=8.8.8.8 dst=10.8.0.2 type=0 code=0 id=7 packets=1 bytes=84 id=99` → ct_id 99, puertos None.
  - `test_parse_garbage_returns_none` para `""`, `"conntrack v1.4.7: 3 flow events"`, `"[NEW] tcp src=x"`.
  - `test_resolver_most_specific`: sitio con `remote_subnets=["10.10.0.0/16"]` y equipo con `assigned_ip="10.10.5.5"` → `resolve("10.10.5.5")` es el equipo; `resolve("10.10.9.9")` es el sitio; `resolve("1.2.3.4") is None`.
  - `test_recorder_new_then_destroy_one_row`: NEW + DESTROY mismo ct_id → una fila con started_at, ended_at, bytes, org_id/peer del equipo.
  - `test_recorder_destroy_without_new`: → fila con `started_at is None` y bytes.
  - `test_recorder_ignores_non_peer_source_and_hub_dns`: origen ajeno → nada; equipo → hub IP puerto 53 → nada; equipo → hub IP puerto 443 → sí.
  - `test_recorder_open_cap`: `max_open=2`, tres NEW y DESTROY del primero → el primero queda abierto y el DESTROY se guarda como fila nueva sin inicio (3+1 filas).
  - `test_purge`: filas terminadas hace 10 días y 1 día, abierta empezada hace 10 días → purge(7) borra 2.
  - `test_org_delete_removes_flow_logs`: borrar organización vía API → sus flow_logs desaparecen.
- [ ] **Step 2:** `pytest tests/test_flow_logs.py -q` → FAIL (ImportError).
- [ ] **Step 3:** Implementar modelo, columnas de `ServerConfig` (`flow_logs_enabled` Boolean default False, `flow_logs_retention_days` Integer default 7, `server_default`s en la migración), migración (`revision="a81b2c3d4e5f"`, `down_revision="b31c2d3e4f5a"`), servicio y borrado en `organizations.py`. `hub_ips`: IPs de `ServerConfig.address` y de cada `Overlay` (parte host). Lote: NEW inserta y guarda `ct_id→FlowLog` en un `OrderedDict`; DESTROY de un ct_id recordado actualiza ese objeto (re-attach con `db.merge` o guardar id y `db.get`).
- [ ] **Step 4:** `pytest tests/test_flow_logs.py -q` → PASS.
- [ ] **Step 5:** Commit `Logs de flujo: modelo, migración y recolector puro`.

### Task 2: Bucle del recolector y API

**Files:**
- Create: `backend/app/routers/flow_logs.py`
- Modify: `backend/app/services/flow_log_service.py`, `backend/app/main.py`, `backend/tests/test_flow_logs.py`

**Interfaces:**
- Consumes: Task 1.
- Produces:
  - `STATUS: dict` con `running: bool`, `last_error: str|None`.
  - `conntrack_cmd() -> list[str]` (los tests lo reemplazan).
  - `async def run_collector(session_factory, is_leader, *, flush_every=2.0, check_every=10.0, retry_after=30.0, max_cycles=None)` — `max_cycles` corta el bucle en tests.
  - `query_flows(db, scope, *, peer_id=None, dst=None, dst_port=None, protocol=None, since=None, until=None)` → Query.
  - Endpoints: `GET /api/flow-logs`, `GET /api/flow-logs/export.csv`, `GET|PUT /api/system/flow-logs`.

- [ ] **Step 1: Tests que fallan:**
  - `test_collector_records_from_process`: `conntrack_cmd` → `["sh","-c","printf '<línea NEW>\\n<línea DESTROY>\\n'; sleep 5"]`, encendido, líder True, `max_cycles` pequeño → una fila cerrada.
  - `test_collector_process_dies_sets_error`: comando `["sh","-c","echo boom >&2; exit 3"]` → `STATUS["running"] is False` y `"boom"` o `"3"` en `last_error`, sin excepción.
  - `test_collector_idle_when_disabled`: apagado → nunca lanza el comando (cmd que crea un archivo testigo).
  - `test_list_scoped_by_org`: dos orgs con un flujo cada una; admin de org 2 → ve solo el suyo; superadmin con org activa 1 ve el de la 1.
  - `test_list_filters`: `dst=10.10`, `dst_port=22`, `protocol=udp`, `since` → resultados esperados; orden `started_at` desc con nulos al final.
  - `test_export_csv`: `text/csv`, encabezado y una fila por flujo, alcance de org.
  - `test_settings_get_put_superadmin_only`: admin de org → 403; superadmin PUT `{enabled:true, retention_days:30}` → 200 y GET lo refleja con `running`/`last_error`; `retention_days` 0 o 91 → 422; deja auditoría `flow_logs.settings`.
- [ ] **Step 2:** `pytest tests/test_flow_logs.py -q` → FAIL.
- [ ] **Step 3:** Implementar. `sysctl` best-effort escribiendo `/proc/sys/net/netfilter/nf_conntrack_acct` (ignorar `OSError`). `watch_flows` en `main.py` llama `run_collector(SessionLocal, is_leader)` y se suma a `watchers`. El router usa `require_admin` + `current_org` para la lista y `require_superadmin` para la configuración; se registra en `main.py`.
- [ ] **Step 4:** `pytest -q` (suite completa) → PASS.
- [ ] **Step 5:** Commit `Logs de flujo: recolector en el líder y API`.

### Task 3: Panel

**Files:**
- Create: `frontend/src/api/flow-logs.ts`, `frontend/src/pages/logs/FlowsTab.tsx`, `frontend/src/pages/settings/FlowLogsSettings.tsx`, `frontend/src/i18n/sections/{es,en}/flows.json`, `frontend/src/pages/logs/flows.test.tsx`
- Modify: `frontend/src/pages/LogsPage.tsx`, `frontend/src/pages/settings/ServerPage.tsx`

**Interfaces:**
- Consumes: endpoints de Task 2.
- Produces: `flowLogsApi.list(params)`, `.exportUrl(params)`, `.getSettings()`, `.updateSettings(body)`.

- [ ] **Step 1: Tests que fallan** (`flows.test.tsx`): la pestaña lista filas (equipo, `dst_ip:dst_port`, bytes legibles); filtrar por puerto manda `dst_port` al API; el bloque de configuración guarda `{enabled, retention_days}` y muestra `last_error`.
- [ ] **Step 2:** `npx vitest run src/pages/logs/flows.test.tsx` → FAIL.
- [ ] **Step 3:** Implementar; pestaña "flows" en `LogsPage`; `FlowLogsSettings` montado en `ServerPage`.
- [ ] **Step 4:** `npx vitest run && npx tsc --noEmit && npm run build` → todo verde.
- [ ] **Step 5:** Commit `Logs de flujo: pestaña Flujos y configuración en el panel`.

### Task 4: Documentación

- [ ] Crear `docs/FLOW-LOGS.md` (qué registra, mesh no visible, retención, privacidad, requisitos `nf_conntrack_acct`); entradas en `CHANGELOG.md` y `docs/ROADMAP.md`. Verificación: `pytest -q` sigue verde. Commit `Logs de flujo: documentación`.
