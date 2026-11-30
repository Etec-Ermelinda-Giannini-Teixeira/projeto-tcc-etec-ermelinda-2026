"""
dependencies.py — Extração de identidade (usuario_id + tenant + empresa) do JWT
                   e injeção de sessão de banco já roteada pro schema certo.

MUDANÇA MULTI-TENANT (Bling por empresa):
  O JWT agora carrega TRÊS claims:
    - "sub"        : usuario_id (int, como já era)
    - "schema"     : schema_name do tenant (ex: "empresa_00001")
    - "empresa_id" : id da empresa em public.empresas — necessário porque a
                     tabela bling_apps (client_id/secret por tenant) é
                     1-para-1 com Empresa e vive em "public", não é resolvida
                     pelo search_path do schema do tenant.
  Tokens antigos (emitidos antes desta mudança) não têm "empresa_id" — nesse
  caso get_tenant_context retorna None e força novo login, igual já fazia
  para tokens pré-multi-tenant sem "schema".

MUDANÇA — FASE 1 (Permissões via Cargo):
  Adicionado requer_permissao(chave), uma dependency factory que bloqueia
  o acesso à rota inteira (binário: tem ou não tem) se o usuário logado não
  tiver a chave de permissão exigida no seu Cargo. Reaproveita get_db (já
  faz o roteamento de schema + guard do passo 2 de cadastro) em vez de
  duplicar a resolução de tenant.
"""

import os
from dataclasses import dataclass

from NEXTSYNC.services import bling_app_service, permissao_service
from fastapi import Depends, HTTPException, Request, status
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession

from NEXTSYNC.db.database import get_db_for_tenant, get_db_public
from NEXTSYNC.services import vendedor_service

JWT_SECRET = os.getenv("JWT_SECRET_KEY")
JWT_ALG    = os.getenv("JWT_ALGORITHM", "HS256")


@dataclass
class TenantContext:
    """Identidade resolvida do JWT: usuário, schema do tenant e id da empresa em public."""
    usuario_id: int
    schema_name: str
    empresa_id: int


def get_tenant_context(request: Request) -> TenantContext | None:
    """
    Lê o cookie 'access_token', decodifica o JWT e retorna usuario_id +
    schema_name + empresa_id. Retorna None em qualquer falha — cada router
    decide o que fazer (geralmente redirecionar pro login).
    """
    token = request.cookies.get("access_token")
    if not token:
        return None
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
        sub = payload.get("sub")
        schema_name = payload.get("schema")
        empresa_id = payload.get("empresa_id")
        if not sub or not schema_name or not empresa_id:
            # Token antigo (pré empresa_id) ou malformado — força novo login
            return None
        return TenantContext(usuario_id=int(sub), schema_name=schema_name, empresa_id=int(empresa_id))
    except (JWTError, ValueError):
        # Token expirado, assinatura inválida ou algum claim não-numérico
        return None


async def get_db(request: Request):
    """
    ...(docstring existente)...
    """
    ctx = get_tenant_context(request)
    if ctx is None:
        async for session in get_db_public():
            yield session
        return

    async for db_public in get_db_public():
        tem_bling_app = await bling_app_service.empresa_tem_bling_app(db_public, ctx.empresa_id)

    if not tem_bling_app:
        raise _RedirectParaConfigurarBling()

    async for session in get_db_for_tenant(ctx.schema_name):
        # Guard de vendedor: precisa vir DEPOIS de abrir a sessão do tenant,
        # pois VendedorVinculo mora no schema do tenant, não em public.
        # Só checa se a rota atual não é a própria tela de completar cadastro
        # (senão criaria um loop de redirect).
        # dependencies.py — dentro de get_db(), ajustar a condição do guard

        if not request.url.path.startswith("/vendedor/completar-cadastro") \
           and not request.url.path.startswith("/vendedor/pular-temporario"):
            precisa_completar = await vendedor_service.usuario_precisa_completar_cadastro(
                session, ctx.usuario_id
            )
            if precisa_completar:
                raise _RedirectParaCompletarCadastroVendedor()

        yield session


async def get_db_public_dep():
    """
    Dependency simples para rotas que precisam de uma sessão em 'public'
    (ex: /auth/bling/configurar, /auth/bling/conectar, /auth/bling/callback)
    sem passar pelo guard do passo 2 — essas são justamente as rotas que
    resolvem a pendência do passo 2, então não podem depender dele mesmo.
    """
    async for session in get_db_public():
        yield session


class _RedirectParaConfigurarBling(Exception):
    """Exceção interna usada só para sinalizar o redirect do guard — ver main.py."""
    pass


# ===========================================================================
# FASE 1 — Guard de permissão por rota
# ===========================================================================

def requer_permissao(chave: str):
    """
    Dependency factory: uso nos routers como

        @router.post("/emitir", dependencies=[Depends(requer_permissao("nfs.emitir"))])

    ou, se a rota também precisa do usuário/contexto:

        async def emitir(..., _perm=Depends(requer_permissao("nfs.emitir"))):

    Bloqueio é BINÁRIO — rota inteira liberada ou 403. Não filtra dados
    dentro da rota; se um dia precisar de granularidade fina (ex: usuário só
    vê os próprios pedidos), isso é lógica de negócio no service, não deste guard.

    Reaproveita get_db (já resolve schema do tenant + guard de "configurou o
    Bling?"). Se get_tenant_context falhar aqui, é porque get_db já teria
    redirecionado pro login antes — mas checamos de novo por segurança, caso
    a dependency seja usada isoladamente sem passar por get_db em algum ponto.
    """

    async def _dependency(
        request: Request,
        db: AsyncSession = Depends(get_db),
    ) -> None:
        ctx = get_tenant_context(request)
        if ctx is None:
            # Sem contexto válido = não autenticado. 401 em vez de redirect
            # porque este guard pode ser usado em rotas chamadas via fetch/JS
            # no futuro, onde um redirect HTML não faz sentido.
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Não autenticado.")

        tem_permissao = await permissao_service.usuario_tem_permissao(db, ctx.usuario_id, chave)
        if not tem_permissao:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Acesso negado — permissão necessária: {chave}",
            )

    return _dependency


async def usuario_pode(request: Request, db: AsyncSession, chave: str) -> bool:
    """
    Versão "não bloqueante" para usar DENTRO de um router já autenticado
    (não como Depends), quando você só quer decidir o que passar pro
    template (ex: esconder um botão de "Emitir NF" se o usuário não pode).

    Uso típico no router:
        pode_emitir = await usuario_pode(request, db, "nfs.emitir")
        return templates.TemplateResponse(..., context={"pode_emitir": pode_emitir})

    Retorna False silenciosamente se não houver contexto — não levanta erro,
    já que quem chamou isso presumivelmente já passou pelo guard de rota.
    """
    ctx = get_tenant_context(request)
    if ctx is None:
        return False
    return await permissao_service.usuario_tem_permissao(db, ctx.usuario_id, chave)


class _RedirectParaCompletarCadastroVendedor(Exception):
    """Exceção interna usada só para sinalizar o redirect do guard de vendedor — ver main.py."""
    pass