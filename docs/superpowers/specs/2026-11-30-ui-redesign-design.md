# NetLoom 2.0 — Rediseño de UI/UX

Estado: aprobado por Juan (con Tailwind 4 y puertos diferidos) · 2026-11-30 · Maqueta: https://claude.ai/artifact/2BFrHuren1YCwYpJ7EwBTV (privada de Juan)

## 1. Intención

La UI heredada de wg-lan (1.1.1) funciona, pero cuesta entenderla. El objetivo de 2.0 es que un administrador responda tres preguntas en segundos:

1. **¿Cómo está mi red?** (qué está conectado, qué no, qué falta aplicar)
2. **¿Quién llega a qué, y por qué?**
3. **¿Qué tengo que hacer para cambiarlo?**

Juan pidió un enfoque "más parecido a Netmaker, con mapas automáticos, más fácil", con la estética de **OpenVMS** y los paneles al estilo de **NetBird**.

### Problemas que resuelve (relevados en la UI actual)

- "Quién accede a qué" se define en cuatro lugares: Grupos→redes, Usuarios→redes, Redes→peers (overrides) y Políticas (grupo→grupo / grupo→IP group). No hay una vista única ni explicación.
- Idiomas y jerga mezclados ("Peers / Networks / Policies" junto a "Rutas / Usuarios"; BOVPN, NETLOOM-FWD, ACCEPT/DROP en pantalla).
- Usuario, peer y dispositivo se confunden.
- Menú plano de 10 entradas; `SystemPage.tsx` tiene ~1.900 líneas (AD, DNS, puertos, TLS, backups).
- El dashboard muestra tráfico pero no estado: conectado ≠ túnel funcionando ≠ configuración aplicada.

## 2. Objetivos, no-objetivos y anti-objetivos

**Objetivos**
- Mapa automático de la red como pantalla de inicio.
- Un único lugar para accesos (matriz grupo × destino) con explicación de cada permiso y un "probar acceso".
- Lista de equipos estilo NetBird con detalle lateral y tres estados separados.
- Estética OpenVMS (tokens, tipografía, shell) con temas Ristretto (por defecto), Dracula y Claro.
- Todo en español, con inglés disponible (i18n); sin jerga interna en pantalla.

**No-objetivos (esta etapa)**
- Multitenancy/MSP, mesh P2P, relay, DNS, apps móviles (son del roadmap 2.0 del PRD).
- Cambiar el modelo hub-and-spoke ni el compilador de políticas, salvo lo necesario para exponer datos.
- Reglas por puerto: la maqueta muestra "Algunos puertos", pero el backend actual no las soporta (ver §6).

**Anti-objetivos (sería un fracaso aunque funcione)**
- Que el mapa muestre algo que no es verdad (p. ej. "conectado" solo por heartbeat, o accesos que el firewall no aplica).
- Que un cambio de acceso se aplique sin que el admin lo vea venir: todo cambio pasa por "Revisar y aplicar".
- Perder funciones de 1.x (MikroTik, QR, AD, backups, speedtest, logs) en la migración de pantallas.
- Copiar activos de NetBird/Netmaker (se toma el patrón, no el diseño).

## 3. Restricciones

- Base de código: FastAPI + SQLite + React 19 / Vite / Tailwind 3 (se migra a 4 en la fase 1) / Radix (shadcn) / TanStack Query / lucide-react (ya instalado).
- Un solo contenedor; la SPA la sirve FastAPI.
- La API de administración actual (`/api/v1/...`) sigue siendo usada por la UI; los clientes gestionados usan la API de clientes (HTTPS 7772), que no cambia.
- Accesibilidad: WCAG 2.2 AA como objetivo (contraste, teclado, objetivos táctiles ≥44 px).

## 4. Enfoques considerados

### Mapa
| Opción | A favor | En contra |
|---|---|---|
| **React Flow (`@xyflow/react`) + ELK (`elkjs`) para el layout** — elegido | Nodos son componentes React con nuestro estilo; zoom/pan/selección incluidos; ELK acomoda solo; MIT/EPL | +~250 KB; el layout ELK corre async (Web Worker) |
| Cytoscape.js | Escala a miles de nodos | Estilos por su propio lenguaje, cuesta igualar OpenVMS |
| SVG a mano (como la maqueta) | Cero dependencias | No escala, sin zoom/pan, mucho código propio |

