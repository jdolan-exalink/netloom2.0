# netloomctl y tokens de API

NetLoom 2.0 permite usar la API del dashboard (`/api/...`) desde scripts sin sesión de navegador,
con **tokens personales de API**, y trae un cliente de línea de comandos: `netloomctl`.

## Tokens de API

- Se crean en **Ajustes → Tokens de API** (`/system/tokens`) o con `netloomctl tokens create`.
- Formato `nlt_<aleatorio>`. Se muestra **una sola vez**; el servidor guarda solo su SHA-256 y un
  prefijo (`nlt_xxxxxxxx`) para reconocerlo en la lista.
- Actúa como su dueño: mismos permisos (solo administradores), se rechaza si el usuario está
  inactivo, si el token venció o si fue revocado. `last_used_at` se actualiza como mucho una vez por minuto.
- Uso: `Authorization: Bearer nlt_...`. Esas requests **no** necesitan el header CSRF, siempre que
  no lleven cookies de sesión (`netloom_token` / `netloom_refresh`); si las llevan, CSRF se exige igual.
- Fuerza bruta: 10 tokens inválidos en 60 s desde una IP bloquean esa IP 10 minutos (HTTP 429).
- Creación y revocación quedan en el registro de auditoría (`api_token.create`, `api_token.revoke`).

| Método | Ruta | Descripción |
|---|---|---|
| `GET` | `/api/tokens` | Tus tokens (sin secretos) |
| `POST` | `/api/tokens` | `{"name": "...", "expires_in_days": 90}` (`null` = no vence) → devuelve `token` una vez |
| `DELETE` | `/api/tokens/{id}` | Revoca (propio, o de otro usuario siendo admin) |
| `GET` | `/api/tokens/cli` | Descarga `netloomctl.py` (admin) |

```bash
curl -H "Authorization: Bearer $NETLOOM_TOKEN" https://vpn.example.com:7776/api/peers
```

## netloomctl

Un único archivo de Python 3 (solo biblioteca estándar), en `cli/netloomctl.py` del repo o
descargable desde el servidor:

```bash
export NETLOOM_URL=https://vpn.example.com:7776
export NETLOOM_TOKEN=nlt_...
curl -fsS -H "Authorization: Bearer $NETLOOM_TOKEN" "$NETLOOM_URL/api/tokens/cli" -o netloomctl.py
python3 netloomctl.py peers list
```

Configuración (los flags tienen prioridad sobre el entorno):

| Variable | Flag | |
|---|---|---|
| `NETLOOM_URL` | `--url` | URL del dashboard |
| `NETLOOM_TOKEN` | `--token` | token `nlt_...` |
| `NETLOOM_CERT_SHA256` | `--cert-sha256` | fija la huella SHA-256 del certificado (reemplaza la validación por CA; útil con certificado autofirmado) |
| `NETLOOM_INSECURE=1` | `--insecure` | no verifica TLS (solo pruebas) |

Comandos (`--json` antes del comando para salida JSON):

```
netloomctl status                               # salud del servidor y dueño del token
netloomctl peers list [--type roadwarrior|branch_office]
netloomctl peers show <id|nombre>
netloomctl peers enable|disable <id|nombre>
netloomctl peers delete <id|nombre> [--yes]     # sin terminal exige --yes
netloomctl peers config <id|nombre> [-o archivo] # solo si el servidor tiene la clave privada; archivo en modo 600
netloomctl users list | networks list | groups list
netloomctl enroll list
netloomctl enroll create --name NOMBRE [--uses N] [--days N] [--group ID ...]
                                                # --uses 1 = un uso (default), 0 = ilimitado; --days 0 = no vence
netloomctl tokens list | tokens create --name NOMBRE [--days N] | tokens revoke ID
```

Códigos de salida: `0` ok, `1` error de la API o de conexión (se imprime el detalle), `2` uso incorrecto.

Para administrar redes, grupos, políticas y claves de alta como código, ver el provider de
Terraform: [docs/TERRAFORM.md](TERRAFORM.md).
