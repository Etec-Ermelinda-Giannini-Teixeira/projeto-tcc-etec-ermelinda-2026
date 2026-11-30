"""
nf_service.py — Orquestrador da emissão de NFs em massa.

Fluxo obrigatório para cada pedido:
  1. GET /pedidos/vendas/{id}     → dados completos do pedido
  2. GET /contatos/{id}           → dados completos do contato (CPF/CNPJ, IE, endereço)
  3. Montar payload completo da NF (tipo, dataOperacao, contato, itens, parcelas, transporte)
  4. POST /nfe (criar_nf)         → cria a NF em "Em digitação" → retorna nf_id
  5. POST /nfe/{id}/enviar        → transmite para SEFAZ → "Autorizada"
  6. GET /nfe/{id}/danfe e /xml   → baixa os documentos
  7. Envia e-mail com os anexos

MUDANÇA (SMTP configurável por empresa):
  Antes de processar QUALQUER pedido, checamos se a empresa já configurou
  SMTP em /configuracoes (smtp_config_service.tem_config_ativa). Se não,
  abortamos ANTES de gastar chamadas na Bling API — não faz sentido emitir
  NFs pra descobrir só no final que não dá pra mandar o e-mail com os anexos.
  O router (routers/pedidos.py) trata esse retorno e redireciona o usuário
  pra página de configuração.
"""

import asyncio
from datetime import datetime, timedelta

from NEXTSYNC.services import bling_client, email_service, smtp_config_service
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.db.models import OperacaoPedidoNF
from NEXTSYNC.services import token_service


# ---------------------------------------------------------------------------
# Ponto de entrada público
# ---------------------------------------------------------------------------

