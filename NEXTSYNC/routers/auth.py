import os
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from NEXTSYNC.services import bling_app_service, bling_client
import bcrypt
from dotenv import load_dotenv
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from jose import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


from NEXTSYNC.db.database import criar_schema_tenant, get_db_for_tenant, get_db_public
from NEXTSYNC.db.models import (
    BlingToken,
    CadastroPendente,
    Cargo,
    CargoPermissao,
    Empresa,
    Permissao,
    Usuario,
)
from NEXTSYNC.dependencies import get_db, get_db_public_dep, get_tenant_context
from NEXTSYNC.services import token_service

# ── Carregamento Absoluto do .env ─────────────────────────────────────────────
base_dir = Path(__file__).resolve().parent.parent
if (base_dir / ".env").exists():
    load_dotenv(base_dir / ".env")
else:
    load_dotenv(base_dir.parent / ".env")

router = APIRouter()
templates = Jinja2Templates(directory="templates")

JWT_SECRET  = os.getenv("JWT_SECRET_KEY")
JWT_ALG     = os.getenv("JWT_ALGORITHM", "HS256")
JWT_MINUTES = int(os.getenv("JWT_EXPIRE_MINUTES", "480"))

# BLING_REDIRECT_URI continua global no .env — é a URL do SEU domínio
# (ex: https://seuapp.com/auth/bling/callback), igual para todas as empresas.
# client_id e client_secret é que agora são por-tenant (tabela bling_apps).
BLING_REDIRECT_URI_PADRAO = os.getenv("BLING_REDIRECT_URI")


# ── Helpers de senha ──────────────────────────────────────────────────────────

