"""assistente_service.py — Assistente de IA (somente leitura, ferramentas fixas).
Empresa/usuário vêm da sessão (nunca do modelo); cada ferramenta checa permissão."""

import json
import os
from collections import Counter
from datetime import date, datetime, timedelta

import httpx
from NEXTSYNC.services import bling_client, entrega_service, permissao_service
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.db.models import OperacaoPedidoNF
from NEXTSYNC.services import token_service

MODELOS = [m.strip() for m in os.getenv(
    "GEMINI_MODELS", "gemini-2.5-flash,gemini-2.5-flash-lite,gemini-2.0-flash").split(",") if m.strip()]
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
MAX_RODADAS = 5
MAX_LINHAS = 30

SYSTEM = (
    "Você é o assistente da plataforma NextSYNC (Bling). Responda em português, curto e direto. "
    "Use SOMENTE as ferramentas para obter dados. Se a ferramenta não trouxer o dado, "
    "ou a permissão for negada, diga que não sabe/não tem acesso. Nunca invente números. "
    f"Hoje é {date.today().isoformat()}."
)

FERRAMENTAS = [{"function_declarations": [
    {"name": "notas_emitidas",
     "description": "Conta NFs emitidas com sucesso e com erro num período.",
     "parameters": {"type": "OBJECT", "properties": {
         "data_inicial": {"type": "STRING", "description": "YYYY-MM-DD"},
         "data_final": {"type": "STRING", "description": "YYYY-MM-DD"}},
         "required": ["data_inicial", "data_final"]}},
    {"name": "pedidos_em_aberto",
     "description": "Lista pedidos em aberto há pelo menos N dias.",
     "parameters": {"type": "OBJECT", "properties": {"dias": {"type": "INTEGER"}},
                    "required": ["dias"]}},
    {"name": "entregas_atrasadas",
     "description": "Lista notas/entregas atrasadas (prazo vencido e sem entrega registrada)."},
    {"name": "vendedor_com_mais_pedidos",
     "description": "Ranking de vendedores por quantidade de pedidos."},
]}]

PERMISSAO_DA_FERRAMENTA = {
    "notas_emitidas": "nfs.visualizar",
    "pedidos_em_aberto": "nfs.visualizar",
    "entregas_atrasadas": "entregas.visualizar",
    "vendedor_com_mais_pedidos": "pedidos.visualizar_area_vendedor",
}


async def _executar(nome: str, args: dict, db: AsyncSession, ctx) -> dict:
    chave = PERMISSAO_DA_FERRAMENTA.get(nome)
    if chave is None:
        return {"erro": "Ferramenta desconhecida."}
    if not await permissao_service.usuario_tem_permissao(db, ctx.usuario_id, chave):
        return {"erro": "Usuário sem permissão para este dado."}

    if nome == "notas_emitidas":
        ini = datetime.fromisoformat(args["data_inicial"])
        fim = datetime.fromisoformat(args["data_final"]) + timedelta(days=1)
        res = await db.execute(
            select(OperacaoPedidoNF.status_operacao, func.count(OperacaoPedidoNF.id))
            .where(OperacaoPedidoNF.created_at >= ini, OperacaoPedidoNF.created_at < fim)
            .group_by(OperacaoPedidoNF.status_operacao)
        )
        c = {s: n for s, n in res.all()}
        return {"emitidas": c.get("sucesso", 0), "com_erro": c.get("erro", 0)}

    if nome == "entregas_atrasadas":
        itens, _ = await entrega_service.listar_itens(db, "atrasada")
        return {"total": len(itens), "itens": [
            {"nf": x["i"].nf_id_bling, "cliente": x["i"].cliente_nome,
             "prazo": x["i"].prazo_entrega.isoformat(), "valor": float(x["i"].valor)}
            for x in itens[:MAX_LINHAS]]}

    token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not token:
        return {"erro": "Integração com Bling inativa."}

    if nome == "pedidos_em_aberto":
        limite = date.today() - timedelta(days=int(args["dias"]))
        pedidos = await bling_client.get_pedidos_abertos(token)
        velhos = [p for p in pedidos if (p.get("data") or "9999")[:10] <= limite.isoformat()]
        return {"total": len(velhos), "pedidos": [
            {"numero": p.get("numero"), "data": p.get("data"),
             "cliente": (p.get("contato") or {}).get("nome")} for p in velhos[:MAX_LINHAS]]}

    if nome == "vendedor_com_mais_pedidos":
        pedidos = await bling_client.get_pedidos_all(token)
        nomes = {v.get("id"): (v.get("contato") or {}).get("nome")
                 for v in await bling_client.listar_todos_vendedores(token)}
        cont = Counter((p.get("vendedor") or {}).get("id") for p in pedidos)
        cont.pop(None, None)
        return {"base": f"{len(pedidos)} pedidos (até 100 mais recentes)",
                "ranking": [{"vendedor": nomes.get(i, str(i)), "pedidos": n}
                            for i, n in cont.most_common(5)]}


class _SemCota(Exception):
    """Modelo esgotado/indisponível: tenta o próximo da lista."""


async def _chamar(http: httpx.AsyncClient, modelo: str, contents: list) -> dict:
    r = await http.post(
        GEMINI_URL.format(modelo=modelo),
        headers={"x-goog-api-key": os.getenv("GEMINI_API_KEY", "")},
        json={
            "system_instruction": {"parts": [{"text": SYSTEM}]},
            "contents": contents,
            "tools": FERRAMENTAS,
            "generationConfig": {"maxOutputTokens": 800},
        },
    )
    if r.status_code in (404, 429, 500, 503):
        raise _SemCota(f"{modelo}: HTTP {r.status_code}")
    r.raise_for_status()
    return r.json()


async def _conversa(modelo: str, db, ctx, pergunta: str) -> str:
    contents = [{"role": "user", "parts": [{"text": pergunta[:1000]}]}]
    async with httpx.AsyncClient(timeout=40.0) as http:
        for _ in range(MAX_RODADAS):
            data = await _chamar(http, modelo, contents)
            cands = data.get("candidates") or []
            if not cands or "content" not in cands[0]:
                return "Sem resposta."
            content = cands[0]["content"]
            parts = content.get("parts") or []
            chamadas = [p["functionCall"] for p in parts if "functionCall" in p]

            if not chamadas:
                return "".join(p.get("text", "") for p in parts) or "Sem resposta."

            contents.append(content)  # devolve como veio (preserva assinaturas de raciocínio)
            respostas = []
            for c in chamadas:
                try:
                    out = await _executar(c["name"], c.get("args") or {}, db, ctx)
                except Exception as exc:
                    out = {"erro": f"Falha ao consultar: {str(exc)[:200]}"}
                respostas.append({"functionResponse": {
                    "name": c["name"], "response": {"result": json.loads(json.dumps(out, default=str))}}})
            contents.append({"role": "user", "parts": respostas})
    return "Não consegui concluir a consulta. Tente uma pergunta mais específica."


async def perguntar(db: AsyncSession, ctx, pergunta: str) -> str:
    if not os.getenv("GEMINI_API_KEY"):
        raise RuntimeError("GEMINI_API_KEY não configurada.")
    for modelo in MODELOS:
        try:
            return await _conversa(modelo, db, ctx, pergunta)
        except _SemCota as exc:
            print(f"⚠️ Assistente: {exc}, tentando próximo modelo.")
    return "O assistente está com o limite diário esgotado. Tente mais tarde."