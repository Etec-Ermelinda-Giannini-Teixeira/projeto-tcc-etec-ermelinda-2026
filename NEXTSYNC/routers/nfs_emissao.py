"""
routers/nfs_emissao.py — Listagem de pedidos abertos + emissão de NFs em massa.
(Renomeado de routers/pedidos.py na reorganização — nome antigo colidia
conceitualmente com routers/pedido_novo.py, que é a tela de montar pedido.)
"""

from typing import List

from NEXTSYNC.services import bling_client, nf_service
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.dependencies import get_db, get_tenant_context, requer_permissao
from NEXTSYNC.services import token_service

router = APIRouter()
templates = Jinja2Templates(directory="templates")


@router.get("/", dependencies=[Depends(requer_permissao("nfs.visualizar"))])
async def listar_pedidos(request: Request, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not access_token:
        return templates.TemplateResponse(
            request=request,
            name="pedidos/listar.html",
            context={
                "pedidos": [],
                "erro": "Integração com Bling inativa. Conecte na dashboard.",
            },
        )

    pedidos = await bling_client.get_pedidos_abertos(access_token)

    return templates.TemplateResponse(
        request=request,
        name="pedidos/listar.html",
        context={"pedidos": pedidos},
    )


@router.post("/emitir", dependencies=[Depends(requer_permissao("nfs.emitir"))])
async def emitir_nfs(
    request: Request,
    pedido_ids: List[str] = Form(...),
    email_destino: str = Form(...),
    data_base: str = Form(None),
    db: AsyncSession = Depends(get_db),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    relatorio = await nf_service.emitir_nfs_massa(
    db=db,
    usuario_id=ctx.usuario_id,
    empresa_id=ctx.empresa_id,
    pedido_ids=pedido_ids,
    data_base=data_base,
    email_destino=email_destino,
)

    if relatorio.get("smtp_nao_configurado"):
        return RedirectResponse("/configuracoes?erro=smtp_nao_configurado", status_code=303)

    return templates.TemplateResponse(
        request=request,
        name="pedidos/relatorio_nf.html",
        context={
            "relatorio": relatorio,
            "email_destino": email_destino,
        },
    )