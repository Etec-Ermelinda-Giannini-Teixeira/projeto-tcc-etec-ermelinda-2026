"""
routers/produtos.py — Listagem e atualização de preços em massa.

Ajustes para multi-tenant:
  - Imports de get_db e get_tenant_context vêm de dependencies.py (não mais
    de db.database + get_usuario_id).
  - AtualizacaoPreco → AtualizacaoLote: a tabela nova é genérica (tipo_operacao
    pode ser 'preco', 'produto', 'categoria', 'estoque'). Aqui sempre gravamos
    tipo_operacao="preco" e usamos detalhes_json para guardar nome/preco_anterior/
    preco_novo por item, já que a coluna antiga com colunas fixas não existe mais.

FASE 1 — guard de permissão: GET / exige produtos.visualizar,
POST /atualizar exige produtos.atualizar (mais sensível — grava preço real no Bling).
"""

from typing import List
from NEXTSYNC.services import bling_client
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.db.models import AtualizacaoLote
from NEXTSYNC.dependencies import get_db, get_tenant_context, requer_permissao
from NEXTSYNC.services import token_service

router = APIRouter()
templates = Jinja2Templates(directory="templates")


def _sem_pais(produtos: list[dict]) -> list[dict]:
    """Remove produtos pai (formato 'V' ou que têm filhos na lista). Variações e simples ficam."""
    ids_pais = {p.get("idProdutoPai") for p in produtos if p.get("idProdutoPai")}
    return [p for p in produtos if p.get("formato") != "V" and p["id"] not in ids_pais]


# ---------------------------------------------------------------------------
# GET /produtos/ — lista produtos por categoria (pré-visualização)
# ---------------------------------------------------------------------------

@router.get("/", dependencies=[Depends(requer_permissao("produtos.visualizar"))])
async def listar_produtos(
    request: Request,
    categoria_id: str = None,
    db: AsyncSession = Depends(get_db),
):
    """
    Sem categoria_id → carrega só o select de categorias (nenhuma tabela exibida).
    Com categoria_id → carrega categorias + produtos para preview antes de atualizar.
    """
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not access_token:
        return templates.TemplateResponse(
            request=request,
            name="produtos/listar.html",
            context={
                "produtos": [],
                "categorias": [],
                "erro": "Integração com Bling inativa. Conecte na dashboard.",
            },
        )

    categorias = await bling_client.get_categorias(access_token)
    produtos: list = []

    if categoria_id:
        produtos = _sem_pais(await bling_client.get_produtos(access_token, categoria_id=categoria_id))

    return templates.TemplateResponse(
        request=request,
        name="produtos/listar.html",
        context={
            "produtos": produtos,
            "categorias": categorias,
            "categoria_selecionada": categoria_id,
        },
    )


# ---------------------------------------------------------------------------
# POST /produtos/atualizar — aplica percentual em todos os produtos da categoria
# ---------------------------------------------------------------------------

