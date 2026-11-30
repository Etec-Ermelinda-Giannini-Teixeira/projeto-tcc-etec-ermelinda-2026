"""
Service de Empresa (dados cadastrais da empresa/tenant).

A tabela Empresa vive em schema="public" (é tabela mestra/globais),
então o service recebe uma sessão pública (get_db_public_dep) e opera
sempre pelo ID da empresa vinculado ao tenant logado.

Separamos este service porque o router de configurações fiscais não
deve acessar o model Empresa diretamente — toda regra de acesso a dados
fica centralizada aqui.
"""

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.db.models import Empresa


async def obter_empresa(db: AsyncSession, empresa_id: int) -> Empresa | None:
    """
    Busca os dados cadastrais da empresa pelo ID.
    A sessão recebida já deve estar com search_path incluindo 'public'
    (ou ser uma sessão pública), já que Empresa tem schema="public" fixo.
    """
    stmt = select(Empresa).where(Empresa.id == empresa_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def atualizar_nome_empresa(
    db: AsyncSession, empresa_id: int, nome_empresa: str
) -> Empresa | None:
    """
    Atualiza apenas o nome da empresa.

    O CNPJ NÃO é atualizável por esta função — ele é chave do tenant
    (usado no login e na composição do schema_name). Ver comentário
    no router de configurações fiscais para mais detalhes.

    Retorna a empresa atualizada ou None se não existir.
    """
    empresa = await obter_empresa(db, empresa_id)
    if empresa is None:
        return None

    empresa.nome_empresa = nome_empresa
    await db.commit()
    await db.refresh(empresa)
    return empresa
