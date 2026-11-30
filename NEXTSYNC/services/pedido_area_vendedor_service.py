"""
pedido_area_vendedor_service.py — Orquestra a Área do Vendedor: lista
pedidos da Bling, opcionalmente filtrados por vendedor, e resolve o
"vendedor logado" a partir do VendedorVinculo do usuário atual.

Regra de acesso (decidida no fluxo de permissões):
  - Todo usuário com a permissão "pedidos.visualizar_area_vendedor" acessa
    a página.
  - Se o usuário logado TEM um VendedorVinculo (cargo eh_vendedor), a
    página mostra por padrão só os pedidos DELE, sem opção de trocar.
  - Se o usuário logado NÃO é vendedor (não tem vínculo), a página mostra
    um <select> para escolher qualquer vendedor cadastrado no Bling e
    filtrar por ele — ou "Todos" para ver tudo sem filtro.
"""

from NEXTSYNC.services import bling_client
from sqlalchemy.ext.asyncio import AsyncSession

from sqlalchemy import select

from NEXTSYNC.db.models import PedidoSituacaoOperacional
from NEXTSYNC.services import vendedor_service

ETAPAS_SITUACAO = [
    "Em separação",
    "Em corte",
    "Em costura",
    "Em acabamento",
    "Pronto para expedição",
    "Expedido",
]


async def _anotar_situacao_op(db: AsyncSession, pedidos: list[dict]) -> None:
    """Adiciona 'situacao_op' (None se ainda não definida) em cada pedido."""
    ids = [str(p.get("id")) for p in pedidos]
    mapa: dict[str, str] = {}
    if ids:
        res = await db.execute(
            select(PedidoSituacaoOperacional.pedido_id_bling, PedidoSituacaoOperacional.situacao)
            .where(PedidoSituacaoOperacional.pedido_id_bling.in_(ids))
        )
        mapa = {pid: sit for pid, sit in res.all()}
    for p in pedidos:
        p["situacao_op"] = mapa.get(str(p.get("id")))


async def definir_situacao(db: AsyncSession, pedido_id: str, situacao: str, usuario_id: int) -> None:
    if situacao not in ETAPAS_SITUACAO:
        raise ValueError("Situação inválida.")
    reg = await db.get(PedidoSituacaoOperacional, pedido_id)
    if reg is None:
        db.add(PedidoSituacaoOperacional(
            pedido_id_bling=pedido_id, situacao=situacao, usuario_id=usuario_id))
    else:
        reg.situacao, reg.usuario_id = situacao, usuario_id
    await db.commit()

async def montar_contexto_pedidos(
    db: AsyncSession,
    access_token: str,
    usuario_id: int,
    id_vendedor_filtro: str | None,
) -> dict:
    situacoes = await bling_client.obter_situacoes_venda(access_token)
    vinculo_proprio = await vendedor_service.obter_vinculo(db, usuario_id)

    if vinculo_proprio is not None:
        pedidos = await bling_client.get_pedidos_all(
            access_token, id_vendedor=vinculo_proprio.id_vendedor_bling
        )
        _anotar_status(pedidos, situacoes)
        await _anotar_situacao_op(db, pedidos)
        return {
            "pedidos": pedidos,
            "eh_vendedor": True,
            "vendedor_nome": vinculo_proprio.nome,
            "vendedores_disponiveis": [],
            "id_vendedor_selecionado": vinculo_proprio.id_vendedor_bling,
        }

    vendedores_raw = await bling_client.listar_todos_vendedores(access_token)
    vendedores_disponiveis = [
         {"id": v.get("id"), "nome": (v.get("contato") or {}).get("nome") or "—"}
         for v in vendedores_raw
    ]

    pedidos = await bling_client.get_pedidos_all(
        access_token, id_vendedor=id_vendedor_filtro or None
    )
    _anotar_status(pedidos, situacoes)
    await _anotar_situacao_op(db, pedidos)

    nome_selecionado = None
    if id_vendedor_filtro:
        encontrado = next(
            (v for v in vendedores_disponiveis if str(v["id"]) == str(id_vendedor_filtro)),
            None,
        )
        nome_selecionado = encontrado["nome"] if encontrado else None

    return {
        "pedidos": pedidos,
        "eh_vendedor": False,
        "vendedor_nome": nome_selecionado,
        "vendedores_disponiveis": vendedores_disponiveis,
        "id_vendedor_selecionado": id_vendedor_filtro,
    }


def _anotar_status(pedidos: list[dict], situacoes: dict[int, str]) -> None:
    """
    Resolve situacao.id -> nome legível e adiciona a chave 'situacao_nome'
    em cada pedido, já que situacao.valor da API é um código numérico
    (não um texto pronto pra exibir).
    """
    for pedido in pedidos:
        situacao = pedido.get("situacao") or {}
        situacao_id = situacao.get("id")
        pedido["situacao_nome"] = situacoes.get(situacao_id, "—")