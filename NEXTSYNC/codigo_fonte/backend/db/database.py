"""
db/database.py — Engine assíncrono Postgres + roteamento multi-tenant
(schema-per-tenant).

Arquitetura:

  - Driver: asyncpg
  - Cada empresa (tenant) possui seu próprio schema PostgreSQL
    (ex: "empresa_00001")
  - O schema_name vem do JWT e é utilizado no search_path
  - Uma única Base/metadata atende todos os tenants

Segurança:

  - search_path é configurado por sessão
  - search_path é resetado antes da conexão voltar ao pool
  - schema_name é validado rigorosamente antes de ser interpolado no SQL
"""

import os
import re

from dotenv import load_dotenv
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import declarative_base
from NEXTSYNC.db.permissoes_seed import sincronizar_schema

load_dotenv()


# ============================================================
# DATABASE
# ============================================================

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL não definida.")


def _preparar_database_url(url: str) -> str:
    """
    Converte a URL do Neon para o formato aceito pelo asyncpg.

    Exemplo recebido do Neon:

        postgresql://user:senha@host/db?sslmode=require&channel_binding=require

    Resultado:

        postgresql+asyncpg://user:senha@host/db

    O SSL é configurado separadamente através de connect_args.
    """

    # Garante o driver asyncpg
    if url.startswith("postgresql://"):
        url = url.replace(
            "postgresql://",
            "postgresql+asyncpg://",
            1,
        )

    # asyncpg não aceita sslmode como argumento de conexão
    url = re.sub(
        r"([?&])sslmode=[^&]*",
        lambda m: "?" if m.group(1) == "?" else "",
        url,
    )

    # Remove channel_binding da query string
    url = re.sub(
        r"([?&])channel_binding=[^&]*",
        lambda m: "?" if m.group(1) == "?" else "",
        url,
    )

    # Limpa possíveis '?' ou '&' sobrando no final
    url = re.sub(r"\?&", "?", url)
    url = re.sub(r"[?&]$", "", url)

    return url


DATABASE_URL_ASYNCPG = _preparar_database_url(DATABASE_URL)


engine = create_async_engine(
    DATABASE_URL_ASYNCPG,
    echo=False,
    pool_pre_ping=True,
    connect_args={
        "ssl": True,
    },
)


AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


# ============================================================
# BASE
# ============================================================

Base = declarative_base()


# ============================================================
# VALIDAÇÃO DO SCHEMA
# ============================================================

_SCHEMA_NAME_RE = re.compile(
    r"^[a-z][a-z0-9_]{0,62}$"
)


def _validar_schema_name(schema_name: str) -> str:
    """
    Garante que o schema_name:

      - não seja vazio
      - comece com letra minúscula
      - contenha somente letras minúsculas, números e _
      - tenha no máximo 63 caracteres

    Isso evita SQL injection quando o valor for utilizado no
    SET search_path.
    """

    if not schema_name or not _SCHEMA_NAME_RE.fullmatch(schema_name):
        raise ValueError(
            f"schema_name inválido ou potencialmente malicioso: "
            f"{schema_name!r}"
        )

    return schema_name


# ============================================================
# DATABASE — TENANT
# ============================================================

async def get_db_for_tenant(schema_name: str):
    """
    Cria uma sessão configurada para o schema do tenant.

    Exemplo:

        schema_name = "empresa_00001"

    Resultará em:

        SET search_path TO "empresa_00001", public

    O schema public fica como fallback para tabelas compartilhadas.
    """

    schema_validado = _validar_schema_name(schema_name)

    async with AsyncSessionLocal() as session:
        try:

            await session.execute(
                text(
                    f'SET search_path TO "{schema_validado}", public'
                )
            )

            yield session

        finally:

            # Muito importante:
            # evita que o search_path de um tenant seja reutilizado
            # por outra requisição quando a conexão voltar para o pool.
            await session.execute(
                text("RESET search_path")
            )


# ============================================================
# DATABASE — PUBLIC
# ============================================================

async def get_db_public():
    """
    Sessão para operações exclusivamente no schema public.

    Utilizada, por exemplo, para:
      - empresas
      - cadastro inicial
      - autenticação
      - criação de tenant
    """

    async with AsyncSessionLocal() as session:
        try:

            await session.execute(
                text("SET search_path TO public")
            )

            yield session

        finally:

            await session.execute(
                text("RESET search_path")
            )


# ============================================================
# CRIAÇÃO DE TENANT
# ============================================================

async def criar_schema_tenant(
    db_public: AsyncSession,
    schema_name: str,
) -> None:
    """
    Chama a função PostgreSQL:

        public.criar_schema_tenant(p_schema_name)

    A função é responsável por criar o schema e suas tabelas.
    """

    schema_validado = _validar_schema_name(schema_name)

    await db_public.execute(
        text(
            f"""
            SELECT public.criar_schema_tenant(
                '{schema_validado}'
            )
            """
        )
    )
    
    await sincronizar_schema(db_public, schema_validado)
    await db_public.commit()