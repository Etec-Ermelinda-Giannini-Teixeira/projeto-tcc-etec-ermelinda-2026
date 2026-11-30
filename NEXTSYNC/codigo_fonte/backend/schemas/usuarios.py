"""
schemas/usuarios.py — Inputs de validação para o CRUD de usuários (Fase 2).

Separado de schemas/schemas.py para não crescer ainda mais aquele arquivo
já extenso — mesma convenção de docstring/organização dele.
"""

from __future__ import annotations

from pydantic import BaseModel, EmailStr, Field


class UsuarioCriarInput(BaseModel):
    """Validação do form POST /usuarios/criar."""
    nome: str = Field(min_length=2, max_length=150)
    email: EmailStr
    senha: str = Field(min_length=6, max_length=128)
    cargo_id: int
    id_vendedor_bling: str | None = None

class UsuarioEditarInput(BaseModel):
    """Validação do form POST /usuarios/{id}/editar — sem senha (ver ResetSenhaInput)."""
    nome: str = Field(min_length=2, max_length=150)
    email: EmailStr
    cargo_id: int


class ResetSenhaInput(BaseModel):
    """Validação do form POST /usuarios/{id}/resetar-senha."""
    nova_senha: str = Field(min_length=6, max_length=128)