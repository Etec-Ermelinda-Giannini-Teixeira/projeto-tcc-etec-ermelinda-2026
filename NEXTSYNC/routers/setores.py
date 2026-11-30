"""
Router de Setores (Cargo).

CORREÇÃO CRÍTICA (bug reportado): os redirects internos usavam paths
absolutos "/setores/..." mas este router é montado em main.py com
prefix="/configuracoes/setores". Isso fazia todo POST (criar/editar/excluir)
redirecionar para uma rota que não existe (404) — por isso "não consigo
criar nem editar setor". Corrigido usando a mesma constante BASE que já
existe em routers/usuarios.py.

Também adicionado:
  - Guard de permissão (só quem tem "usuarios.gerenciar" mexe em setores —
    reaproveita a mesma chave de usuários pois setor = parte da gestão de
    equipe; se quiser uma chave própria "setores.gerenciar" no futuro, é
    só trocar aqui e no seed de permissões em db/init_db.py).
  - Proteção contra excluir o Cargo "Administrador" (delegada ao service,
    ver setor_service.py).
"""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.dependencies import get_db, get_tenant_context, requer_permissao
from NEXTSYNC.services import setor_service

router = APIRouter(dependencies=[Depends(requer_permissao("usuarios.gerenciar"))])
templates = Jinja2Templates(directory="templates")

BASE = "/configuracoes/setores"  # centraliza o prefixo — mesmo padrão de routers/usuarios.py

# Regras de negócio que não podem depender só do JS do form (POST direto burlaria):
#   - dashboard.visualizar sempre ativa, em qualquer setor
#   - dependente exige o requisito junto
DASHBOARD_CHAVE = "dashboard.visualizar"
DEPENDENCIAS = {
    "nfs.emitir": "nfs.visualizar",
    "produtos.atualizar": "produtos.visualizar", 
    "expedicao.processar": "expedicao.visualizar",
        "pedidos.editar": "pedidos.visualizar",
    "produtos.status": "produtos.acompanhamento",
    "lotes.criar": "lotes.visualizar",
    "lotes.editar": "lotes.visualizar",
    "entregas.registrar": "entregas.visualizar",
    "securitizacao.criar": "securitizacao.visualizar",
    "prorrogacoes.criar": "prorrogacoes.visualizar",
    "operacoes.criar": "operacoes.visualizar",
    "pedidos.atualizar_situacao": "pedidos.visualizar_area_vendedor",
}


async def _aplicar_regras_permissoes(db: AsyncSession, permissao_ids: list[int]) -> list[int]:
    """Garante dashboard sempre presente e resolve dependências antes de salvar."""
    todas = await setor_service.listar_todas_permissoes(db)
    id_por_chave = {p.chave: p.id for p in todas}
    chave_por_id = {p.id: p.chave for p in todas}

    ids = set(permissao_ids)

    # dashboard sempre entra, não importa o que veio do form
    if DASHBOARD_CHAVE in id_por_chave:
        ids.add(id_por_chave[DASHBOARD_CHAVE])

    # se a dependente foi marcada, o requisito entra junto
    for dependente_chave, requisito_chave in DEPENDENCIAS.items():
        dependente_id = id_por_chave.get(dependente_chave)
        requisito_id = id_por_chave.get(requisito_chave)
        if dependente_id in ids and requisito_id is not None:
            ids.add(requisito_id)

    return list(ids)

@router.get("/", response_class=HTMLResponse)
async def listar_setores(request: Request, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    setores = await setor_service.listar_setores_com_contagem(db)

    return templates.TemplateResponse(
        request=request,
        name="configuracoes/setores/listar.html",
        context={
            "setores": setores,
            "aba_ativa": "setores",
            "sucesso": request.query_params.get("sucesso"),
            "erro": request.query_params.get("erro"),
        },
    )


@router.get("/novo", response_class=HTMLResponse)
async def formulario_novo_setor(request: Request, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    permissoes = await setor_service.listar_todas_permissoes(db)

    return templates.TemplateResponse(
        request=request,
        name="configuracoes/setores/form.html",
        context={
            "setor": None,
            "modo": "criar",
            "aba_ativa": "setores",
            "permissoes": permissoes,
            "permissoes_do_setor": set(),
            "eh_admin": False,
        },
    )


@router.post("/criar")
async def criar_setor(
    request: Request,
    db: AsyncSession = Depends(get_db),
    nome: str = Form(...),
    descricao: str = Form(None),
    eh_vendedor: bool = Form(False),
    permissao_ids: list[int] = Form(default=[]),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    nome = nome.strip()
    if not nome:
        return RedirectResponse(f"{BASE}/novo?erro=nome_obrigatorio", status_code=303)

    descricao = descricao.strip() if descricao else None

    try:
        novo_setor = await setor_service.criar_setor(db, nome, descricao, eh_vendedor)
        permissao_ids = await _aplicar_regras_permissoes(db, permissao_ids)
        await setor_service.definir_permissoes_do_setor(db, novo_setor.id, permissao_ids)
    except setor_service.SetorServiceError as exc:
        return RedirectResponse(f"{BASE}/novo?erro={exc}", status_code=303)

    return RedirectResponse(f"{BASE}?sucesso=setor_criado", status_code=303)


@router.get("/{setor_id}/editar", response_class=HTMLResponse)
async def formulario_editar_setor(
    setor_id: int, request: Request, db: AsyncSession = Depends(get_db)
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    setor = await setor_service.obter_setor(db, setor_id)
    if setor is None:
        return RedirectResponse(f"{BASE}?erro=setor_nao_encontrado", status_code=303)

    permissoes = await setor_service.listar_todas_permissoes(db)
    permissoes_do_setor = await setor_service.listar_permissao_ids_do_setor(db, setor_id)

    return templates.TemplateResponse(
        request=request,
        name="configuracoes/setores/form.html",
        context={
            "setor": setor,
            "modo": "editar",
            "aba_ativa": "setores",
            "permissoes": permissoes,
            "permissoes_do_setor": permissoes_do_setor,
            "eh_admin": setor_service.eh_cargo_administrador(setor),
        },
    )

@router.post("/{setor_id}")
async def atualizar_setor(
    setor_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    nome: str = Form(...),
    descricao: str = Form(None),
    eh_vendedor: bool = Form(False),
    permissao_ids: list[int] = Form(default=[]),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    nome = nome.strip()
    if not nome:
        return RedirectResponse(f"{BASE}/{setor_id}/editar?erro=nome_obrigatorio", status_code=303)

    descricao = descricao.strip() if descricao else None

    try:
        resultado = await setor_service.atualizar_setor(db, setor_id, nome, descricao, eh_vendedor)
        if resultado is None:
            return RedirectResponse(f"{BASE}?erro=setor_nao_encontrado", status_code=303)

        permissao_ids = await _aplicar_regras_permissoes(db, permissao_ids)
        await setor_service.definir_permissoes_do_setor(db, setor_id, permissao_ids)

    except setor_service.SetorServiceError as exc:
        return RedirectResponse(f"{BASE}/{setor_id}/editar?erro={exc}", status_code=303)

    return RedirectResponse(f"{BASE}?sucesso=setor_atualizado", status_code=303)

@router.post("/{setor_id}/excluir")
async def excluir_setor(
    setor_id: int, request: Request, db: AsyncSession = Depends(get_db)
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    sucesso, mensagem = await setor_service.excluir_setor(db, setor_id)
    if sucesso:
        return RedirectResponse(f"{BASE}?sucesso=setor_excluido", status_code=303)
    return RedirectResponse(f"{BASE}?erro={mensagem}", status_code=303)