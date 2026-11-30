from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.db.models import OperacaoPedidoNF
from NEXTSYNC.dependencies import get_db, get_tenant_context, requer_permissao
from NEXTSYNC.services import paginacao

router = APIRouter()
templates = Jinja2Templates(directory="templates")


@router.get("/historico", dependencies=[Depends(requer_permissao("nfs.visualizar"))])
async def historico_nf(request: Request, q: str = "", status: str = "", pagina: int = 1,
                       db: AsyncSession = Depends(get_db)):
    """Consulta direta no banco — não bate na Bling API. Filtros: ?q=&status=&pagina="""
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    stmt = select(OperacaoPedidoNF).where(OperacaoPedidoNF.usuario_id == ctx.usuario_id)
    if status in ("sucesso", "erro"):
        stmt = stmt.where(OperacaoPedidoNF.status_operacao == status)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(
            OperacaoPedidoNF.pedido_id_bling.ilike(like),
            OperacaoPedidoNF.numero_nf.ilike(like),
            OperacaoPedidoNF.nf_id_bling.ilike(like),
        ))
    result = await db.execute(stmt.order_by(OperacaoPedidoNF.created_at.desc()))
    todas = result.scalars().all()

    pag = paginacao.paginar(todas, pagina)
    return templates.TemplateResponse(
        request=request,
        name="nfs/historico.html",
        context={
            "operacoes": pag["itens"], "pag": pag, "q": q, "status": status,
            "qs": paginacao.montar_qs(q=q.strip(), status=status),
            "opcoes_status": [("sucesso", "Emitidas"), ("erro", "Com erro")],
            "n_ok": sum(1 for o in todas if o.status_operacao == "sucesso"),
            "n_erro": sum(1 for o in todas if o.status_operacao == "erro"),
        },
    )