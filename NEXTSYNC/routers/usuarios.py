"""
routers/usuarios.py — CRUD de usuários, agora como sub-rota de Configurações.

MUDANÇA: prefixo passou de "/usuarios" para "/configuracoes/usuarios" (ver
main.py). Todos os redirects internos abaixo foram ajustados de volta para
esse novo path — se você adicionar uma rota nova aqui, lembre de usar o
prefixo completo "/configuracoes/usuarios/..." no RedirectResponse (o
FastAPI NÃO resolve isso sozinho a partir do prefix do router).

Lógica de negócio inalterada — continua toda em services/usuario_service.py,
este router só valida input e trata UsuarioServiceError.
"""

from NEXTSYNC.services import setor_service, token_service, usuario_service
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi.responses import JSONResponse

from NEXTSYNC.dependencies import get_db, get_tenant_context, requer_permissao
from NEXTSYNC.schemas.usuarios import ResetSenhaInput, UsuarioCriarInput, UsuarioEditarInput
from NEXTSYNC.services import vendedor_service
from NEXTSYNC.services import vendedor_service

router = APIRouter(dependencies=[Depends(requer_permissao("usuarios.gerenciar"))])
templates = Jinja2Templates(directory="templates")

BASE = "/configuracoes/usuarios"  # centraliza o prefixo pros redirects — evita erro de digitação


# ---------------------------------------------------------------------------
# Listagem
# ---------------------------------------------------------------------------

