from datetime import date

from NEXTSYNC.services import entrega_service as ent
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.dependencies import get_db, get_tenant_context, requer_permissao
from NEXTSYNC.services import paginacao

router = APIRouter()
templates = Jinja2Templates(directory="templates")
BASE = "/entregas"


@router.get("/", dependencies=[Depends(requer_permissao("entregas.visualizar"))])
async def painel(request: Request, status: str = None, q: str = "", pagina: int = 1,
                 db: AsyncSession = Depends(get_db)):
    if get_tenant_context(request) is None:
        return RedirectResponse("/auth/login")
    itens, cont = await ent.listar_itens(db, status)
    grupos = [g for g in ent.agrupar_por_nf(itens)
              if paginacao.contem(q, g["numero_nf"], g["nf_id"], g["cliente"], g["pedido"])]
    pag = paginacao.paginar(grupos, pagina)
    return templates.TemplateResponse(request=request, name="entregas/painel.html", context={
        "itens": itens, "grupos": pag["itens"], "cont": cont, "filtro": status,
        "pag": pag, "q": q, "status": status or "", "qs": paginacao.montar_qs(q=q.strip(), status=status),
        "opcoes_status": [("pendente", "Pendentes"), ("atrasada", "Atrasadas"), ("entregue", "Entregues")],
        "erro": request.query_params.get("erro"), "sucesso": request.query_params.get("sucesso"),
    })


@router.get("/{item_id}/registrar", dependencies=[Depends(requer_permissao("entregas.registrar"))])
async def form(item_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    item = await ent.obter_item(db, item_id)
    if item is None:
        return RedirectResponse(f"{BASE}/?erro=item_nao_encontrado", status_code=303)
    return templates.TemplateResponse(request=request, name="entregas/registrar.html", context={
        "item": item, "hoje": date.today().isoformat(), "erro": request.query_params.get("erro"),
    })


@router.post("/{item_id}/registrar", dependencies=[Depends(requer_permissao("entregas.registrar"))])
async def salvar(item_id: int, recebido_por: str = Form(...), meio_entrega: str = Form(...),
                 data_entrega: date = Form(...), canhoto: UploadFile = File(None),
                 db: AsyncSession = Depends(get_db)):
    dados = tipo = None
    if canhoto and canhoto.filename:
        dados, tipo = await canhoto.read(), canhoto.content_type
    try:
        await ent.registrar_entrega(db, item_id, recebido_por, meio_entrega, data_entrega, dados, tipo)
    except ValueError as exc:
        return RedirectResponse(f"{BASE}/{item_id}/registrar?erro={exc}", status_code=303)
    return RedirectResponse(f"{BASE}/?sucesso=entrega_registrada", status_code=303)


@router.get("/{item_id}/canhoto", dependencies=[Depends(requer_permissao("entregas.visualizar"))])
async def ver_canhoto(item_id: int, db: AsyncSession = Depends(get_db)):
    item = await ent.obter_item(db, item_id)
    if item is None or not item.canhoto:
        return RedirectResponse(f"{BASE}/?erro=sem_canhoto", status_code=303)
    return Response(content=item.canhoto, media_type=item.canhoto_tipo or "application/octet-stream")