"""
expedicao_service.py — Orquestra a Parte 3 (seleção de NFs para expedição).

Sem persistência nesta etapa: a tela é só um formulário de trabalho — o
usuário filtra por período, marca quais NFs processar, informa volumes e
se precisa de CC-e, e submete tudo de uma vez para a Parte 4 (que aí sim
cria as linhas em ExecucaoRobo e dispara o robô via BackgroundTasks).

Isso evita rascunho órfão no banco (ex: usuário filtra, marca 3 NFs e
fecha a aba sem confirmar — nada fica salvo pela metade).
"""

from datetime import datetime, timedelta
from NEXTSYNC.services import bling_client, cce_service
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.services import empresa_service

_DIAS_PADRAO_FILTRO = 7


def periodo_padrao() -> tuple[str, str]:
    """
    Retorna (data_inicial, data_final) no formato YYYY-MM-DD cobrindo os
    últimos N dias — usado para pré-preencher o form na primeira carga da
    tela (antes do usuário aplicar um filtro próprio).
    """
    hoje = datetime.now()
    inicio = hoje - timedelta(days=_DIAS_PADRAO_FILTRO)
    return inicio.strftime("%Y-%m-%d"), hoje.strftime("%Y-%m-%d")


async def listar_nfs_para_expedicao(
    access_token: str,
    data_inicial: str,
    data_final: str,
) -> list[dict]:
    """
    Busca NFs autorizadas/com DANFE emitido no período e normaliza o shape
    para o template — evita que expedicao.html precise conhecer os nomes
    de campo exatos da API Bling (mesmo princípio de pedido_novo_service).
    """
    nfs_raw = await bling_client.get_nfs_para_expedicao(access_token, data_inicial, data_final)

    _MAPA_SITUACAO = {5: "Autorizada", 6: "Emitida DANFE"}

    resultado = []
    for nf in nfs_raw:
        contato = nf.get("contato") or {}
        resultado.append({
            "id": nf.get("id"),
            "numero": nf.get("numero") or "—",
            "data_emissao": (nf.get("dataEmissao") or "")[:10],
            "situacao_nome": _MAPA_SITUACAO.get(nf.get("situacao"), "—"),
            "cliente_nome": contato.get("nome") or "—",
            "chave_acesso": nf.get("chaveAcesso") or "",
        })

    return resultado


class ExpedicaoResultado:
    """Shape de retorno de processar_itens — cada item já sai com o texto da CC-e pronto, se aplicável."""
    def __init__(self):
        self.itens_processados: list[dict] = []


async def processar_itens(itens: list[dict]) -> ExpedicaoResultado:
    """
    Para cada item com precisa_cce=true, calcula o texto padronizado da
    Carta de Correção (ver cce_service.gerar_texto_cce). Não há mais
    persistência nem processamento em background — é um cálculo puro,
    instantâneo, exibido na tela de confirmação para o colaborador copiar
    e colar manualmente no painel Bling.
    """
    resultado = ExpedicaoResultado()

    for item in itens:
        texto_cce = cce_service.gerar_texto_cce(item["volumes"]) if item["precisa_cce"] else None
        resultado.itens_processados.append({
            **item,
            "texto_cce": texto_cce,
        })

    return resultado

        