async def emitir_nfs_massa(
    db: AsyncSession,
    empresa_id: int,
    usuario_id: int,
    pedido_ids: list[str],
    data_base: str | None,
    email_destino: str,
) -> dict:
    """
    Emite NFs para uma lista de pedidos selecionados.
    Best-effort: erro em um pedido não interrompe os demais.

    Retorna dict com:
      sucesso: [{"pedido_id": str, "nf_id": str}, ...]
      erros:   [{"pedido_id": str, "motivo": str}, ...]
      aviso_email: str | None
      smtp_nao_configurado: bool  ← NOVO: True quando abortamos antes de começar
                                     porque a empresa não tem SMTP configurado.
                                     O router usa esta flag pra redirecionar
                                     pra /configuracoes em vez de mostrar o
                                     relatório normal (que ficaria vazio/confuso).
    """
    # ── 0. Checagem de SMTP ANTES de gastar qualquer chamada na Bling API ────
    if not await smtp_config_service.tem_config_ativa(db):
        return {
            "sucesso": [],
            "erros": [],
            "aviso_email": None,
            "smtp_nao_configurado": True,
        }

    access_token = await token_service.get_valid_access_token(db, usuario_id, empresa_id)
    if not access_token:
        return {
            "sucesso": [],
            "erros": [{"pedido_id": "—", "motivo": "Integração com Bling desconectada. Reconecte no dashboard."}],
            "aviso_email": None,
            "smtp_nao_configurado": False,
        }

    await bling_client.descobrir_ids_situacoes_venda(access_token)

    relatorio: dict = {"sucesso": [], "erros": [], "aviso_email": None, "smtp_nao_configurado": False}
    anexos: list[dict] = []

    for idx, pedido_id in enumerate(pedido_ids):

        # ── 1. Busca detalhes completos do pedido ────────────────────────────
        try:
            pedido = await bling_client.get_pedido(access_token, pedido_id)
        except Exception as exc:
            motivo = f"Erro ao buscar pedido: {exc}"
            _adicionar_erro(relatorio, pedido_id, motivo)
            await _salvar_operacao(db, usuario_id, pedido_id, None, "erro", motivo, None)
            continue

        # ── 2. Valida campos mínimos antes de ir à API ───────────────────────
        erro_validacao = _validar_pedido_basico(pedido)
        if erro_validacao:
            _adicionar_erro(relatorio, pedido_id, erro_validacao)
            await _salvar_operacao(db, usuario_id, pedido_id, None, "erro", erro_validacao, None)
            continue

        # ── 3. Busca dados completos do contato ──────────────────────────────
        contato_id = (pedido.get("contato") or {}).get("id")
        try:
            contato_completo = await bling_client.get_contato(access_token, int(contato_id))
        except Exception as exc:
            motivo = f"Erro ao buscar contato {contato_id}: {exc}"
            _adicionar_erro(relatorio, pedido_id, motivo)
            await _salvar_operacao(db, usuario_id, pedido_id, None, "erro", motivo, None)
            continue

        # ── 4. Monta payload completo da NF ──────────────────────────────────
        try:
            payload_nf = _montar_payload_nf(pedido, contato_completo, data_base, pedido_id)
        except Exception as exc:
            motivo = f"Erro ao montar payload da NF: {exc}"
            _adicionar_erro(relatorio, pedido_id, motivo)
            await _salvar_operacao(db, usuario_id, pedido_id, None, "erro", motivo, None)
            continue

        # ── 5. Cria a NF no Bling (POST /nfe com payload completo) ───────────
        try:
            nf_data = await bling_client.criar_nf(access_token, payload_nf)
            await asyncio.sleep(3)
            nf_id = nf_data.get("id")
            if not nf_id:
                raise ValueError(f"Bling não retornou ID da NF. Resposta: {nf_data}")
        except Exception as exc:
            motivo = f"Falha ao criar NF: {exc}"
            _adicionar_erro(relatorio, pedido_id, motivo)
            await _salvar_operacao(db, usuario_id, pedido_id, None, "erro", motivo, email_destino)
            continue

        # ── 6. Envia a NF para SEFAZ (POST /nfe/{id}/enviar) ─────────────────
        await asyncio.sleep(5)
        try:
            await bling_client.enviar_nf(access_token, nf_id)
        except Exception as exc:
            motivo = f"NF criada (id={nf_id}) mas falhou ao enviar para SEFAZ: {exc}"
            _adicionar_erro(relatorio, pedido_id, motivo)
            await _salvar_operacao(db, usuario_id, pedido_id, str(nf_id), "erro", motivo, email_destino)
            continue

        # ── 7. Baixa DANFE e XML (disponíveis após autorização) ───────────────
        danfe_bytes: bytes | None = None
        xml_bytes:   bytes | None = None

        try:
            danfe_bytes = await bling_client.get_danfe(access_token, str(nf_id))
        except Exception as exc:
            print(f"⚠️  DANFE não disponível para NF {nf_id}: {exc}")

        try:
            xml_bytes = await bling_client.get_xml(access_token, str(nf_id))
        except Exception as exc:
            print(f"⚠️  XML não disponível para NF {nf_id}: {exc}")

        if danfe_bytes:
            anexos.append({"nome": f"DANFE_{nf_id}.pdf", "bytes": danfe_bytes})
        if xml_bytes:
            anexos.append({"nome": f"NF_{nf_id}.xml", "bytes": xml_bytes})

        # ── 8. Registra sucesso ───────────────────────────────────────────────
        relatorio["sucesso"].append({"pedido_id": pedido_id, "nf_id": str(nf_id)})
        await _salvar_operacao(db, usuario_id, pedido_id, str(nf_id), "sucesso", None, email_destino)

        # ── 8.5 Atualiza situação do pedido para "Faturado" (status 9) ────────
        try:
            await bling_client.atualizar_situacao_pedido(access_token, pedido_id, 9)
        except Exception as exc:
            print(f"⚠️  Aviso: não foi possível atualizar situação do pedido {pedido_id}: {exc}")

    # ── 9. E-mail único com todos os anexos ───────────────────────────────────
    # Chegamos aqui só se a etapa 0 já confirmou que existe SMTP configurado,
    # então SmtpNaoConfiguradoError não deveria disparar — mas capturamos
    # mesmo assim (defensivo) caso a config seja desativada no meio da execução.
    if relatorio["sucesso"]:
        try:
            await email_service.enviar_email_nfs(db, email_destino, anexos)
        except email_service.SmtpNaoConfiguradoError as exc:
            relatorio["aviso_email"] = (
                f"NFs emitidas com sucesso, mas o e-mail não pôde ser enviado: {exc} "
                "Os documentos podem ser baixados manualmente no Bling."
            )
        except Exception as exc:
            relatorio["aviso_email"] = (
                f"NFs emitidas com sucesso, mas falha no envio do e-mail: {exc}. "
                "Os documentos podem ser baixados manualmente no Bling."
            )

    return relatorio


# ---------------------------------------------------------------------------
# Montagem do payload completo da NF-e
# ---------------------------------------------------------------------------