@router.get("/")
async def listar_usuarios(request: Request, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    usuarios = await usuario_service.listar_usuarios(db)

    return templates.TemplateResponse(
        request=request,
        name="configuracoes/usuarios/listar.html",
        context={
            "usuarios": usuarios,
            "usuario_logado_id": ctx.usuario_id,
            "aba_ativa": "usuarios",  # ativa a aba certa no include _tabs.html
            "erro": request.query_params.get("erro"),
            "sucesso": request.query_params.get("sucesso"),
        },
    )

@router.get("/vendedores/buscar")
async def buscar_vendedores(request: Request, termo: str = "", db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return JSONResponse({"erro": "Sessão expirada."}, status_code=401)

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not access_token:
        return JSONResponse({"erro": "Integração com Bling inativa."}, status_code=409)

    try:
        vendedores = await vendedor_service.buscar_vendedores_bling(access_token, termo)
    except ValueError as exc:
        return JSONResponse({"erro": str(exc)}, status_code=502)

    return JSONResponse({"vendedores": vendedores})

# ---------------------------------------------------------------------------
# Formulário (criar/editar) — a versão anterior não tinha essa rota GET;
# o template usuarios.html linka pra /usuarios/novo mas o router só tinha
# POST /criar. Adicionado aqui pra fechar o fluxo (link -> form -> POST).
# ---------------------------------------------------------------------------

@router.get("/novo")
async def formulario_novo_usuario(request: Request, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    cargos = await setor_service.listar_todos_setores(db)

    return templates.TemplateResponse(
        request=request,
        name="configuracoes/usuarios/form.html",
        context={"usuario": None, "modo": "criar", "cargos": cargos, "aba_ativa": "usuarios"},
    )


@router.get("/{usuario_id}/editar")
async def formulario_editar_usuario(
    usuario_id: int, request: Request, db: AsyncSession = Depends(get_db)
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    usuario = await usuario_service.get_usuario(db, usuario_id)
    if usuario is None:
        return RedirectResponse(f"{BASE}?erro=usuario_nao_encontrado", status_code=303)

    cargos = await setor_service.listar_todos_setores(db)

    vinculo = None
    if usuario.cargo and usuario.cargo.eh_vendedor:
        vinculo = await vendedor_service.obter_vinculo(db, usuario_id)

    return templates.TemplateResponse(
        request=request,
        name="configuracoes/usuarios/form.html",
        context={
            "usuario": usuario, "modo": "editar", "cargos": cargos,
            "aba_ativa": "usuarios", "vinculo": vinculo,
        },
    )

# ---------------------------------------------------------------------------
# Criação
# ---------------------------------------------------------------------------

@router.post("/criar")
async def criar_usuario(
    request: Request,
    nome: str = Form(...),
    email: str = Form(...),
    senha: str = Form(...),
    cargo_id: int = Form(...),
    id_vendedor_bling: str = Form(None),
    db: AsyncSession = Depends(get_db),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    try:
        dados = UsuarioCriarInput(
            nome=nome, email=email, senha=senha, cargo_id=cargo_id,
            id_vendedor_bling=id_vendedor_bling,
        )
    except ValidationError as exc:
        return RedirectResponse(
            f"{BASE}/novo?erro={_primeira_mensagem_validacao(exc)}", status_code=303
        )

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)

    try:
        await usuario_service.criar_usuario(
            db=db, nome=dados.nome, email=dados.email, senha=dados.senha, cargo_id=dados.cargo_id,
            access_token=access_token, id_vendedor_bling=dados.id_vendedor_bling,
        )
    except usuario_service.UsuarioServiceError as exc:
        return RedirectResponse(f"{BASE}/novo?erro={exc}", status_code=303)

    return RedirectResponse(f"{BASE}?sucesso=usuario_criado", status_code=303)


# ---------------------------------------------------------------------------
# Edição
# ---------------------------------------------------------------------------

@router.post("/{usuario_id}/editar")
async def editar_usuario(
    request: Request,
    usuario_id: int,
    nome: str = Form(...),
    email: str = Form(...),
    cargo_id: int = Form(...),
    db: AsyncSession = Depends(get_db),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    try:
        dados = UsuarioEditarInput(nome=nome, email=email, cargo_id=cargo_id)
    except ValidationError as exc:
        return RedirectResponse(
            f"{BASE}/{usuario_id}/editar?erro={_primeira_mensagem_validacao(exc)}", status_code=303
        )

    try:
        await usuario_service.editar_usuario(
            db=db, usuario_id=usuario_id, nome=dados.nome, email=dados.email, cargo_id=dados.cargo_id,
        )
    except usuario_service.UsuarioServiceError as exc:
        return RedirectResponse(f"{BASE}/{usuario_id}/editar?erro={exc}", status_code=303)

    return RedirectResponse(f"{BASE}?sucesso=usuario_editado", status_code=303)


# ---------------------------------------------------------------------------
# Reset de senha
# ---------------------------------------------------------------------------

@router.post("/{usuario_id}/resetar-senha")
async def resetar_senha(
    request: Request,
    usuario_id: int,
    nova_senha: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    try:
        dados = ResetSenhaInput(nova_senha=nova_senha)
    except ValidationError as exc:
        return RedirectResponse(f"{BASE}?erro={_primeira_mensagem_validacao(exc)}", status_code=303)

    try:
        await usuario_service.resetar_senha(db, usuario_id, dados.nova_senha)
    except usuario_service.UsuarioServiceError as exc:
        return RedirectResponse(f"{BASE}?erro={exc}", status_code=303)

    return RedirectResponse(f"{BASE}?sucesso=senha_resetada", status_code=303)

# ---------------------------------------------------------------------------
# Excluir
# ---------------------------------------------------------------------------

@router.post("/{usuario_id}/excluir")
async def excluir_usuario(request: Request, usuario_id: int, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    try:
        await usuario_service.excluir_usuario(db, usuario_id)
    except usuario_service.UsuarioServiceError as exc:
        return RedirectResponse(f"{BASE}?erro={exc}", status_code=303)

    return RedirectResponse(f"{BASE}?sucesso=usuario_excluido", status_code=303)

# ---------------------------------------------------------------------------
# Ativar / Inativar
# ---------------------------------------------------------------------------

@router.post("/{usuario_id}/inativar")
async def inativar_usuario(request: Request, usuario_id: int, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    try:
        await usuario_service.inativar_usuario(db, usuario_id)
    except usuario_service.UsuarioServiceError as exc:
        return RedirectResponse(f"{BASE}?erro={exc}", status_code=303)

    return RedirectResponse(f"{BASE}?sucesso=usuario_inativado", status_code=303)


@router.post("/{usuario_id}/ativar")
async def ativar_usuario(request: Request, usuario_id: int, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    try:
        await usuario_service.ativar_usuario(db, usuario_id)
    except usuario_service.UsuarioServiceError as exc:
        return RedirectResponse(f"{BASE}?erro={exc}", status_code=303)

    return RedirectResponse(f"{BASE}?sucesso=usuario_ativado", status_code=303)


def _primeira_mensagem_validacao(exc: ValidationError) -> str:
    primeiro_erro = exc.errors()[0]
    return str(primeiro_erro.get("msg", "Dados inválidos."))