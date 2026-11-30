"""
cce_service.py — Gera o TEXTO da Carta de Correção de volumes, para o
colaborador copiar e colar manualmente no painel Bling.

DECISÃO: nenhuma automação de navegador. A Bling API v3 não tem endpoint
para emitir CC-e de volumes (confirmado anteriormente em
robo_bling_service.py, agora removido), e rodar Playwright em ambiente
serverless (Vercel) não é viável (precisa de Chromium empacotado, que a
plataforma não suporta nativamente). A alternativa adotada: o sistema só
calcula o texto padronizado e o colaborador cola manualmente no formulário
de CC-e do Bling — zero dependência de automação de UI de terceiros.

Regra fixa de peso: 1 volume = 5kg (constante de negócio, sem variação por
produto/pedido — confirmado como fixo, não uma estimativa).
"""

_PESO_POR_VOLUME_KG = 5


def gerar_texto_cce(volumes: int) -> str:
    """
    Monta o texto no formato exigido:
      "CARTA DE CORREÇÃO: VOLUMES: CONSIDERAR 00 VOLUMES 00KGS (1VOL=5KGS)"

    Números formatados com 2 dígitos (zero-padded) para bater exatamente
    com o modelo informado — volumes/peso acima de 99 ainda funcionam
    (o zfill não trunca, só garante o mínimo de 2 dígitos).
    """
    peso_total = volumes * _PESO_POR_VOLUME_KG
    volumes_str = str(volumes).zfill(2)
    peso_str = str(peso_total).zfill(2)

    return (
        f"CARTA DE CORREÇÃO: VOLUMES: CONSIDERAR {volumes_str} VOLUMES "
        f"{peso_str}KGS (1VOL={_PESO_POR_VOLUME_KG}KGS)"
    )