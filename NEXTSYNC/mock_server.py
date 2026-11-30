"""
mock_server.py — Servidor FastAPI PARALELO, só para o front-end (Carlos)
                  visualizar e editar os templates Jinja2 sem precisar de:
                    - Postgres rodando
                    - JWT / cookie de login
                    - Credenciais Bling reais
                    - Multi-tenant / search_path

COMO USAR:
  1. Copie este arquivo pra RAIZ do projeto (mesmo nível de main.py) — ele
     precisa enxergar as pastas templates/ e static/ que já existem.
  2. pip install fastapi uvicorn jinja2 (só isso, nada de asyncpg/httpx/etc)
  3. uvicorn mock_server:app --reload --port 8001
  4. Abre http://localhost:8000/dashboard (ou a porta que o Codespaces expuser)

NÃO IMPORTA NADA do projeto real (nem dependencies.py, nem services/, nem
db/) — de propósito, pra não puxar junto a exigência de DATABASE_URL etc.
Isso significa que os poucos lugares que os templates chamam funções Python
(ex: strftime em datetime, filtros de string) continuam funcionando, mas
qualquer lugar que dependeria de dados reais da Bling usa dado fake abaixo.

Todas as rotas aqui são GET simples — o Carlos edita o .html, salva, dá
refresh no navegador e vê a mudança. Sem formulário funcional de verdade
(os <form> renderizam mas o POST não é tratado neste mock — não é o
objetivo dele aqui).
"""

from datetime import datetime, timedelta

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

app = FastAPI(title="Mock Frontend — Bling Automação (SEM backend real)")
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")


# ---------------------------------------------------------------------------
# Objetos fake simples — só pra template ter atributo pra ler (obj.campo).
# Usamos SimpleNamespace ao invés de dict porque os templates acessam via
# ponto (pedido.numero), não colchete.
# ---------------------------------------------------------------------------

from types import SimpleNamespace


def _token_status_fake(conectado: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        ativo=conectado,
        expires_at=datetime.now() + timedelta(hours=1) if conectado else None,
    )


def _pedido_fake(i: int) -> SimpleNamespace:
    return SimpleNamespace(
        id=1000 + i,
        numero=f"{2000 + i}",
        data="2026-09-01",
        contato={"nome": f"Cliente Fake {i}", "numeroDocumento": "123.456.789-00"},
        totalVenda=150.90 + i * 10,
    )


def _produto_fake(i: int) -> SimpleNamespace:
    return SimpleNamespace(
        id=i,
        codigo=f"PROD{i:04d}",
        nome=f"Produto Fake {i}",
        preco=99.90 + i,
        situacao="A",
        variacoes=[],
    )


def _operacao_nf_fake(i: int) -> SimpleNamespace:
    return SimpleNamespace(
        id=i,
        created_at=datetime.now() - timedelta(days=i),
        pedido_id_bling=str(2000 + i),
        nf_id_bling=str(500 + i) if i % 3 != 0 else None,
        status_operacao="sucesso" if i % 3 != 0 else "erro",
        status=SimpleNamespace(value="sucesso" if i % 3 != 0 else "erro"),
        email_enviado="cliente@teste.com" if i % 3 != 0 else None,
        erro_descricao=None if i % 3 != 0 else "Cliente sem CPF/CNPJ cadastrado.",
    )


def _usuario_fake(i: int, cargo_nome: str = "Vendedor") -> SimpleNamespace:
    return SimpleNamespace(
        id=i,
        nome=f"Usuário Fake {i}",
        email=f"usuario{i}@teste.com",
        status="ativo" if i % 2 == 0 else "inativo",
        cargo_id=i,
        cargo_nome=cargo_nome,
        cargo=SimpleNamespace(nome=cargo_nome),
    )


def _cargo_fake(i: int, nome: str = "Financeiro") -> dict:
    # setor_service.listar_setores_com_contagem retorna dict, não objeto — mantemos igual
    return {
        "id": i,
        "nome": nome,
        "descricao": "Setor de exemplo para visualização de layout.",
        "total_usuarios": i * 2,
        "eh_admin": nome == "Administrador",
    }


def _permissao_fake(i: int, chave: str) -> SimpleNamespace:
    return SimpleNamespace(id=i, chave=chave, descricao=f"Descrição da permissão {chave}")


