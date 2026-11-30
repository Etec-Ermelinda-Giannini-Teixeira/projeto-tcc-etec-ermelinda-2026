"""
securitizacao_service.py — Simulação de deságio (função pura, sem Bling/DB).
Deságio simples: valor × (taxa_dia/100) × dias, dias = emissão da NF → data base (mín. 0).
"""

from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

PRAZO_ENTREGA_DIAS_ANTES_VENCIMENTO = 5
_CENT = Decimal("0.01")


def _q(v: Decimal) -> Decimal:
    return v.quantize(_CENT, rounding=ROUND_HALF_UP)

def simular(itens: list[dict], taxa_dia: Decimal | float | str, data_base: date) -> dict:
    """
    itens: [{"pedido_id", "valor", "vencimento": date, "data_emissao": date, ...}]
    Deságio do item = valor × (taxa_dia/100) × dias, dias = data_base − data_emissao.
    Todas as parcelas de um pedido compartilham a mesma data_emissao, então a soma
    equivale a valor_nf × taxa × dias. Data base anterior à emissão → dias = 0.
    Retorna {"itens": [...com dias/desagio/liquido/prazo_entrega], "bruto", "desagio", "liquido"}.
    """
    taxa = Decimal(str(taxa_dia))
    saida, bruto, desagio_total = [], Decimal("0"), Decimal("0")

    for it in itens:
        valor = Decimal(str(it["valor"]))
        dias = max(0, (data_base - it["data_emissao"]).days)
        desagio = _q(valor * taxa / Decimal(100) * dias)
        saida.append({
            **it,
            "dias": dias,
            "desagio": desagio,
            "liquido": _q(valor - desagio),
            "prazo_entrega": it["vencimento"] - timedelta(days=PRAZO_ENTREGA_DIAS_ANTES_VENCIMENTO),
        })
        bruto += valor
        desagio_total += desagio

    return {
        "itens": saida,
        "bruto": _q(bruto),
        "desagio": _q(desagio_total),
        "liquido": _q(bruto - desagio_total),
    }

# ---------------------------------------------------------------------------
# CRUD de securitizadoras + montagem de itens a partir do pedido Bling
# ---------------------------------------------------------------------------
from NEXTSYNC.services import bling_client, email_service, nf_service
from sqlalchemy import and_, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.db.models import Securitizadora


async def listar_securitizadoras(db: AsyncSession, so_ativas: bool = True) -> list[Securitizadora]:
    stmt = select(Securitizadora).order_by(Securitizadora.nome)
    if so_ativas:
        stmt = stmt.where(Securitizadora.ativo == True)
    return list((await db.execute(stmt)).scalars().all())


async def obter_securitizadora(db: AsyncSession, sec_id: int) -> Securitizadora | None:
    return (await db.execute(select(Securitizadora).where(Securitizadora.id == sec_id))).scalar_one_or_none()


async def criar_securitizadora(db: AsyncSession, nome: str, email: str, taxa_padrao: float) -> None:
    db.add(Securitizadora(nome=nome.strip(), email=email.strip().lower(), taxa_padrao=taxa_padrao))
    await db.commit()


async def desativar_securitizadora(db: AsyncSession, sec_id: int) -> None:
    sec = await obter_securitizadora(db, sec_id)
    if sec:
        sec.ativo = False
        await db.commit()


def data_emissao_nf(pedido: dict) -> date:
    """Mesma regra de nf_service._montar_payload_nf: dataSaida válida, senão hoje."""
    bruto = (pedido.get("dataSaida") or "").strip()[:10]
    if bruto and bruto != "0000-00-00":
        try:
            return date.fromisoformat(bruto)
        except ValueError:
            pass
    return date.today()


def itens_do_pedido(pedido: dict) -> list[dict]:
    """Um item por parcela. Sem parcelas: usa o total com vencimento = hoje."""
    contato = (pedido.get("contato") or {}).get("nome") or "—"
    base = {
        "pedido_id": str(pedido.get("id")), "numero": pedido.get("numero"), "cliente": contato,
        "data_emissao": data_emissao_nf(pedido),
    }
    itens = []
    for p in pedido.get("parcelas") or []:
        venc = (p.get("dataVencimento") or "")[:10]
        try:
            vd = date.fromisoformat(venc)
        except ValueError:
            continue
        itens.append({**base, "valor": float(p.get("valor") or 0), "vencimento": vd})
    if not itens:
        total = float(pedido.get("total") or pedido.get("totalProdutos") or 0)
        itens.append({**base, "valor": total, "vencimento": date.today()})
    return itens

