"""
token_service.py — Gerencia o ciclo de vida dos tokens OAuth do Bling.
Nenhum router acessa a tabela bling_tokens diretamente — tudo passa por aqui.
"""

from datetime import datetime, timedelta

from NEXTSYNC.services import bling_app_service
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.db.database import get_db_public
from NEXTSYNC.db.models import BlingToken
from NEXTSYNC.services import bling_client


# ---------------------------------------------------------------------------
# Salvar / atualizar token
# ---------------------------------------------------------------------------

async def save_token(
    db: AsyncSession,
    usuario_id: int,
    access_token: str,
    refresh_token: str,
    expires_in: int,  # segundos — campo "expires_in" da resposta OAuth do Bling
) -> None:
    """
    Desativa tokens anteriores do usuário e persiste o novo par access/refresh.
    Garante que nunca existam dois tokens ativos para o mesmo usuário.
    """
    # Desativa qualquer token ativo anterior antes de salvar o novo
    await db.execute(
        update(BlingToken)
        .where(BlingToken.ativo == True)  # antes: .where(BlingToken.usuario_id == usuario_id, ...)
        .values(ativo=False)
    )

    # expires_at = momento atual + validade em segundos (access_token expira em 1h no Bling)
    expires_at = datetime.utcnow() + timedelta(seconds=expires_in)

    novo_token = BlingToken(
        usuario_id=usuario_id,
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at=expires_at,
        ativo=True,
    )
    db.add(novo_token)
    await db.commit()


# ---------------------------------------------------------------------------
# Obter token válido (com refresh automático)
# ---------------------------------------------------------------------------

async def get_valid_access_token(db: AsyncSession, usuario_id: int, empresa_id: int) -> str | None:
    """
    Retorna um access_token válido para a EMPRESA. Pode existir mais de um
    token ativo=True no schema (ex: dois usuários já conectaram em algum
    momento) — pegamos o mais recente por expires_at para evitar
    MultipleResultsFound, sem precisar de migração pra travar unicidade agora.
    """
    result = await db.execute(
        select(BlingToken)
        .where(BlingToken.ativo == True)
        .order_by(BlingToken.expires_at.desc())
        .limit(1)
    )
    token = result.scalar_one_or_none()

    if token is None:
        return None

    if token.expires_at > datetime.utcnow() + timedelta(seconds=60):
        return token.access_token

    bling_app = None
    async for db_public in get_db_public():
        bling_app = await bling_app_service.get_bling_app(db_public, empresa_id)

    if bling_app is None:
        token.ativo = False
        await db.commit()
        return None

    try:
        data = await bling_client.refresh_access_token(
            refresh_token=token.refresh_token,
            client_id=bling_app.client_id,
            client_secret=bling_app.client_secret,
        )
        token.access_token  = data["access_token"]
        token.refresh_token = data.get("refresh_token", token.refresh_token)
        token.expires_at    = datetime.utcnow() + timedelta(seconds=data["expires_in"])
        await db.commit()
        return token.access_token
    except Exception:
        token.ativo = False
        await db.commit()
        return None


# ---------------------------------------------------------------------------
# Desativar / status
# ---------------------------------------------------------------------------

async def deactivate_token(db: AsyncSession, usuario_id: int) -> None:
    """
    Desconecta a integração Bling manualmente.
    Usado no botão "Desligar integração" do dashboard.
    Não revoga o token no Bling — apenas marca como inativo no banco local.
    """
    await db.execute(
    update(BlingToken)
    .where(BlingToken.ativo == True, BlingToken.usuario_id == usuario_id)
    .values(ativo=False)
)
    await db.commit()


async def get_token_status(db: AsyncSession, usuario_id: int) -> dict:
    """
    Retorna o status da integração para renderizar o badge no dashboard.
    Retorno: {"ativo": bool, "expires_at": datetime | None}
    """
    result = await db.execute(
    select(BlingToken).where(BlingToken.ativo == True)
    .order_by(BlingToken.expires_at.desc()).limit(1)
    )
    token = result.scalar_one_or_none()
    
    if token is None:
        return {"ativo": False, "expires_at": None}

    return {
        "ativo": True,
        "expires_at": token.expires_at,  # exibido no dashboard: "Expira às HH:MM"
    }