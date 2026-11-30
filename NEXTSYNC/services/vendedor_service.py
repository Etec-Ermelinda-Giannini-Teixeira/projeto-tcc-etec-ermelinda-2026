"""
vendedor_service.py — Vínculo entre Usuario (tenant) e vendedor do Bling.

Regra central: um usuário de setor eh_vendedor=True DEVE ter um
VendedorVinculo. A criação/edição do vínculo em si não decide QUANDO ele é
obrigatório — isso é responsabilidade de usuario_service.py, que já sabe
se o cargo escolhido é vendedor ou não.

Este service só faz CRUD do vínculo e chama a Bling API quando necessário
para popular os dados iniciais (nome/contato/comissão vêm do Bling na hora
de vincular, servindo de valor default até o usuário confirmar/editar no
formulário de primeiro login — ver Parte 6).
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.db.models import VendedorVinculo
from NEXTSYNC.services import bling_client


class VendedorServiceError(Exception):
    """Erro de regra de negócio — o router traduz pra mensagem amigável."""
    pass


async def obter_vinculo(db: AsyncSession, usuario_id: int) -> VendedorVinculo | None:
    result = await db.execute(
        select(VendedorVinculo).where(VendedorVinculo.usuario_id == usuario_id)
    )
    return result.scalar_one_or_none()


async def buscar_vendedores_bling(access_token: str, termo: str) -> list[dict]:
    """
    Repassa a busca para bling_client, normalizando o shape pro frontend
    (id, nome) — os demais campos (contato/comissão) só são puxados no
    detalhe individual, na hora de efetivamente criar o vínculo.
    """
    vendedores = await bling_client.buscar_vendedores(access_token, termo)
    return [
        {"id": v.get("id"), "nome": v.get("nome") or v.get("contato", {}).get("nome") or "—"}
        for v in vendedores
    ]


async def criar_vinculo(
    db: AsyncSession,
    access_token: str,
    usuario_id: int,
    id_vendedor_bling: str,
) -> VendedorVinculo:
    """
    Cria o vínculo entre o Usuario e o vendedor do Bling escolhido, já
    puxando nome/contato/comissão como valores iniciais (o usuário confirma
    ou ajusta isso no primeiro login — Parte 6). cadastro_completo começa
    False até esse formulário ser preenchido.

    Levanta VendedorServiceError se o usuário já tiver vínculo (1-para-1) —
    quem quiser trocar o vendedor vinculado deve usar atualizar_vinculo.
    """
    existente = await obter_vinculo(db, usuario_id)
    if existente is not None:
        raise VendedorServiceError("Este usuário já possui um vendedor Bling vinculado.")

    detalhe = await bling_client.get_vendedor(access_token, id_vendedor_bling)

    vinculo = VendedorVinculo(
        usuario_id=usuario_id,
        id_vendedor_bling=str(id_vendedor_bling),
        nome=detalhe.get("nome"),
        contato=_extrair_contato(detalhe),
        comissao=_extrair_comissao(detalhe),
        cadastro_completo=False,
    )
    db.add(vinculo)
    await db.commit()
    await db.refresh(vinculo)
    return vinculo


async def atualizar_vinculo(
    db: AsyncSession,
    usuario_id: int,
    nome: str | None = None,
    contato: str | None = None,
    comissao: float | None = None,
    marcar_completo: bool = False,
) -> VendedorVinculo:
    """
    Atualiza os dados locais do vínculo. Usado pelo formulário de primeiro
    login (Parte 6) — a sincronização de volta pro Bling (PUT /vendedores/{id})
    é feita pelo CALLER (router), não aqui, porque só o router tem acesso ao
    access_token do usuário logado nesse momento.
    """
    vinculo = await obter_vinculo(db, usuario_id)
    if vinculo is None:
        raise VendedorServiceError("Usuário não possui vínculo com vendedor Bling.")

    if nome is not None:
        vinculo.nome = nome.strip()
    if contato is not None:
        vinculo.contato = contato.strip()
    if comissao is not None:
        vinculo.comissao = comissao
    if marcar_completo:
        vinculo.cadastro_completo = True

    await db.commit()
    await db.refresh(vinculo)
    return vinculo

async def usuario_precisa_completar_cadastro(db: AsyncSession, usuario_id: int) -> bool:
    """
    True se o usuário tem um vínculo de vendedor pendente (cadastro_completo=False).
    Usado pelo guard em dependencies.py para forçar a tela de primeiro login.
    Usuário sem vínculo nenhum (não é vendedor) -> False, nada a forçar.
    """
    vinculo = await obter_vinculo(db, usuario_id)
    if vinculo is None:
        return False
    return not vinculo.cadastro_completo

# ---------------------------------------------------------------------------
# Helpers de extração — schema do Bling não é garantido, tudo defensivo
# ---------------------------------------------------------------------------

def _extrair_contato(detalhe: dict) -> str | None:
    contato_obj = detalhe.get("contato") or {}
    return (
        contato_obj.get("celular")
        or contato_obj.get("telefone")
        or contato_obj.get("email")
        or None
    )


def _extrair_comissao(detalhe: dict) -> float | None:
    comissao_obj = detalhe.get("comissao") or {}
    valor = comissao_obj.get("valor") if isinstance(comissao_obj, dict) else comissao_obj
    try:
        return float(valor) if valor is not None else None
    except (TypeError, ValueError):
        return None