"""
bling_client.py — ÚNICO arquivo que faz chamadas HTTP à Bling API v3.
Nenhum outro service ou router deve usar httpx diretamente.

Alterações desta versão:
  - REMOVIDO: emitir_nf(access_token, pedido_id) — mandava só {"pedidoVenda": {"id": N}}
    e recebia VALIDATION_ERROR porque o Bling não preenche dados automaticamente via API.
  - ADICIONADO: criar_nf(access_token, payload) — recebe o payload completo montado
    pelo nf_service e faz POST /nfe com todos os campos obrigatórios.
  - ADICIONADO: enviar_nf(access_token, nf_id) — faz POST /nfe/{id}/enviar para
    transmitir a NF para a SEFAZ e obter a autorização.
  - Logs de payload e resposta bruta adicionados em criar_nf e enviar_nf para debug.
"""

import base64
import asyncio
import ssl
import json
import os

import httpx
from dotenv import load_dotenv

load_dotenv()

BLING_BASE_URL      = "https://api.bling.com.br/Api/v3"


# ---------------------------------------------------------------------------
# Helpers internos
# ---------------------------------------------------------------------------
def _basic_auth_header(client_id: str, client_secret: str) -> str:
    """Bling exige Basic Auth na troca/refresh de tokens: base64(client_id:client_secret)."""
    credenciais = f"{client_id}:{client_secret}"
    return f"Basic {base64.b64encode(credenciais.encode()).decode()}"


def _bearer(access_token: str) -> dict:
    return {"Authorization": f"Bearer {access_token}"}


def _extrair_erro_bling(response: httpx.Response) -> str:
    """
    Extrai mensagem de erro da resposta Bling v3 para log/exibição.
    """
    try:
        body = response.json()
        print("DEBUG — corpo bruto do erro Bling:", json.dumps(body, indent=2, ensure_ascii=False))  # remover depois
        err = body.get("error", {})

        code = err.get("type") or err.get("code") or ""
        msg  = err.get("message") or err.get("description") or ""
        fields: list = err.get("fields") or []

        partes: list[str] = []
        if msg:
            partes.append(msg)
        if fields:
            field_strs = [
                f"{f.get('name', '?')}: {f.get('msg', '?')}"
                for f in fields[:5]
            ]
            partes.append("Campos inválidos → " + " | ".join(field_strs))

        if not partes:
            errors = body.get("errors", [])
            if errors:
                partes = [e.get("message", str(e)) for e in errors[:3]]

        if not partes:
            partes = [response.text[:400]]

        prefixo = f"HTTP {response.status_code}"
        if code:
            prefixo += f" [{code}]"

        return f"{prefixo}: {' | '.join(partes)}"
    except Exception:
        return f"HTTP {response.status_code}: {response.text[:400]}"

async def _com_retry(coro_factory, tentativas: int = 3, espera_base: float = 0.6):
    """
    Executa coro_factory() com retry para falhas transitórias de rede
    (SSL bad record mac, timeout, conexão resetada) — o padrão intermitente
    relatado ("clico, falha, clico de novo, funciona") é típico de blip de
    rede/TLS, não de erro de lógica. NÃO faz retry de erros da própria Bling
    (4xx/5xx com corpo JSON) — esses já viram ValueError com mensagem clara
    e devem estourar na primeira tentativa.
    """
    ultimo_erro: Exception | None = None
    for tentativa in range(1, tentativas + 1):
        try:
            return await coro_factory()
        except (httpx.TransportError, ssl.SSLError) as exc:
            ultimo_erro = exc
            if tentativa < tentativas:
                await asyncio.sleep(espera_base * tentativa)
    raise ValueError(f"Falha de conexão com a Bling após {tentativas} tentativas: {ultimo_erro}")


# ---------------------------------------------------------------------------
# OAuth — troca de código e refresh de token
# ---------------------------------------------------------------------------
async def exchange_code_for_token(
    code: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
) -> dict:
    """
    Troca o authorization code (recebido no callback) por access_token + refresh_token.
    client_id/secret/redirect_uri vêm da tabela bling_apps do tenant (não mais
    do .env global) — cada empresa tem seu próprio app Bling.
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            response = await client.post(
                f"{BLING_BASE_URL}/oauth/token",
                headers={
                    "Authorization": _basic_auth_header(client_id, client_secret),
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                },
            )
        except httpx.ReadTimeout:
            raise ValueError("Erro de Timeout: A API do Bling demorou muito ao trocar o código OAuth.")
 
    if response.is_error:
        raise ValueError(f"Falha ao trocar código OAuth: {_extrair_erro_bling(response)}")
    return response.json()
 
 
async def refresh_access_token(refresh_token: str, client_id: str, client_secret: str) -> dict:
    """
    Obtém novo access_token usando o refresh_token — sem reautorização do usuário.
    client_id/secret agora vêm por parâmetro (tabela bling_apps do tenant),
    pois o refresh também exige Basic Auth com as credenciais do app Bling
    da empresa dona do token, não um app global único.
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            response = await client.post(
                f"{BLING_BASE_URL}/oauth/token",
                headers={
                    "Authorization": _basic_auth_header(client_id, client_secret),
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                },
            )
        except httpx.ReadTimeout:
            raise ValueError("Erro de Timeout: A API do Bling demorou muito para renovar o token.")
 
    if response.is_error:
        raise ValueError(f"Refresh token inválido ou expirado: {_extrair_erro_bling(response)}")
    return response.json()


