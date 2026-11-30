"""
testes.py -> comparar dois pedidos do Bling
"""

import sys
import os
import asyncio
import json

# Faz o Python enxergar a raiz do projeto
pasta_projeto = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, pasta_projeto)

from NEXTSYNC.services import bling_client
from NEXTSYNC.services import token_service
from NEXTSYNC.db.database import AsyncSessionLocal


async def inspecionar_pedido(access_token, pedido_id, nome_arquivo):
    print("\n" + "=" * 80)
    print(f"BUSCANDO PEDIDO {pedido_id}")
    print("=" * 80)

    pedido = await bling_client.get_pedido(
        access_token,
        pedido_id
    )

    with open(nome_arquivo, "w", encoding="utf-8") as f:
        json.dump(
            pedido,
            f,
            indent=2,
            ensure_ascii=False
        )

    print(f"Arquivo salvo: {os.path.abspath(nome_arquivo)}")

    contato = pedido.get("contato", {})
    itens = pedido.get("itens", [])

    print("\nRESUMO")
    print("-" * 40)
    print(f"ID: {pedido.get('id')}")
    print(f"Data: {pedido.get('data')}")
    print(f"Data Saída: {pedido.get('dataSaida')}")
    print(f"Data Prevista: {pedido.get('dataPrevista')}")

    print("\nCONTATO")
    print("-" * 40)
    print(f"Nome: {contato.get('nome')}")
    print(f"Documento: {contato.get('numeroDocumento')}")
    print(f"Tipo Pessoa: {contato.get('tipoPessoa')}")

    print("\nITENS")
    print("-" * 40)
    print(f"Quantidade de itens: {len(itens)}")

    if itens:
        primeiro = itens[0]

        print("\nPrimeiro item:")
        print(f"Código: {primeiro.get('codigo')}")
        print(f"Descrição: {primeiro.get('descricao')}")
        print(f"Quantidade: {primeiro.get('quantidade')}")

        print(
            f"Natureza Operação ID: "
            f"{primeiro.get('naturezaOperacao', {}).get('id')}"
        )

    return pedido


async def teste1():

    USUARIO_ID_TESTE = "1"

    # Pedido que FALHA
    PEDIDO_RUIM = "25921477424"

    # Pedido que FUNCIONA
    PEDIDO_BOM = "26078342288"

    print("🔌 Abrindo conexão assíncrona...")

    async with AsyncSessionLocal() as db_session:

        try:

            print(
                f"🔑 Obtendo token do usuário "
                f"{USUARIO_ID_TESTE}"
            )

            access_token = (
                await token_service.get_valid_access_token(
                    db_session,
                    USUARIO_ID_TESTE
                )
            )

            print("✅ Token obtido")

            pedido_ruim = await inspecionar_pedido(
                access_token,
                PEDIDO_RUIM,
                f"pedido_ruim_{PEDIDO_RUIM}.json"
            )

            pedido_bom = await inspecionar_pedido(
                access_token,
                PEDIDO_BOM,
                f"pedido_bom_{PEDIDO_BOM}.json"
            )

            print("\n" + "=" * 80)
            print("COMPARAÇÃO RÁPIDA")
            print("=" * 80)

            print(
                f"Itens ruim: "
                f"{len(pedido_ruim.get('itens', []))}"
            )

            print(
                f"Itens bom: "
                f"{len(pedido_bom.get('itens', []))}"
            )

            print(
                f"Documento ruim: "
                f"{pedido_ruim.get('contato', {}).get('numeroDocumento')}"
            )

            print(
                f"Documento bom: "
                f"{pedido_bom.get('contato', {}).get('numeroDocumento')}"
            )

            print(
                f"Data ruim: "
                f"{pedido_ruim.get('data')}"
            )

            print(
                f"Data boa: "
                f"{pedido_bom.get('data')}"
            )

            print(
                f"Data saída ruim: "
                f"{pedido_ruim.get('dataSaida')}"
            )

            print(
                f"Data saída boa: "
                f"{pedido_bom.get('dataSaida')}"
            )

            print("\n✅ Arquivos gerados com sucesso.")

        except Exception as e:

            print("\n❌ ERRO")
            print(str(e))


if __name__ == "__main__":
    asyncio.run(teste1())