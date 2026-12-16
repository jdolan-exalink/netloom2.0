# Métricas por equipo Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans.

**Goal:** guardar el tráfico y la conexión de cada equipo y mostrarlos en su detalle (1 h a 30 días).
**Architecture:** tarea periódica del líder que lee `wg show`, escribe muestras crudas (48 h) y agregados por hora (30 días); endpoint por equipo; tarjeta "Tráfico" en el detalle.
**Tech Stack:** FastAPI, SQLAlchemy, Alembic, React/TS, recharts.
**Spec:** docs/superpowers/specs/2026-12-16-metricas-por-equipo-design.md

## Global Constraints
- Migración `3e7c1c5a0001`, `down_revision = "9057e0c40001"`; SQLite y PostgreSQL.
- Deltas negativos, clave nueva o equipo nuevo → 0 y nueva base. Base solo en memoria.
- Solo se guardan muestras conectadas o con tráfico; inserción en lote.
- La tarea corre solo en el líder; al perder el liderazgo olvida la base.
- Sin consultas pesadas por pedido: crudas solo para ≤ 24 h de un equipo; el resto, agregados.
- i18n es+en con las mismas claves.

## Review Focus
1. Reinicio de WireGuard y cambio de clave: nunca un delta negativo ni un pico falso.
2. Alcance por organización del endpoint (404 para otra organización).
3. Agregado horario idempotente (recalcular la hora actual no duplica).
4. Retención: 48 h crudas, 30 días por hora.

### Task 1: Modelo, migración y muestreo
- [ ] Tests: deltas, primera vez, contador reiniciado, clave nueva, equipos desconectados sin fila, equipo del sistema fuera; agregado horario (recalcula la hora actual sin duplicar); retención; migración en `test_migrations` (ya compara modelos y esquema).
- [ ] Implementar `peer_metric_samples`, `peer_metric_hourly`, `peer_metrics_service` (`Sampler`, `rollup`, `purge`, `tick`), la migración y `watch_peer_metrics` en `main.py`. Commit.

### Task 2: API
- [ ] Tests: `GET /api/peers/{id}/metrics` para cada rango (baldes, totales, `connected_ratio`, `null` sin datos), 404 de otra organización, 422 rango inválido, `rx_24h`/`tx_24h` en la lista.
- [ ] Implementar. Commit.

### Task 3: Panel
- [ ] Tests (Vitest): la tarjeta pide el rango por defecto (24 h), cambia de rango, muestra totales y última conexión, sin datos.
- [ ] Implementar `DeviceTraffic`, `peersApi.getMetrics`, tipos e i18n; tsc, vitest, build. Commit.

### Task 4: Documentación
- [ ] README (Monitoring), CHANGELOG "Unreleased" con la migración. Commit.
- [ ] Suite completa backend y frontend.
