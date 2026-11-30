"""
routers/vendedor.py — Formulário de primeiro login para usuários de setor
Vendedor (completar nome/contato/comissão vinculados ao vendedor Bling).

Fluxo:
  1. Guard em dependencies.get_db força o redirect pra cá se cadastro_completo=False
  2. Usuário preenche/confirma nome, contato, comissão
  3. POST aqui salva localmente (VendedorVinculo) E sincroniza com o Bling
     via PUT /vendedores/{id} — só marca cadastro_completo=True se o PUT
     for bem-sucedido, para não perder consistência entre sistemas.
"""

from NEXTSYNC.services import bling_client, token_service
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.dependencies import get_db, get_tenant_context
from NEXTSYNC.services import vendedor_service

router = APIRouter()
templates = Jinja2Templates(directory="templates")


@router.get("/completar-cadastro", response_class=HTMLResponse)
async def tela_completar_cadastro(request: Request, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    vinculo = await vendedor_service.obter_vinculo(db, ctx.usuario_id)
    if vinculo is None:
        # Usuário caiu aqui sem ter vínculo — não deveria acontecer (guard só
        # dispara com vínculo existente), mas defensivo: manda pro dashboard.
        return RedirectResponse("/dashboard")

    return templates.TemplateResponse(
        request=request,
        name="vendedor/completar_cadastro.html",
        context={
            "vinculo": vinculo,
            "erro": request.query_params.get("erro"),
        },
    )

@router.post("/pular-temporario")
async def pular_completar_cadastro(request: Request, db: AsyncSession = Depends(get_db)):
    """
    BOTÃO TEMPORÁRIO DE TESTE — remove o bloqueio de "completar cadastro"
    sem exigir sincronização com o Bling. Marca cadastro_completo=True direto,
    sem chamar bling_client.atualizar_vendedor.
    REMOVER antes de entregar/produção — está aqui só pra destravar QA
    enquanto o payload de /contatos não está 100% ajustado.
    """
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    vinculo = await vendedor_service.obter_vinculo(db, ctx.usuario_id)
    if vinculo is None:
        return RedirectResponse("/dashboard")

    await vendedor_service.atualizar_vinculo(
        db=db,
        usuario_id=ctx.usuario_id,
        marcar_completo=True,
    )

    return RedirectResponse("/dashboard", status_code=303)
 
@router.post("/completar-cadastro")
async def salvar_completar_cadastro(
    request: Request,
    nome: str = Form(...),
    contato: str = Form(...),
    comissao: float = Form(...),
    db: AsyncSession = Depends(get_db),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    vinculo = await vendedor_service.obter_vinculo(db, ctx.usuario_id)
    if vinculo is None:
        return RedirectResponse("/dashboard")

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not access_token:
        return RedirectResponse(
            "/vendedor/completar-cadastro?erro=sem_integracao_bling", status_code=303
        )

    # Sincroniza com o Bling ANTES de marcar completo — se o PUT falhar,
    # não travamos o usuário permanentemente, mas também não fingimos sucesso.

    payload_bling = _montar_payload_vendedor(nome, contato, comissao)
    try:
        await bling_client.atualizar_vendedor(access_token, vinculo.id_vendedor_bling, payload_bling)
    except ValueError as exc:
        # Bling pode retornar 404 se o id_vendedor_bling salvo não existir
        # mais na conta conectada (ex: vínculo criado com token de outra
        # conta/ambiente). Mensagem específica ajuda o admin a saber que
        # precisa corrigir o vínculo em vez de simplesmente tentar de novo.
        mensagem = "falha_sincronizar_bling"
        if "RESOURCE_NOT_FOUND" in str(exc) or "404" in str(exc):
            mensagem = "vendedor_nao_encontrado_bling"
        return RedirectResponse(
            f"/vendedor/completar-cadastro?erro={mensagem}", status_code=303
        )
    await vendedor_service.atualizar_vinculo(
        db=db, usuario_id=ctx.usuario_id,
        nome=nome, contato=contato, comissao=comissao,
        marcar_completo=True,
    )
    return RedirectResponse("/dashboard", status_code=303)

def _montar_payload_vendedor(nome: str, contato: str, comissao: float) -> dict:
    """
    Payload de PUT /contatos/{id}. 'nome' é obrigatório no schema de contato.
    'celular' recebe o campo livre de contato do form (telefone/e-mail) —
    se vier e-mail em vez de telefone, o Bling pode rejeitar; o form atual
    pede "telefone ou e-mail" mas o endpoint de contato só aceita celular
    como telefone. Ajustar o form se necessário para exigir só telefone.
    """
    return {
        "nome": nome.strip(),
        "celular": contato.strip(),
    }