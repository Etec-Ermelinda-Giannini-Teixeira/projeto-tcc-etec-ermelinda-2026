"""
pedido_novo_service.py — Orquestra a tela de criação de "pedido" (protótipo).
(Renomeado de pedido_service.py — nome antigo colidia conceitualmente com o
domínio de nf_service.py / OperacaoPedidoNF, que é sobre pedidos JÁ existentes
vindos do Bling, não sobre montar um pedido novo do zero.)

CORREÇÃO DE ARQUITETURA (v2):
  A API v3 do Bling NÃO retorna um campo 'variacoes' embutido no produto
  pai, nem 'midia'/'imageURL' aninhado. A doc real do endpoint mostra:
    - cada variação é um ITEM PRÓPRIO na listagem, com "idProdutoPai"
      apontando pro pai (pais têm idProdutoPai nulo/ausente).
    - a foto vem direto no campo "imagemURL" de cada item (sem chamada extra).

  Por isso o agrupamento agora é feito aqui, em Python, a partir da lista
  crua de /produtos. E como pai e filhos podem cair em PÁGINAS DIFERENTES
  da paginação nativa da Bling, buscamos a categoria INTEIRA internamente
  (em blocos de 100, o limite da API) antes de agrupar — senão um produto
  poderia aparecer "quebrado" se o filho estivesse na página 2 e o pai na 1.

  A paginação exposta pro frontend (10 em 10, com seta de próxima página)
  acontece DEPOIS do agrupamento completo, fatiando a lista já correta.
"""

from NEXTSYNC.services import bling_client

import asyncio

_TAMANHO_PAGINA_FRONTEND = 10
_LIMITE_BLING_POR_CHAMADA = 100  # máximo aceito pela API por página


# ---------------------------------------------------------------------------
# 1. Busca de cliente (sem mudança de lógica, só documentado aqui de novo)
# ---------------------------------------------------------------------------

async def buscar_clientes(access_token: str, termo: str) -> list[dict]:
    if not termo or len(termo.strip()) < 2:
        return []

    contatos = await bling_client.buscar_contatos(access_token, termo)

    return [
        {
            "id": c.get("id"),
            "nome": c.get("nome") or "—",
            "documento": c.get("numeroDocumento") or "",
        }
        for c in contatos
    ]


# ---------------------------------------------------------------------------
# 2. Produtos — busca completa da categoria + agrupamento + paginação
# ---------------------------------------------------------------------------

def _extrair_tamanho(codigo_pai: str, codigo_variacao: str) -> str:
    """'ED03263D' + 'ED03263DP' -> 'P'. Fallback pro próprio código se não bater."""
    codigo_pai = (codigo_pai or "").strip().upper()
    codigo_variacao = (codigo_variacao or "").strip().upper()

    if codigo_pai and codigo_variacao.startswith(codigo_pai):
        sufixo = codigo_variacao[len(codigo_pai):].strip()
        return sufixo or "ÚNICO"

    return codigo_variacao or "ÚNICO"


async def _buscar_todos_produtos_categoria(access_token: str, categoria_id: str) -> list[dict]:
    """
    Percorre TODAS as páginas da Bling para a categoria (limite=100 por
    chamada) até vir uma página incompleta — sinal de que acabou.
    Necessário para o agrupamento pai/filho não quebrar por causa da
    paginação nativa da Bling (ver docstring do módulo).
    """
    todos: list[dict] = []
    pagina = 1

    while True:
        lote = await bling_client.get_produtos(
            access_token, categoria_id, pagina=pagina, limite=_LIMITE_BLING_POR_CHAMADA
        )
        todos.extend(lote)

        if len(lote) < _LIMITE_BLING_POR_CHAMADA:
            break  # página incompleta = última página
        pagina += 1

    return todos


