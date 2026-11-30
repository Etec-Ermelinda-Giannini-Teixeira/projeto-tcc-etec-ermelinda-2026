"""
email_service.py — Monta e envia e-mail com DANFEs e XMLs como anexo.
smtplib é síncrono → roda em thread pool via run_in_executor para não bloquear o event loop.

MUDANÇA (config SMTP por empresa):
  Antes lia SMTP_HOST/SMTP_USER/SMTP_PASSWORD fixos do .env (um SMTP só,
  compartilhado por toda a plataforma). Agora cada empresa configura o
  próprio SMTP (Gmail, domínio próprio, etc.) na página de Configurações,
  salvo cifrado em configuracoes_smtp (services/smtp_config_service.py).

  Por isso as funções públicas agora recebem `db: AsyncSession` — precisam
  buscar a config ativa do schema do tenant ANTES de montar o e-mail.
  Se a empresa não configurou nada, levanta SmtpNaoConfiguradoError — quem
  chama (nf_service) decide o que fazer (hoje: aborta a emissão com uma
  mensagem clara em vez de tentar mandar e-mail e falhar feio no meio).
"""

import asyncio
import smtplib
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.services import smtp_config_service


class SmtpNaoConfiguradoError(Exception):
    """
    Levantada quando a empresa ainda não configurou SMTP em /configuracoes.
    Routers/services que chamam email_service devem tratar esta exceção
    especificamente para redirecionar o usuário à página de configuração,
    em vez de mostrar um erro genérico de "falha no envio".
    """
    pass


# ---------------------------------------------------------------------------
# Função síncrona — executada fora do event loop
# ---------------------------------------------------------------------------

def _enviar_sync(credenciais: dict, email_destino: str, anexos: list[dict]) -> None:
    """
    Monta e envia o e-mail de forma síncrona.
    Chamada via run_in_executor — nunca chamar diretamente de código async.

    credenciais: dict retornado por smtp_config_service.get_credenciais_decifradas()
      {"smtp_host", "smtp_port", "smtp_usuario", "senha", "email_remetente"}
    anexos: lista de dicts com keys:
      - "nome"  (str)  → nome do arquivo no anexo (ex: "DANFE_12345.pdf")
      - "bytes" (bytes) → conteúdo do arquivo
    """
    msg = MIMEMultipart()
    msg["From"]    = credenciais["email_remetente"]
    msg["To"]      = email_destino
    msg["Subject"] = f"Documentos Fiscais — {len(anexos)} arquivo(s) em anexo"

    corpo = (
        "Olá,\n\n"
        "Segue em anexo os documentos fiscais gerados pela Plataforma Bling.\n\n"
        f"• Total de arquivos: {len(anexos)}\n"
        "• Arquivos PDF = DANFE das notas fiscais\n"
        "• Arquivos XML = NF-e assinada para envio à contabilidade\n\n"
        "Atenciosamente,\n"
        "Plataforma de Automação Bling"
    )
    msg.attach(MIMEText(corpo, "plain", "utf-8"))

    for anexo in anexos:
        parte = MIMEBase("application", "octet-stream")
        parte.set_payload(anexo["bytes"])
        encoders.encode_base64(parte)
        parte.add_header(
            "Content-Disposition",
            f'attachment; filename="{anexo["nome"]}"',
        )
        msg.attach(parte)

    # STARTTLS: conecta sem TLS e faz upgrade — padrão Gmail/Outlook/domínio próprio.
    # NUNCA logar credenciais["senha"] aqui, nem em caso de exceção (não fazemos
    # print do dict `credenciais` em nenhum lugar deste arquivo por isso).
    with smtplib.SMTP(credenciais["smtp_host"], credenciais["smtp_port"], timeout=30) as smtp:
        smtp.ehlo()
        smtp.starttls()
        smtp.login(credenciais["smtp_usuario"], credenciais["senha"])
        smtp.sendmail(credenciais["email_remetente"], email_destino, msg.as_string())


# ---------------------------------------------------------------------------
# Wrapper async
# ---------------------------------------------------------------------------

async def enviar_email_nfs(db: AsyncSession, email_destino: str, anexos: list[dict]) -> None:
    """
    Envia e-mail com todos os DANFEs e XMLs como anexo, usando o SMTP
    configurado pela empresa (não mais um SMTP fixo da plataforma).

    Levanta SmtpNaoConfiguradoError se a empresa não tiver configurado SMTP
    ainda — isso deve acontecer ANTES de qualquer NF ser emitida (ver
    checagem em nf_service.emitir_nfs_massa), então na prática este ponto
    raramente deveria disparar aqui; mantido como segunda barreira de segurança.
    """
    if not anexos:
        return  # nada a enviar — todas as NFs falharam

    credenciais = await smtp_config_service.get_credenciais_decifradas(db)
    if credenciais is None:
        raise SmtpNaoConfiguradoError(
            "Nenhuma configuração de SMTP ativa encontrada. "
            "Configure o envio de e-mails em Configurações antes de emitir NFs."
        )

    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, _enviar_sync, credenciais, email_destino, anexos)


async def enviar_email_teste(db: AsyncSession, email_destino: str) -> None:
    """
    Usado no botão "Testar Envio" da página de configurações — valida que
    host/porta/usuário/senha realmente autenticam no SMTP antes do usuário
    confiar a configuração pra emissão de NFs de verdade.
    Reaproveita a mesma config ativa e o mesmo caminho de envio.
    """
    credenciais = await smtp_config_service.get_credenciais_decifradas(db)
    if credenciais is None:
        raise SmtpNaoConfiguradoError("Nenhuma configuração de SMTP ativa para testar.")

    anexo_teste = [{
        "nome": "teste.txt",
        "bytes": b"Este e-mail confirma que a configuracao SMTP esta funcionando.",
    }]

    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, _enviar_sync, credenciais, email_destino, anexo_teste)

def _enviar_texto_sync(cred: dict, destino: str, assunto: str, corpo: str) -> None:
    msg = MIMEMultipart()
    msg["From"], msg["To"], msg["Subject"] = cred["email_remetente"], destino, assunto
    msg.attach(MIMEText(corpo, "plain", "utf-8"))
    with smtplib.SMTP(cred["smtp_host"], cred["smtp_port"], timeout=30) as smtp:
        smtp.ehlo()
        smtp.starttls()
        smtp.login(cred["smtp_usuario"], cred["senha"])
        smtp.sendmail(cred["email_remetente"], destino, msg.as_string())


async def enviar_email_texto(db: AsyncSession, destino: str, assunto: str, corpo: str) -> None:
    cred = await smtp_config_service.get_credenciais_decifradas(db)
    if cred is None:
        raise SmtpNaoConfiguradoError("Nenhuma configuração de SMTP ativa.")
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, _enviar_texto_sync, cred, destino, assunto, corpo)