"""
Service de Setores (Cargo).

Centraliza toda a lógica de acesso a dados relacionada à entidade Cargo,
que no contexto de negócio representa "setores" da empresa. O model
existente (Cargo) foi reaproveitado — não há tabela nova.

NOVO (permissões por cargo):
  A tela de Setores agora edita quais Permissao cada Cargo tem, via a
  tabela N:N CargoPermissao já existente em db/models.py. Não criamos
  tabela nova — só passamos a manipular esse relacionamento por aqui.

REGRA DE NEGÓCIO — Cargo "Administrador" é especial:
  1. Nunca pode ser excluído (mesmo sem usuários vinculados) — é o cargo
     que garante que sempre exista alguém com acesso total ao sistema.
  2. Suas permissões nunca são editáveis via form — ele sempre tem TODAS
     as permissões cadastradas no tenant. Se novas permissões forem
     adicionadas no futuro (seed em db/init_db.py), o Administrador já
     nasce com elas de novo na próxima chamada de definir_permissoes_do_setor
     — não precisa de migração manual.

Separamos este service do router para manter a regra de arquitetura:
routers apenas orquestram requisições/respostas, toda regra de negócio
e acesso a dados vive aqui.
"""

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.db.models import Cargo, CargoPermissao, Permissao, Usuario

NOME_CARGO_ADMIN = "Administrador"

CHAVES_PERMISSAO_VENDEDOR = {"dashboard.visualizar", "pedidos.criar", "pedidos.visualizar_area_vendedor"}


class SetorServiceError(Exception):
    """Erro de regra de negócio (não é erro de banco) — o router traduz pra mensagem amigável."""
    pass


def eh_cargo_administrador(cargo: Cargo) -> bool:
    """Único ponto de checagem do "é o admin?" — mesmo critério usado em usuario_service.py."""
    return cargo is not None and cargo.nome == NOME_CARGO_ADMIN


# ---------------------------------------------------------------------------
# Leitura de setores
# ---------------------------------------------------------------------------

async def listar_setores_com_contagem(db: AsyncSession) -> list[dict]:
    """
    Lista todos os setores (cargos) do tenant logado, junto com a contagem
    de usuários vinculados a cada um.
    """
    stmt = (
        select(
            Cargo.id,
            Cargo.nome,
            Cargo.descricao,
            Cargo.created_at,
            func.count(Usuario.id).label("total_usuarios"),
        )
        .outerjoin(Usuario, Usuario.cargo_id == Cargo.id)
        .group_by(Cargo.id, Cargo.nome, Cargo.descricao, Cargo.created_at)
        .order_by(Cargo.nome)
    )
    result = await db.execute(stmt)
    return [
        {
            "id": row.id,
            "nome": row.nome,
            "descricao": row.descricao,
            "created_at": row.created_at,
            "total_usuarios": row.total_usuarios,
            "eh_admin": row.nome == NOME_CARGO_ADMIN,
        }
        for row in result.all()
    ]