Juan aprobó la dirección de la maqueta y React Flow ("vamos por acá").

### Tokens de estilo
| Opción | Decisión |
|---|---|
| **Migrar a Tailwind 4 con `@theme` y `@custom-variant`, igual que OpenVMS** — elegido por Juan | Paridad total con OpenVMS (mismo `index.css` de tokens, mismas utilidades `bg-surface`, `text-on-surface-variant`, `rounded-m3-2xl`), permite reutilizar patrones de OpenVMS tal cual |
| Variables CSS + Tailwind 3 | Descartada: menos riesgo, pero obliga a traducir cada patrón de OpenVMS |

## 5. Diseño

### 5.1 Shell (igual a OpenVMS)
- Fondo `surface-dim`; **riel de íconos** de 72 px a la izquierda (ícono + etiqueta corta); **panel de contexto** opcional (filtros de la pantalla); **área principal** como hoja elevada `surface` con radio 36 px y margen 12 px.
- En móvil: riel → barra inferior; panel de contexto → hoja desplegable.
- Menú del usuario (arriba a la derecha): idioma, tema (Ristretto / Dracula / Claro), cambiar contraseña, salir.

**Navegación (7 entradas, reemplaza las 10 actuales)**

| Riel | Contiene (de la UI actual) |
|---|---|
| Mapa | Dashboard |
| Equipos | Peers (roadwarrior, managed, servidores) |
| Sitios | Peers branch office + Networks (LAN) + Rutas |
| Personas | Usuarios + Grupos (+ mapeo AD) |
| Accesos | Policies + IP Groups + accesos grupo/usuario→red + overrides |
| Actividad | Logs (conexión + auditoría) |
| Ajustes | System, dividido en secciones: Servidor, Seguridad y certificados, Active Directory, DNS de clientes, Copias de seguridad, Acerca de |

### 5.2 Tokens
Tailwind 4 (`@tailwindcss/vite`), configurado en CSS como OpenVMS: copiar de OpenVMS (`apps/web/src/index.css`) el bloque `@theme`, el `@custom-variant light` y los roles `--md-surface-dim…--md-scrim`, `--md-primary`, `--md-success/warning/danger`, y los tres temas (`ristretto` por defecto, `dracula`, `light`). Tipografía: Manrope (via `@fontsource-variable/manrope`, sin CDN) + IBM Plex Mono para IP, CIDR, claves y revisiones. Radios: 4/8/12/16/28/36. Íconos: lucide-react (reemplaza Material Symbols por CDN).

### 5.3 Pantallas

**Mapa (inicio)**
- Tarjetas de resumen: equipos conectados (x/y), sitios en línea, cambios sin aplicar, revisión aplicada.
- Lienzo React Flow: sitios (con su LAN) a la izquierda, servidor al centro, equipos a la derecha; layout ELK en capas. Color de arista = estado (directo / desconectado / cambios pendientes); con un grupo elegido en el panel de contexto, se resaltan sus equipos y los destinos a los que llega (el resto se atenúa).
- Panel de detalle al seleccionar un nodo: estado, IP, "puede llegar a" / "quién puede entrar", explicación en lenguaje llano, acciones (ver detalle, editar accesos).
- Con >150 equipos, los equipos se agrupan por grupo en nodos colapsables (expandir al hacer clic).

**Accesos**
- Pestañas: **Matriz** (grupo × destino), **Reglas** (lista ordenada de las políticas actuales grupo→grupo / grupo→IP group, con arrastrar para ordenar), **Recursos** (IP groups).
- Celda = estado efectivo de `GroupNetworkAccess`: Permitido / Bloqueado / (sin regla = bloqueado por defecto). Clic alterna; los cambios quedan como borrador local marcado en amarillo hasta "Revisar y aplicar".
- "Revisar y aplicar" muestra un diff en lenguaje llano ("Ventas podrá entrar a Planta — afecta a 2 equipos") y recién ahí llama a la API.
- Panel derecho: explicación de la celda elegida, equipos afectados y **Probar un acceso** (desde equipo → hacia IP[:puerto]) que responde Permitido/Bloqueado y qué regla decide.

