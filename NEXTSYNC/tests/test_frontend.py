"""Render production templates and verify their backend contracts offline."""
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.requests import Request

ROOT = Path(__file__).resolve().parents[1]
ENV = Environment(loader=FileSystemLoader(ROOT / 'templates'), autoescape=select_autoescape(['html']))
PAGES = {
    'auth/login.html': '/auth/login',
    'auth/cadastro.html': '/auth/cadastro',
    'auth/bling_configurar.html': '/auth/bling/configurar',
    'dashboard/index.html': '/dashboard',
    'hub/index.html': '/hub/',
    'assistente/index.html': '/assistente/',
    'configuracoes.html': '/configuracoes',
    'configuracoes/smtp.html': '/configuracoes/smtp',
    'configuracoes/dados_fiscais.html': '/configuracoes/fiscais',
    'configuracoes/usuarios/listar.html': '/configuracoes/usuarios/',
    'configuracoes/usuarios/form.html': '/configuracoes/usuarios/novo',
    'configuracoes/setores/listar.html': '/configuracoes/setores/',
    'configuracoes/setores/form.html': '/configuracoes/setores/novo',
    'produtos/listar.html': '/produtos/',
    'produtos/manual.html': '/produtos/manual',
    'produtos/remanejar.html': '/produtos/remanejar',
    'produtos/relatorio_preco.html': '/produtos/atualizar',
    'produtos/relatorio_remanejar.html': '/produtos/remanejar/confirmar',
    'pedidos/listar.html': '/pedidos/',
    'pedidos/relatorio_nf.html': '/pedidos/emitir',
    'pedido_novo/index.html': '/pedido/novo',
    'nfs/historico.html': '/nfs/historico',
    'expedicao/listar.html': '/expedicao/',
    'expedicao/confirmacao.html': '/expedicao/processar',
    'expedicao/enderecos.html': '/expedicao/enderecos',
    'entregas/painel.html': '/entregas/',
    'entregas/registrar.html': '/entregas/1/registrar',
    'prorrogacoes/listar.html': '/prorrogacoes/',
    'prorrogacoes/nova.html': '/prorrogacoes/nova',
    'securitizacao/listar.html': '/securitizacao/',
    'securitizacao/nova.html': '/securitizacao/nova',
    'securitizacao/simulacao.html': '/securitizacao/simular',
    'securitizacao/detalhe.html': '/securitizacao/1',
    'securitizacao/securitizadoras.html': '/securitizacao/securitizadoras',
    'vendedor/completar_cadastro.html': '/vendedor/completar-cadastro',
    'vendedor/pedidos.html': '/area-vendedor/',
}


def context_for(template, populated=False, request=None):
    """Representative router contexts, without importing the database layer."""
    today = date(2026, 11, 12)
    now = datetime(2026, 11, 12, 12, 30)
    req = request or Request({'type': 'http', 'method': 'GET', 'scheme': 'http',
                             'server': ('localhost', 8000), 'path': PAGES[template],
                             'query_string': b'', 'headers': []})
    sec = NS(id=1, nome='Securitizadora Exemplo', email='financeiro@example.com', taxa_padrao=0.1)
    item = NS(id=1, pedido_id_bling='101', numero_nf='3001', nf_id_bling='501',
              cliente_nome='Cliente Exemplo', valor=1000, vencimento=today,
              prazo_entrega=today, numero_boleto='3001-01', status_nf='sucesso',
              data_emissao=today, pedido_id='101', numero='101', cliente='Cliente Exemplo',
              dias=10, desagio=10, liquido=990)
    op = NS(id=1, securitizadora=sec, taxa_dia=0.1, status='concluida',
            valor_bruto=1000, valor_desagio=10, valor_liquido=990, data_operacao=today,
            itens=[item] if populated else [])
    item.operacao = op
    pedido = {'id': 101, 'numero': '101', 'data': '2026-11-12', 'total': 1000,
              'totalVenda': 1000, 'contato': {'nome': 'Cliente Exemplo'},
              'situacao': {'id': 6, 'nome': 'Em aberto'}}
    produto = NS(id=1, codigo='CAM-001', nome='Camiseta Exemplo', preco=99.90, situacao='A')
    cargo = NS(id=1, nome='Administrador', eh_vendedor=False, total_usuarios=1)
    usuario = NS(id=1, nome='Pessoa Exemplo', email='usuario@example.com',
                 cargo=cargo, cargo_id=1, status='ativo')
    result = dict(
        request=req, erro=None, sucesso=None, hoje=today, data_base=today,
        data_inicial='2026-11-05', data_final='2026-11-12',
        token_status=NS(ativo=populated, expires_at=now),
        total_nfs_emitidas=42 if populated else 0, total_atualizacoes=17 if populated else 0,
        entregas_atrasadas=2 if populated else 0,
        empresa=NS(nome_empresa='Empresa Exemplo', cnpj='12345678000190'),
        config=None, smtp_config=None, app_existente=None, redirect_uri_sugerida='https://example.com/auth/bling/callback',
        aba_ativa='smtp', usuarios=[usuario] if populated else [], usuario=None,
        modo='criar', cargos=[cargo], setores=[cargo] if populated else [], setor=None,
        eh_admin=False, permissoes=[], permissoes_do_setor=set(), vinculo=None,
        categorias=[NS(id=1, descricao='Camisetas')], categoria_selecionada='1' if populated else '',
        produtos=[produto] if populated else [], origem_id='1',
        pedidos=[pedido] if populated else [], nfs=[], enderecos=[], nf_ids_query='',
        itens=[item] if populated else [], item=item, grupos=[], historico=[], nf_id='501',
        rascunho='Pedido de prorrogação', securitizadoras=[sec] if populated else [],
        securitizadora=sec, taxa_dia=0.1, pedido_ids=['101'] if populated else [],
        r=NS(itens=[item] if populated else [], bruto=1000, desagio=10, liquido=990),
        op=op, duracao=65, operacoes=[], avisos=[],
        resumo=NS(bruto=1000, desagio=10, liquido=990, total=1, processando=0, concluidas=1, erros=0),
        cont=NS(entregue=1, pendente=2, atrasada=0),
        pag=NS(paginas=2, pagina=1, total=25), qs='', q='', status='', opcoes_status=[],
        n_ok=0, n_erro=0, percentual=10, total=0, resultados=[], erros=[],
        relatorio=NS(sucesso=[], erros=[], aviso_email=None), email_destino='financeiro@example.com',
        eh_vendedor=False, pode_atualizar_situacao=True, etapas=[],
        vendedores_disponiveis=[], id_vendedor_selecionado=None, vendedor_nome='',
    )
    # This route returns 404 before rendering if no titles exist for the NF.
    if template == 'prorrogacoes/nova.html':
        result['itens'] = [item]
    return result


