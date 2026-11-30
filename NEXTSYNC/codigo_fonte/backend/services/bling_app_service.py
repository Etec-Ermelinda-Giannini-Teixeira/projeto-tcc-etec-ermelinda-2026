"""
bling_app_service.py — CRUD das credenciais do app Bling (client_id/secret)
                        de cada empresa/tenant.

Tabela public.bling_apps é 1-para-1 com public.empresas. Diferente das
tabelas de tenant (usuarios, bling_tokens, etc.), esta NÃO depende de
search_path — ela sempre roda contra o schema "public", então os métodos
aqui recebem uma sessão já apontada pra public (get_db_public) e o
empresa_id (não usuario_id).

Nenhuma criptografia por enquanto (decisão do MVP/TCC) — client_secret
fica em texto puro no banco. Ponto de melhoria futura óbvio.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.db.models import BlingApp


async def get_bling_app(db_public: AsyncSession, empresa_id: int) -> BlingApp | None:
    """Retorna as credenciais Bling da empresa, ou None se ainda não configurou (passo 2 pendente)."""
    result = await db_public.execute(
        select(BlingApp).where(BlingApp.empresa_id == empresa_id)
    )
    return result.scalar_one_or_none()


async def empresa_tem_bling_app(db_public: AsyncSession, empresa_id: int) -> bool:
    """
    Usado no guard de login/middleware pra decidir se força o passo 2.
    Só checa existência — não carrega o objeto todo.
    """
    app = await get_bling_app(db_public, empresa_id)
    return app is not None


async def salvar_bling_app(
    db_public: AsyncSession,
    empresa_id: int,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
) -> BlingApp:
    """
    Cria ou atualiza (upsert simples) as credenciais Bling da empresa.
    Upsert manual porque é 1 linha por empresa — não precisa de
    ON CONFLICT do Postgres pra isso, um SELECT + decide já resolve
    e fica mais legível pro nível do projeto.
    """
    app_existente = await get_bling_app(db_public, empresa_id)

    if app_existente:
        app_existente.client_id     = client_id.strip()
        app_existente.client_secret = client_secret.strip()
        app_existente.redirect_uri  = redirect_uri.strip()
        await db_public.commit()
        await db_public.refresh(app_existente)
        return app_existente

    novo_app = BlingApp(
        empresa_id=empresa_id,
        client_id=client_id.strip(),
        client_secret=client_secret.strip(),
        redirect_uri=redirect_uri.strip(),
    )
    db_public.add(novo_app)
    await db_public.commit()
    await db_public.refresh(novo_app)
    return novo_app