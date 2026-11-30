"""
usuario_service.py — CRUD de usuários dentro do schema do tenant.

REGRA CRÍTICA DE NEGÓCIO — "não pode ficar sem admin":
  A empresa nunca pode ficar com ZERO usuários ativos vinculados a um Cargo
  chamado "Administrador" (criado automaticamente no cadastro — ver
  routers/auth.py::_criar_cargo_admin). Isso cobre dois casos:
    1. Um admin tentando se auto-inativar sendo o último ativo.
    2. Um admin tentando inativar outro admin que é o último ativo.
  Não usamos uma coluna is_admin separada — o Cargo "Administrador" já É
  a fonte da verdade, então a checagem é feita via JOIN/count na hora da
  inativação (ver _garantir_nao_e_ultimo_admin).

  Trade-off consciente: se alguém RENOMEAR o Cargo "Administrador" pela
  futura tela de Setores (Fase 2 do Carlos), essa proteção quebra
  silenciosamente. Ponto de melhoria óbvio pro relatório do TCC: marcar o
  cargo raiz com uma flag booleana em vez de comparar por nome. Fora do
  escopo desta fase.

SENHA: reset é sempre feito pelo admin definindo uma senha nova diretamente
(sem e-mail, sem token de redefinição) — decisão consciente de simplicidade
pro MVP. O hash usa a mesma função bcrypt já usada em routers/auth.py.
"""

from __future__ import annotations
import email

import bcrypt
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.db.models import Cargo, Usuario

NOME_CARGO_ADMIN = "Administrador"


class UsuarioServiceError(Exception):
    """Erro de regra de negócio (não é erro de banco) — o router traduz pra mensagem amigável."""
    pass


# ---------------------------------------------------------------------------
# Helpers de senha — mesmo padrão de routers/auth.py
# ---------------------------------------------------------------------------

