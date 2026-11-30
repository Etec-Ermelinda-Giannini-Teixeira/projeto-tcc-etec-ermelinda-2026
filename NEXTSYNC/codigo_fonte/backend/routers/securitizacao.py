from datetime import date
from typing import List

from NEXTSYNC.services import bling_client, entrega_service, paginacao, securitizacao_service as sec
from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request
from NEXTSYNC.services import smtp_config_service
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.dependencies import get_db, get_tenant_context, requer_permissao
from NEXTSYNC.services import token_service

router = APIRouter()
templates = Jinja2Templates(directory="templates")
BASE = "/securitizacao"

@router.get("/", dependencies=[Depends(requer_permissao("securitizacao.visualizar"))])
async def listar(request: Request, q: str = "", status: str = "", pagina: int = 1,
                 db: AsyncSession = Depends(get_db)):
    """Página de Operações — entrada do menu 'Operar'."""
    if get_tenant_context(request) is None:
        return RedirectResponse("/auth/login")

    operacoes = await sec.listar_operacoes(db)
    avisos = await entrega_service.avisos_por_operacao(db)
    resumo = {
        "processando": sum(1 for o in operacoes if o.status == "processando"),
        "atrasadas": sum(a["atrasadas"] for a in avisos.values()),
        "sem_canhoto": sum(a["sem_canhoto"] for a in avisos.values()),
    }
    filtradas = [o for o in operacoes
                 if (not status or o.status == status)
                 and paginacao.contem(q, o.id, o.securitizadora.nome)]
    pag = paginacao.paginar(filtradas, pagina)
    return templates.TemplateResponse(request=request, name="securitizacao/listar.html", context={
        "operacoes": pag["itens"], "avisos": avisos, "resumo": resumo,
        "pag": pag, "q": q, "status": status, "qs": paginacao.montar_qs(q=q.strip(), status=status),
        "opcoes_status": [("processando", "Processando"), ("concluida", "Concluídas"),
                          ("parcial", "Parciais"), ("erro", "Com erro")],
        "erro": request.query_params.get("erro"),
        "sucesso": request.query_params.get("sucesso"),
    })


# Declarada ANTES de "/{op_id}" (senão o FastAPI tenta converter "securitizadoras" para int)
@router.get("/securitizadoras", dependencies=[Depends(requer_permissao("securitizacao.visualizar"))])
async def pagina_securitizadoras(request: Request, db: AsyncSession = Depends(get_db)):
    if get_tenant_context(request) is None:
        return RedirectResponse("/auth/login")
    return templates.TemplateResponse(request=request, name="securitizacao/securitizadoras.html", context={
        "securitizadoras": await sec.listar_securitizadoras(db),
        "erro": request.query_params.get("erro"),
        "sucesso": request.query_params.get("sucesso"),
    })


@router.post("/criar", dependencies=[Depends(requer_permissao("securitizacao.criar"))])
async def criar(nome: str = Form(...), email: str = Form(...), taxa_padrao: float = Form(...),
                db: AsyncSession = Depends(get_db)):
    if not nome.strip() or taxa_padrao < 0:
        return RedirectResponse(f"{BASE}/securitizadoras?erro=dados_invalidos", status_code=303)
    await sec.criar_securitizadora(db, nome, email, taxa_padrao)
    return RedirectResponse(f"{BASE}/securitizadoras?sucesso=criada", status_code=303)


@router.post("/{sec_id}/excluir", dependencies=[Depends(requer_permissao("securitizacao.criar"))])
async def excluir(sec_id: int, db: AsyncSession = Depends(get_db)):
    await sec.desativar_securitizadora(db, sec_id)
    return RedirectResponse(f"{BASE}/securitizadoras?sucesso=removida", status_code=303)


@router.get("/nova", dependencies=[Depends(requer_permissao("securitizacao.criar"))])
async def nova(request: Request, q: str = "", pagina: int = 1,
               db: AsyncSession = Depends(get_db)):
    """Seleciona pedidos em aberto com busca e paginação."""
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not token:
        return RedirectResponse("/dashboard?erro=sem_integracao")

    pedidos = await bling_client.get_pedidos_abertos(token)
    q_limpa = (q or "").strip()

    filtrados = []
    for pedido in pedidos:
        contato = pedido.get("contato") or {}
        nome_cliente = contato.get("nome") or ""
        if paginacao.contem(
            q_limpa,
            pedido.get("id"),
            pedido.get("numero"),
            pedido.get("data"),
            nome_cliente,
            pedido.get("total"),
            pedido.get("totalVenda"),
        ):
            filtrados.append(pedido)

    pag = paginacao.paginar(filtrados, pagina)
    return templates.TemplateResponse(request=request, name="securitizacao/nova.html", context={
        "hoje": date.today().isoformat(),
        "pedidos": pag["itens"],
        "pag": pag,
        "q": q_limpa,
        "status": "",
        "opcoes_status": [],
        "qs": paginacao.montar_qs(q=q_limpa),
        "securitizadoras": await sec.listar_securitizadoras(db),
        "erro": request.query_params.get("erro"),
    })