# ---------------------------------------------------------------------------
# Confirmação: cria operação + emissão em background
# ---------------------------------------------------------------------------
import asyncio
from datetime import datetime

from sqlalchemy.orm import selectinload

from NEXTSYNC.db.database import get_db_for_tenant
from NEXTSYNC.db.models import OperacaoItem, OperacaoSecuritizacao
from NEXTSYNC.services import token_service


async def criar_operacao(
    db: AsyncSession, usuario_id: int, sec: Securitizadora, taxa_dia: float, r: dict, data_base: date
) -> int:
    op = OperacaoSecuritizacao(
        securitizadora_id=sec.id, usuario_id=usuario_id, data_operacao=data_base,
        taxa_dia=taxa_dia, valor_bruto=r["bruto"], valor_desagio=r["desagio"],
        valor_liquido=r["liquido"], status="processando", inicio_em=datetime.utcnow(),
    )
    db.add(op)
    await db.flush()
    for i in r["itens"]:
        db.add(OperacaoItem(
            operacao_id=op.id, pedido_id_bling=i["pedido_id"], cliente_nome=i["cliente"],
            valor=i["valor"], vencimento=i["vencimento"], prazo_entrega=i["prazo_entrega"],
            desagio=i["desagio"],
        ))
    await db.commit()
    return op.id


async def obter_operacao(db: AsyncSession, op_id: int) -> OperacaoSecuritizacao | None:
    res = await db.execute(
        select(OperacaoSecuritizacao)
        .options(selectinload(OperacaoSecuritizacao.itens), selectinload(OperacaoSecuritizacao.securitizadora))
        .where(OperacaoSecuritizacao.id == op_id)
    )
    return res.scalar_one_or_none()


async def processar_operacao(
    schema_name: str, empresa_id: int, usuario_id: int,
    operacao_id: int, email_destino: str, pedidos: dict[str, dict],
) -> None:
    """Roda em BackgroundTasks: abre sessão própria (a da request já fechou)."""
    async for db in get_db_for_tenant(schema_name):
        try:
            await _processar(db, empresa_id, usuario_id, operacao_id, email_destino, pedidos, schema_name)
        except Exception as exc:
            await _limpar_sessao(db, schema_name)
            op = await db.get(OperacaoSecuritizacao, operacao_id)
            if op:
                itens = (await db.execute(
                    select(OperacaoItem).where(OperacaoItem.operacao_id == operacao_id)
                )).scalars().all()
                emitidos = sum(1 for i in itens if i.status_nf == "sucesso")
                if emitidos == 0:
                    op.status = "erro"
                elif emitidos == len(itens):
                    op.status = "concluida"
                else:
                    op.status = "parcial"
                op.fim_em = datetime.utcnow()
                await db.commit()
            print(f"❌ Operação {operacao_id} falhou: {exc}")

async def _limpar_sessao(db, schema_name: str) -> None:
    """Rollback + reaplica o search_path (o rollback desfaz o SET da sessão)."""
    await db.rollback()
    await db.execute(text(f'SET search_path TO "{schema_name}", public'))


async def _emitir_um(token: str, pedido: dict, pid: str):
    """Emite 1 NF. Retorna (nf_id, numero_nf, anexos). Levanta exceção se falhar."""
    erro = nf_service._validar_pedido_basico(pedido)
    if erro:
        raise ValueError(erro)

    contato_id = (pedido.get("contato") or {}).get("id")
    contato = await bling_client.get_contato(token, int(contato_id))
    payload = nf_service._montar_payload_nf(pedido, contato, None, pid)

    nf = await bling_client.criar_nf(token, payload)
    nf_id = nf.get("id")
    if not nf_id:
        raise ValueError(f"Bling não retornou ID da NF: {nf}")

    await asyncio.sleep(8)
    await bling_client.enviar_nf(token, nf_id)

    # Número REAL da NF (nf_id é o ID interno do Bling)
    numero = None
    for _ in range(3):
        try:
            det = await bling_client.get_nfe_detalhe(token, str(nf_id))
            numero = str(det.get("numero") or "").strip() or None
        except Exception as exc:
            print(f"⚠️ Número da NF {nf_id}: {exc}")
        if numero:
            break
        await asyncio.sleep(3)

    anexos = []
    for nome, fn, ext in (("DANFE", bling_client.get_danfe, "pdf"), ("NF", bling_client.get_xml, "xml")):
        try:
            anexos.append({"nome": f"{nome}_{numero or nf_id}.{ext}", "bytes": await fn(token, str(nf_id))})
        except Exception as exc:
            print(f"⚠️ {nome} indisponível NF {nf_id}: {exc}")

    return nf_id, numero, anexos