# ---------------------------------------------------------------------------
# Pedidos de venda
# ---------------------------------------------------------------------------

async def get_pedidos_abertos(access_token: str, id_vendedor: str | None = None) -> list[dict]:
    """
    Retorna pedidos de venda prontos para faturar.

    idsSituacoes[] é o parâmetro correto da API v3 (array, não idSituacao
    singular) — 6 = "Em aberto". O nome antigo (idSituacao) não é reconhecido
    pela API e provavelmente fazia a Bling ignorar o filtro silenciosamente,
    retornando pedidos de QUALQUER situação.
    """
    params = {"idsSituacoes[]": [6], "pagina": 1, "limite": 100}
    if id_vendedor:
        params["idVendedor"] = id_vendedor

    async def _chamada():
        async with httpx.AsyncClient(timeout=30.0) as client:
            return await client.get(
                f"{BLING_BASE_URL}/pedidos/vendas",
                headers=_bearer(access_token),
                params=params,
            )

    response = await _com_retry(_chamada)

    if response.is_error:
        raise ValueError(f"Erro ao listar pedidos: {_extrair_erro_bling(response)}")
    return response.json().get("data", [])

async def get_pedidos_all(access_token: str, id_vendedor: str | None = None) -> list[dict]:
    """
    Retorna todos os pedidos de venda.

    idsSituacoes[] é o parâmetro correto da API v3 (array, não idSituacao
    singular) — 6 = "Em aberto". O nome antigo (idSituacao) não é reconhecido
    pela API e provavelmente fazia a Bling ignorar o filtro silenciosamente,
    retornando pedidos de QUALQUER situação.
    """
    params = {"idsSituacoes[]": [], "pagina": 1, "limite": 100}
    if id_vendedor:
        params["idVendedor"] = id_vendedor

    async def _chamada():
        async with httpx.AsyncClient(timeout=30.0) as client:
            return await client.get(
                f"{BLING_BASE_URL}/pedidos/vendas",
                headers=_bearer(access_token),
                params=params,
            )

    response = await _com_retry(_chamada)

    if response.is_error:
        raise ValueError(f"Erro ao listar pedidos: {_extrair_erro_bling(response)}")
    return response.json().get("data", [])


async def get_pedido(access_token: str, pedido_id: str) -> dict:
    """
    Detalha um pedido de venda.
    Retorna o objeto completo com contato, itens, parcelas e transporte.
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            response = await client.get(
                f"{BLING_BASE_URL}/pedidos/vendas/{pedido_id}",
                headers=_bearer(access_token),
            )
        except httpx.ReadTimeout:
            raise ValueError(f"Erro de Timeout: A API do Bling demorou muito ao buscar o pedido {pedido_id}.")

    if response.is_error:
        raise ValueError(f"Pedido {pedido_id} não encontrado: {_extrair_erro_bling(response)}")
    return response.json().get("data", {})


async def atualizar_pedido(access_token: str, pedido_id: str, payload: dict) -> dict:
    """
    PUT /pedidos/vendas/{id} — atualiza dados do pedido antes da emissão.
    """
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            response = await client.put(
                f"{BLING_BASE_URL}/pedidos/vendas/{pedido_id}",
                headers={**_bearer(access_token), "Content-Type": "application/json"},
                json=payload,
            )
        except httpx.ReadTimeout:
            raise ValueError(f"Erro de Timeout: A API do Bling demorou muito ao atualizar o pedido {pedido_id}.")

    if response.is_error:
        raise ValueError(f"Erro ao atualizar pedido {pedido_id}: {_extrair_erro_bling(response)}")
    try:
        return response.json().get("data", {})
    except Exception:
        return {}  # 204 No Content


# ---------------------------------------------------------------------------
# Contatos
# ---------------------------------------------------------------------------

async def get_contato(access_token: str, contato_id: int) -> dict:
    """
    Busca dados completos de um contato, incluindo endereço e IE.
    Necessário porque o objeto contato dentro do pedido é resumido.
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            response = await client.get(
                f"{BLING_BASE_URL}/contatos/{contato_id}",
                headers=_bearer(access_token),
            )
        except httpx.ReadTimeout:
            raise ValueError(f"Erro de Timeout: A API do Bling demorou muito ao buscar o contato {contato_id}.")

    if response.is_error:
        raise ValueError(f"Contato {contato_id} não encontrado: {_extrair_erro_bling(response)}")
    return response.json().get("data", {})

