"""
hub_service.py — Catálogo de widgets do hub e layout salvo por usuário.

Cada widget = uma funcionalidade, com a permissão que libera. O layout salvo
guarda só (id, visivel) na ordem escolhida; o catálogo é a fonte da verdade,
então widget novo aparece sozinho (no fim, visível) e widget sem permissão
nunca é devolvido, mesmo que esteja no JSON salvo.
"""

from NEXTSYNC.services import entrega_service, permissao_service, smtp_config_service
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.db.models import AtualizacaoLote, OperacaoPedidoNF, OperacaoSecuritizacao, UsuarioPreferencias
from NEXTSYNC.services import token_service

# id, título, ícone (bootstrap-icons), link, permissão exigida
WIDGETS_CATALOGO: list[dict] = [
    {"id": "bling",       "titulo": "Integração Bling",    "icone": "bi-plug",              "href": "/dashboard",        "permissao": "dashboard.visualizar"},
    {"id": "operar",      "titulo": "Operar",              "icone": "bi-cash-coin",         "href": "/securitizacao/",   "permissao": "securitizacao.visualizar"},
    {"id": "emitir_nfs",  "titulo": "Emitir NFs",          "icone": "bi-file-earmark-plus", "href": "/pedidos/",         "permissao": "nfs.emitir"},
    {"id": "entregas",    "titulo": "Entregas",            "icone": "bi-box-seam",          "href": "/entregas/",        "permissao": "entregas.visualizar"},
    {"id": "prorrogacoes", "titulo": "Prorrogações",       "icone": "bi-calendar2-plus",    "href": "/prorrogacoes/",    "permissao": "prorrogacoes.visualizar"},
    {"id": "historico",   "titulo": "Histórico de NFs",    "icone": "bi-clock-history",     "href": "/nfs/historico",    "permissao": "nfs.visualizar"},
    {"id": "precos",      "titulo": "Preços em massa",     "icone": "bi-tags",              "href": "/produtos/",        "permissao": "produtos.visualizar"},
    {"id": "remanejar",   "titulo": "Remanejar categoria", "icone": "bi-arrow-left-right",  "href": "/produtos/remanejar", "permissao": "produtos.atualizar"},
    {"id": "novo_pedido", "titulo": "Novo pedido",         "icone": "bi-cart-plus",         "href": "/pedido/novo",      "permissao": "pedidos.criar"},
    {"id": "vendedor",    "titulo": "Área do Vendedor",    "icone": "bi-person-badge",      "href": "/area-vendedor/",   "permissao": "pedidos.visualizar_area_vendedor"},
    {"id": "expedicao",   "titulo": "Expedição",           "icone": "bi-truck",             "href": "/expedicao/",       "permissao": "expedicao.visualizar"},
    {"id": "config",      "titulo": "Configurações",       "icone": "bi-gear",              "href": "/configuracoes",    "permissao": "configuracoes.gerenciar"},
]


def _catalogo_permitido(permissoes: set[str]) -> list[dict]:
    return [w for w in WIDGETS_CATALOGO if w["permissao"] in permissoes]


async def _obter_preferencias(db: AsyncSession, usuario_id: int) -> UsuarioPreferencias | None:
    result = await db.execute(
        select(UsuarioPreferencias).where(UsuarioPreferencias.usuario_id == usuario_id)
    )
    return result.scalar_one_or_none()


async def obter_layout(db: AsyncSession, usuario_id: int) -> dict:
    """Layout final: widgets permitidos, na ordem salva, + widgets novos no fim."""
    permissoes = await permissao_service.listar_permissoes_do_usuario(db, usuario_id)
    permitidos = {w["id"]: w for w in _catalogo_permitido(permissoes)}

    prefs = await _obter_preferencias(db, usuario_id)
    salvo = (prefs.hub_widgets if prefs and prefs.hub_widgets else [])

    widgets: list[dict] = []
    vistos: set[str] = set()

    for item in salvo:
        wid = item.get("id")
        if wid in permitidos and wid not in vistos:
            widgets.append({**permitidos[wid], "visivel": bool(item.get("visivel", True))})
            vistos.add(wid)

    for wid, w in permitidos.items():
        if wid not in vistos:
            widgets.append({**w, "visivel": True})

    return {
        "navbar_visivel": prefs.navbar_visivel if prefs else True,
        "widgets": widgets,
    }


async def salvar_layout(
    db: AsyncSession,
    usuario_id: int,
    navbar_visivel: bool,
    widgets: list[dict],
) -> dict:
    """
    Valida os ids contra o que o usuário PODE ver (POST direto não burla
    permissão) e persiste ordem + visibilidade. Retorna o layout resultante.
    """
    permissoes = await permissao_service.listar_permissoes_do_usuario(db, usuario_id)
    permitidos = {w["id"] for w in _catalogo_permitido(permissoes)}

    limpo: list[dict] = []
    vistos: set[str] = set()
    for item in widgets:
        wid = item.get("id")
        if wid in permitidos and wid not in vistos:
            limpo.append({"id": wid, "visivel": bool(item.get("visivel", True))})
            vistos.add(wid)

    prefs = await _obter_preferencias(db, usuario_id)
    if prefs is None:
        prefs = UsuarioPreferencias(usuario_id=usuario_id)
        db.add(prefs)

    prefs.navbar_visivel = navbar_visivel
    prefs.hub_widgets = limpo
    await db.commit()

    return await obter_layout(db, usuario_id)



# ---------------------------------------------------------------------------
# Dados dos widgets (Parte 1B) — só banco local, nunca chama a Bling API
# ---------------------------------------------------------------------------

