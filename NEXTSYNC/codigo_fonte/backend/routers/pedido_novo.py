"""
routers/pedido_novo.py — Tela de montagem de pedido (protótipo).
Renomeado de routers/pedido.py para não colidir em leitura com nfs_emissao.py.
"""

from NEXTSYNC.services import bling_client, pedido_novo_service, token_service
from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.dependencies import get_db, get_tenant_context, requer_permissao
from NEXTSYNC.services import vendedor_service

router = APIRouter(dependencies=[Depends(requer_permissao("pedidos.criar"))])
templates = Jinja2Templates(directory="templates")

@router.get("/novo")
async def tela_novo_pedido(request: Request, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not access_token:
        return RedirectResponse("/dashboard?erro=sem_integracao")

    categorias = await bling_client.get_categorias(access_token)

    return templates.TemplateResponse(
        request=request,
        name="pedido_novo/index.html",
        context={"categorias": categorias},
    )


@router.get("/clientes/buscar")
async def buscar_clientes(request: Request, termo: str = "", db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return JSONResponse({"erro": "Sessão expirada."}, status_code=401)

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not access_token:
        return JSONResponse({"erro": "Integração com Bling inativa."}, status_code=409)

    try:
        clientes = await pedido_novo_service.buscar_clientes(access_token, termo)
    except ValueError as exc:
        return JSONResponse({"erro": str(exc)}, status_code=502)

    return JSONResponse({"clientes": clientes})


@router.get("/produtos")
async def listar_produtos(
    request: Request,
    categoria_id: str,
    pagina: int = 1,
    db: AsyncSession = Depends(get_db),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return JSONResponse({"erro": "Sessão expirada."}, status_code=401)

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not access_token:
        return JSONResponse({"erro": "Integração com Bling inativa."}, status_code=409)

    try:
        resultado = await pedido_novo_service.listar_produtos_paginado(access_token, categoria_id, pagina)
    except ValueError as exc:
        return JSONResponse({"erro": str(exc)}, status_code=502)

    return JSONResponse(resultado)


@router.get("/produtos/buscar")
async def buscar_produtos(
    request: Request,
    termo: str = "",
    pagina: int = 1,
    db: AsyncSession = Depends(get_db),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return JSONResponse({"erro": "Sessão expirada."}, status_code=401)

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not access_token:
        return JSONResponse({"erro": "Integração com Bling inativa."}, status_code=409)

    try:
        resultado = await pedido_novo_service.buscar_produtos_paginado(access_token, termo, pagina)
    except ValueError as exc:
        return JSONResponse({"erro": str(exc)}, status_code=502)

    return JSONResponse(resultado)

@router.post("/criar")
async def criar_pedido(request: Request, dados: dict = Body(...), db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return JSONResponse({"erro": "Sessão expirada."}, status_code=401)

    cliente = dados.get("cliente") or {}
    itens = dados.get("itens") or []
    if not cliente.get("id") or not itens:
        return JSONResponse({"erro": "Informe cliente e ao menos um item."}, status_code=422)

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not access_token:
        return JSONResponse({"erro": "Integração com Bling inativa."}, status_code=409)

    vinculo = await vendedor_service.obter_vinculo(db, ctx.usuario_id)
    payload = pedido_novo_service.montar_payload_pedido(
        cliente["id"], itens, vinculo.id_vendedor_bling if vinculo else None
    )

    try:
        criado = await bling_client.criar_pedido(access_token, payload)
    except ValueError as exc:
        print(f"❌ criar_pedido falhou: {exc}\nPAYLOAD: {payload}")
        return JSONResponse({"erro": str(exc)}, status_code=502)

    return JSONResponse({"id": criado.get("id")})