async def buscar_contatos(access_token: str, termo: str) -> list[dict]:
    termo_limpo = termo.strip()
    if not termo_limpo:
        return []

    params = {"pesquisa": termo_limpo, "criterio": 1, "pagina": 1, "limite": 20}

    async def _chamada():
        async with httpx.AsyncClient(timeout=15.0) as client:
            return await client.get(
                f"{BLING_BASE_URL}/contatos",
                headers=_bearer(access_token),
                params=params,
            )

    response = await _com_retry(_chamada)

    if response.is_error:
        raise ValueError(f"Erro ao buscar contatos: {_extrair_erro_bling(response)}")
    return response.json().get("data", [])

# ---------------------------------------------------------------------------
# NF-e — FLUXO CORRETO
#
# O fluxo obrigatório é:
#   1. nf_service monta o payload completo a partir dos dados do pedido + contato + produtos
#   2. criar_nf(payload) → POST /nfe → retorna id da NF (status: "Em digitação")
#   3. enviar_nf(nf_id)  → POST /nfe/{id}/enviar → transmite para SEFAZ → "Autorizada"
#
# O método emitir_nf antigo (que mandava só {"pedidoVenda": {"id": N}}) foi REMOVIDO
# porque o Bling não preenche os dados automaticamente via API v3 quando o payload
# está incompleto, gerando VALIDATION_ERROR.
# ---------------------------------------------------------------------------

async def criar_nf(access_token: str, payload: dict) -> dict:
    """
    POST /nfe — Cria (salva) a NF no Bling com payload completo.

    O payload deve conter todos os campos obrigatórios montados pelo nf_service:
    tipo, dataOperacao, contato (completo), itens, parcelas, transporte.

    Após esta chamada a NF fica em status "Em digitação" — ainda NÃO transmitida.
    Chame enviar_nf() logo em seguida para autorizar na SEFAZ.

    Retorna o objeto data da resposta com o 'id' da NF criada.
    """
    print("PAYLOAD ENVIADO PARA POST /nfe:")
    print(json.dumps(payload, indent=2, ensure_ascii=False))

    async with httpx.AsyncClient(timeout=60.0) as client:
        try:
            response = await client.post(
                f"{BLING_BASE_URL}/nfe",
                headers={**_bearer(access_token), "Content-Type": "application/json"},
                json=payload,
            )
        except httpx.ReadTimeout:
            raise ValueError("Erro de Timeout: A API do Bling demorou muito para criar a NF.")

    print("\nRESPOSTA BRUTA BLING (POST /nfe):")
    print(f"Status HTTP: {response.status_code}")
    print(response.text[:2000])

    if response.is_error:
        raise ValueError(f"Falha ao criar NF: {_extrair_erro_bling(response)}")

    return response.json().get("data", {})


async def enviar_nf(access_token: str, nf_id: int) -> dict:
    """
    POST /nfe/{idNotaFiscal}/enviar — Transmite a NF para a SEFAZ.

    Deve ser chamado APÓS criar_nf() — a NF precisa existir no Bling
    antes de ser enviada. Após o envio bem-sucedido, a NF fica "Autorizada".

    O Bling processa de forma assíncrona: a resposta pode indicar que o
    envio foi enfileirado (status 202) — neste MVP não aguardamos o callback.
    """
    print(f"\nENVIANDO NF {nf_id} PARA SEFAZ (POST /nfe/{nf_id}/enviar)...")

    async with httpx.AsyncClient(timeout=60.0) as client:
        try:
            response = await client.post(
                f"{BLING_BASE_URL}/nfe/{nf_id}/enviar",
                headers={**_bearer(access_token), "Content-Type": "application/json"},
                json={},  # body vazio — o Bling não exige campos no envio
            )
        except httpx.ReadTimeout:
            raise ValueError(f"Erro de Timeout: A API do Bling demorou muito para enviar a NF {nf_id}.")

    print(f"RESPOSTA BRUTA BLING (POST /nfe/{nf_id}/enviar):")
    print(f"Status HTTP: {response.status_code}")
    print(response.text[:2000])
    print("=" * 60)

    if response.is_error:
        raise ValueError(f"Falha ao enviar NF {nf_id} para SEFAZ: {_extrair_erro_bling(response)}")

    # 204 No Content é resposta válida para o envio
    try:
        return response.json().get("data", {})
    except Exception:
        return {}

    import base64
