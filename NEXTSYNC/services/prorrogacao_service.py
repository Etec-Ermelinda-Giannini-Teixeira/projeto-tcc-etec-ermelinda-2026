"""prorrogacao_service.py — Prorrogação por NF (vários boletos), rascunho, envio e histórico."""

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from NEXTSYNC.db.models import OperacaoItem, OperacaoSecuritizacao, Prorrogacao
from NEXTSYNC.services import email_service
from NEXTSYNC.services.securitizacao_service import PRAZO_ENTREGA_DIAS_ANTES_VENCIMENTO

TOKEN_ENTREGA = "{NOVA_ENTREGA}"


def _fmt_valor(v) -> str:
    return f"{float(v):.2f}".replace(".", ",")


async def obter_itens(db: AsyncSession, item_ids: list[int]) -> list[OperacaoItem]:
    res = await db.execute(
        select(OperacaoItem)
        .options(selectinload(OperacaoItem.operacao).selectinload(OperacaoSecuritizacao.securitizadora))
        .where(OperacaoItem.id.in_(item_ids))
        .order_by(OperacaoItem.vencimento, OperacaoItem.id)
    )
    return list(res.scalars().all())


async def itens_abertos_da_nf(db: AsyncSession, nf_id: str) -> list[OperacaoItem]:
    res = await db.execute(
        select(OperacaoItem)
        .options(selectinload(OperacaoItem.operacao).selectinload(OperacaoSecuritizacao.securitizadora))
        .where(OperacaoItem.nf_id_bling == nf_id, OperacaoItem.status_entrega != "entregue")
        .order_by(OperacaoItem.vencimento, OperacaoItem.id)
    )
    return list(res.scalars().all())


def rascunho(itens: list[OperacaoItem]) -> str:
    nf = itens[0].numero_nf or itens[0].nf_id_bling
    linhas = "\n".join(
        f"- Boleto {i.numero_boleto or i.id}: R$ {_fmt_valor(i.valor)} | "
        f"vencimento atual {i.vencimento.strftime('%d/%m/%Y')} | "
        f"novo vencimento {{VENC_{i.id}}} (+{{DIAS_{i.id}}} dias)"
        for i in itens
    )
    return (
        "Prezados,\n\n"
        f"Solicitamos a prorrogação dos títulos da NF {nf} ({itens[0].cliente_nome}).\n"
        f"Nova data de entrega: {TOKEN_ENTREGA}\n\n"
        f"{linhas}\n\n"
        "Atenciosamente."
    )


async def historico(db: AsyncSession) -> list[Prorrogacao]:
    res = await db.execute(select(Prorrogacao).order_by(Prorrogacao.id.desc()).limit(50))
    return list(res.scalars().all())


async def registrar(db: AsyncSession, item_ids: list[int], usuario_id: int,
                    nova_entrega: date, mensagem: str) -> None:
    ids = sorted(set(item_ids))
    if not ids:
        raise ValueError("Selecione ao menos um boleto.")
    itens = await obter_itens(db, ids)
    if len(itens) != len(ids):
        raise ValueError("Item não encontrado.")
    if len({i.nf_id_bling for i in itens}) != 1:
        raise ValueError("Os boletos precisam ser da mesma NF.")

    delta = timedelta(days=PRAZO_ENTREGA_DIAS_ANTES_VENCIMENTO)
    novo_venc = nova_entrega + delta

    corpo = mensagem.replace(TOKEN_ENTREGA, nova_entrega.strftime("%d/%m/%Y"))
    for i in itens:
        if i.status_entrega == "entregue":
            raise ValueError(f"Boleto {i.numero_boleto or i.id} já entregue.")
        if novo_venc <= i.vencimento:
            raise ValueError(
                f"Boleto {i.numero_boleto or i.id}: o novo vencimento ({novo_venc.strftime('%d/%m/%Y')}) "
                "deve ser posterior ao atual."
            )
        corpo = (corpo.replace(f"{{VENC_{i.id}}}", novo_venc.strftime("%d/%m/%Y"))
                      .replace(f"{{DIAS_{i.id}}}", str((novo_venc - i.vencimento).days)))

    destino = itens[0].operacao.securitizadora.email
    assunto = f"Solicitação de prorrogação — NF {itens[0].numero_nf or itens[0].nf_id_bling}"
    await email_service.enviar_email_texto(db, destino, assunto, corpo)  # se falhar, nada é gravado

    for i in itens:
        db.add(Prorrogacao(
            item_id=i.id, nf_id_bling=i.nf_id_bling, cliente_nome=i.cliente_nome,
            vencimento_original=i.vencimento, novo_vencimento=novo_venc,
            mensagem=corpo, enviado_para=destino, usuario_id=usuario_id,
        ))
        i.vencimento = novo_venc
        i.prazo_entrega = nova_entrega
    await db.commit()