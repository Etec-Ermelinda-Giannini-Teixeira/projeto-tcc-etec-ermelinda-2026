"""
pdf_merge_service.py — Junta DANFE + Romaneio num único PDF por execução
de expedição, na ordem: para cada NF, DANFE completo (1 folha) seguido
das etiquetas de romaneio daquela NF (2 por folha, ver romaneio_service).

Usa pypdf (puro Python, sem dependência de binário de sistema — mesma
razão da escolha do ReportLab na Parte 5: precisa rodar em ambiente
serverless como a Vercel).
"""

import io

from NEXTSYNC.services import bling_client
from pypdf import PdfReader, PdfWriter

from NEXTSYNC.services import romaneio_service


async def gerar_pdf_expedicao_completo(
    access_token: str,
    dados_empresa: dict,
    itens_nf: list[dict],
) -> tuple[bytes, list[dict]]:
    """
    Para cada item em itens_nf (na ordem recebida):
      1. Baixa o DANFE da NF via bling_client.get_danfe (já existe)
      2. Gera as etiquetas de romaneio SÓ daquela NF (chamando
         romaneio_service.gerar_romaneios_pdf com uma lista de 1 item)
      3. Anexa DANFE + etiquetas, nessa ordem, ao PDF final

    Cada NF é tratada isoladamente para o romaneio (em vez de gerar todos
    os romaneios de uma vez no fim) porque a ORDEM exigida é
    "DANFE da NF 1, romaneio da NF 1, DANFE da NF 2, romaneio da NF 2...",
    não "todos os DANFEs, depois todos os romaneios".

    Falha ao baixar DANFE de uma NF específica não aborta as demais — a
    NF problemática é pulada (mesmo princípio best-effort de nf_service.py),
    mas o problema fica registrado no retorno para o router decidir como
    avisar o usuário.
    """
    writer = PdfWriter()
    nfs_com_erro: list[dict] = []

    for item in itens_nf:
        nf_id = item["nf_id_bling"] if "nf_id_bling" in item else item.get("numero")

        try:
            danfe_bytes = await bling_client.get_danfe(access_token, str(nf_id))
            _anexar_pdf_bytes(writer, danfe_bytes)
        except Exception as exc:
            nfs_com_erro.append({"nf_id_bling": nf_id, "motivo": f"Falha ao baixar DANFE: {exc}"})
            continue  # sem DANFE, não faz sentido gerar só o romaneio dessa NF sozinho

        romaneio_bytes = romaneio_service.gerar_romaneios_pdf(dados_empresa, [item])
        _anexar_pdf_bytes(writer, romaneio_bytes)

    buffer_final = io.BytesIO()
    writer.write(buffer_final)
    buffer_final.seek(0)

    return buffer_final.read(), nfs_com_erro


def _anexar_pdf_bytes(writer: PdfWriter, pdf_bytes: bytes) -> None:
    """Lê um PDF em memória e anexa todas as páginas ao writer final, na ordem."""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    for pagina in reader.pages:
        writer.add_page(pagina)