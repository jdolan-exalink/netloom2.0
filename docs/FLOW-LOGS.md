# Logs de flujo

NetLoom puede registrar cada conexión que abre un equipo de la VPN a través del hub. Responde
preguntas como "¿a qué se conectó esta notebook el martes?" o "¿quién entró al 10.10.10.5:22?".

## Qué se guarda

Una fila por conexión con:

- el equipo (nombre, organización y dueño);
- el protocolo (tcp, udp, icmp…);
- el origen y el destino con sus puertos;
- el inicio y el fin;
- los bytes y paquetes en cada sentido. "Enviado" va del equipo al destino y "recibido" son las respuestas.

**No** se guarda el contenido, los nombres consultados por DNS ni las URLs.

Las consultas DNS al propio hub (puerto 53) no se registran porque serían una fila por cada
búsqueda. Tampoco se registran las conexiones que no abre un equipo, como una LAN que llega
a un equipo o el hub que se conecta a algo.

## Cómo funciona

El hub ya pasa todo el tráfico de la VPN por netfilter. Mientras la función está prendida, el
nodo líder corre `conntrack -E -e NEW,DESTROY -o timestamp,id`:

- **NEW** abre la fila.
- **DESTROY** la cierra con los contadores.

Una conexión que ya estaba abierta cuando arrancó el recolector, y que el registro no tenía, aparece
sin hora de inicio ("antes del registro") y se ordena por su hora de cierre. Si el recolector se
reinicia (por un cambio de líder, una actualización o un corte de `conntrack`), las conexiones que
quedaron abiertas en la base se cierran igual cuando terminan.

Para tener bytes, el kernel necesita `net.netfilter.nf_conntrack_acct=1`. NetLoom intenta
activarlo al arrancar el recolector. Si el contenedor no puede escribir esa sysctl, los flujos
se registran igual pero sin bytes. En ese caso, activala en el host:

```sh
sysctl -w net.netfilter.nf_conntrack_acct=1
echo net.netfilter.nf_conntrack_acct=1 > /etc/sysctl.d/90-netloom.conf
```

Si `conntrack` se cae, el error se ve en Sistema → Servidor y se reintenta cada 30 s. Si el
kernel avisa que se están perdiendo eventos (ENOBUFS, con mucho tráfico), ese aviso también
aparece ahí. La VPN
no se ve afectada: el recolector no toca WireGuard ni iptables.

## Límites

- **Mesh**: el tráfico directo entre equipos (P2P) no pasa por el hub y no aparece.
- **Muchas conexiones**: el recolector recuerda hasta 50 000 conexiones abiertas a la vez. Una
  conexión que pasa ese tope queda registrada como abierta y su cierre aparece como una fila aparte.
- **Alta disponibilidad**: el recolector corre en el nodo líder. Si el líder no es el que tiene
  la IP virtual por la que entra el tráfico, no registra nada; el estado que muestra cada nodo es
  el suyo.
- **Exportación**: el CSV trae hasta 50 000 filas por descarga. Si necesitás más, acotá por fecha.

## Activar y retención

Sistema → Servidor → **Logs de flujo** (solo superadmin). Viene **apagado**. La retención va de 1
a 90 días (7 por defecto) y una vez por hora se borra lo más viejo. Cada cambio queda en la
auditoría como `flow_logs.settings`.

## Dónde se ven

Actividad → **Flujos**. Se puede filtrar por equipo, destino, puerto, protocolo y fechas, y
exportar a CSV. Cada organización ve solo los flujos de sus equipos; el superadmin ve los de la
organización activa, o todos.

API:

- `GET /api/flow-logs?peer_id=&dst=&dst_port=&protocol=&since=&until=&limit=&offset=`
- `GET /api/flow-logs/export.csv` (mismos filtros)
- `GET|PUT /api/system/flow-logs` → `{enabled, retention_days, running, last_error}`

## Privacidad

Los logs de flujo muestran a qué se conecta cada persona. Antes de prenderlos, avisá a quienes
usan la VPN y elegí la retención más corta que te sirva.
