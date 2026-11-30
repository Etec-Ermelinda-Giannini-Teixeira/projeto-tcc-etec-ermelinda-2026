from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.dependencies import get_db, get_tenant_context, requer_permissao
from NEXTSYNC.services import assistente_service

router = APIRouter(dependencies=[Depends(requer_permissao("assistente.visualizar"))])
templates = Jinja2Templates(directory="templates")


@router.get("/", response_class=HTMLResponse)
async def tela(request: Request):
    if get_tenant_context(request) is None:
        return RedirectResponse("/auth/login")
    return templates.TemplateResponse(request=request, name="assistente/index.html")


@router.post("/perguntar")
async def perguntar(request: Request, dados: dict = Body(...), db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return JSONResponse({"erro": "Sessão expirada."}, status_code=401)
    pergunta = (dados.get("pergunta") or "").strip()
    if not pergunta:
        return JSONResponse({"erro": "Digite uma pergunta."}, status_code=422)
    try:
        resposta = await assistente_service.perguntar(db, ctx, pergunta)
    except Exception as exc:
        print(f"❌ Assistente: {exc}")
        return JSONResponse({"erro": "Assistente indisponível no momento."}, status_code=502)
    return JSONResponse({"resposta": resposta})