def _montar_payload_nf(pedido: dict, contato_completo: dict, data_base: str | None, pedido_id: str) -> dict:
    """
    Monta o payload para POST /nfe conforme o schema da API v3 do Bling.

    Schema obrigatório confirmado via TS interface do SDK oficial:
      tipo          (int)  : 1 = NF-e de saída
      dataOperacao  (str)  : data no formato "YYYY-MM-DD"
      contato       (dict) : nome, tipoPessoa, numeroDocumento, ie, endereço
      itens         (list) : codigo, descricao, unidade, quantidade, valor
      parcelas      (list) : data, valor, formaPagamento.id
      transporte    (dict) : fretePorConta, etiqueta (endereço de entrega)

    Campos opcionais incluídos: naturezaOperacao, observacoes, desconto.
    """
    # ── Data de operação ─────────────────────────────────────────────────────
    if data_base:
        data_operacao = data_base.strip()[:10]
    else:
        data_saida_raw = (pedido.get("dataSaida") or "").strip()
        if data_saida_raw and data_saida_raw != "0000-00-00":
            data_operacao = data_saida_raw[:10]
        else:
            data_operacao = datetime.now().strftime("%Y-%m-%d")

    # ── Contato completo ─────────────────────────────────────────────────────
    contato_pedido = pedido.get("contato") or {}

    numero_doc = (
        (contato_completo.get("numeroDocumento") or "")
        or (contato_pedido.get("numeroDocumento") or "")
    ).strip()

    ie = (contato_completo.get("ie") or "").strip()
    end_geral = (contato_completo.get("endereco") or {}).get("geral") or {}

    contato_nf = {
        "nome": (contato_completo.get("nome") or contato_pedido.get("nome") or "").strip(),
        "tipoPessoa": (contato_completo.get("tipoPessoa") or contato_pedido.get("tipoPessoa") or "F"),
        "numeroDocumento": numero_doc,
    }

    if ie:
        contato_nf["ie"] = ie

    telefone = (contato_completo.get("telefone") or "").strip()
    email    = (contato_completo.get("email") or "").strip()
    if telefone:
        contato_nf["telefone"] = telefone
    if email:
        contato_nf["email"] = email

    if end_geral.get("endereco") and end_geral.get("municipio"):
        contato_nf["endereco"] = {
            "endereco":   (end_geral.get("endereco") or "")[:60],
            "numero":     (end_geral.get("numero") or "S/N")[:10],
            "complemento":(end_geral.get("complemento") or "")[:60],
            "bairro":     (end_geral.get("bairro") or "")[:60],
            "cep":        (end_geral.get("cep") or "").replace("-", "").strip()[:8],
            "municipio":  (end_geral.get("municipio") or "")[:60],
            "uf":         (end_geral.get("uf") or "")[:2],
        }

    # ── Itens ────────────────────────────────────────────────────────────────
    itens_pedido = pedido.get("itens") or []
    itens_nf = []

    for item in itens_pedido:
        item_nf = {
            "codigo":    str(item.get("codigo") or ""),
            "descricao": str(item.get("descricao") or "Produto"),
            "unidade":   str(item.get("unidade") or "UN"),
            "quantidade": float(item.get("quantidade") or 1),
            "valor":      float(item.get("valor") or 0),
        }

        desconto_item = float(item.get("desconto") or 0)
        if desconto_item > 0:
            item_nf["desconto"] = desconto_item

        aliq_ipi = float(item.get("aliquotaIPI") or 0)
        if aliq_ipi > 0:
            item_nf["aliquotaIPI"] = aliq_ipi

        itens_nf.append(item_nf)

    # ── Parcelas ─────────────────────────────────────────────────────────────
    parcelas_pedido = pedido.get("parcelas") or []
    parcelas_nf = []

    data_saida_original = (pedido.get("dataSaida") or "").strip()[:10]
    dt_operacao = datetime.strptime(data_operacao, "%Y-%m-%d")

    for parcela in parcelas_pedido:
        data_venc_str = (parcela.get("dataVencimento") or "")[:10]

        if data_base and data_saida_original and data_saida_original != "0000-00-00" and data_venc_str:
            try:
                dt_base_orig = datetime.strptime(data_saida_original, "%Y-%m-%d")
                dt_venc      = datetime.strptime(data_venc_str, "%Y-%m-%d")
                ddl = max(0, (dt_venc - dt_base_orig).days)
                data_venc_str = (dt_operacao + timedelta(days=ddl)).strftime("%Y-%m-%d")
            except ValueError:
                pass

        parcela_nf: dict = {
            "data":  data_venc_str or data_operacao,
            "valor": float(parcela.get("valor") or 0),
        }

        forma_pag_id = (parcela.get("formaPagamento") or {}).get("id")
        if forma_pag_id:
            parcela_nf["formaPagamento"] = {"id": forma_pag_id}

        parcelas_nf.append(parcela_nf)

    if not parcelas_nf:
        total = float(pedido.get("total") or pedido.get("totalProdutos") or 0)
        parcelas_nf.append({"data": data_operacao, "valor": total})

    # ── Transporte ────────────────────────────────────────────────────────────
    transporte_pedido = pedido.get("transporte") or {}
    etiqueta_pedido   = transporte_pedido.get("etiqueta") or {}

    transporte_nf: dict = {
        "fretePorConta": transporte_pedido.get("fretePorConta", 9),
        "volumes": [],
    }

    if etiqueta_pedido.get("cep") or etiqueta_pedido.get("municipio"):
        transporte_nf["etiqueta"] = {
            "nome":        (etiqueta_pedido.get("nome") or "")[:60],
            "endereco":    (etiqueta_pedido.get("endereco") or "")[:60],
            "numero":      (etiqueta_pedido.get("numero") or "S/N")[:10],
            "complemento": (etiqueta_pedido.get("complemento") or "")[:60],
            "municipio":   (etiqueta_pedido.get("municipio") or "")[:60],
            "uf":          (etiqueta_pedido.get("uf") or "")[:2],
            "cep":         (etiqueta_pedido.get("cep") or "").replace("-", "").strip()[:8],
            "bairro":      (etiqueta_pedido.get("bairro") or "")[:60],
        }

    # ── Monta o payload final ─────────────────────────────────────────────────
    payload: dict = {
        "tipo":         1,
        "dataOperacao": data_operacao,
        "contato":      contato_nf,
        "itens":        itens_nf,
        "parcelas":     parcelas_nf,
        "transporte":   transporte_nf,
    }

    observacoes = (pedido.get("observacoes") or "").strip()
    observacoes_finais = f"Pedido Original: {pedido_id}"
    if observacoes:
        observacoes_finais = f"{observacoes} | {observacoes_finais}"
    if observacoes_finais:
        payload["observacoes"] = observacoes_finais

    desconto = pedido.get("desconto") or {}
    valor_desconto = float(desconto.get("valor") or 0)
    if valor_desconto > 0:
        payload["desconto"] = valor_desconto

    return payload