@router.post("/atualizar", dependencies=[Depends(requer_permissao("produtos.atualizar"))])
async def atualizar_precos(
    request: Request,
    categoria_id: str = Form(...),
    percentual: float = Form(...),
    db: AsyncSession = Depends(get_db),
):
    """
    Para cada produto da categoria:
      1. Verifica se tem variações (campo 'variacoes' não vazio na listagem)
      2. Se SIM → busca detalhe individual para obter variações completas com preços
         e aplica o percentual no pai + em cada variação com preço próprio
      3. Se NÃO → PUT simples com novo preco
      4. Captura exceção por produto — um erro não para os demais
      5. Registra UM AtualizacaoLote com detalhes_json contendo todos os itens
         (resultados + erros) — diferente do modelo antigo que gravava uma linha
         por produto em AtualizacaoPreco.

    Commit único no final — evita registros parciais se o loop travar no meio.
    """
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not access_token:
        return RedirectResponse("/dashboard?erro=sem_integracao")

    produtos = _sem_pais(await bling_client.get_produtos(access_token, categoria_id=categoria_id))

    resultados: list[dict] = []
    erros:      list[dict] = []

    for produto in produtos:
        preco_anterior = float(produto.get("preco") or 0)
        preco_novo     = round(preco_anterior * (1 + percentual / 100), 2)

        entrada = {
            "nome":           produto.get("nome") or "—",
            "preco_anterior": preco_anterior,
            "preco_novo":     preco_novo,
        }

        try:
            tem_variacoes = bool(produto.get("variacoes"))

            if tem_variacoes:
                # A listagem retorna variacoes sem detalhe de preço.
                # O PUT exige o array completo — buscamos o detalhe individual.
                produto_completo = await bling_client.get_produto_detalhe(
                    access_token, produto["id"]
                )
                payload = _aplicar_percentual_com_variacoes(produto_completo, percentual)

                preco_anterior = float(produto_completo.get("preco") or preco_anterior)
                preco_novo     = round(preco_anterior * (1 + percentual / 100), 2)
                entrada.update({"preco_anterior": preco_anterior, "preco_novo": preco_novo})

            else:
                # round(x, 2) evita float sujo: 10.5 * 1.1 = 11.549999... → 11.55
                payload = {**produto, "preco": preco_novo}

            await bling_client.atualizar_produto(access_token, produto["id"], payload)
            resultados.append(entrada)

        except Exception as exc:
            print(f"❌ Falha ao atualizar produto '{produto.get('nome', produto['id'])}': {exc}")
            erros.append(entrada)

    # Um único registro por execução — detalhes_json guarda o relatório completo,
    # que é o padrão da nova tabela genérica AtualizacaoLote (JSONB no Postgres).
    status_lote = "sucesso" if not erros else ("parcial" if resultados else "erro")
    db.add(AtualizacaoLote(
        usuario_id=ctx.usuario_id,
        tipo_operacao="preco",
        total_itens_processados=len(produtos),
        status=status_lote,
        detalhes_json={
            "categoria_id": categoria_id,
            "percentual": percentual,
            "resultados": resultados,
            "erros": erros,
        },
    ))
    await db.commit()

    return templates.TemplateResponse(
        request=request,
        name="produtos/relatorio_preco.html",
        context={
            "resultados": resultados,
            "erros":      erros,
            "percentual": percentual,
            "total":      len(produtos),
        },
    )


# ---------------------------------------------------------------------------
# Helper — payload de produto com variações
# ---------------------------------------------------------------------------

def _aplicar_percentual_com_variacoes(produto: dict, percentual: float) -> dict:
    """
    Aplica o percentual ao produto pai e a cada variação que tem preço próprio.

    Variações com preco=0 herdam o preço do pai no Bling (campo
    'Utilizar informações do produto pai' ativado) — não alteramos o campo
    delas para não sobrescrever a herança.

    O array 'variacoes' COMPLETO é obrigatório no PUT de produtos com grade.
    """
    preco_pai      = float(produto.get("preco") or 0)
    novo_preco_pai = round(preco_pai * (1 + percentual / 100), 2)

    variacoes_originais = produto.get("variacoes") or []
    novas_variacoes: list[dict] = []

    for variacao in variacoes_originais:
        preco_var = float(variacao.get("preco") or 0)
        if preco_var > 0:
            novas_variacoes.append({
                **variacao,
                "preco": round(preco_var * (1 + percentual / 100), 2),
            })
        else:
            novas_variacoes.append(variacao)

    return {**produto, "preco": novo_preco_pai, "variacoes": novas_variacoes}

# ---------------------------------------------------------------------------
# Preços manuais (busca por nome/código + checkbox + percentual)
# ---------------------------------------------------------------------------