def _hash_senha(senha: str) -> str:
    return bcrypt.hashpw(senha.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


# ---------------------------------------------------------------------------
# Leitura
# ---------------------------------------------------------------------------

async def listar_usuarios(db: AsyncSession) -> list[Usuario]:
    """Lista todos os usuários do tenant (ativos e inativos), com o cargo já carregado."""
    result = await db.execute(
        select(Usuario)
        .options(selectinload(Usuario.cargo))
        .order_by(Usuario.nome)
    )
    return list(result.scalars().all())

async def get_usuario(db: AsyncSession, usuario_id: int) -> Usuario | None:
    result = await db.execute(
        select(Usuario)
        .where(Usuario.id == usuario_id)
        .options(selectinload(Usuario.cargo))
    )
    return result.scalar_one_or_none()


# ---------------------------------------------------------------------------
# Criação
# ---------------------------------------------------------------------------

async def criar_usuario(
    db: AsyncSession,
    nome: str,
    email: str,
    senha: str,
    cargo_id: int,
    access_token: str | None = None,
    id_vendedor_bling: str | None = None,
) -> Usuario:
    """
    Cria um novo usuário no schema do tenant, já com senha definida (sem
    fluxo de "definir senha depois" — decisão do MVP).

    Levanta UsuarioServiceError se o e-mail já existir ou o cargo não existir
    — o router converte isso em mensagem de erro no template, sem quebrar
    com uma exceção genérica do SQLAlchemy.
    """
    email_normalizado = email.strip().lower()

    existente = await db.execute(select(Usuario).where(Usuario.email == email_normalizado))
    if existente.scalar_one_or_none():
        raise UsuarioServiceError("Já existe um usuário com este e-mail.")

    cargo = await db.execute(select(Cargo).where(Cargo.id == cargo_id))
    cargo = cargo.scalar_one_or_none()
    if cargo is None:
        raise UsuarioServiceError("Cargo/setor selecionado não existe.")

    if cargo.eh_vendedor and not id_vendedor_bling:
        raise UsuarioServiceError(
            "Este setor é de Vendedor — selecione um vendedor do Bling para vincular."
        )

    novo_usuario = Usuario(
        nome=nome.strip(),
        email=email_normalizado,
        senha_hash=_hash_senha(senha),
        status="ativo",
        cargo_id=cargo_id,
    )
    db.add(novo_usuario)
    await db.flush()  # garante novo_usuario.id antes de criar o vínculo

    if cargo.eh_vendedor:
        from NEXTSYNC.services import vendedor_service  # import local — evita ciclo (vendedor_service não importa usuario_service, mas mantém simetria)
        if not access_token:
            raise UsuarioServiceError("Token Bling inválido — não foi possível vincular o vendedor.")
        await vendedor_service.criar_vinculo(db, access_token, novo_usuario.id, id_vendedor_bling)

    await db.commit()
    await db.refresh(novo_usuario)
    return novo_usuario


# ---------------------------------------------------------------------------
# Edição (nome, e-mail, cargo — NÃO inclui senha nem status, ver funções dedicadas)
# ---------------------------------------------------------------------------

async def editar_usuario(
    db: AsyncSession,
    usuario_id: int,
    nome: str,
    email: str,
    cargo_id: int,
) -> Usuario:
    """
    ...(docstring existente)...

    TRAVA (Vendedor): se o cargo ATUAL do usuário tem eh_vendedor=True, o
    cargo_id não pode ser alterado — nem para outro setor comum, nem para
    outro setor vendedor. Isso protege o vínculo usuario↔vendedor_bling
    (Parte 4/5) de ficar associado a um usuário que não é mais vendedor.
    Única forma de sair: excluir o usuário.
    """
    usuario = await get_usuario(db, usuario_id)
    if usuario is None:
        raise UsuarioServiceError("Usuário não encontrado.")

    email_normalizado = email.strip().lower()
    if email_normalizado != usuario.email:
        existente = await db.execute(
            select(Usuario).where(Usuario.email == email_normalizado, Usuario.id != usuario_id)
        )
        if existente.scalar_one_or_none():
            raise UsuarioServiceError("Já existe um usuário com este e-mail.")

    cargo_novo = await db.execute(select(Cargo).where(Cargo.id == cargo_id))
    cargo_novo = cargo_novo.scalar_one_or_none()
    if cargo_novo is None:
        raise UsuarioServiceError("Cargo/setor selecionado não existe.")

    if cargo_id != usuario.cargo_id and cargo_novo.eh_vendedor:
        raise UsuarioServiceError(
            "Para setor Vendedor, crie um novo usuário já vinculado a um vendedor do Bling."
        )

    if cargo_id != usuario.cargo_id:
        cargo_atual = await db.execute(select(Cargo).where(Cargo.id == usuario.cargo_id))
        cargo_atual = cargo_atual.scalar_one_or_none()

        if cargo_atual is not None and cargo_atual.eh_vendedor:
            raise UsuarioServiceError(
                "Este usuário pertence a um setor de Vendedor e não pode ser movido para "
                "outro setor. Para desfazer, exclua o usuário."
            )

        # Se está tirando o usuário do cargo Administrador, precisa checar se
        # ele é o último admin ativo ANTES de aplicar a troca.
        if usuario.status == "ativo":
            await _garantir_nao_e_ultimo_admin(db, usuario, ignorar_cargo_atual=True)

    usuario.nome = nome.strip()
    usuario.email = email_normalizado
    usuario.cargo_id = cargo_id
    await db.commit()
    await db.refresh(usuario)
    return usuario

# ---------------------------------------------------------------------------
# Reset de senha
# ---------------------------------------------------------------------------

async def resetar_senha(db: AsyncSession, usuario_id: int, nova_senha: str) -> None:
    """
    Admin define uma senha nova diretamente — sem e-mail, sem token.
    nova_senha já vem validada quanto ao tamanho mínimo pelo schema Pydantic
    no router (reaproveita UsuarioCadastroInput ou similar).
    """
    usuario = await get_usuario(db, usuario_id)
    if usuario is None:
        raise UsuarioServiceError("Usuário não encontrado.")

    usuario.senha_hash = _hash_senha(nova_senha)
    await db.commit()
# ---------------------------------------------------------------------------
# Excluir 
# ---------------------------------------------------------------------------

async def excluir_usuario(db: AsyncSession, usuario_id: int) -> None:
    """
    Hard delete — diferente de inativar_usuario (soft). Usado quando o
    usuário nunca operou nada relevante (ex: vendedor recém-criado com
    vínculo errado) e precisa sumir de vez, inclusive o VendedorVinculo
    (cascade="all, delete-orphan" já cuida disso via relationship).

    Mesma proteção "não pode ficar sem admin" do inativar_usuario.
    """
    usuario = await get_usuario(db, usuario_id)
    if usuario is None:
        raise UsuarioServiceError("Usuário não encontrado.")

    await _garantir_nao_e_ultimo_admin(db, usuario, ignorar_cargo_atual=False)

    await db.delete(usuario)
    await db.commit()

# ---------------------------------------------------------------------------
# Ativar / Inativar
# ---------------------------------------------------------------------------

async def inativar_usuario(db: AsyncSession, usuario_id: int) -> None:
    """
    Marca o usuário como inativo (soft — nunca deleta linha, por causa do
    histórico de NFs/operações vinculado via FK). Bloqueia se for o último
    admin ativo da empresa (auto-inativação inclusa).
    """
    usuario = await get_usuario(db, usuario_id)
    if usuario is None:
        raise UsuarioServiceError("Usuário não encontrado.")

    if usuario.status == "inativo":
        return  # idempotente — já está inativo, não faz nada

    await _garantir_nao_e_ultimo_admin(db, usuario, ignorar_cargo_atual=False)

    usuario.status = "inativo"
    await db.commit()


async def ativar_usuario(db: AsyncSession, usuario_id: int) -> None:
    """Reverte a inativação — sem restrição, sempre permitido."""
    usuario = await get_usuario(db, usuario_id)
    if usuario is None:
        raise UsuarioServiceError("Usuário não encontrado.")

    usuario.status = "ativo"
    await db.commit()


# ---------------------------------------------------------------------------
# Proteção "não pode ficar sem admin"
# ---------------------------------------------------------------------------

async def _garantir_nao_e_ultimo_admin(
    db: AsyncSession,
    usuario: Usuario,
    ignorar_cargo_atual: bool,
) -> None:
    """
    Levanta UsuarioServiceError se `usuario` for o único usuário ativo
    vinculado ao Cargo "Administrador" da empresa.

    ignorar_cargo_atual=True é usado em editar_usuario: nesse caso já
    sabemos que o cargo VAI mudar, então a checagem precisa valer mesmo que
    `usuario` ainda esteja com o cargo_id antigo no objeto Python.
    """
    cargo_do_usuario = await db.execute(select(Cargo).where(Cargo.id == usuario.cargo_id))
    cargo_atual = cargo_do_usuario.scalar_one_or_none()

    if cargo_atual is None or cargo_atual.nome != NOME_CARGO_ADMIN:
        return  # usuário não é admin — nada a proteger

    resultado = await db.execute(
        select(func.count(Usuario.id))
        .join(Cargo, Cargo.id == Usuario.cargo_id)
        .where(
            Cargo.nome == NOME_CARGO_ADMIN,
            Usuario.status == "ativo",
            Usuario.id != usuario.id,  # exclui o próprio usuário da contagem
        )
    )
    outros_admins_ativos = resultado.scalar() or 0

    if outros_admins_ativos == 0:
        raise UsuarioServiceError(
            "Não é possível concluir esta ação: a empresa ficaria sem nenhum "
            "administrador ativo. Promova outro usuário a Administrador antes."
        )