import gzip
import httpx

# Certifique-se de que BLING_BASE_URL e _bearer estejam definidos no seu código principal

async def get_danfe(access_token: str, nf_id: str) -> bytes:
    """
    Baixa o PDF DANFE da NF-e emitida e descompacta se necessário.
    """
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            # 1. Busca a chave de acesso
            info_response = await client.get(
                f"{BLING_BASE_URL}/nfe/{nf_id}",
                headers=_bearer(access_token),
            )
            if info_response.is_error:
                raise ValueError(f"Falha ao buscar dados da NF {nf_id}.")
            
            chave_acesso = info_response.json().get("data", {}).get("chaveAcesso")
            if not chave_acesso:
                raise ValueError(f"Chave de acesso não encontrada para a NF {nf_id}.")

            # 2. Faz o download usando a chave
            response = await client.get(
                f"{BLING_BASE_URL}/nfe/documento/{chave_acesso}",
                params={"formato": "pdf"},
                headers=_bearer(access_token),
            )
        except httpx.ReadTimeout:
            raise ValueError(f"Timeout ao baixar DANFE da NF {nf_id}.")

    if response.is_error:
        raise ValueError(f"DANFE indisponível. Status: {response.status_code}")
    
    dados_json = response.json()
    conteudo = dados_json.get("data")

    # Desempacota se o Bling tiver retornado uma lista
    if isinstance(conteudo, list) and len(conteudo) > 0:
        item = conteudo[0]
        # Se for um dicionário, busca pela chave 'conteudo' ou pega o primeiro valor
        if isinstance(item, dict):
            conteudo = item.get("conteudo") or list(item.values())[0]
        else:
            conteudo = item

    if not isinstance(conteudo, str):
        raise ValueError(f"Formato inesperado retornado pelo Bling: {str(dados_json)[:100]}")

    # Limpeza da string
    conteudo = conteudo.strip().replace("\n", "").replace("\r", "").replace(" ", "")

    # Correção do Padding do Base64
    resto = len(conteudo) % 4
    if resto > 0:
        conteudo += "=" * (4 - resto)

    # Decodifica o Base64 obtendo os bytes compactados
    dados_compactados = base64.b64decode(conteudo, altchars=b'-_')

    # CORREÇÃO CRÍTICA: Descompacta o GZIP
    try:
        return gzip.decompress(dados_compactados)
    except Exception:
        # Se por acaso não estiver compactado, retorna os bytes originais do Base64
        return dados_compactados


async def get_xml(access_token: str, nf_id: str) -> bytes:
    """
    Baixa o XML assinado da NF-e emitida e descompacta se necessário.
    """
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            # 1. Busca a chave de acesso
            info_response = await client.get(
                f"{BLING_BASE_URL}/nfe/{nf_id}",
                headers=_bearer(access_token),
            )
            if info_response.is_error:
                raise ValueError(f"Falha ao buscar dados da NF {nf_id}.")
            
            chave_acesso = info_response.json().get("data", {}).get("chaveAcesso")
            if not chave_acesso:
                raise ValueError(f"Chave de acesso não encontrada para a NF {nf_id}.")

            # 2. Faz o download usando a chave
            response = await client.get(
                f"{BLING_BASE_URL}/nfe/documento/{chave_acesso}",
                params={"formato": "xml"},
                headers=_bearer(access_token),
            )
        except httpx.ReadTimeout:
            raise ValueError(f"Timeout ao baixar XML da NF {nf_id}.")

    if response.is_error:
        raise ValueError(f"XML indisponível. Status: {response.status_code}")
    
    dados_json = response.json()
    conteudo = dados_json.get("data")

    # Desempacota se o Bling tiver retornado uma lista
    if isinstance(conteudo, list) and len(conteudo) > 0:
        item = conteudo[0]
        if isinstance(item, dict):
            conteudo = item.get("conteudo") or list(item.values())[0]
        else:
            conteudo = item

    if not isinstance(conteudo, str):
        raise ValueError(f"Formato inesperado retornado pelo Bling: {str(dados_json)[:100]}")

    # Limpeza da string
    conteudo = conteudo.strip().replace("\n", "").replace("\r", "").replace(" ", "")

    # Correção do Padding do Base64
    resto = len(conteudo) % 4
    if resto > 0:
        conteudo += "=" * (4 - resto)

    # Decodifica o Base64 obtendo os bytes compactados
    dados_compactados = base64.b64decode(conteudo, altchars=b'-_')

    # CORREÇÃO CRÍTICA: Descompacta o GZIP
    try:
        return gzip.decompress(dados_compactados)
    except Exception:
        # Se por acaso não estiver compactado, retorna os bytes originais do Base64
        return dados_compactados
    