# ---------------------------------------------------------------------------
# Contexto base — presente em quase todo template (usado pela navbar em base.html)
# ---------------------------------------------------------------------------

def _ctx(request: Request, **extra) -> dict:
    return {"request": request, **extra}


# ═══════════════════════════════════════════════════════════════════════════
# ROTAS — uma por página, todas GET, todas com dado fake
# ═══════════════════════════════════════════════════════════════════════════

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse(request=request, name="login.html", context=_ctx(request))


@app.get("/auth/login", response_class=HTMLResponse)
async def login(request: Request):
    return templates.TemplateResponse(request=request, name="login.html", context=_ctx(request))


@app.get("/auth/cadastro", response_class=HTMLResponse)
async def cadastro(request: Request):
    return templates.TemplateResponse(request=request, name="cadastro.html", context=_ctx(request))


@app.get("/auth/bling/configurar", response_class=HTMLResponse)
async def bling_configurar(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="bling_configurar.html",
        context=_ctx(request, redirect_uri_sugerida="https://seuapp.com/auth/bling/callback", app_existente=None, erro=None),
    )


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request, conectado: bool = True, erro: str = None):
    # ?conectado=false na URL simula integração desligada — útil pra testar o card vermelho
    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context=_ctx(
            request,
            token_status=_token_status_fake(conectado),
            total_nfs_emitidas=42,
            total_atualizacoes=17,
            erro=erro,
        ),
    )


@app.get("/pedidos/", response_class=HTMLResponse)
async def pedidos(request: Request, vazio: bool = False):
    lista = [] if vazio else [_pedido_fake(i) for i in range(1, 8)]
    return templates.TemplateResponse(
        request=request, name="pedidos.html", context=_ctx(request, pedidos=lista, erro=None)
    )


@app.get("/nfs/relatorio-exemplo", response_class=HTMLResponse)
async def relatorio_nf(request: Request):
    # Simula o relatório pós-emissão com 1 sucesso + 1 erro + aviso de e-mail
    relatorio = {
        "sucesso": [{"pedido_id": "2001", "nf_id": "5001"}],
        "erros": [{"pedido_id": "2002", "motivo": "Cliente sem CPF/CNPJ cadastrado."}],
        "aviso_email": None,
    }
    return templates.TemplateResponse(
        request=request,
        name="relatorio_nf.html",
        context=_ctx(request, relatorio=relatorio, email_destino="teste@empresa.com"),
    )


@app.get("/nfs/historico", response_class=HTMLResponse)
async def historico_nf(request: Request, vazio: bool = False):
    operacoes = [] if vazio else [_operacao_nf_fake(i) for i in range(1, 10)]
    return templates.TemplateResponse(
        request=request, name="historico_nf.html", context=_ctx(request, operacoes=operacoes)
    )


@app.get("/produtos/", response_class=HTMLResponse)
async def produtos(request: Request, categoria_id: str = None):
    categorias = [{"id": 1, "descricao": "Camisetas"}, {"id": 2, "descricao": "Calças"}]
    lista_produtos = [_produto_fake(i) for i in range(1, 6)] if categoria_id else []
    return templates.TemplateResponse(
        request=request,
        name="produtos.html",
        context=_ctx(
            request,
            categorias=categorias,
            produtos=lista_produtos,
            categoria_selecionada=categoria_id,
            erro=None,
        ),
    )


@app.get("/produtos/relatorio-exemplo", response_class=HTMLResponse)
async def relatorio_preco(request: Request):
    resultados = [
        {"nome": "Camiseta Azul P", "preco_anterior": 50.0, "preco_novo": 55.0},
        {"nome": "Camiseta Azul M", "preco_anterior": 52.0, "preco_novo": 57.2},
    ]
    erros = [{"nome": "Camiseta Azul G", "preco_anterior": 54.0, "preco_novo": 59.4}]
    return templates.TemplateResponse(
        request=request,
        name="relatorio_preco.html",
        context=_ctx(request, resultados=resultados, erros=erros, percentual=10.0, total=3),
    )


@app.get("/configuracoes/smtp", response_class=HTMLResponse)
async def smtp(request: Request, configurado: bool = True):
    smtp_config = SimpleNamespace(
        servidor="smtp.gmail.com", porta=587, usuario="empresa@gmail.com",
        remetente_email="empresa@gmail.com", ativo=True,
    ) if configurado else None
    return templates.TemplateResponse(
        request=request,
        name="smtp.html",
        context=_ctx(request, smtp_config=smtp_config, aba_ativa="smtp", erro=None, sucesso=None),
    )