@router.get("/manual", dependencies=[Depends(requer_permissao("produtos.atualizar"))])
async def manual_tela(request: Request, q: str = "", db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not token:
        return RedirectResponse("/dashboard?erro=sem_integracao")

    produtos, erro = [], None
    if q.strip():
        try:
            bruto = await bling_client.buscar_produtos_por_termo(token, q)
            produtos = [p for p in bruto if not p.get("idProdutoPai")]  # só pais/simples; variações acompanham o pai
        except ValueError as exc:
            erro = str(exc)

    return templates.TemplateResponse(
        request=request, name="produtos/manual.html",
        context={"produtos": produtos, "q": q, "erro": erro},
    )


@router.post("/manual", dependencies=[Depends(requer_permissao("produtos.atualizar"))])
async def manual_executar(
    request: Request,
    percentual: float = Form(...),
    produto_ids: List[str] = Form(default=[]),
    db: AsyncSession = Depends(get_db),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")
    if not produto_ids:
        return RedirectResponse("/produtos/manual", status_code=303)

    token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not token:
        return RedirectResponse("/dashboard?erro=sem_integracao")

    resultados, erros = [], []
    for pid in produto_ids:
        entrada = {"nome": pid, "preco_anterior": 0.0, "preco_novo": 0.0}
        try:
            prod = await bling_client.get_produto_detalhe(token, pid)
            anterior = float(prod.get("preco") or 0)
            entrada = {
                "nome": prod.get("nome") or pid,
                "preco_anterior": anterior,
                "preco_novo": round(anterior * (1 + percentual / 100), 2),
            }
            payload = _aplicar_percentual_com_variacoes(prod, percentual)
            await bling_client.atualizar_produto(token, pid, payload)
            resultados.append(entrada)
        except Exception as exc:
            print(f"❌ Preço manual {pid}: {exc}")
            erros.append(entrada)

    status = "sucesso" if not erros else ("parcial" if resultados else "erro")
    db.add(AtualizacaoLote(
        usuario_id=ctx.usuario_id, tipo_operacao="preco",
        total_itens_processados=len(produto_ids), status=status,
        detalhes_json={"manual": True, "percentual": percentual,
                       "resultados": resultados, "erros": erros},
    ))
    await db.commit()

    return templates.TemplateResponse(
        request=request, name="produtos/relatorio_preco.html",
        context={"resultados": resultados, "erros": erros,
                 "percentual": percentual, "total": len(produto_ids)},
    )

@router.get("/remanejar", dependencies=[Depends(requer_permissao("produtos.atualizar"))])
async def remanejar_tela(
    request: Request, origem_id: str = None, db: AsyncSession = Depends(get_db),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not token:
        return RedirectResponse("/dashboard?erro=sem_integracao")

    categorias = await bling_client.get_categorias(token)
    produtos = []
    if origem_id:
        produtos = await bling_client.listar_produtos_pais_categoria(token, origem_id)

    return templates.TemplateResponse(
        request=request, name="produtos/remanejar.html",
        context={"categorias": categorias, "produtos": produtos, "origem_id": origem_id},
    )


@router.post("/remanejar", dependencies=[Depends(requer_permissao("produtos.atualizar"))])
async def remanejar_executar(
    request: Request,
    origem_id: str = Form(...),
    destino_id: str = Form(...),
    produto_ids: List[str] = Form(default=[]),
    db: AsyncSession = Depends(get_db),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")
    if not produto_ids or origem_id == destino_id:
        return RedirectResponse(f"/produtos/remanejar?origem_id={origem_id}", status_code=303)

    token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not token:
        return RedirectResponse("/dashboard?erro=sem_integracao")

    resultados, erros = [], []
    for pid in produto_ids:
        nome = pid
        try:
            prod = await bling_client.get_produto_detalhe(token, pid)
            nome = prod.get("nome") or pid
            payload = {**prod, "categoria": {"id": int(destino_id)}}
            await bling_client.atualizar_produto(token, pid, payload)
            resultados.append({"nome": nome, "id": pid})
        except Exception as exc:
            print(f"❌ Remanejar {pid}: {exc}")
            erros.append({"nome": nome, "id": pid, "motivo": str(exc)[:300]})

    status = "sucesso" if not erros else ("parcial" if resultados else "erro")
    db.add(AtualizacaoLote(
        usuario_id=ctx.usuario_id, tipo_operacao="categoria",
        total_itens_processados=len(produto_ids), status=status,
        detalhes_json={"origem_id": origem_id, "destino_id": destino_id,
                       "resultados": resultados, "erros": erros},
    ))
    await db.commit()

    return templates.TemplateResponse(
        request=request, name="produtos/relatorio_remanejar.html",
        context={"resultados": resultados, "erros": erros, "total": len(produto_ids)},
    )