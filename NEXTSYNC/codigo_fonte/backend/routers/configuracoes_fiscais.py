"""
Router de Configurações Fiscais (dados cadastrais da empresa).

CORREÇÃO: a versão anterior usava request.app.state.templates, que nunca
foi setado em main.py (nenhum app.state.templates = ... no lifespan) — isso
quebraria com AttributeError na primeira requisição a /configuracoes/fiscais.
Revertido para o mesmo padrão usado no resto do projeto: Jinja2Templates
local ao módulo.

CNPJ é somente leitura — ver dados_fiscais.html e comentário original.
Tabela Empresa fica em schema="public", por isso get_db_public_dep.
"""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.dependencies import get_db_public_dep, get_tenant_context
from NEXTSYNC.services import empresa_service

router = APIRouter()
templates = Jinja2Templates(directory="templates")


@router.get("/", response_class=HTMLResponse)
async def dados_fiscais(
    request: Request, db: AsyncSession = Depends(get_db_public_dep)
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    empresa = await empresa_service.obter_empresa(db, ctx.empresa_id)
    if empresa is None:
        return RedirectResponse("/auth/login")

    return templates.TemplateResponse(
        request=request,
        name="configuracoes/dados_fiscais.html",
        context={
            "empresa": empresa,
            "aba_ativa": "fiscais",
            "sucesso": request.query_params.get("sucesso"),
            "erro": request.query_params.get("erro"),
        },
    )


@router.post("/")
async def atualizar_dados_fiscais(
    request: Request,
    db: AsyncSession = Depends(get_db_public_dep),
    nome_empresa: str = Form(...),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    nome_empresa = nome_empresa.strip()
    if not nome_empresa:
        return RedirectResponse(
            "/configuracoes/fiscais?erro=nome_obrigatorio", status_code=303
        )

    resultado = await empresa_service.atualizar_nome_empresa(
        db, ctx.empresa_id, nome_empresa
    )
    if resultado is None:
        return RedirectResponse(
            "/configuracoes/fiscais?erro=empresa_nao_encontrada", status_code=303
        )

    return RedirectResponse(
        "/configuracoes/fiscais?sucesso=dados_atualizados", status_code=303
    )