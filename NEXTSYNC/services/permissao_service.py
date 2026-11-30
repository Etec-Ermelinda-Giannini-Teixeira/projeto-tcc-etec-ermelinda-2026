"""
permissao_service.py — Checagem de permissões do usuário via Cargo.

MODELO: permissões vêm do Cargo (Cargo <-> CargoPermissao <-> Permissao),
não há tabela usuario_permissoes separada — o roadmap original citava essa
tabela chave-valor direto no usuário, mas decidimos usar o N:N que já existe
em db/models.py (Cargo.permissoes), que é equivalente e evita duplicar
lógica de associação.

Usuário sem cargo (cargo_id NULL) = zero permissões. Isso é proposital:
força que todo usuário operacional tenha um cargo atribuído explicitamente
(o próprio "Administrador" criado no cadastro é só mais um Cargo).
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from NEXTSYNC.db.models import Usuario, Cargo, CargoPermissao

# ---------------------------------------------------------------------------
# Carregamento — sempre com eager load para evitar N+1 (ver nota na Etapa 1)
# ---------------------------------------------------------------------------

async def _get_usuario_com_permissoes(db: AsyncSession, usuario_id: int) -> Usuario | None:
    """
    Busca o usuário já trazendo cargo -> permissoes -> permissao numa única
    query (selectinload em cadeia). Evita disparar uma query por permissão
    do cargo toda vez que o guard checar uma rota.
    """
    result = await db.execute(
        select(Usuario)
        .where(Usuario.id == usuario_id)
        .options(
            selectinload(Usuario.cargo)
            .selectinload(Cargo.permissoes)
            .selectinload(CargoPermissao.permissao)
        )
    )
    return result.scalar_one_or_none()


# ---------------------------------------------------------------------------
# API pública do service
# ---------------------------------------------------------------------------

async def listar_permissoes_do_usuario(db: AsyncSession, usuario_id: int) -> set[str]:
    """
    Retorna o conjunto de chaves de permissão (ex: {"nfs.emitir", "produtos.visualizar"}).
    Usado tanto pelo guard (requer_permissao) quanto por templates/routers que
    precisam decidir o que mostrar (ex: esconder um botão de ação).
    Usuário sem cargo -> conjunto vazio.
    """
    usuario = await _get_usuario_com_permissoes(db, usuario_id)
    if usuario is None or usuario.cargo is None:
        return set()

    return set(usuario.cargo.chaves_permissao)


async def usuario_tem_permissao(db: AsyncSession, usuario_id: int, chave: str) -> bool:
    """
    Checagem pontual de uma permissão específica — usada pelo guard
    requer_permissao(chave) em dependencies.py.
    """
    permissoes = await listar_permissoes_do_usuario(db, usuario_id)
    return chave in permissoes