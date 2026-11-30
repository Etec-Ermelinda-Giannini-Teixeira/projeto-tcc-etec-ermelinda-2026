"""
romaneio_service.py — Gera etiquetas de Romaneio de Carga em PDF, 2 por
folha A4 (meia folha cada), uma etiqueta por VOLUME (não por NF).

LAYOUT: cada folha A4 é dividida em metade superior e metade inferior por
uma linha tracejada de corte. Etiquetas são preenchidas em ordem —
volumes de uma NF ocupam as posições disponíveis; se sobrar uma posição
ímpar ao trocar de NF, a metade da folha fica em branco (não mistura
etiquetas de NFs diferentes na mesma folha, por decisão de negócio).
"""

import io

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

_ALTURA_METADE = A4[1] / 2


def _desenhar_etiqueta(c: canvas.Canvas, y_base: float, dados_empresa: dict, dados_nf: dict, volume_atual: int, volume_total: int) -> None:
    """
    Desenha uma etiqueta dentro da metade da folha que começa em y_base
    (y_base = 0 para a metade inferior, y_base = _ALTURA_METADE para a
    metade superior — canvas do ReportLab tem origem no canto inferior
    esquerdo).
    """
    margem = 10 * mm
    largura = A4[0]
    y = y_base + _ALTURA_METADE - margem

    c.setFont("Helvetica-Bold", 12)
    c.drawString(margem, y, "ROMANEIO DE CARGA")
    y -= 6 * mm

    c.setFont("Helvetica-Bold", 9)
    c.drawString(margem, y, dados_empresa.get("nome_empresa") or "—")
    y -= 4.5 * mm

    c.setFont("Helvetica", 7.5)
    cnpj_formatado = _formatar_cnpj(dados_empresa.get("cnpj") or "")
    c.drawString(margem, y, f"CNPJ: {cnpj_formatado}")
    y -= 4 * mm

    endereco_empresa = dados_empresa.get("endereco") or "Endereço não cadastrado"
    c.drawString(margem, y, endereco_empresa[:80])
    y -= 6 * mm

    c.setLineWidth(0.5)
    c.line(margem, y, largura - margem, y)
    y -= 6 * mm

    c.setFont("Helvetica-Bold", 8)
    c.drawString(margem, y, "DESTINATÁRIO")
    y -= 4.5 * mm

    c.setFont("Helvetica", 8)
    c.drawString(margem, y, (dados_nf.get("cliente_nome") or "—")[:70])
    y -= 4 * mm

    endereco_cliente = dados_nf.get("cliente_endereco") or "Endereço não informado"
    c.drawString(margem, y, endereco_cliente[:90])
    y -= 8 * mm

    c.setFont("Helvetica", 8)
    c.drawString(margem, y, f"NF nº: {dados_nf.get('numero') or '—'}")
    y -= 10 * mm

    c.setFont("Helvetica-Bold", 16)
    c.drawCentredString(largura / 2, y, f"VOLUME {volume_atual} DE {volume_total}")


def _desenhar_linha_corte(c: canvas.Canvas) -> None:
    """Linha tracejada horizontal na metade exata da folha — guia visual para corte manual da etiqueta."""
    c.saveState()
    c.setDash(3, 3)
    c.setLineWidth(0.75)
    c.line(5 * mm, _ALTURA_METADE, A4[0] - 5 * mm, _ALTURA_METADE)
    c.restoreState()


def _formatar_cnpj(cnpj_digitos: str) -> str:
    d = "".join(ch for ch in cnpj_digitos if ch.isdigit())
    if len(d) != 14:
        return cnpj_digitos
    return f"{d[0:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:14]}"


def gerar_romaneios_pdf(dados_empresa: dict, itens_nf: list[dict]) -> bytes:
    """
    Gera um PDF com 2 etiquetas por folha A4 (uma na metade de cima, uma
    na de baixo). Cada NF gera N etiquetas (N = volumes), numeradas
    "Volume X de N". Ao trocar de NF, se a posição atual for a metade de
    cima (posição ímpar ocupada), a metade de baixo fica em branco — não
    mistura etiquetas de NFs diferentes na mesma folha.

    itens_nf: [{"numero", "cliente_nome", "cliente_endereco", "volumes"}]
    """
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)

    posicao_na_folha = 0  # 0 = metade de cima livre, 1 = metade de baixo livre

    for item in itens_nf:
        volumes_total = item.get("volumes") or 1

        for volume_atual in range(1, volumes_total + 1):
            if posicao_na_folha == 0:
                y_base = _ALTURA_METADE  # metade de cima
            else:
                y_base = 0  # metade de baixo

            _desenhar_etiqueta(c, y_base, dados_empresa, item, volume_atual, volumes_total)

            if posicao_na_folha == 0:
                _desenhar_linha_corte(c)
                posicao_na_folha = 1
            else:
                c.showPage()  # folha completa (2 etiquetas) — vira página
                posicao_na_folha = 0

        # Troca de NF: se a folha ficou com só a metade de cima preenchida,
        # fecha a folha aqui mesmo (deixando a de baixo em branco) e começa
        # limpo para a próxima NF — decisão de negócio: nunca misturar NFs
        # diferentes na mesma folha física.
        if posicao_na_folha == 1:
            c.showPage()
            posicao_na_folha = 0

    # Se a última NF processada deixou uma etiqueta pendente sem fechar
    # a página (não deveria acontecer dado o fechamento acima, mas defensivo
    # contra itens_nf vazio ou volumes=0 mal formado).
    if posicao_na_folha != 0:
        c.showPage()

    c.save()
    buffer.seek(0)
    return buffer.read()