async def montar_dados_romaneio(
    db_public,  # sessão em schema public — Empresa mora lá
    access_token: str,
    empresa_id: int,
    nf_ids: list[str],
) -> tuple[dict, list[dict]]:
    """
    Monta (dados_empresa, itens_nf) prontos pra romaneio_service.gerar_romaneios_pdf.

    Para cada NF: busca a NF (pra pegar contato.id e volumes registrado na
    ExecucaoRobo, se houver) + busca o contato completo (pra endereço).
    Reaproveita o mesmo padrão de nf_service.py — GET /nfe/{id} não retorna
    endereço completo do destinatário, só o contato resumido.
    """
    empresa = await empresa_service.obter_empresa(db_public, empresa_id)
    dados_empresa = {
        "nome_empresa": empresa.nome_empresa if empresa else None,
        "cnpj": empresa.cnpj if empresa else None,
        # Empresa (db/models.py) não tem campo de endereço estruturado hoje —
        # fica None até uma futura migração adicionar esses campos em
        # Configurações > Dados Fiscais. Sem isso, o romaneio imprime sem
        # endereço do remetente (aceitável para o MVP, mas fica documentado).
        "endereco": None,
    }

    itens_nf: list[dict] = []
    for nf_id in nf_ids:
        try:
            nf = await bling_client.get_nfe_detalhe(access_token, nf_id)  # ver nota abaixo
        except ValueError:
            continue

        contato_nf = nf.get("contato") or {}
        contato_id = contato_nf.get("id")

        endereco_str = None
        if contato_id:
            try:
                contato_completo = await bling_client.get_contato(access_token, int(contato_id))
                end_geral = (contato_completo.get("endereco") or {}).get("geral") or {}
                if end_geral.get("endereco"):
                    endereco_str = (
                        f"{end_geral.get('endereco')}, {end_geral.get('numero') or 'S/N'} — "
                        f"{end_geral.get('bairro') or ''}, {end_geral.get('municipio') or ''}/"
                        f"{end_geral.get('uf') or ''}"
                    )
            except ValueError:
                pass  # endereço fica None — não impede o romaneio de ser gerado

        itens_nf.append({
            "numero": nf.get("numero"),
            "nf_id_bling": nf_id,
            "cliente_nome": contato_nf.get("nome"),
            "cliente_endereco": endereco_str,
            "volumes": None,  # preenchido pelo caller com o valor da ExecucaoRobo/form, se disponível
        })

    return dados_empresa, itens_nf


async def montar_enderecos_para_exportacao(
    access_token: str,
    nf_ids: list[str],
) -> list[dict]:
    """
    Monta uma lista de endereços de entrega por NF, com campos SEPARADOS
    (não concatenados como em montar_dados_romaneio) — CSV de endereço
    é mais útil para importação em outro sistema (Lalamove, transportadora)
    quando os campos vêm discriminados, não como uma string só.

    Reaproveita a mesma extração de endereco.geral já usada no romaneio
    e em nf_service.py — não duplica a lógica de "qual campo é o endereço
    completo", só muda o shape de saída.
    """
    resultado: list[dict] = []

    for nf_id in nf_ids:
        try:
            nf = await bling_client.get_nfe_detalhe(access_token, nf_id)
        except ValueError:
            resultado.append({
                "nf_id_bling": nf_id,
                "numero": None,
                "cliente_nome": None,
                "endereco": None, "numero_endereco": None, "complemento": None,
                "bairro": None, "municipio": None, "uf": None, "cep": None,
                "erro": "Falha ao buscar dados da NF no Bling.",
            })
            continue

        contato_nf = nf.get("contato") or {}
        contato_id = contato_nf.get("id")

        end_geral: dict = {}
        erro_endereco = None
        if contato_id:
            try:
                contato_completo = await bling_client.get_contato(access_token, int(contato_id))
                end_geral = (contato_completo.get("endereco") or {}).get("geral") or {}
            except ValueError as exc:
                erro_endereco = f"Falha ao buscar contato: {exc}"
        else:
            erro_endereco = "NF sem contato vinculado."

        resultado.append({
            "nf_id_bling": nf_id,
            "numero": nf.get("numero"),
            "cliente_nome": contato_nf.get("nome") or "—",
            "endereco": end_geral.get("endereco"),
            "numero_endereco": end_geral.get("numero"),
            "complemento": end_geral.get("complemento"),
            "bairro": end_geral.get("bairro"),
            "municipio": end_geral.get("municipio"),
            "uf": end_geral.get("uf"),
            "cep": end_geral.get("cep"),
            "erro": erro_endereco,
        })

    return resultado