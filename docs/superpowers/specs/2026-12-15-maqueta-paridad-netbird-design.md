# Maqueta navegable: NetLoom al nivel de NetBird / Netmaker

Estado: aprobado (2026-12-15) · Tamaño: pequeño (maqueta, sin código de producto)

## Intención
Mostrarle al equipo cómo se vería NetLoom como producto comparable a NetBird/Netmaker y qué falta
construir, para priorizar NetLoom 3. El backend ya cubre casi todo lo de NetBird; los gaps son
sobre todo de UI/UX (funciones sin pantalla propia, flujos de alta, navegación).

## Objetivos
- Demo navegable (HTML, datos ficticios) con los temas actuales (Dracula por defecto, Claro).
- Pantallas: Inicio (mapa + estado + checklist), Equipos (tabla, detalle, cola de aprobación),
  Agregar equipo (wizard por SO con espera en vivo), Claves de alta, Accesos (reglas
  origen→destino con puertos y postura, probar acceso), Posture checks, Redes y rutas (failover,
  salidas a internet), DNS (nameservers, split DNS), Personas (usuarios, invitaciones, grupos),
  Actividad (eventos, flujos), Integraciones.
- Interruptor "ver gaps" que marca en cada pantalla lo que hoy no existe en NetLoom.
- Documento aparte con la comparación contra NetBird y Netmaker y los gaps priorizados
  (impacto/esfuerzo).

## No-objetivos / anti-objetivos
- No es código de producto ni toca el repo más allá de este documento.
- No copia activos ni diseño visual de NetBird/Netmaker: se toman patrones.
- Un gap marcado que en realidad ya existe sería un fracaso: cada marca se verifica contra el código.

## Enfoques
- **Demo HTML autocontenida publicada como página privada (elegido)**: se navega en el navegador,
  se comparte con el equipo con un link, cero setup.
- Rama del frontend con pantallas nuevas sobre datos mock: más fiel, pero es código de producto y
  tarda mucho más; queda para cuando se prioricen los gaps.
- Mockups estáticos (imágenes): no son navegables, que era lo pedido.

## Decisiones
- Para el equipo: gaps visibles dentro de la demo (pedido de Juan).
- Línea visual: tokens actuales de NetLoom (OpenVMS), lucide-style icons, Manrope / IBM Plex Mono.