# ---------------------------------------------------------------------------
# Vendedores
# ---------------------------------------------------------------------------

async def listar_todos_vendedores(access_token: str) -> list[dict]:
    """
    Lista vendedores cadastrados no Bling sem filtro de termo — usado para
    popular o <select> de "filtrar por vendedor" na Área do Vendedor.

    O nome do vendedor vem aninhado em contato.nome (não em v["nome"]
    direto) — mesmo padrão observado em GET /vendedores/{id} e replicado
    aqui. situacaoContato=A filtra só vendedores ativos (já é o default da
    API, mas deixamos explícito).
    """
    async def _chamada():
        async with httpx.AsyncClient(timeout=15.0) as client:
            return await client.get(
                f"{BLING_BASE_URL}/vendedores",
                headers=_bearer(access_token),
                params={"pagina": 1, "limite": 100, "situacaoContato": "A"},
            )

    response = await _com_retry(_chamada)

    if response.is_error:
        raise ValueError(f"Erro ao listar vendedores: {_extrair_erro_bling(response)}")
    return response.json().get("data", [])

async def buscar_vendedores(access_token: str, termo: str) -> list[dict]:
    """
    Busca vendedores cadastrados no Bling por nome — usado para linkar um
    Usuario local a um vendedor real na hora de criar/editar um usuário de
    setor Vendedor (ver usuario_service.py / vendedor_service.py).

    Schema de campos não documentado publicamente com certeza — extraímos
    de forma defensiva (.get) e deixamos a normalização final para
    vendedor_service.py, que decide o que salvar em VendedorVinculo.
    """
    termo_limpo = termo.strip()
    if not termo_limpo:
        return []

    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            response = await client.get(
                f"{BLING_BASE_URL}/vendedores",
                headers=_bearer(access_token),
                params={"pesquisa": termo_limpo, "pagina": 1, "limite": 20},
            )
        except httpx.ReadTimeout:
            raise ValueError("Erro de Timeout: A API do Bling demorou muito ao buscar vendedores.")

    if response.is_error:
        raise ValueError(f"Erro ao buscar vendedores: {_extrair_erro_bling(response)}")
    return response.json().get("data", [])


async def get_vendedor(access_token: str, vendedor_id: str) -> dict:
    """Detalha um vendedor específico pelo ID Bling — usado para sincronizar dados."""
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            response = await client.get(
                f"{BLING_BASE_URL}/vendedores/{vendedor_id}",
                headers=_bearer(access_token),
            )
        except httpx.ReadTimeout:
            raise ValueError(f"Erro de Timeout: A API do Bling demorou muito ao buscar o vendedor {vendedor_id}.")

    if response.is_error:
        raise ValueError(f"Vendedor {vendedor_id} não encontrado: {_extrair_erro_bling(response)}")
    return response.json().get("data", {})

async def atualizar_vendedor(access_token: str, vendedor_id: str, payload: dict) -> dict:
    """
    PUT /contatos/{id} — o Bling NÃO tem PUT /vendedores/{id}, vendedor é
    um contato com tipo específico. O id_vendedor_bling salvo em
    VendedorVinculo é, na prática, o id do contato correspondente.
    """
    async with httpx.AsyncClient(timeout=20.0) as client:
        try:
            response = await client.put(
                f"{BLING_BASE_URL}/contatos/{vendedor_id}",
                headers={**_bearer(access_token), "Content-Type": "application/json"},
                json=payload,
            )
        except httpx.ReadTimeout:
            raise ValueError(f"Erro de Timeout: A API do Bling demorou muito ao atualizar o contato {vendedor_id}.")

    if response.is_error:
        raise ValueError(f"Erro ao atualizar contato {vendedor_id}: {_extrair_erro_bling(response)}")
    try:
        return response.json().get("data", {})
    except Exception:
        return {}
    
# ---------------------------------------------------------------------------
# Produtos
# ---------------------------------------------------------------------------

async def get_categorias(access_token: str) -> list[dict]:
    """Lista categorias de produtos."""
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            response = await client.get(
                f"{BLING_BASE_URL}/categorias/produtos",
                headers=_bearer(access_token),
                params={"pagina": 1, "limite": 100},
            )
        except httpx.ReadTimeout:
            raise ValueError("Erro de Timeout: A API do Bling demorou muito ao listar categorias.")

    if response.is_error:
        raise ValueError(f"Erro ao listar categorias: {_extrair_erro_bling(response)}")
    return response.json().get("data", [])