def _agrupar_produtos(produtos_raw: list[dict]) -> list[dict]:
    """
    Separa pais (idProdutoPai vazio) de filhos (idProdutoPai preenchido) e
    monta a estrutura final pronta pro card: um item por PAI, com suas
    variações (tamanhos) dentro. Produtos sem nenhum filho viram uma
    variação única "ÚNICO", usando os próprios dados do pai.
    """
    pais: dict[int, dict] = {}
    filhos_por_pai: dict[int, list[dict]] = {}

    for produto in produtos_raw:
        id_pai_do_item = produto.get("idProdutoPai")

        if not id_pai_do_item:
            # Item sem idProdutoPai = é ele mesmo um pai (ou produto simples)
            pais[produto["id"]] = produto
        else:
            filhos_por_pai.setdefault(id_pai_do_item, []).append(produto)

    resultado: list[dict] = []

    for pai_id, pai in pais.items():
        codigo_pai = pai.get("codigo") or ""
        filhos = filhos_por_pai.get(pai_id, [])

        if filhos:
            variacoes = [
                {
                    "id": filho.get("id"),
                    "tamanho": _extrair_tamanho(codigo_pai, filho.get("codigo") or ""),
                    "codigo": filho.get("codigo") or "",
                    "preco": float(filho.get("preco") or pai.get("preco") or 0),
                }
                for filho in filhos
            ]
        else:
            # Produto simples — sem grade de tamanho
            variacoes = [{
                "id": pai.get("id"),
                "tamanho": "ÚNICO",
                "codigo": codigo_pai,
                "preco": float(pai.get("preco") or 0),
            }]

        resultado.append({
            "id": pai_id,
            "nome": pai.get("nome") or "—",
            "codigo": codigo_pai,
            "foto": pai.get("imagemURL") or None,  # vem direto no item, sem chamada extra
            "variacoes": variacoes,
        })

    return resultado

_LIMITE_CONCORRENCIA_FOTOS = 5  # protege contra rate limit do Bling


def _extrair_foto_grande(produto_detalhe: dict) -> str | None:
    """
    O campo 'imagemURL' da LISTAGEM é sempre um thumbnail 70x70 (confirmado
    via naturalWidth no navegador) — fica borrado em qualquer card maior
    que isso. A foto em resolução real só existe no detalhe individual
    (GET /produtos/{id}), em midia.imagens.internas[].link (campo é 'link',
    não 'url'). externas[] é fallback para produtos com imagem hospedada
    fora do Bling (ex: shutterstock).
    """
    midia = produto_detalhe.get("midia") or {}
    imagens = midia.get("imagens") or {}

    internas = imagens.get("internas") or []
    if internas:
        return internas[0].get("link")

    externas = imagens.get("externas") or []
    if externas:
        return externas[0].get("link")

    return None


async def _buscar_foto_grande_com_limite(
    access_token: str, produto_id: int, semaforo: asyncio.Semaphore
) -> str | None:
    """
    Busca o detalhe SÓ para pegar a foto em resolução real. Chamado apenas
    para os produtos já filtrados pela paginação de 10 (não pra categoria
    inteira) — mantém o volume de chamadas extras baixo e previsível.
    Falha vira None (cai no imagemURL pequeno como fallback), nunca quebra
    a listagem por causa de uma foto.
    """
    async with semaforo:
        try:
            detalhe = await bling_client.get_produto_detalhe(access_token, produto_id)
            print(detalhe.get('midia')) 
            return _extrair_foto_grande(detalhe)
        except Exception:
            return None

async def listar_produtos_paginado(
    access_token: str, categoria_id: str, pagina: int = 1
) -> dict:
    """
    Retorna uma "página" de produtos JÁ AGRUPADOS, com foto em resolução
    real (busca detalhe individual só dos 10 produtos da página atual —
    ver _buscar_foto_grande_com_limite).
    """
    produtos_raw = await _buscar_todos_produtos_categoria(access_token, categoria_id)
    produtos_agrupados = _agrupar_produtos(produtos_raw)

    inicio = (pagina - 1) * _TAMANHO_PAGINA_FRONTEND
    fim = inicio + _TAMANHO_PAGINA_FRONTEND

    itens_pagina = produtos_agrupados[inicio:fim]
    tem_proxima = fim < len(produtos_agrupados)

    # Busca a foto grande só dos itens desta página (não da categoria
    # inteira) — mantém o custo de chamadas extras previsível e pequeno.
    semaforo = asyncio.Semaphore(_LIMITE_CONCORRENCIA_FOTOS)
    tarefas_foto = [
        _buscar_foto_grande_com_limite(access_token, item["id"], semaforo)
        for item in itens_pagina
    ]
    fotos_grandes = await asyncio.gather(*tarefas_foto)

    for item, foto_grande in zip(itens_pagina, fotos_grandes):
        # Se a busca do detalhe falhar ou não tiver foto interna/externa,
        # mantém o thumbnail pequeno (melhor que nada) em vez de None.
        item["foto"] = foto_grande or item["foto"]

    return {"itens": itens_pagina, "pagina": pagina, "tem_proxima": tem_proxima}