async def listar_todos_setores(db: AsyncSession) -> list[Cargo]:
    """Lista simples de todos os setores, sem contagem. Usado no <select> de usuário."""
    stmt = select(Cargo).order_by(Cargo.nome)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def obter_setor(db: AsyncSession, setor_id: int) -> Cargo | None:
    stmt = select(Cargo).where(Cargo.id == setor_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


# ---------------------------------------------------------------------------
# CRUD de setor
# ---------------------------------------------------------------------------

async def criar_setor(db: AsyncSession, nome: str, descricao: str | None, eh_vendedor: bool = False) -> Cargo:
    if nome.strip().lower() == NOME_CARGO_ADMIN.lower():
        raise SetorServiceError(
            "O nome 'Administrador' é reservado para o cargo criado automaticamente."
        )

    setor = Cargo(nome=nome, descricao=descricao, eh_vendedor=eh_vendedor)
    db.add(setor)
    await db.commit()
    await db.refresh(setor)
    return setor


async def atualizar_setor(
    db: AsyncSession, setor_id: int, nome: str, descricao: str | None, eh_vendedor: bool = False
) -> Cargo | None:
    setor = await obter_setor(db, setor_id)
    if setor is None:
        return None

    if eh_cargo_administrador(setor) and nome.strip() != NOME_CARGO_ADMIN:
        raise SetorServiceError("O cargo Administrador não pode ser renomeado.")

    if nome.strip().lower() == NOME_CARGO_ADMIN.lower() and not eh_cargo_administrador(setor):
        raise SetorServiceError(
            "O nome 'Administrador' é reservado para o cargo criado automaticamente."
        )

    # TRAVA: uma vez marcado como Vendedor, não pode ser desmarcado — existe
    # o risco de usuários vinculados perderem a exigência de vínculo com
    # vendedor Bling silenciosamente. Se precisar reverter, excluir o setor.
    if setor.eh_vendedor and not eh_vendedor:
        raise SetorServiceError(
            "Este setor é do tipo Vendedor e não pode deixar de ser — "
            "exclua o setor (sem usuários vinculados) se precisar desfazer."
        )

    setor.nome = nome
    setor.descricao = descricao
    setor.eh_vendedor = eh_vendedor
    await db.commit()
    await db.refresh(setor)
    return setor

async def excluir_setor(db: AsyncSession, setor_id: int) -> tuple[bool, str]:
    """
    Exclui um setor, com duas travas antes de apagar:
      1. Não pode ser o Cargo "Administrador" (sempre precisa existir).
      2. Não pode ter usuários vinculados (evita cargo_id órfão em usuários
         ativos — mesmo com ondelete=SET NULL no FK, é mais claro barrar
         aqui e pedir pro admin realocar os usuários primeiro).
    """
    setor = await obter_setor(db, setor_id)
    if setor is None:
        return False, "setor_nao_encontrado"

    if eh_cargo_administrador(setor):
        return False, "setor_admin_protegido"

    stmt = select(func.count(Usuario.id)).where(Usuario.cargo_id == setor_id)
    result = await db.execute(stmt)
    total_vinculados = result.scalar()

    if total_vinculados > 0:
        return False, "setor_em_uso"

    await db.delete(setor)
    await db.commit()
    return True, "setor_excluido"


# ---------------------------------------------------------------------------
# Permissões por cargo (NOVO)
# ---------------------------------------------------------------------------

async def listar_todas_permissoes(db: AsyncSession) -> list[Permissao]:
    """Todas as permissões cadastradas no tenant — popula os checkboxes do form."""
    result = await db.execute(select(Permissao).order_by(Permissao.chave))
    return list(result.scalars().all())


async def listar_permissao_ids_do_setor(db: AsyncSession, setor_id: int) -> set[int]:
    """IDs de Permissao já vinculados a este Cargo — usado para pré-marcar os checkboxes."""
    result = await db.execute(
        select(CargoPermissao.permissao_id).where(CargoPermissao.cargo_id == setor_id)
    )
    return set(result.scalars().all())


async def definir_permissoes_do_setor(
    db: AsyncSession, setor_id: int, permissao_ids: list[int]
) -> None:
    """
    ...(docstring existente)...

    TRAVA (Vendedor): setores com eh_vendedor=True ignoram permissao_ids e
    recebem exatamente CHAVES_PERMISSAO_VENDEDOR — mesmo princípio da trava
    do Administrador, mas com um conjunto fixo menor em vez de "todas".
    """
    setor = await obter_setor(db, setor_id)
    if setor is None:
        raise SetorServiceError("Setor não encontrado.")

    if eh_cargo_administrador(setor):
        todas = await listar_todas_permissoes(db)
        permissao_ids = [p.id for p in todas]
    elif setor.eh_vendedor:
        todas = await listar_todas_permissoes(db)
        permissao_ids = [p.id for p in todas if p.chave in CHAVES_PERMISSAO_VENDEDOR]

    # Remove vínculos atuais e recria do zero
    result = await db.execute(select(CargoPermissao).where(CargoPermissao.cargo_id == setor_id))
    for vinculo in result.scalars().all():
        await db.delete(vinculo)
    await db.flush()

    for permissao_id in set(permissao_ids):
        db.add(CargoPermissao(cargo_id=setor_id, permissao_id=permissao_id))

    await db.commit()