# ---------------------------------------------------------------------------
# Validação prévia
# ---------------------------------------------------------------------------

def _validar_pedido_basico(pedido: dict) -> str | None:
    """
    Valida campos obrigatórios ANTES de ir à API.
    Evita chamadas desnecessárias e retorna mensagem de erro clara.
    """
    contato  = pedido.get("contato") or {}
    cpf_cnpj = (contato.get("numeroDocumento") or "").strip()
    digitos  = "".join(c for c in cpf_cnpj if c.isdigit())

    if not digitos:
        return f"Cliente '{contato.get('nome', '?')}' sem CPF/CNPJ cadastrado."

    if len(digitos) not in (11, 14):
        return (
            f"Cliente '{contato.get('nome', '?')}': CPF/CNPJ inválido "
            f"({len(digitos)} dígitos — esperado 11 ou 14)."
        )

    itens = pedido.get("itens") or []
    if not itens:
        return "Pedido sem itens — não é possível emitir NF."

    for item in itens:
        if float(item.get("valor") or 0) <= 0:
            desc = item.get("descricao") or item.get("codigo") or "?"
            return f"Item '{desc}' com valor zero — corrija o pedido no Bling."

    return None


# ---------------------------------------------------------------------------
# Helpers privados
# ---------------------------------------------------------------------------

def _adicionar_erro(relatorio: dict, pedido_id: str, motivo: str) -> None:
    relatorio["erros"].append({"pedido_id": pedido_id, "motivo": motivo})


async def _salvar_operacao(
    db: AsyncSession,
    usuario_id: int,
    pedido_id: str,
    nf_id: str | None,
    status_operacao: str,
    erro_descricao: str | None,
    email_enviado: str | None,
    operacao_id: int | None = None,
    numero_nf: str | None = None,
) -> None:
    """
    Persiste o resultado de cada NF na tabela operacoes_pedidos_nfs.
    Commit por operação — garante que falhas futuras não apagam registros já salvos.
    """
    operacao = OperacaoPedidoNF(
        usuario_id      = usuario_id,
        pedido_id_bling = pedido_id,
        nf_id_bling     = nf_id,
        numero_nf       = numero_nf,
        operacao_id     = operacao_id,
        status_operacao = status_operacao,
        erro_descricao  = erro_descricao,
        email_enviado   = email_enviado,
    )
    db.add(operacao)
    await db.commit()