**Equipos**
- Tabla estilo NetBird: equipo (nombre, persona, SO), IP VPN, grupo(s), conexión, configuración. Buscador + filtros en píldora (Todos / Conectados / Desconectados / Sin aplicar).
- Detalle lateral con **tres estados separados**: Conectado (último contacto con la API), Túnel (último handshake WireGuard), Configuración (revisión aplicada vs. deseada). Lista "A qué puede llegar" con el origen de cada permiso (grupo, excepción de usuario, excepción del equipo).
- Acciones: descargar config / QR / script MikroTik, regenerar claves, suspender, eliminar (con confirmación).

**Sitios, Personas, Actividad, Ajustes**: mismas piezas (tabla NetBird + detalle lateral), sin cambios de funcionalidad respecto a 1.x salvo el reacomodo descrito en 5.1.

### 5.4 Backend nuevo (mínimo)
- `GET /api/v1/topology` → `{server, sites[], devices[], groups[], edges[], reach{group_id: [destination_id]}}`. Estados por equipo: `online` (heartbeat de cliente o handshake reciente), `tunnel_up` (handshake WireGuard < 3 min), `config_state` (`applied|pending|unknown` desde el seguimiento de sync/ACK existente). `reach` se calcula con el compilador actual (`compile_allowed_cidrs`).
- `POST /api/v1/access/check` → `{from_peer_id, to_ip, port?}` → `{allowed, reason, rule_ref}` usando el mismo compilador (sin puerto, mientras no existan reglas por puerto).
- `POST /api/v1/access/changes` (lote) → aplica en una transacción un conjunto de cambios de la matriz y devuelve la nueva revisión. Reutiliza los servicios existentes de grupos/redes.
- Se reutilizan: `/policies/matrix`, `/policies/preview`, `/peers/{id}/permissions`, `/peers/{id}/sync-status`, `/dashboard/*`.

### 5.5 i18n
`react-i18next`, español por defecto, inglés completo. Glosario fijo (en código y en UI): peer → **equipo**; branch office → **sitio**; network LAN → **red del sitio**; policy → **regla**; IP group → **recurso**; allow/deny → **permitido/bloqueado**.

## 6. Decisiones abiertas que quedan fuera de esta etapa
- **Reglas por puerto/protocolo** ("Algunos puertos" en la maqueta): requiere modelo nuevo y soporte en el firewall (`iptables` NETLOOM-FWD). Decidido con Juan: queda para más adelante (roadmap); hasta entonces la matriz solo ofrece Permitido/Bloqueado y la opción no se muestra.
- **Excepciones por usuario/equipo** (`UserNetworkAccess`, `PeerNetworkAccess`): se ven en el detalle del equipo/persona y se editan ahí, no en la matriz.

## 7. Plan por fases (alto nivel)
1. **Fundaciones**: migración a Tailwind 4 (sin `tailwind.config.js`, `@tailwindcss/vite`, revisar utilidades renombradas en los componentes `ui/`), tokens/temas, fuentes locales, lucide, shell (riel + contexto + hoja), i18n con glosario, menú de usuario. Las páginas viejas siguen funcionando dentro del shell nuevo.
2. **Equipos** (tabla + detalle con tres estados).
3. **Mapa** (endpoint `topology`, React Flow + ELK, resaltado por grupo).
4. **Accesos** (matriz con borrador + revisar y aplicar, reglas, recursos, probar acceso).
5. **Sitios, Personas, Actividad, Ajustes** reacomodados; eliminar páginas viejas.

Cada fase se entrega en su PR con tests (pytest para endpoints nuevos, Vitest + Testing Library para componentes clave) y capturas en los tres temas.

## 8. Qué queda a criterio de quien implemente
- Estructura de carpetas del frontend y nombres de componentes.
- Umbral exacto de agrupamiento del mapa y parámetros de ELK.
- Detalle visual fino (espaciados, animaciones) siempre que respete los tokens de OpenVMS.