def _hash_senha(senha: str) -> str:
    return bcrypt.hashpw(senha.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def _verificar_senha(senha: str, senha_hash: str) -> bool:
    return bcrypt.checkpw(senha.encode("utf-8"), senha_hash.encode("utf-8"))


# ── Helpers JWT ───────────────────────────────────────────────────────────────

def _criar_jwt(usuario_id: int, schema_name: str, empresa_id: int) -> str:
    """
    JWT agora carrega TRÊS claims:
      - "sub"        : usuario_id
      - "schema"     : schema_name do tenant (pra rotear o search_path)
      - "empresa_id" : id da empresa em public.empresas (pra consultar bling_apps,
                       que vive em public e não é resolvido por search_path)
    empresa_id é necessário porque bling_apps é 1-para-1 com Empresa, não com
    Usuario — sem isso, o guard de "configurou o app Bling?" precisaria bater
    no banco de novo só pra descobrir schema→empresa.
    """
    expira = datetime.utcnow() + timedelta(minutes=JWT_MINUTES)
    return jwt.encode(
        {"sub": str(usuario_id), "schema": schema_name, "empresa_id": empresa_id, "exp": expira},
        JWT_SECRET,
        algorithm=JWT_ALG,
    )


def _set_jwt_cookie(response, token: str):
    response.set_cookie(
        "access_token", token,
        httponly=True,
        samesite="lax",
        max_age=JWT_MINUTES * 60,
    )
    return response


def _normalizar_cnpj(cnpj: str) -> str:
    """Remove pontuação — comparamos CNPJ só pelos dígitos para evitar erro de formatação no form."""
    return "".join(c for c in cnpj if c.isdigit())


# ── FASE 1 — Helper: cargo Administrador com todas as permissões ──────────────

async def _criar_cargo_admin(db_tenant: AsyncSession) -> Cargo:
    """
    Cria o Cargo "Administrador" com TODAS as permissões cadastradas no
    tenant (seed feito por init_db.py) e retorna o objeto pronto pra
    associar ao primeiro usuário da empresa.

    Roda dentro da MESMA sessão/schema do tenant recém-criado — a tabela
    'permissoes' já existe nesse ponto porque criar_schema_tenant() (chamado
    antes, ainda em public) já rodou o DDL + seed via função SQL.

    Não precisa de ON CONFLICT aqui: só é chamado uma vez, no cadastro da
    empresa, quando o schema acabou de ser criado (não existe Cargo ainda).
    """
    resultado = await db_tenant.execute(select(Permissao))
    todas_permissoes = resultado.scalars().all()

    cargo_admin = Cargo(
        nome="Administrador",
        descricao="Cargo padrão do primeiro usuário — acesso total ao sistema.",
    )
    db_tenant.add(cargo_admin)
    await db_tenant.flush()  # garante cargo_admin.id antes de criar os vínculos

    for permissao in todas_permissoes:
        db_tenant.add(CargoPermissao(cargo_id=cargo_admin.id, permissao_id=permissao.id))

    return cargo_admin


# ── Login ─────────────────────────────────────────────────────────────────────

@router.get("/login", response_class=HTMLResponse)
async def login_get(request: Request):
    return templates.TemplateResponse(request=request, name="auth/login.html")

@router.post("/login")
async def login_post(
    request: Request,
    cnpj: str = Form(""),
    email: str = Form(""),
    senha: str = Form(""),
):
    """
    Fluxo multi-tenant de login:
      1. Identifica a empresa pelo CNPJ em public.empresas → obtém schema_name + id.
      2. Abre uma sessão com search_path no schema dessa empresa.
      3. Busca o usuário por e-mail DENTRO desse schema e valida a senha.
      4. Se login OK mas a empresa ainda não configurou o app Bling (passo 2
         do cadastro pendente), redireciona para /auth/bling/configurar em
         vez do dashboard — força completar antes de usar o sistema.
    """
    if not cnpj.strip() or not email.strip() or not senha:
        return templates.TemplateResponse(
            request=request,
            name="auth/login.html",
            context={"erro": "Preencha CNPJ, e-mail e senha."},
            status_code=400,
        )

    cnpj_normalizado = _normalizar_cnpj(cnpj)

    empresa = None
    tem_bling_app = False

    async for db_public in get_db_public():
        result = await db_public.execute(
            select(Empresa).where(Empresa.cnpj == cnpj_normalizado)
        )
        empresa = result.scalar_one_or_none()

        if not empresa:
            return templates.TemplateResponse(
                request=request,
                name="auth/login.html",
                context={"erro": "CNPJ, e-mail ou senha inválidos."},
                status_code=401,
            )

        # Checa aqui (ainda com db_public aberto) se falta configurar o app Bling
        tem_bling_app = await bling_app_service.empresa_tem_bling_app(db_public, empresa.id)

    # Agora que sabemos o schema, buscamos o usuário dentro do tenant
    async for db_tenant in get_db_for_tenant(empresa.schema_name):
        result = await db_tenant.execute(select(Usuario).where(Usuario.email == email))
        usuario = result.scalar_one_or_none()

        # Mensagem genérica — não revela se foi o CNPJ, e-mail ou senha que errou (anti-enumeração)
        if not usuario or not _verificar_senha(senha, usuario.senha_hash):
            return templates.TemplateResponse(
                request=request,
                name="auth/login.html",
                context={"erro": "CNPJ, e-mail ou senha inválidos."},
                status_code=401,
            )

        if usuario.status != "ativo":
            return templates.TemplateResponse(
                request=request,
                name="auth/login.html",
                context={"erro": "Usuário inativo. Contate o administrador da empresa."},
                status_code=403,
            )

        token = _criar_jwt(usuario.id, empresa.schema_name, empresa.id)

        # Passo 2 pendente → força ir configurar antes do dashboard
        destino = "/dashboard" if tem_bling_app else "/auth/bling/configurar"
        resp = RedirectResponse(destino, status_code=303)
        return _set_jwt_cookie(resp, token)


# ── Cadastro ──────────────────────────────────────────────────────────────────

@router.get("/cadastro", response_class=HTMLResponse)
async def cadastro_get(request: Request):
    return templates.TemplateResponse(request=request, name="auth/cadastro.html")


@router.post("/cadastro")
async def cadastro_post(
    request: Request,
    nome_empresa: str = Form(...),
    cnpj: str = Form(...),
    nome: str = Form(...),
    email: str = Form(...),
    senha: str = Form(...),
):
    cnpj_normalizado = _normalizar_cnpj(cnpj)

    if len(cnpj_normalizado) != 14:
        return templates.TemplateResponse(
            request=request,
            name="auth/cadastro.html",
            context={"erro": "CNPJ inválido — informe os 14 dígitos."},
            status_code=422,
        )

    email = email.strip().lower()

    # ---------------------------------------------------------
    # 1. Verifica se a empresa já existe
    # ---------------------------------------------------------
    async for db_public in get_db_public():

        existente = await db_public.execute(
            select(Empresa).where(Empresa.cnpj == cnpj_normalizado)
        )

        if existente.scalar_one_or_none():
            return templates.TemplateResponse(
                request=request,
                name="auth/cadastro.html",
                context={
                    "erro": "Empresa com este CNPJ já cadastrada."
                },
                status_code=409,
            )

        # -----------------------------------------------------
        # 2. Remove eventual cadastro pendente anterior
        # -----------------------------------------------------
        pendente_existente = await db_public.execute(
            select(CadastroPendente).where(
                CadastroPendente.cnpj == cnpj_normalizado
            )
        )

        pendentes = pendente_existente.scalars().all()

        for pendente in pendentes:
            await db_public.delete(pendente)

        await db_public.flush()

        # -----------------------------------------------------
        # 3. Cria somente um cadastro temporário
        # -----------------------------------------------------
        token_pendente = secrets.token_urlsafe(32)

        senha_hash = _hash_senha(senha)

        agora = datetime.utcnow()
        expira_em = agora + timedelta(minutes=30)

        cadastro_pendente = CadastroPendente(
            token=token_pendente,
            nome_empresa=nome_empresa.strip(),
            cnpj=cnpj_normalizado,
            nome=nome.strip(),
            email=email,
            senha_hash=senha_hash,
            expira_em=expira_em,
        )

        db_public.add(cadastro_pendente)
        await db_public.commit()

    # ---------------------------------------------------------
    # 4. Vai para o segundo passo
    # ---------------------------------------------------------
    resp = RedirectResponse(
        f"/auth/bling/configurar?cadastro={token_pendente}",
        status_code=303,
    )

    resp.set_cookie(
        key="cadastro_pendente",
        value=token_pendente,
        httponly=True,
        samesite="lax",
        max_age=1800,
    )

    return resp


# ── Cadastro passo 2 — Configurar app Bling (client_id/secret por tenant) ─────

@router.get("/bling/configurar", response_class=HTMLResponse)
async def bling_configurar_get(
    request: Request,
    db_public: AsyncSession = Depends(get_db_public_dep),
):
    token = request.cookies.get("cadastro_pendente")

    # Também aceita ?cadastro=...
    if not token:
        token = request.query_params.get("cadastro")

    if not token:
        return RedirectResponse("/auth/cadastro")

    result = await db_public.execute(
        select(CadastroPendente).where(
            CadastroPendente.token == token
        )
    )

    cadastro = result.scalar_one_or_none()

    if not cadastro:
        return RedirectResponse("/auth/cadastro")

    if cadastro.expira_em < datetime.utcnow():
        await db_public.delete(cadastro)
        await db_public.commit()

        return RedirectResponse(
            "/auth/cadastro?erro=Cadastro expirado. Faça o cadastro novamente."
        )

    return templates.TemplateResponse(
        request=request,
        name="auth/bling_configurar.html",
        context={
            "cadastro_pendente": cadastro,
            "redirect_uri_sugerida": BLING_REDIRECT_URI_PADRAO,
            "erro": request.query_params.get("erro"),
        },
    )

@router.post("/bling/configurar")
async def bling_configurar_post(
    request: Request,
    client_id: str = Form(...),
    client_secret: str = Form(...),
    redirect_uri: str = Form(None),
    db_public: AsyncSession = Depends(get_db_public_dep),
):
    token_pendente = request.cookies.get("cadastro_pendente")

    if not token_pendente:
        return RedirectResponse("/auth/cadastro")

    # ---------------------------------------------------------
    # 1. Busca cadastro temporário
    # ---------------------------------------------------------
    result = await db_public.execute(
        select(CadastroPendente).where(
            CadastroPendente.token == token_pendente
        )
    )

    cadastro = result.scalar_one_or_none()

    if not cadastro:
        return RedirectResponse("/auth/cadastro")

    # ---------------------------------------------------------
    # 2. Verifica expiração
    # ---------------------------------------------------------
    if cadastro.expira_em < datetime.utcnow():
        await db_public.delete(cadastro)
        await db_public.commit()

        return RedirectResponse(
            "/auth/cadastro?erro=Cadastro expirado. Faça novamente."
        )

    client_id = client_id.strip()
    client_secret = client_secret.strip()
    redirect_uri = (
        redirect_uri.strip()
        if redirect_uri
        else BLING_REDIRECT_URI_PADRAO
    )

    if not client_id or not client_secret:
        return templates.TemplateResponse(
            request=request,
            name="auth/bling_configurar.html",
            context={
                "cadastro_pendente": cadastro,
                "redirect_uri_sugerida": BLING_REDIRECT_URI_PADRAO,
                "erro": "Client ID e Client Secret são obrigatórios.",
            },
            status_code=422,
        )

    # ---------------------------------------------------------
    # 3. Confirma novamente que CNPJ ainda está livre
    # ---------------------------------------------------------
    empresa_existente_result = await db_public.execute(
        select(Empresa).where(
            Empresa.cnpj == cadastro.cnpj
        )
    )

    empresa_existente = empresa_existente_result.scalar_one_or_none()

    if empresa_existente:
        await db_public.delete(cadastro)
        await db_public.commit()

        return templates.TemplateResponse(
            request=request,
            name="auth/cadastro.html",
            context={
                "erro": "Empresa com este CNPJ já foi cadastrada."
            },
            status_code=409,
        )

    # ---------------------------------------------------------
    # 4. AGORA sim cria a empresa
    # ---------------------------------------------------------
    schema_name = f"empresa_{cadastro.cnpj}"

    empresa = Empresa(
        nome_empresa=cadastro.nome_empresa,
        cnpj=cadastro.cnpj,
        schema_name=schema_name,
    )

    db_public.add(empresa)

    await db_public.flush()

    empresa_id = empresa.id

    # ---------------------------------------------------------
    # 5. Cria schema do tenant
    # ---------------------------------------------------------
    await criar_schema_tenant(
        db_public,
        schema_name,
    )

    # ---------------------------------------------------------
    # 6. Salva as credenciais do Bling
    # ---------------------------------------------------------
    novo_app = await bling_app_service.salvar_bling_app(
        db_public=db_public,
        empresa_id=empresa_id,
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
    )

    # ---------------------------------------------------------
    # 7. Cria usuário dentro do tenant
    # ---------------------------------------------------------
    async for db_tenant in get_db_for_tenant(schema_name):

        email_existente = await db_tenant.execute(
            select(Usuario).where(
                Usuario.email == cadastro.email
            )
        )

        if email_existente.scalar_one_or_none():
            return templates.TemplateResponse(
                request=request,
                name="auth/bling_configurar.html",
                context={
                    "cadastro_pendente": cadastro,
                    "redirect_uri_sugerida": redirect_uri,
                    "erro": "E-mail já cadastrado nesta empresa.",
                },
                status_code=409,
            )

        cargo_admin = await _criar_cargo_admin(db_tenant)

        novo_usuario = Usuario(
            nome=cadastro.nome,
            email=cadastro.email,
            senha_hash=cadastro.senha_hash,
            status="ativo",
            cargo_id=cargo_admin.id,
        )

        db_tenant.add(novo_usuario)

        await db_tenant.commit()
        await db_tenant.refresh(novo_usuario)

        # -----------------------------------------------------
        # 8. Apaga cadastro temporário
        # -----------------------------------------------------
        await db_public.delete(cadastro)
        await db_public.commit()

        # -----------------------------------------------------
        # 9. Login automático
        # -----------------------------------------------------
        jwt_token = _criar_jwt(
            novo_usuario.id,
            schema_name,
            empresa_id,
        )

        resp = RedirectResponse(
            "/dashboard",
            status_code=303,
        )

        resp = _set_jwt_cookie(
            resp,
            jwt_token,
        )

        resp.delete_cookie(
            "cadastro_pendente"
        )

        return resp
    
# ── LOGIN DEMONSTRAÇÃO ────────────────────────────────────────────────────────

@router.get("/demo")
async def demo_login(
    request: Request,
    db_public: AsyncSession = Depends(get_db_public_dep),
):
    nome_empresa = os.getenv("DEMO_NOME_EMPRESA", "MASQUERADE TESTE")
    cnpj = _normalizar_cnpj(os.getenv("DEMO_CNPJ", "27191195000150"))
    nome_usuario = os.getenv("DEMO_NOME_USUARIO", "MASQUERADE")
    email = os.getenv("DEMO_EMAIL", "ADM@ADM.COM")
    senha = os.getenv("DEMO_SENHA", "Kaboom_1245")

    client_id = os.getenv("DEMO_BLING_CLIENT_ID")
    client_secret = os.getenv("DEMO_BLING_CLIENT_SECRET")
    redirect_uri = os.getenv(
        "DEMO_BLING_REDIRECT_URI",
        BLING_REDIRECT_URI_PADRAO
    )

    if len(cnpj) != 14:
        return RedirectResponse("/auth/login?erro=demo_cnpj_invalido")

    schema_name = f"empresa_{cnpj}"

    # ── Procura empresa demo ────────────────────────────────────────────────
    resultado = await db_public.execute(
        select(Empresa).where(Empresa.cnpj == cnpj)
    )

    empresa = resultado.scalar_one_or_none()

    # ── Se não existir, cria a empresa ──────────────────────────────────────
    if empresa is None:

        empresa = Empresa(
            nome_empresa=nome_empresa,
            cnpj=cnpj,
            schema_name=schema_name,
        )

        db_public.add(empresa)
        await db_public.commit()
        await db_public.refresh(empresa)

        empresa_id = empresa.id

        # Cria schema + tabelas + permissões
        await criar_schema_tenant(
            db_public,
            schema_name
        )

    else:
        empresa_id = empresa.id

    # ── Configura o tenant ─────────────────────────────────────────────────
    async for db_tenant in get_db_for_tenant(schema_name):

        resultado_usuario = await db_tenant.execute(
            select(Usuario).where(Usuario.email == email)
        )

        usuario = resultado_usuario.scalar_one_or_none()

        # Se usuário demo ainda não existir, cria
        if usuario is None:

            cargo_admin = await _criar_cargo_admin(db_tenant)

            usuario = Usuario(
                nome=nome_usuario,
                email=email,
                senha_hash=_hash_senha(senha),
                status="ativo",
                cargo_id=cargo_admin.id,
            )

            db_tenant.add(usuario)

            await db_tenant.commit()
            await db_tenant.refresh(usuario)

        # ── Gera JWT ───────────────────────────────────────────────────────
        token = _criar_jwt(
            usuario.id,
            schema_name,
            empresa_id
        )

    # ── Configura Bling automaticamente ────────────────────────────────────
    if client_id and client_secret and redirect_uri:

        app_existente = await bling_app_service.get_bling_app(
            db_public,
            empresa_id
        )

        if app_existente is None:

            await bling_app_service.salvar_bling_app(
                db_public=db_public,
                empresa_id=empresa_id,
                client_id=client_id,
                client_secret=client_secret,
                redirect_uri=redirect_uri,
            )

    # ── Entra direto no sistema ─────────────────────────────────────────────
    resp = RedirectResponse(
        "/dashboard",
        status_code=303
    )

    return _set_jwt_cookie(resp, token)


# ── Logout ────────────────────────────────────────────────────────────────────

@router.post("/logout")
async def logout():
    resp = RedirectResponse("/auth/login", status_code=303)
    resp.delete_cookie("access_token")
    return resp


# ── Bling OAuth — Ligar integração ────────────────────────────────────────────

@router.get("/bling/conectar")
async def bling_conectar(request: Request, db_public: AsyncSession = Depends(get_db_public_dep)):
    """
    Redireciona o cliente para autorização na plataforma Bling.
    client_id agora vem da tabela bling_apps do tenant, não mais do .env global.
    """
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    bling_app = await bling_app_service.get_bling_app(db_public, ctx.empresa_id)
    if bling_app is None:
        # Defesa extra — o guard do passo 2 (Parte 3) já deveria ter barrado antes disso.
        return RedirectResponse("/auth/bling/configurar?erro=configure_antes")

    state = secrets.token_hex(16)
    url = (
        "https://www.bling.com.br/Api/v3/oauth/authorize"
        f"?response_type=code"
        f"&client_id={bling_app.client_id}"
        f"&redirect_uri={bling_app.redirect_uri}"
        f"&state={state}"
    )
    resp = RedirectResponse(url)
    resp.set_cookie("oauth_state", state, httponly=True, max_age=300)
    return resp


@router.get("/bling/callback")
async def bling_callback(
    request: Request,
    code: str,
    state: str,
    db_public: AsyncSession = Depends(get_db_public_dep),
):
    """
    Processa o retorno do fluxo de autorização OAuth2.
    Busca client_id/secret do tenant (bling_apps) para trocar o code por
    tokens — bling_client.exchange_code_for_token agora recebe as
    credenciais como parâmetro em vez de ler do .env global (ver Parte 3).
    """
    if request.cookies.get("oauth_state") != state:
        return RedirectResponse("/dashboard?erro=oauth_state_invalido")

    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    bling_app = await bling_app_service.get_bling_app(db_public, ctx.empresa_id)
    if bling_app is None:
        return RedirectResponse("/auth/bling/configurar?erro=configure_antes")

    token_data = await bling_client.exchange_code_for_token(
        code=code,
        client_id=bling_app.client_id,
        client_secret=bling_app.client_secret,
        redirect_uri=bling_app.redirect_uri,
    )
    if not token_data:
        return RedirectResponse("/dashboard?erro=bling_token_falhou")

    async for db in get_db_for_tenant(ctx.schema_name):
        await token_service.save_token(
            db=db,
            usuario_id=ctx.usuario_id,
            access_token=token_data["access_token"],
            refresh_token=token_data["refresh_token"],
            expires_in=token_data["expires_in"],
        )

    resp = RedirectResponse("/dashboard", status_code=303)
    resp.delete_cookie("oauth_state")
    return resp


# ── Bling OAuth — Desligar integração ────────────────────────────────────────

@router.post("/bling/desconectar")
async def bling_desconectar(request: Request, db: AsyncSession = Depends(get_db)):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    await token_service.deactivate_token(db, ctx.usuario_id)
    return RedirectResponse("/dashboard", status_code=303)