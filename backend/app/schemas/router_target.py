from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.services.routers.desired import HOST_RE, NAME_RE


class RouterTargetBase(BaseModel):
    vendor: Literal["mikrotik", "opnsense"]
    host: str
    port: int = Field(22, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=64)
    auth_method: Literal["password", "key"] = "password"
    interface_name: str = "netloom"
    auto_sync: bool = False

    @field_validator("host")
    @classmethod
    def _host(cls, v: str) -> str:
        v = v.strip()
        if not HOST_RE.fullmatch(v):
            raise ValueError("Dirección inválida")
        return v

    @field_validator("interface_name")
    @classmethod
    def _iface(cls, v: str) -> str:
        if not NAME_RE.fullmatch(v):
            raise ValueError("Usá letras, números, - o _ (máx. 32)")
        return v


class RouterTargetCreate(RouterTargetBase):
    peer_id: int
    secret: str = Field(min_length=1, description="Contraseña o clave privada SSH (PEM)")


class RouterTargetUpdate(RouterTargetBase):
    secret: str | None = Field(None, description="Vacío = conservar la credencial guardada")
