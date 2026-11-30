"""
routers/configuracoes.py — Sub-rota de SMTP dentro de Configurações.

MUDANÇA: antes renderizava "configuracoes.html" (single-page antigo). Agora
aponta para "smtp.html", que já existia no projeto com o layout de abas mas
não estava sendo servido por nenhum router — só o template tinha sido
criado, a troca no router ficou pendente. Corrigido aqui.

Padrão de templates: Jinja2Templates(directory="templates") local a este
arquivo — é o padrão usado em auth.py, pedidos.py, nfs.py, produtos.py.
NÃO usar request.app.state.templates (não existe setado no main.py — ver
routers/configuracoes_fiscais.py e routers/setores.py, que tinham esse bug
e foram revertidos pro mesmo padrão local nesta revisão).

FASE 1 — guard de permissão: todas as rotas exigem configuracoes.gerenciar.
"""

from NEXTSYNC.services import email_service
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.dependencies import get_db, get_tenant_context, requer_permissao
from NEXTSYNC.services import smtp_config_service

router = APIRouter(dependencies=[Depends(requer_permissao("configuracoes.gerenciar"))])
templates = Jinja2Templates(directory="templates")


@router.get("/")
async def configuracoes_index():
    """
    GET /configuracoes — hub de Configurações.

    Não existe uma página própria "todas as opções numa lista": a navegação
    entre Fiscais/Usuários/SMTP/Setores já é feita pelas abas em
    templates/configuracoes/_tabs.html, presentes em cada sub-página.
    Então aqui só redirecionamos para a primeira aba (SMTP), que já chega
    com as abas renderizadas — clicando em "Configurações" no menu o
    usuário cai direto numa dessas páginas, com as outras opções visíveis
    logo abaixo do título.
    """
    return RedirectResponse("/configuracoes/smtp")


@router.get("/smtp", response_class=HTMLResponse)
async def configuracoes_smtp(request: Request, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    config = await smtp_config_service.get_config_ativa(db)

    return templates.TemplateResponse(
        request=request,
        name="configuracoes/smtp.html",
        context={
            # smtp.html usa a variável 'smtp_config' (não 'config') — nomes
            # de campo também diferem do model (servidor/porta/usuario vs
            # smtp_host/smtp_port/smtp_usuario). Ver nota de compatibilidade
            # abaixo em _adaptar_para_template().
            "smtp_config": _adaptar_para_template(config),
            "aba_ativa": "smtp",
            "erro": request.query_params.get("erro"),
            "sucesso": request.query_params.get("sucesso"),
        },
    )


@router.post("/smtp")
async def salvar_smtp(
    request: Request,
    servidor: str = Form(...),
    porta: int = Form(587),
    usuario: str = Form(...),
    senha: str = Form(""),
    remetente_email: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    """
    Nomes de campo aqui seguem o form de smtp.html (servidor/porta/usuario/
    remetente_email), diferente dos nomes internos do service
    (smtp_host/smtp_port/smtp_usuario/email_remetente) — mapeamento feito
    na chamada abaixo. Se um dia os dois forem unificados, dá pra remover
    esse mapeamento.
    """
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    try:
        await smtp_config_service.salvar_config(
            db=db,
            smtp_host=servidor,
            smtp_port=porta,
            smtp_usuario=usuario,
            senha=senha,
            email_remetente=remetente_email,
            usuario_id=ctx.usuario_id,
        )
    except ValueError:
        return RedirectResponse("/configuracoes/smtp?erro=senha_obrigatoria", status_code=303)

    return RedirectResponse("/configuracoes/smtp?sucesso=smtp_salvo", status_code=303)


@router.post("/smtp/desativar")
async def desativar_smtp(request: Request, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    await smtp_config_service.desativar_config(db)
    return RedirectResponse("/configuracoes/smtp?sucesso=smtp_desativado", status_code=303)


@router.post("/smtp/testar")
async def testar_smtp(
    request: Request,
    email_teste: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    try:
        await email_service.enviar_email_teste(db, email_teste)
        return RedirectResponse("/configuracoes/smtp?sucesso=smtp_testado", status_code=303)
    except email_service.SmtpNaoConfiguradoError:
        return RedirectResponse("/configuracoes/smtp?erro=smtp_nao_configurado", status_code=303)
    except Exception:
        # smtp.html só trata erro == "smtp_teste_falha" (sem detalhe da exceção
        # no template) — diferente do configuracoes.html antigo que embutia
        # a mensagem crua no query param. Mantido simples pra bater com o template atual.
        return RedirectResponse("/configuracoes/smtp?erro=smtp_teste_falha", status_code=303)


# ---------------------------------------------------------------------------
# Adaptação model → shape esperado por smtp.html
# ---------------------------------------------------------------------------

def _adaptar_para_template(config) -> dict | None:
    """
    smtp.html foi escrito esperando 'smtp_config.servidor/porta/usuario/
    remetente_email/ativo' — nomes diferentes das colunas reais do model
    ConfiguracaoSmtp (smtp_host/smtp_port/smtp_usuario/email_remetente).
    Em vez de reescrever o template ou o model, adaptamos aqui no router.
    """
    if config is None:
        return None
    return {
        "servidor": config.smtp_host,
        "porta": config.smtp_port,
        "usuario": config.smtp_usuario,
        "remetente_email": config.email_remetente,
        "remetente_nome": "",  # não existe no model — campo decorativo do form
        "ativo": config.ativo,
    }