class Tags(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


@pytest.mark.parametrize('template', PAGES)
@pytest.mark.parametrize('populated', [False, True])
def test_templates_render_with_local_assets(template, populated):
    html = ENV.get_template(template).render(**context_for(template, populated))
    assert '<html lang="pt-BR">' in html
    for tag, attrs in Tags(html).tags:
        url = attrs.get('src') if tag == 'script' else attrs.get('href') if tag == 'link' else None
        if url and url.startswith('/static/'):
            assert (ROOT / url.lstrip('/')).is_file(), (template, url)
    assert '../dashboard/dashboard.html' not in html


@pytest.mark.parametrize('active,nfs,prices,steps', [(False, 0, 0, 0), (True, 0, 0, 1), (True, 42, 17, 3)])
def test_dashboard_uses_real_state(active, nfs, prices, steps):
    ctx = context_for('dashboard/index.html', active)
    ctx.update(total_nfs_emitidas=nfs, total_atualizacoes=prices)
    html = ENV.get_template('dashboard/index.html').render(**ctx)
    assert f'{steps} de 3' in html
    assert f'>{nfs}</span>' in html
    assert f'>{prices}</span>' in html
    assert ('action="/auth/bling/desconectar"' in html) == active
    assert ('href="/auth/bling/conectar"' in html) == (not active)


def test_dashboard_escapes_external_error():
    ctx = context_for('dashboard/index.html')
    ctx['erro'] = '<script>alert(1)</script>'
    html = ENV.get_template('dashboard/index.html').render(**ctx)
    assert '<script>alert(1)</script>' not in html
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in html


@pytest.mark.parametrize('populated', [False, True])
def test_completed_setup_is_collapsed_but_still_available(populated):
    tags = Tags(ENV.get_template('dashboard/index.html').render(**context_for('dashboard/index.html', populated))).tags
    details = next(attrs for tag, attrs in tags if tag == 'details' and attrs.get('class') == 'setup-checklist')
    assert ('open' in details) == (not populated)


@pytest.mark.parametrize('template,action,fields', [
    ('auth/login.html', '/auth/login', {'email', 'senha', 'cnpj'}),
    ('pedidos/listar.html', '/pedidos/emitir', {'pedido_ids', 'email_destino', 'data_base'}),
    ('produtos/listar.html', '/produtos/atualizar', {'categoria_id', 'percentual'}),
    ('securitizacao/simulacao.html', '/securitizacao/confirmar', {'pedido_ids', 'data_base', 'securitizadora_id', 'taxa_dia'}),
])
def test_post_contracts(template, action, fields):
    tags = Tags(ENV.get_template(template).render(**context_for(template, True))).tags
    assert any(tag == 'form' and attrs.get('action') == action and attrs.get('method', '').lower() == 'post' for tag, attrs in tags)
    names = {attrs.get('name') for tag, attrs in tags if tag in {'input', 'select', 'textarea'}}
    assert fields <= names