async def dados_widget(db: AsyncSession, usuario_id: int, widget_id: str) -> dict | None:
    """
    Dados de UM widget. Retorna None se o widget não existe OU se o usuário
    não tem a permissão dele (o router responde 404 nos dois casos, para não
    revelar o que existe).
    """
    permissoes = await permissao_service.listar_permissoes_do_usuario(db, usuario_id)
    widget = next((w for w in _catalogo_permitido(permissoes) if w["id"] == widget_id), None)
    if widget is None:
        return None

    coletor = _COLETORES.get(widget_id, _coletar_estatico)
    return {"id": widget_id, **await coletor(db, usuario_id)}


def _fmt(dt) -> str:
    return dt.strftime("%d/%m %H:%M") if dt else "—"


async def _coletar_estatico(db: AsyncSession, usuario_id: int) -> dict:
    """Widgets que são só atalho (sem número para mostrar)."""
    return {"principal": None, "legenda": "", "status": "neutro", "itens": []}


async def _coletar_bling(db: AsyncSession, usuario_id: int) -> dict:
    status = await token_service.get_token_status(db, usuario_id)
    if status["ativo"]:
        return {
            "principal": "Conectado",
            "legenda": f"Token expira em {_fmt(status['expires_at'])}",
            "status": "ok",
            "itens": [],
        }
    return {"principal": "Desconectado", "legenda": "Conecte para operar", "status": "alerta", "itens": []}


async def _contar_operacoes(db: AsyncSession, usuario_id: int, status_operacao: str) -> int:
    result = await db.execute(
        select(func.count(OperacaoPedidoNF.id)).where(
            OperacaoPedidoNF.usuario_id == usuario_id,
            OperacaoPedidoNF.status_operacao == status_operacao,
        )
    )
    return result.scalar() or 0

async def _coletar_operar(db: AsyncSession, usuario_id: int) -> dict:
    total = (await db.execute(select(func.count(OperacaoSecuritizacao.id)))).scalar() or 0
    em_proc = (await db.execute(
        select(func.count(OperacaoSecuritizacao.id)).where(OperacaoSecuritizacao.status == "processando")
    )).scalar() or 0
    avisos = await entrega_service.avisos_por_operacao(db)
    atrasadas = sum(a["atrasadas"] for a in avisos.values())
    sem_canhoto = sum(a["sem_canhoto"] for a in avisos.values())

    itens = []
    if em_proc:
        itens.append(f"{em_proc} em processamento")
    if atrasadas:
        itens.append(f"{atrasadas} entrega(s) atrasada(s)")
    if sem_canhoto:
        itens.append(f"{sem_canhoto} canhoto(s) pendente(s)")

    return {
        "principal": str(total),
        "legenda": "operações registradas",
        "status": "alerta" if (atrasadas or sem_canhoto) else "ok",
        "itens": itens,
    }


async def _coletar_prorrogacoes(db: AsyncSession, usuario_id: int) -> dict:
    avisos = await entrega_service.avisos_por_operacao(db)
    atrasadas = sum(a["atrasadas"] for a in avisos.values())
    if atrasadas:
        return {"principal": str(atrasadas), "legenda": "entregas atrasadas — avaliar prorrogação",
                "status": "alerta", "itens": []}
    return {"principal": "0", "legenda": "nenhuma prorrogação necessária", "status": "ok", "itens": []}


async def _coletar_historico(db: AsyncSession, usuario_id: int) -> dict:
    result = await db.execute(
        select(OperacaoPedidoNF)
        .where(OperacaoPedidoNF.usuario_id == usuario_id)
        .order_by(OperacaoPedidoNF.created_at.desc())
        .limit(5)
    )
    ultimas = result.scalars().all()
    return {
        "principal": str(len(ultimas)),
        "legenda": "últimas operações",
        "status": "neutro",
        "itens": [
            f"{_fmt(op.created_at)} · pedido #{op.pedido_id_bling} · "
            f"{'emitida' if op.status_operacao == 'sucesso' else 'erro'}"
            for op in ultimas
        ],
    }


async def _coletar_precos(db: AsyncSession, usuario_id: int) -> dict:
    base = (AtualizacaoLote.usuario_id == usuario_id, AtualizacaoLote.tipo_operacao == "preco")
    total = (await db.execute(select(func.count(AtualizacaoLote.id)).where(*base))).scalar() or 0
    ultima = (await db.execute(select(func.max(AtualizacaoLote.created_at)).where(*base))).scalar()
    return {
        "principal": str(total),
        "legenda": "atualizações de preço",
        "status": "neutro",
        "itens": [f"Última: {_fmt(ultima)}"] if ultima else [],
    }


async def _coletar_config(db: AsyncSession, usuario_id: int) -> dict:
    if await smtp_config_service.tem_config_ativa(db):
        return {"principal": "SMTP ok", "legenda": "envio de e-mail configurado", "status": "ok", "itens": []}
    return {"principal": "SMTP pendente", "legenda": "configure antes de emitir NFs", "status": "alerta", "itens": []}


async def _coletar_entregas(db: AsyncSession, usuario_id: int) -> dict:
    _, cont = await entrega_service.listar_itens(db)
    itens = [f"{cont['atrasada']} atrasada(s)"] if cont["atrasada"] else []
    return {
        "principal": str(cont["pendente"] + cont["atrasada"]),
        "legenda": "entregas em aberto",
        "status": "alerta" if cont["atrasada"] else "ok",
        "itens": itens,
    }


_COLETORES = {
    "entregas": _coletar_entregas,
    "bling": _coletar_bling,
    "operar": _coletar_operar,
    "prorrogacoes": _coletar_prorrogacoes,
    "historico": _coletar_historico,
    "precos": _coletar_precos,
    "config": _coletar_config,
}