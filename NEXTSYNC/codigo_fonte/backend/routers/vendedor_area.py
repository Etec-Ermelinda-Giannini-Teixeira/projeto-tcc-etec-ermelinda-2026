"""
routers/vendedor_area.py — Área do Vendedor: lista de pedidos com status,
filtro por vendedor (para quem não é vendedor) e atalho para Novo Pedido.

Permissão única "pedidos.visualizar_area_vendedor" controla o acesso à
rota inteira (binário, igual ao resto do guard de permissões). A
diferenciação "vejo só os meus" vs "posso filtrar" NÃO é uma permissão
separada — é decidida em tempo de execução por
pedido_area_vendedor_service.montar_contexto_pedidos(), com base em o
usuário logado ter ou não um VendedorVinculo.
"""

from NEXTSYNC.services import pedido_area_vendedor_service
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.dependencies import get_db, get_tenant_context, requer_permissao, usuario_pode
from NEXTSYNC.services import token_service

router = APIRouter(dependencies=[Depends(requer_permissao("pedidos.visualizar_area_vendedor"))])
templates = Jinja2Templates(directory="templates")


@router.get("/", response_class=HTMLResponse)
async def area_vendedor(
    request: Request,
    id_vendedor: str = None,
    db: AsyncSession = Depends(get_db),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not access_token:
        return templates.TemplateResponse(
            request=request,
            name="vendedor/pedidos.html",
            context={
                "pedidos": [],
                "eh_vendedor": False,
                "vendedores_disponiveis": [],
                "vendedor_nome": None,
                "id_vendedor_selecionado": None,
                "erro": "Integração com Bling inativa. Conecte na dashboard.",
            },
        )

    contexto = await pedido_area_vendedor_service.montar_contexto_pedidos(
        db=db,
        access_token=access_token,
        usuario_id=ctx.usuario_id,
        id_vendedor_filtro=id_vendedor,
    )
    contexto["erro"] = None
    contexto["pode_atualizar_situacao"] = await usuario_pode(request, db, "pedidos.atualizar_situacao")
    contexto["etapas"] = pedido_area_vendedor_service.ETAPAS_SITUACAO

    return templates.TemplateResponse(
        request=request,
        name="vendedor/pedidos.html",
        context=contexto,
    )

@router.post("/situacao", dependencies=[Depends(requer_permissao("pedidos.atualizar_situacao"))])
async def atualizar_situacao(
    request: Request,
    pedido_id: str = Form(...),
    situacao: str = Form(...),
    id_vendedor: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    try:
        await pedido_area_vendedor_service.definir_situacao(db, pedido_id, situacao, ctx.usuario_id)
    except ValueError:
        pass  # etapa inválida (POST forjado): ignora e só recarrega

    destino = "/area-vendedor/" + (f"?id_vendedor={id_vendedor}" if id_vendedor else "")
    return RedirectResponse(destino, status_code=303)