async def buscar_produtos_paginado(access_token: str, termo: str, pagina: int = 1) -> dict:
    """
    Mesmo formato de retorno de listar_produtos_paginado, mas para busca
    global por nome/código.

    IMPORTANTE: o filtro '?codigo=' da Bling não traz os filhos (variações)
    junto quando o termo bate só no PAI — diferente de '?nome=' e da
    listagem por categoria, que trazem tudo junto. Por isso, depois de
    agrupar, detectamos pais sem nenhum filho e buscamos o detalhe
    individual deles (_completar_filhos_via_detalhe) para recuperar os
    tamanhos reais, evitando que apareçam como "ÚNICO" por engano.
    """
    produtos_raw = await bling_client.buscar_produtos_por_termo(access_token, termo)

    # Primeira passada de agrupamento — detecta quem ficou "órfão"
    pais_ids_com_filho = {
        p.get("idProdutoPai") for p in produtos_raw if p.get("idProdutoPai")
    }
    pais_sem_filho_na_resposta = [
        p for p in produtos_raw
        if not p.get("idProdutoPai") and p["id"] not in pais_ids_com_filho
    ]

    if pais_sem_filho_na_resposta:
        semaforo_completar = asyncio.Semaphore(_LIMITE_CONCORRENCIA_FOTOS)

        async def _completar_com_limite(pai):
            async with semaforo_completar:
                return await _completar_filhos_via_detalhe(access_token, pai)

        listas_de_filhos = await asyncio.gather(
            *[_completar_com_limite(pai) for pai in pais_sem_filho_na_resposta]
        )
        for filhos in listas_de_filhos:
            produtos_raw.extend(filhos)

    produtos_agrupados = _agrupar_produtos(produtos_raw)

    inicio = (pagina - 1) * _TAMANHO_PAGINA_FRONTEND
    fim = inicio + _TAMANHO_PAGINA_FRONTEND

    itens_pagina = produtos_agrupados[inicio:fim]
    tem_proxima = fim < len(produtos_agrupados)

    semaforo = asyncio.Semaphore(_LIMITE_CONCORRENCIA_FOTOS)
    tarefas_foto = [
        _buscar_foto_grande_com_limite(access_token, item["id"], semaforo)
        for item in itens_pagina
    ]
    fotos_grandes = await asyncio.gather(*tarefas_foto)

    for item, foto_grande in zip(itens_pagina, fotos_grandes):
        item["foto"] = foto_grande or item["foto"]

    return {"itens": itens_pagina, "pagina": pagina, "tem_proxima": tem_proxima}

async def _completar_filhos_via_detalhe(access_token: str, produto_pai: dict) -> list[dict]:
    """
    Quando a busca por código retorna só o PAI (a Bling não traz filhos
    juntos nesse filtro, diferente da busca por nome ou da listagem por
    categoria), buscamos o detalhe do produto — que inclui 'variacoes'
    completo — para não deixar o card aparecer como "ÚNICO" quando na
    verdade existem tamanhos cadastrados.
    """
    try:
        detalhe = await bling_client.get_produto_detalhe(access_token, produto_pai["id"])
    except Exception:
        return []

    variacoes_detalhe = detalhe.get("variacoes") or []
    filhos: list[dict] = []

    for var in variacoes_detalhe:
        filhos.append({
            "id": var.get("id"),
            "idProdutoPai": produto_pai["id"],
            "codigo": var.get("codigo") or "",
            "preco": var.get("preco"),
        })

    return filhos

from datetime import date

_SITUACAO_EM_ABERTO = 6


def montar_payload_pedido(cliente_id: int, itens: list[dict], id_vendedor: str | None) -> dict:
    """Pedido novo: Em aberto, parcela única à vista (hoje)."""
    hoje = date.today().isoformat()
    itens_bling = []
    for i in itens:
        item = {
            "codigo": str(i["codigo_variacao"]),
            "descricao": f'{i.get("nome_produto") or ""} {i.get("tamanho") or ""}'.strip() or str(i["codigo_variacao"]),
            "unidade": "UN",
            "quantidade": float(i["quantidade"]),
            "valor": float(i["preco_unitario"]),
        }
        if i.get("id_variacao"):
            item["produto"] = {"id": int(i["id_variacao"])}
        itens_bling.append(item)
    total = round(sum(i["quantidade"] * i["valor"] for i in itens_bling), 2)
    payload = {
        "data": hoje,
             "contato": {"id": int(cliente_id)},
        "itens": itens_bling,
        "parcelas": [{"dataVencimento": hoje, "valor": total}],
    }
    if id_vendedor:
        payload["vendedor"] = {"id": int(id_vendedor)}
    return payload