"""entrega_service.py — Painel de entregas e registro de canhoto."""

from datetime import date, datetime

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm import defer

from NEXTSYNC.db.models import OperacaoItem, OperacaoSecuritizacao

MAX_CANHOTO_BYTES = 3 * 1024 * 1024  # 3 MB (guardado no Postgres)
TIPOS_CANHOTO = {"image/jpeg", "image/png", "application/pdf"}


def situacao(item: OperacaoItem, hoje: date | None = None) -> str:
    hoje = hoje or date.today()
    if item.status_entrega == "entregue":
        return "entregue"
    return "atrasada" if item.prazo_entrega < hoje else "pendente"



async def listar_itens(db: AsyncSession, filtro: str | None = None) -> tuple[list[dict], dict]:
    res = await db.execute(
        select(
            OperacaoItem,
            OperacaoItem.canhoto.isnot(None).label("tem_canhoto")
        )
        .options(defer(OperacaoItem.canhoto))
        .where(OperacaoItem.status_nf == "sucesso")
        .order_by(OperacaoItem.prazo_entrega)
    )

    hoje = date.today()
    itens, cont = [], {"entregue": 0, "pendente": 0, "atrasada": 0}

    for it, tem in res.all():
        s = situacao(it, hoje)
        cont[s] += 1

        if filtro in (None, "", s):
            itens.append({
                "i": it,
                "situacao": s,
                "tem_canhoto": tem
            })

    return itens, cont



async def contar_atrasadas(db: AsyncSession) -> int:
    _, cont = await listar_itens(db)
    return cont["atrasada"]


async def obter_item(db: AsyncSession, item_id: int) -> OperacaoItem | None:
    return (await db.execute(select(OperacaoItem).where(OperacaoItem.id == item_id))).scalar_one_or_none()


async def registrar_entrega(db, item_id: int, recebido_por: str, meio: str,
                            data_entrega: date, arquivo: bytes | None, tipo: str | None) -> None:
    item = await obter_item(db, item_id)
    if item is None:
        raise ValueError("Item não encontrado.")
    if arquivo:
        if len(arquivo) > MAX_CANHOTO_BYTES:
            raise ValueError("Canhoto maior que 3 MB.")
        if tipo not in TIPOS_CANHOTO:
            raise ValueError("Use JPG, PNG ou PDF.")
        item.canhoto, item.canhoto_tipo = arquivo, tipo
    item.status_entrega = "entregue"
    item.entregue_em = datetime.combine(data_entrega, datetime.min.time())
    item.recebido_por = recebido_por.strip()[:150]
    item.meio_entrega = meio.strip()[:100]
    await db.commit()




async def avisos_por_operacao(db: AsyncSession) -> dict[int, dict]:
    """
    Avisos agregados por operação, em UMA query (não carrega o blob do canhoto):
      atrasadas   → emitida, não entregue, prazo_entrega vencido (prorrogação necessária)
      a_entregar  → emitida e ainda não entregue
      sem_canhoto → marcada como entregue, mas sem arquivo de canhoto
    """
    hoje = date.today()
    emitida = OperacaoItem.status_nf == "sucesso"
    nao_entregue = OperacaoItem.status_entrega != "entregue"
    atrasada = and_(emitida, nao_entregue, OperacaoItem.prazo_entrega < hoje)
    a_entregar = and_(emitida, nao_entregue)
    sem_canhoto = and_(OperacaoItem.status_entrega == "entregue", OperacaoItem.canhoto.is_(None))

    res = await db.execute(
        select(
            OperacaoItem.operacao_id,
            func.count(OperacaoItem.id).filter(atrasada),
            func.count(OperacaoItem.id).filter(a_entregar),
            func.count(OperacaoItem.id).filter(sem_canhoto),
        ).group_by(OperacaoItem.operacao_id)
    )
    return {
        op_id: {"atrasadas": a, "a_entregar": e, "sem_canhoto": c}
        for op_id, a, e, c in res.all()
    }


def agrupar_por_nf(itens: list[dict]) -> list[dict]:
    """Agrupa os itens (boletos) de listar_itens por NF, mantendo a ordem."""
    grupos: dict[str, dict] = {}

    for x in itens:
        i = x["i"]
        chave = i.nf_id_bling or f"ped-{i.pedido_id_bling}"

        g = grupos.setdefault(chave, {
            "nf_id": i.nf_id_bling,
            "numero_nf": i.numero_nf,
            "cliente": i.cliente_nome,
            "pedido": i.pedido_id_bling,
            "operacao_id": i.operacao_id,
            "itens": [],
        })
        g["itens"].append(x)

    for g in grupos.values():
        sits = {x["situacao"] for x in g["itens"]}
        g["situacao"] = (
            "atrasada" if "atrasada" in sits
            else "pendente" if "pendente" in sits
            else "entregue"
        )
        g["prazo"] = min(x["i"].prazo_entrega for x in g["itens"])
        g["valor"] = sum(float(x["i"].valor) for x in g["itens"])

    return list(grupos.values())
