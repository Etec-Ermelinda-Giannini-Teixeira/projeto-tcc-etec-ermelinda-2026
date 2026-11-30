"""
smtp_config_service.py — CRUD da config SMTP por empresa (schema do tenant).

Regras:
  - Só existe UMA config ativa por empresa. Salvar uma nova desativa a
    anterior (mesmo padrão de token_service.save_token para o BlingToken).
  - A senha nunca trafega em texto puro fora deste arquivo + email_service:
    é cifrada aqui antes de salvar, e só é decifrada no momento exato do
    smtplib.login() dentro de email_service.py.
  - Nenhuma função aqui deve logar (print/log) a senha em nenhuma forma.
"""

from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.db.models import ConfiguracaoSmtp
from NEXTSYNC.services import crypto_service


# ---------------------------------------------------------------------------
# Salvar / atualizar config
# ---------------------------------------------------------------------------

async def salvar_config(
    db: AsyncSession,
    smtp_host: str,
    smtp_port: int,
    smtp_usuario: str,
    senha: str | None,
    email_remetente: str,
    usuario_id: int | None = None,
) -> None:

    anterior = await get_config_ativa(db)
    if senha:
        senha_cifrada = crypto_service.criptografar(senha)
    elif anterior:
        senha_cifrada = anterior.senha_criptografada
    else:
        raise ValueError("Senha obrigatória na primeira configuração.")
        
    """
    Desativa qualquer config anterior e salva a nova como ativa.
    A senha chega em texto puro (vinda do form) e é cifrada aqui — nunca
    persistida em claro.
    """
    await db.execute(
        update(ConfiguracaoSmtp)
        .where(ConfiguracaoSmtp.ativo == True)
        .values(ativo=False)
    )

    nova_config = ConfiguracaoSmtp(
        smtp_host=smtp_host.strip(),
        smtp_port=smtp_port,
        smtp_usuario=smtp_usuario.strip(),
        senha_criptografada=senha_cifrada,
        email_remetente=email_remetente.strip(),
        ativo=True,
        criado_por_id=usuario_id,
    )
    db.add(nova_config)
    await db.commit()


# ---------------------------------------------------------------------------
# Obter config ativa
# ---------------------------------------------------------------------------

async def get_config_ativa(db: AsyncSession) -> ConfiguracaoSmtp | None:
    """
    Retorna a config SMTP ativa da empresa (schema atual da sessão), ou None
    se a empresa ainda não configurou nada.
    Usado tanto pela página de configurações (pra pré-preencher o form,
    exceto a senha) quanto pelo email_service (pra decidir se pode enviar).
    """
    result = await db.execute(
        select(ConfiguracaoSmtp).where(ConfiguracaoSmtp.ativo == True)
    )
    return result.scalar_one_or_none()


async def tem_config_ativa(db: AsyncSession) -> bool:
    """
    Checagem rápida e barata (sem trazer a senha pro Python) usada pelo
    nf_service ANTES de tentar emitir NFs — se False, o router redireciona
    pra página de configurações em vez de deixar o fluxo travar no meio.
    """
    config = await get_config_ativa(db)
    return config is not None


# ---------------------------------------------------------------------------
# Obter credenciais decifradas (uso interno do email_service apenas)
# ---------------------------------------------------------------------------

async def get_credenciais_decifradas(db: AsyncSession) -> dict | None:
    """
    Retorna host/port/usuario/senha (em texto puro) + remetente, prontos
    para o smtplib. Only email_service.py deve chamar esta função — qualquer
    outro lugar que precisar saber "tem SMTP configurado?" deve usar
    tem_config_ativa() em vez desta, para não circular senha em claro
    desnecessariamente pela aplicação.
    """
    config = await get_config_ativa(db)
    if config is None:
        return None

    return {
        "smtp_host": config.smtp_host,
        "smtp_port": config.smtp_port,
        "smtp_usuario": config.smtp_usuario,
        "senha": crypto_service.descriptografar(config.senha_criptografada),
        "email_remetente": config.email_remetente,
    }


# ---------------------------------------------------------------------------
# Desativar (botão "remover configuração" na página)
# ---------------------------------------------------------------------------

async def desativar_config(db: AsyncSession) -> None:
    await db.execute(
        update(ConfiguracaoSmtp)
        .where(ConfiguracaoSmtp.ativo == True)
        .values(ativo=False)
    )
    await db.commit()