async def _carregar_itens(db, operacao_id: int, pid: str) -> list:
    res = await db.execute(
        select(OperacaoItem)
        .where(OperacaoItem.operacao_id == operacao_id, OperacaoItem.pedido_id_bling == pid)
        .order_by(OperacaoItem.vencimento, OperacaoItem.id)
    )
    return list(res.scalars().all())


async def _processar(db, empresa_id, usuario_id, operacao_id, email_destino, pedidos, schema_name):
    token = await token_service.get_valid_access_token(db, usuario_id, empresa_id)
    anexos: list[dict] = []
    ok = falhas = 0

    for pid, pedido in pedidos.items():
        erro_msg = None
        try:
            if not token:
                raise ValueError("Integração com Bling desconectada.")
            # Teto por pedido: nunca mais fica "processando" para sempre
            nf_id, numero, novos = await asyncio.wait_for(_emitir_um(token, pedido, pid), timeout=240)
        except asyncio.TimeoutError:
            erro_msg = "Tempo esgotado ao emitir. Confira no Bling se a NF foi criada antes de refazer."
        except Exception as exc:
            erro_msg = str(exc)[:1000]

        await _limpar_sessao(db, schema_name)
        itens = await _carregar_itens(db, operacao_id, pid)

        if erro_msg:
            for it in itens:
                it.status_nf, it.erro_descricao = "erro", erro_msg
            await db.commit()
            await nf_service._salvar_operacao(db, usuario_id, pid, None, "erro", erro_msg,
                                              email_destino, operacao_id)
            falhas += 1
            continue

        for n, it in enumerate(itens, 1):
            it.nf_id_bling = str(nf_id)
            it.numero_nf = numero
            it.numero_boleto = f"{numero}-{n:02d}" if numero else None
            it.status_nf = "sucesso"
        await db.commit()
        await nf_service._salvar_operacao(db, usuario_id, pid, str(nf_id), "sucesso", None,
                                          email_destino, operacao_id, numero)
        anexos.extend(novos)
        try:
            await bling_client.atualizar_situacao_pedido(token, pid, 9)
        except Exception as exc:
            print(f"⚠️ Situação do pedido {pid}: {exc}")
        ok += 1

    if anexos:
        try:
            await email_service.enviar_email_nfs(db, email_destino, anexos)
        except Exception as exc:
            print(f"⚠️ E-mail para securitizadora falhou: {exc}")
        finally:
            await _limpar_sessao(db, schema_name)

    op = await db.get(OperacaoSecuritizacao, operacao_id)
    op.status = "erro" if ok == 0 else ("parcial" if falhas else "concluida")
    op.fim_em = datetime.utcnow()
    await db.commit()

async def listar_operacoes(db: AsyncSession) -> list[OperacaoSecuritizacao]:
    res = await db.execute(
        select(OperacaoSecuritizacao)
        .options(selectinload(OperacaoSecuritizacao.securitizadora))
        .order_by(OperacaoSecuritizacao.id.desc()).limit(50)
    )
    return list(res.scalars().all())

async def pedidos_ja_em_operacao(db: AsyncSession, pedido_ids: list[str]) -> list[str]:
    """
    Pedidos que já têm NF emitida, ou que estão pendentes numa operação ainda
    'processando'. Operação travada em 'erro' não bloqueia (o startup do main.py
    já converte processando órfãs em erro).
    """
    res = await db.execute(
        select(OperacaoItem.pedido_id_bling)
        .join(OperacaoSecuritizacao, OperacaoSecuritizacao.id == OperacaoItem.operacao_id)
        .where(
            OperacaoItem.pedido_id_bling.in_([str(p) for p in pedido_ids]),
            or_(
                OperacaoItem.status_nf == "sucesso",
                and_(OperacaoItem.status_nf == "pendente", OperacaoSecuritizacao.status == "processando"),
            ),
        )
        .distinct()
    )
    return list(res.scalars().all())