async def get_produtos(access_token: str, categoria_id: str, pagina: int = 1, limite: int = 100) -> list[dict]:
    """
    Lista produtos filtrados por categoria. tipo=T traz pais E variações
    juntos na mesma listagem — o agrupamento (pai + filhos por idProdutoPai)
    é feito em services/pedido_service.py, não aqui.
    pagina/limite são parâmetros explícitos porque pedido_service percorre
    TODAS as páginas da categoria internamente para poder agrupar
    corretamente mesmo quando pai e filhos caem em páginas diferentes.
    """
    async def _chamada():
        async with httpx.AsyncClient(timeout=15.0) as client:
            return await client.get(
                f"{BLING_BASE_URL}/produtos",
                headers=_bearer(access_token),
                params={"idCategoria": categoria_id, "tipo": "T", "pagina": pagina, "limite": limite},
            )

    response = await _com_retry(_chamada)

    if response.is_error:
        raise ValueError(f"Erro ao listar produtos: {_extrair_erro_bling(response)}")
    return response.json().get("data", [])


async def get_produto_detalhe(access_token: str, produto_id: str | int) -> dict:
    """
    Busca dados COMPLETOS de um produto individual.
    Necessário para produtos com variações antes do PUT (listagem omite campos).
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            response = await client.get(
                f"{BLING_BASE_URL}/produtos/{produto_id}",
                headers=_bearer(access_token),
            )
        except httpx.ReadTimeout:
            raise ValueError(f"Erro de Timeout: A API demorou muito ao buscar o produto {produto_id}.")

    if response.is_error:
        raise ValueError(f"Produto {produto_id} não encontrado: {_extrair_erro_bling(response)}")
    return response.json().get("data", {})

async def buscar_produtos_por_termo(access_token: str, termo: str, pagina: int = 1, limite: int = 100) -> list[dict]:
    """
    Busca produtos por nome OU código — a Bling trata os dois como filtros
    isolados (nome faz "contém" no campo nome; codigo é filtro exato/prefixo
    no SKU), então disparamos as duas chamadas em paralelo e deduplicamos
    por id. tipo=T garante que pais e variações venham juntos, igual em
    get_produtos, pro agrupamento por idProdutoPai funcionar do mesmo jeito.
    """
    termo_limpo = termo.strip()
    if not termo_limpo:
        return []

    async def _por_nome():
        async with httpx.AsyncClient(timeout=15.0) as client:
            return await client.get(
                f"{BLING_BASE_URL}/produtos",
                headers=_bearer(access_token),
                params={"nome": termo_limpo, "tipo": "T", "pagina": pagina, "limite": limite},
            )

    async def _por_codigo():
        async with httpx.AsyncClient(timeout=15.0) as client:
            return await client.get(
                f"{BLING_BASE_URL}/produtos",
                headers=_bearer(access_token),
                params={"codigo": termo_limpo, "tipo": "T", "pagina": pagina, "limite": limite},
            )

    resp_nome, resp_codigo = await asyncio.gather(
        _com_retry(_por_nome),
        _com_retry(_por_codigo),
    )

    if resp_nome.is_error and resp_codigo.is_error:
        raise ValueError(f"Erro ao buscar produtos: {_extrair_erro_bling(resp_nome)}")

    itens_nome = resp_nome.json().get("data", []) if not resp_nome.is_error else []
    itens_codigo = resp_codigo.json().get("data", []) if not resp_codigo.is_error else []

    # Dedup por id — o mesmo produto pode bater nos dois filtros
    vistos: dict[int, dict] = {}
    for item in itens_nome + itens_codigo:
        vistos[item["id"]] = item

    return list(vistos.values())

async def atualizar_produto(access_token: str, produto_id: str | int, payload: dict) -> dict:
    """PUT /produtos/{id} — atualiza produto no Bling."""
    async with httpx.AsyncClient(timeout=20.0) as client:
        try:
            response = await client.put(
                f"{BLING_BASE_URL}/produtos/{produto_id}",
                headers={**_bearer(access_token), "Content-Type": "application/json"},
                json=payload,
            )
        except httpx.ReadTimeout:
            raise ValueError(f"Erro de Timeout: A API demorou muito ao atualizar o produto {produto_id}.")

    if response.is_error:
        raise ValueError(f"Erro ao atualizar produto {produto_id}: {_extrair_erro_bling(response)}")
    try:
        return response.json().get("data", {})
    except Exception:
        return {}
    
async def atualizar_situacao_pedido(access_token: str, pedido_id: str, id_situacao: int) -> dict:
    """
    PUT /pedidos/vendas/{idPedidoVenda}/situacoes/{idSituacao}
    Atualiza a situação de um pedido de venda.
    id_situacao = 9 marca o pedido como "Faturado" — após emissão bem-sucedida da NF.
    """
    async with httpx.AsyncClient(timeout=20.0) as client:
        try:
            response = await client.patch(
                f"{BLING_BASE_URL}/pedidos/vendas/{pedido_id}/situacoes/{id_situacao}",
                headers={**_bearer(access_token), "Content-Type": "application/json"},
                json={},
            )
        except httpx.ReadTimeout:
            raise ValueError(f"Erro de Timeout: A API demorou muito ao atualizar situação do pedido {pedido_id}.")

    if response.is_error:
        raise ValueError(f"Erro ao atualizar situação do pedido {pedido_id}: {_extrair_erro_bling(response)}")
    try:
        return response.json().get("data", {})
    except Exception:
        return {}
    
async def descobrir_ids_situacoes_venda(access_token: str):
    """
    Rode isso uma vez para descobrir os IDs corretos.
    O idModulo 9 corresponde ao módulo de Pedidos de Venda.
    """
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"{BLING_BASE_URL}/situacoes/modulos/9",
            headers=_bearer(access_token)
        )
        
        situacoes = response.json().get("data", [])
        for sit in situacoes:
            print(f"Situação: {sit.get('nome')} | ID v3: {sit.get('id')} | ID Herdado (v2): {sit.get('idHerdado')}")

_CACHE_SITUACOES: dict[str, dict] = {}
_CACHE_ID_MODULO_PEDIDOS_VENDA: dict[str, int] = {}

# Nome do módulo como aparece em GET /situacoes/modulos — usado para
# descobrir o ID certo em vez de hardcodar um número que varia por conta.
_NOME_MODULO_PEDIDOS_VENDA = "Pedidos de venda"


async def _descobrir_id_modulo_pedidos_venda(access_token: str) -> int | None:
    """
    GET /situacoes/modulos — lista todos os módulos do sistema com seus IDs.
    Precisamos disso porque o ID do módulo "Pedidos de Venda" não é fixo
    entre contas/versões da API (não documentado publicamente como
    constante) — precisa ser resolvido em runtime.
    """
    cache_key = access_token[:20]
    if cache_key in _CACHE_ID_MODULO_PEDIDOS_VENDA:
        return _CACHE_ID_MODULO_PEDIDOS_VENDA[cache_key]

    async def _chamada():
        async with httpx.AsyncClient(timeout=15.0) as client:
            return await client.get(
                f"{BLING_BASE_URL}/situacoes/modulos",
                headers=_bearer(access_token),
            )

    try:
        response = await _com_retry(_chamada)
    except ValueError as exc:
        print(f"⚠️  Não foi possível listar módulos de situação: {exc}")
        return None

    if response.is_error:
        print(f"⚠️  Falha ao listar módulos: {_extrair_erro_bling(response)}")
        return None

    modulos = response.json().get("data", [])
    print("DEBUG — módulos de situação disponíveis:", json.dumps(modulos, indent=2, ensure_ascii=False))

    # A Bling nomeia o módulo como "Vendas" (campo 'nome'), mas 'descricao'
    # vem como "Pedidos de Venda" — confirmado via debug em produção.
    # Buscamos nos dois campos porque o 'nome' pode variar entre contas,
    # mas a 'descricao' tende a ser mais estável.
    termo = _NOME_MODULO_PEDIDOS_VENDA.lower()
    encontrado = next(
        (
            m for m in modulos
            if termo in (m.get("nome") or "").lower()
            or termo in (m.get("descricao") or "").lower()
        ),
        None,
    )
    if encontrado is None:
        return None
    
    id_modulo = encontrado.get("id")
    _CACHE_ID_MODULO_PEDIDOS_VENDA[cache_key] = id_modulo
    return id_modulo


async def obter_situacoes_venda(access_token: str) -> dict[int, str]:
    """
    Busca o mapa {id_situacao: nome} do módulo de Pedidos de Venda.
    Descobre o ID do módulo dinamicamente via _descobrir_id_modulo_pedidos_venda
    em vez de hardcodar um número — o valor antigo (9) causava 404 nesta conta.

    Nunca propaga exceção: se qualquer etapa falhar, retorna {} e quem chama
    (pedido_area_vendedor_service) cai no fallback "Situação #{id}".
    """
    cache_key = access_token[:20]
    if cache_key in _CACHE_SITUACOES:
        return _CACHE_SITUACOES[cache_key]

    id_modulo = await _descobrir_id_modulo_pedidos_venda(access_token)
    if id_modulo is None:
        print("⚠️  Não foi possível determinar o ID do módulo 'Pedidos de venda'.")
        return {}

    async def _chamada():
        async with httpx.AsyncClient(timeout=15.0) as client:
            return await client.get(
                f"{BLING_BASE_URL}/situacoes/modulos/{id_modulo}",
                headers=_bearer(access_token),
            )

    try:
        response = await _com_retry(_chamada)
    except ValueError as exc:
        print(f"⚠️  Não foi possível buscar situações de venda: {exc}")
        return {}

    if response.is_error:
        print(f"⚠️  Situações de venda indisponíveis: {_extrair_erro_bling(response)}")
        return {}

    situacoes = response.json().get("data", [])
    mapa = {s["id"]: s.get("nome", "—") for s in situacoes if s.get("id") is not None}

    _CACHE_SITUACOES[cache_key] = mapa
    return mapa

# ---------------------------------------------------------------------------
# NF-e — listagem para expedição
# ---------------------------------------------------------------------------

async def get_nfs_para_expedicao(
    access_token: str,
    data_emissao_inicial: str,
    data_emissao_final: str,
) -> list[dict]:
    """
    GET /nfe — lista NFs autorizadas OU já com DANFE emitido, no período
    informado. A API do Bling só aceita UM valor no parâmetro 'situacao'
    por chamada (não é array, diferente de idsSituacoes[] em pedidos), então
    disparamos duas chamadas em paralelo (5=Autorizada, 6=Emitida DANFE) e
    deduplicamos por id — mesmo padrão já usado em
    bling_client.buscar_produtos_por_termo (nome + código).
    """
    params_base = {
        "pagina": 1,
        "limite": 100,
        "tipo": "1",  # 1 = Saída — não faz sentido expedir NF de entrada
        "dataEmissaoInicial": data_emissao_inicial,
        "dataEmissaoFinal": data_emissao_final,
    }

    async def _chamada(situacao: int):
        async with httpx.AsyncClient(timeout=20.0) as client:
            return await client.get(
                f"{BLING_BASE_URL}/nfe",
                headers=_bearer(access_token),
                params={**params_base, "situacao": situacao},
            )

    resp_autorizada, resp_danfe = await asyncio.gather(
        _com_retry(lambda: _chamada(5)),
        _com_retry(lambda: _chamada(6)),
    )

    if resp_autorizada.is_error and resp_danfe.is_error:
        raise ValueError(f"Erro ao listar NFs: {_extrair_erro_bling(resp_autorizada)}")

    itens_autorizada = resp_autorizada.json().get("data", []) if not resp_autorizada.is_error else []
    itens_danfe = resp_danfe.json().get("data", []) if not resp_danfe.is_error else []

    # Dedup por id — uma NF pode, teoricamente, bater nos dois filtros
    # dependendo de como o Bling atualiza o campo situacao ao longo do fluxo.
    vistas: dict[int, dict] = {}
    for item in itens_autorizada + itens_danfe:
        vistas[item["id"]] = item

    return sorted(vistas.values(), key=lambda nf: nf.get("dataEmissao") or "", reverse=True)

async def get_nfe_detalhe(access_token: str, nf_id: str) -> dict:
    """
    GET /nfe/{id} — detalhe de uma NF-e específica (não confundir com
    get_nfs_para_expedicao, que é a listagem paginada por período/situação).
    Usado pelo romaneio para recuperar número, contato e chave de acesso.
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            response = await client.get(
                f"{BLING_BASE_URL}/nfe/{nf_id}",
                headers=_bearer(access_token),
            )
        except httpx.ReadTimeout:
            raise ValueError(f"Erro de Timeout: A API do Bling demorou muito ao buscar a NF {nf_id}.")

    if response.is_error:
        raise ValueError(f"NF {nf_id} não encontrada: {_extrair_erro_bling(response)}")
    return response.json().get("data", {})

async def listar_produtos_pais_categoria(access_token: str, categoria_id: str) -> list[dict]:
    """Todas as páginas da categoria, só itens sem idProdutoPai (pais/simples)."""
    todos, pagina = [], 1
    while True:
        lote = await get_produtos(access_token, categoria_id, pagina=pagina, limite=100)
        todos.extend(lote)
        if len(lote) < 100:
            break
        pagina += 1
    return [p for p in todos if not p.get("idProdutoPai")]

async def criar_pedido(access_token: str, payload: dict) -> dict:
    """POST /pedidos/vendas — cria pedido de venda."""
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            response = await client.post(
                f"{BLING_BASE_URL}/pedidos/vendas",
                headers={**_bearer(access_token), "Content-Type": "application/json"},
                json=payload,
            )
        except httpx.ReadTimeout:
            raise ValueError("Erro de Timeout: A API do Bling demorou muito ao criar o pedido.")

    if response.is_error:
        raise ValueError(f"Falha ao criar pedido: {_extrair_erro_bling(response)}")
    return response.json().get("data", {})