def _data_base(valor: str) -> date | None:
    try:
        return date.fromisoformat((valor or "").strip()[:10])
    except ValueError:
        return None


@router.post("/simular", dependencies=[Depends(requer_permissao("securitizacao.criar"))])
async def simular(request: Request, pedido_ids: List[str] = Form(default=[]),
                  securitizadora_id: int = Form(...), taxa_dia: float = Form(...),
                  data_base: str = Form(...), db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")
    if not pedido_ids:
        return RedirectResponse(f"{BASE}/nova?erro=selecione_pedidos", status_code=303)
    base = _data_base(data_base)
    if base is None:
        return RedirectResponse(f"{BASE}/nova?erro=data_base_invalida", status_code=303)
    ja = await sec.pedidos_ja_em_operacao(db, pedido_ids)
    if ja:
        return RedirectResponse(
            f"{BASE}/nova?erro=Pedidos já emitidos ou em processamento: {', '.join(ja)}", status_code=303)
    s = await sec.obter_securitizadora(db, securitizadora_id)
    if s is None:
        return RedirectResponse(f"{BASE}/nova?erro=securitizadora_invalida", status_code=303)
    token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not token:
        return RedirectResponse("/dashboard?erro=sem_integracao")

    itens, falhas = [], []
    for pid in pedido_ids:
        try:
            itens += sec.itens_do_pedido(await bling_client.get_pedido(token, pid))
        except ValueError as exc:
            falhas.append(f"Pedido {pid}: {exc}")

    resultado = sec.simular(itens, taxa_dia, base)
    return templates.TemplateResponse(request=request, name="securitizacao/simulacao.html", context={
        "r": resultado, "securitizadora": s, "taxa_dia": taxa_dia, "falhas": falhas,
        "pedido_ids": pedido_ids, "data_base": base,
    })


@router.post("/confirmar", dependencies=[Depends(requer_permissao("securitizacao.criar"))])
async def confirmar(request: Request, background_tasks: BackgroundTasks,
                    pedido_ids: List[str] = Form(default=[]),
                    securitizadora_id: int = Form(...), taxa_dia: float = Form(...),
                    data_base: str = Form(...), db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")
    if not pedido_ids:
        return RedirectResponse(f"{BASE}/nova?erro=selecione_pedidos", status_code=303)
    base = _data_base(data_base)
    if base is None:
        return RedirectResponse(f"{BASE}/nova?erro=data_base_invalida", status_code=303)
    if not await smtp_config_service.tem_config_ativa(db):
        return RedirectResponse("/configuracoes/smtp?erro=smtp_nao_configurado", status_code=303)

    # Trava contra emissão duplicada (duplo clique / pedido já faturado em outra operação)
    ja = await sec.pedidos_ja_em_operacao(db, pedido_ids)
    if ja:
        return RedirectResponse(
            f"{BASE}/nova?erro=Pedidos já emitidos ou em processamento: {', '.join(ja)}", status_code=303)

    s = await sec.obter_securitizadora(db, securitizadora_id)
    if s is None:
        return RedirectResponse(f"{BASE}/nova?erro=securitizadora_invalida", status_code=303)
    token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not token:
        return RedirectResponse("/dashboard?erro=sem_integracao")

    pedidos: dict[str, dict] = {}
    itens = []
    for pid in pedido_ids:
        try:
            ped = await bling_client.get_pedido(token, pid)
        except ValueError as exc:
            return RedirectResponse(f"{BASE}/nova?erro=Pedido {pid}: {exc}", status_code=303)
        pedidos[str(ped.get("id"))] = ped
        itens += sec.itens_do_pedido(ped)

    resultado = sec.simular(itens, taxa_dia, base)
    op_id = await sec.criar_operacao(db, ctx.usuario_id, s, taxa_dia, resultado, base)

    background_tasks.add_task(
        sec.processar_operacao, ctx.schema_name, ctx.empresa_id, ctx.usuario_id, op_id, s.email, pedidos
    )
    return RedirectResponse(f"{BASE}/?sucesso=operacao_iniciada", status_code=303)

@router.get("/{op_id}", dependencies=[Depends(requer_permissao("securitizacao.visualizar"))])
async def detalhe(op_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    if get_tenant_context(request) is None:
        return RedirectResponse("/auth/login")
    op = await sec.obter_operacao(db, op_id)
    if op is None:
        return RedirectResponse(f"{BASE}/?erro=operacao_nao_encontrada", status_code=303)
    duracao = None
    if op.inicio_em and op.fim_em:
        duracao = int((op.fim_em - op.inicio_em).total_seconds())
    return templates.TemplateResponse(request=request, name="securitizacao/detalhe.html",
                                      context={"op": op, "duracao": duracao})