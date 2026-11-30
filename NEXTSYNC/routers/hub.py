"""
routers/hub.py — Layout do hub por usuário.
Parte 1A: só API JSON. A página hub.html entra na Parte 1C.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.dependencies import get_db, get_tenant_context, requer_permissao
from NEXTSYNC.services import hub_service

router = APIRouter(dependencies=[Depends(requer_permissao("dashboard.visualizar"))])
templates = Jinja2Templates(directory="templates")


@router.get("/", response_class=HTMLResponse)
async def pagina_hub(request: Request):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    return templates.TemplateResponse(request=request, name="hub/index.html", context={})


class WidgetIn(BaseModel):
    id: str
    visivel: bool = True


class LayoutIn(BaseModel):
    navbar_visivel: bool = True
    widgets: list[WidgetIn] = []


@router.get("/layout")
async def obter_layout(request: Request, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return JSONResponse({"erro": "Sessão expirada."}, status_code=401)

    return JSONResponse(await hub_service.obter_layout(db, ctx.usuario_id))


@router.post("/layout")
async def salvar_layout(request: Request, dados: LayoutIn, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return JSONResponse({"erro": "Sessão expirada."}, status_code=401)

    layout = await hub_service.salvar_layout(
        db, ctx.usuario_id, dados.navbar_visivel, [w.model_dump() for w in dados.widgets]
    )
    return JSONResponse(layout)

@router.get("/widgets/{widget_id}")
async def dados_widget(widget_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return JSONResponse({"erro": "Sessão expirada."}, status_code=401)

    dados = await hub_service.dados_widget(db, ctx.usuario_id, widget_id)
    if dados is None:
        return JSONResponse({"erro": "Widget não encontrado."}, status_code=404)

    return JSONResponse(dados)