from datetime import date
from typing import List

from NEXTSYNC.services import email_service, entrega_service
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.dependencies import get_db, get_tenant_context, requer_permissao
from NEXTSYNC.services import prorrogacao_service as pro

router = APIRouter()
templates = Jinja2Templates(directory="templates")
BASE = "/prorrogacoes"


@router.get("/", dependencies=[Depends(requer_permissao("prorrogacoes.visualizar"))])
async def listar(request: Request, db: AsyncSession = Depends(get_db)):
    if get_tenant_context(request) is None:
        return RedirectResponse("/auth/login")
    itens, _ = await entrega_service.listar_itens(db)
    abertos = [x for x in itens if x["situacao"] != "entregue"]
    grupos = sorted(entrega_service.agrupar_por_nf(abertos), key=lambda g: g["situacao"] != "atrasada")
    return templates.TemplateResponse(request=request, name="prorrogacoes/listar.html", context={
        "grupos": grupos, "historico": await pro.historico(db),
        "erro": request.query_params.get("erro"), "sucesso": request.query_params.get("sucesso"),
    })


@router.get("/nova", dependencies=[Depends(requer_permissao("prorrogacoes.criar"))])
async def form(nf_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    itens = await pro.itens_abertos_da_nf(db, nf_id)
    if not itens:
        return RedirectResponse(f"{BASE}/?erro=item_nao_encontrado", status_code=303)
    return templates.TemplateResponse(request=request, name="prorrogacoes/nova.html", context={
        "itens": itens, "nf_id": nf_id, "rascunho": pro.rascunho(itens),
        "hoje": date.today().isoformat(), "erro": request.query_params.get("erro"),
    })


@router.post("/nova", dependencies=[Depends(requer_permissao("prorrogacoes.criar"))])
async def enviar(request: Request, nf_id: str = Form(...), item_ids: List[int] = Form(default=[]),
                 nova_entrega: date = Form(...), mensagem: str = Form(...),
                 db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")
    try:
        await pro.registrar(db, item_ids, ctx.usuario_id, nova_entrega, mensagem)
    except email_service.SmtpNaoConfiguradoError:
        return RedirectResponse("/configuracoes/smtp?erro=smtp_nao_configurado", status_code=303)
    except ValueError as exc:
        return RedirectResponse(f"{BASE}/nova?nf_id={nf_id}&erro={exc}", status_code=303)
    except Exception:
        return RedirectResponse(f"{BASE}/nova?nf_id={nf_id}&erro=Falha ao enviar o e-mail. Nada foi alterado.", status_code=303)
    return RedirectResponse(f"{BASE}/?sucesso=prorrogacao_enviada", status_code=303)