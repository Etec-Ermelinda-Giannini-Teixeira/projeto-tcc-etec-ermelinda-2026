from contextlib import asynccontextmanager

from NEXTSYNC.routers import assistente, auth, configuracoes_fiscais, entregas, expedicao, hub, nfs, nfs_emissao, pedido_novo, produtos, prorrogacoes, securitizacao, setores, smtp, usuarios, vendedor
from NEXTSYNC.services import entrega_service
from fastapi import Depends, FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text as _t

from NEXTSYNC.db.database import Base, engine
from NEXTSYNC.db.models import AtualizacaoLote, BlingApp, CadastroPendente, Empresa, OperacaoPedidoNF
from NEXTSYNC.dependencies import (
    get_db,
    get_tenant_context,
    _RedirectParaConfigurarBling,
    _RedirectParaCompletarCadastroVendedor,
)
from NEXTSYNC.routers import (
    vendedor_area
)
from NEXTSYNC.services import token_service
from NEXTSYNC.dependencies import usuario_pode
from NEXTSYNC.db.permissoes_seed import sincronizar_todos_tenants
from NEXTSYNC.db.init_db import garantir_funcoes_banco


# ── Startup ──────────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):

    await garantir_funcoes_banco()

    # CORREÇÃO: CadastroPendente (schema="public") estava faltando aqui —
    # a tabela nunca era criada no banco, e o primeiro INSERT nela (feito
    # em routers/auth.py::cadastro_post, no passo 1 do cadastro) explodia
    # com "relation cadastros_pendentes does not exist" -> 500. Isso batia
    # exatamente com o sintoma "dá erro assim que clico no form de cadastro".
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda c: Base.metadata.create_all(
                c, tables=[Empresa.__table__, BlingApp.__table__, CadastroPendente.__table__]
            )
        )

    await sincronizar_todos_tenants()

    async with engine.begin() as conn:
        for (sch,) in (await conn.execute(_t("SELECT schema_name FROM public.empresas"))).all():
            try:
                async with conn.begin_nested():
                    await conn.execute(_t(
                        f'UPDATE "{sch}".operacoes_securitizacao SET status=\'erro\', fim_em=now() '
                        "WHERE status='processando'"
                    ))
            except Exception:
                pass
    yield


app = FastAPI(title="Plataforma Bling MVP — Multi-tenant", lifespan=lifespan)

app.mount("/static", StaticFiles(directory="static"), name="static")

app.include_router(auth.router,                    prefix="/auth")
app.include_router(nfs_emissao.router,              prefix="/pedidos")
app.include_router(nfs.router,                      prefix="/nfs")
app.include_router(produtos.router,                 prefix="/produtos")
app.include_router(smtp.router,                     prefix="/configuracoes")
app.include_router(usuarios.router,                 prefix="/configuracoes/usuarios")
app.include_router(setores.router,                  prefix="/configuracoes/setores")
app.include_router(configuracoes_fiscais.router,    prefix="/configuracoes/fiscais")
app.include_router(pedido_novo.router,              prefix="/pedido")
app.include_router(vendedor.router,                 prefix="/vendedor")
app.include_router(vendedor_area.router,            prefix="/area-vendedor")
app.include_router(expedicao.router, prefix="/expedicao")
app.include_router(hub.router,                      prefix="/hub")
app.include_router(securitizacao.router, prefix="/securitizacao")
app.include_router(entregas.router, prefix="/entregas")
app.include_router(prorrogacoes.router, prefix="/prorrogacoes")
app.include_router(assistente.router, prefix="/assistente")

@app.exception_handler(_RedirectParaConfigurarBling)
async def _handler_redirect_configurar_bling(request: Request, exc: _RedirectParaConfigurarBling):
    return RedirectResponse("/auth/bling/configurar")


@app.exception_handler(_RedirectParaCompletarCadastroVendedor)
async def _handler_redirect_completar_cadastro(request: Request, exc: _RedirectParaCompletarCadastroVendedor):
    return RedirectResponse("/vendedor/completar-cadastro")


templates = Jinja2Templates(directory="templates")


# ── Rota raiz → redireciona para login ────────────────────────────────────────
@app.get("/")
async def home():
    return RedirectResponse("/auth/login")


# ── Dashboard ─────────────────────────────────────────────────────────────────
@app.get("/dashboard")
async def dashboard(request: Request, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    token_status = await token_service.get_token_status(db, ctx.usuario_id)

    result_nfs = await db.execute(
        select(func.count(OperacaoPedidoNF.id)).where(
            OperacaoPedidoNF.usuario_id == ctx.usuario_id,
            OperacaoPedidoNF.status_operacao == "sucesso",
        )
    )
    total_nfs = result_nfs.scalar() or 0

    result_precos = await db.execute(
        select(func.count(AtualizacaoLote.id)).where(
            AtualizacaoLote.usuario_id == ctx.usuario_id,
            AtualizacaoLote.tipo_operacao == "preco",
        )
    )
    total_precos = result_precos.scalar() or 0

    atrasadas = 0
    if await usuario_pode(request, db, "entregas.visualizar"):
        atrasadas = await entrega_service.contar_atrasadas(db)
    return templates.TemplateResponse(
        request=request,
        name="dashboard/index.html",
        context={
            "token_status": token_status,
            "total_nfs_emitidas": total_nfs,
            "total_atualizacoes": total_precos,
            "entregas_atrasadas": atrasadas,
            "erro": request.query_params.get("erro"),
        },
    )