@app.get("/configuracoes/fiscais", response_class=HTMLResponse)
async def dados_fiscais(request: Request):
    empresa = SimpleNamespace(nome_empresa="Empresa Fake LTDA", cnpj="12345678000199")
    return templates.TemplateResponse(
        request=request,
        name="dados_fiscais.html",
        context=_ctx(request, empresa=empresa, aba_ativa="fiscais", sucesso=None, erro=None),
    )


@app.get("/configuracoes/usuarios", response_class=HTMLResponse)
async def usuarios(request: Request, vazio: bool = False):
    lista = [] if vazio else [_usuario_fake(i, "Administrador" if i == 1 else "Vendedor") for i in range(1, 6)]
    return templates.TemplateResponse(
        request=request,
        name="usuarios.html",
        context=_ctx(request, usuarios=lista, usuario_logado_id=1, aba_ativa="usuarios", erro=None, sucesso=None),
    )


@app.get("/configuracoes/usuarios/novo", response_class=HTMLResponse)
async def usuarios_novo(request: Request):
    cargos = [SimpleNamespace(id=1, nome="Administrador"), SimpleNamespace(id=2, nome="Vendedor")]
    return templates.TemplateResponse(
        request=request,
        name="usuarios_form.html",
        context=_ctx(request, usuario=None, modo="criar", cargos=cargos, aba_ativa="usuarios", erro=None),
    )


@app.get("/configuracoes/usuarios/{usuario_id}/editar", response_class=HTMLResponse)
async def usuarios_editar(request: Request, usuario_id: int):
    cargos = [SimpleNamespace(id=1, nome="Administrador"), SimpleNamespace(id=2, nome="Vendedor")]
    usuario = _usuario_fake(usuario_id)
    return templates.TemplateResponse(
        request=request,
        name="usuarios_form.html",
        context=_ctx(request, usuario=usuario, modo="editar", cargos=cargos, aba_ativa="usuarios", erro=None, sucesso=None),
    )


@app.get("/configuracoes/setores", response_class=HTMLResponse)
async def setores(request: Request, vazio: bool = False):
    lista = [] if vazio else [
        _cargo_fake(1, "Administrador"),
        _cargo_fake(2, "Vendedor"),
        _cargo_fake(3, "Financeiro"),
    ]
    return templates.TemplateResponse(
        request=request, name="setores.html", context=_ctx(request, setores=lista, aba_ativa="setores", erro=None, sucesso=None)
    )


@app.get("/configuracoes/setores/novo", response_class=HTMLResponse)
async def setores_novo(request: Request):
    permissoes = [
        _permissao_fake(1, "dashboard.visualizar"),
        _permissao_fake(2, "nfs.visualizar"),
        _permissao_fake(3, "nfs.emitir"),
        _permissao_fake(4, "produtos.visualizar"),
        _permissao_fake(5, "produtos.atualizar"),
    ]
    return templates.TemplateResponse(
        request=request,
        name="setores_form.html",
        context=_ctx(request, setor=None, modo="criar", aba_ativa="setores", permissoes=permissoes, permissoes_do_setor=set(), erro=None),
    )


@app.get("/pedido/novo", response_class=HTMLResponse)
async def pedido_novo(request: Request):
    categorias = [{"id": 1, "descricao": "Camisetas"}, {"id": 2, "descricao": "Calças"}]
    return templates.TemplateResponse(
        request=request, name="pedido.html", context=_ctx(request, categorias=categorias)
    )


# ---------------------------------------------------------------------------
# Página índice — lista todas as rotas fake acima, pra não precisar decorar URL
# ---------------------------------------------------------------------------

@app.get("/_index", response_class=HTMLResponse)
async def indice(request: Request):
    rotas = sorted(
        {r.path for r in app.routes if getattr(r, "path", "").startswith(("/dashboard", "/pedidos", "/nfs", "/produtos", "/configuracoes", "/pedido", "/auth"))}
    )
    links = "".join(f'<li><a href="{r}">{r}</a></li>' for r in rotas)
    return HTMLResponse(f"<h1>Páginas disponíveis (mock)</h1><ul>{links}</ul>")
