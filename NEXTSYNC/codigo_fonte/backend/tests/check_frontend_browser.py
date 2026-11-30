"""Run against the offline preview: python tests/check_frontend_browser.py.

Start first: uvicorn preview_frontend:app --app-dir tests --port 8765
Requires the optional Playwright package and `playwright install chromium`.
"""
import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright, expect
from NEXTSYNC.codigo_fonte.backend.tests.test_frontend import PAGES

BASE = os.environ.get('FRONTEND_PREVIEW_URL', 'http://127.0.0.1:8765')
ARTIFACTS = Path(os.environ.get('FRONTEND_ARTIFACTS', '/tmp/nextsync-browser'))
ARTIFACTS.mkdir(parents=True, exist_ok=True)


def contrast(foreground, background):
    def luminance(color):
        rgb = [int(v) / 255 for v in re.findall(r'\d+', color)[:3]]
        channels = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in rgb]
        return sum(v * factor for v, factor in zip(channels, [.2126, .7152, .0722]))
    lo, hi = sorted([luminance(foreground), luminance(background)])
    return (hi + .05) / (lo + .05)


def main():
    failures = []
    tested = 0
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(viewport={'width': 1440, 'height': 1000}, color_scheme='dark')
        page = context.new_page()
        page.set_default_timeout(8000)
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        # Typography has a local system fallback. No external services are used
        # by this offline check, including Google Fonts or production APIs.
        page.route('https://fonts.googleapis.com/**', lambda route: route.fulfill(content_type='text/css', body=''))
        layout = {'navbar_visivel': True, 'widgets': [
            {'id': 'notas', 'visivel': True, 'titulo': 'Notas fiscais', 'icone': 'bi-receipt', 'href': '/nfs/historico'},
            {'id': 'pedidos', 'visivel': True, 'titulo': 'Pedidos', 'icone': 'bi-cart', 'href': '/pedidos/'},
        ]}
        saved = []

        def hub_layout(route):
            if route.request.method == 'POST':
                saved.append(route.request.post_data_json)
            route.fulfill(json=layout)

        page.route('**/hub/layout', hub_layout)
        page.route('**/hub/widgets/*', lambda route: route.fulfill(json={'status': 'ok', 'principal': '42', 'legenda': 'Este mês', 'itens': []}))
        page.route('**/hub/catalogo', lambda route: route.fulfill(json=layout['widgets']))
        page.route('**/assistente/perguntar', lambda route: route.fulfill(json={'resposta': 'Há 42 notas no período.'}))

        for width in (1440, 390):
            page.set_viewport_size({'width': width, 'height': 1000 if width == 1440 else 844})
            for theme in ('dark', 'light'):
                page.goto(BASE + '/dashboard', wait_until='load')
                page.evaluate('(t) => localStorage.setItem("nextsync-tema", t)', theme)
                for template, path in PAGES.items():
                    errors.clear()
                    response = page.goto(BASE + path, wait_until='load')
                    page.wait_for_timeout(40)
                    tested += 1
                    if response.status != 200:
                        failures.append([template, width, theme, 'HTTP ' + str(response.status)])
                        continue
                    if errors:
                        failures.append([template, width, theme, 'JS: ' + '; '.join(errors)])
                    overflow = page.evaluate('document.documentElement.scrollWidth > innerWidth + 1')
                    if overflow:
                        wide = page.locator('body *').evaluate_all('(es) => es.filter(e => e.getBoundingClientRect().right > innerWidth + 1).slice(0, 6).map(e => e.tagName + "." + e.className)')
                        failures.append([template, width, theme, 'overflow', wide])
                    if template in ('dashboard/index.html', 'produtos/listar.html', 'configuracoes/smtp.html', 'pedido_novo/index.html', 'auth/login.html'):
                        page.screenshot(path=str(ARTIFACTS / f'{template.replace("/", "-")}-{width}-{theme}.png'), full_page=True)

        print(json.dumps({'rendered_views': tested, 'render_failures': failures}, ensure_ascii=False), flush=True)
        page.set_viewport_size({'width': 1440, 'height': 1000})
        page.goto(BASE + '/dashboard', wait_until='load')
        old = page.locator('html').get_attribute('data-theme')
        page.locator('#alternarTema').click()
        new = 'light' if old == 'dark' else 'dark'
        expect(page.locator('html')).to_have_attribute('data-theme', new)
        expect(page.locator('html')).to_have_attribute('data-bs-theme', new)
        page.reload(wait_until='load')
        expect(page.locator('html')).to_have_attribute('data-theme', new)

        for theme in ('dark', 'light'):
            page.goto(BASE + '/auth/login', wait_until='load')
            page.evaluate('(t) => localStorage.setItem("nextsync-tema", t)', theme)
            page.reload(wait_until='load')
            styles = page.evaluate('''() => {
                const input = document.querySelector('#email'), button = document.querySelector('.auth-submit');
                const body = getComputedStyle(document.body), field = getComputedStyle(input), cta = getComputedStyle(button);
                return {text: body.color, background: body.backgroundColor, input: field.color,
                        inputBg: field.backgroundColor, border: field.borderColor,
                        placeholder: getComputedStyle(input, '::placeholder').color,
                        button: cta.color, buttonBg: cta.backgroundColor};
            }''')
            for foreground, background in [('text', 'background'), ('input', 'inputBg'), ('placeholder', 'inputBg'), ('button', 'buttonBg')]:
                assert contrast(styles[foreground], styles[background]) >= 4.5, (theme, foreground, styles)
            assert contrast(styles['border'], styles['inputBg']) >= 3, (theme, styles)
            assert contrast(styles['border'], styles['background']) >= 3, (theme, styles)
            page.locator('#email').focus()
            assert page.locator('#email').evaluate('(e) => getComputedStyle(e).outlineStyle') != 'none'

        page.goto(BASE + '/dashboard', wait_until='load')

        dropdown = page.locator('[data-front-dropdown]').first
        dropdown.click()
        expect(dropdown).to_have_attribute('aria-expanded', 'true')
        expect(page.locator('.dropdown.aberto .dropdown-menu')).to_be_visible()
        page.keyboard.press('ArrowDown')
        expect(page.locator('.dropdown.aberto a').first).to_be_focused()
        page.keyboard.press('Escape')
        expect(dropdown).to_have_attribute('aria-expanded', 'false')
        expect(dropdown).to_be_focused()

        context.add_cookies([{'name': 'navbar_visivel', 'value': '0', 'url': BASE}])
        page.reload(wait_until='load')
        expect(page.locator('#menu-principal')).to_be_hidden()
        page.locator('#btnMenu').click()
        expect(page.locator('#menu-principal')).to_be_visible()
        expect(page.locator('#btnMenu')).to_have_attribute('aria-expanded', 'true')
        page.keyboard.press('Escape')
        expect(page.locator('#menu-principal')).to_be_hidden()
        context.clear_cookies()

        page.goto(BASE + '/securitizacao/simular', wait_until='load')
        page.locator('[data-bs-target="#modalConfirmar"]').click()
        expect(page.locator('#modalConfirmar')).to_be_visible()
        page.locator('#modalConfirmar [data-bs-dismiss="modal"]').last.click()
        expect(page.locator('#modalConfirmar')).to_be_hidden()

        # Intercept POSTs: browser checks must never create NFs or change prices.
        posts = []
        def capture(route):
            posts.append((urlparse(route.request.url).path, route.request.post_data))
            route.fulfill(content_type='text/html', body='<p>Offline form received</p>')
        page.route('**/pedidos/emitir', capture)
        page.goto(BASE + '/pedidos/', wait_until='load')
        page.locator('[name="pedido_ids"]').first.check()
        page.locator('[name="email_destino"]').fill('financeiro@example.com')
        page.locator('form[action="/pedidos/emitir"] button[type="submit"]').click()
        page.wait_for_url('**/pedidos/emitir')
        assert posts and 'pedido_ids=101' in posts[-1][1] and 'email_destino=' in posts[-1][1]

        page.route('**/produtos/atualizar', capture)
        page.goto(BASE + '/produtos/', wait_until='load')
        page.locator('[name="percentual"]').fill('10.5')
        page.locator('form[action="/produtos/atualizar"] button[type="submit"]').click()
        page.wait_for_url('**/produtos/atualizar')
        assert 'categoria_id=1' in posts[-1][1] and 'percentual=10.5' in posts[-1][1]

        page.goto(BASE + '/assistente/', wait_until='load')
        page.locator('#pergunta').fill('Quantas notas emitimos?')
        page.locator('#enviar').click()
        expect(page.locator('#chat')).to_contain_text('Há 42 notas no período.')

        page.goto(BASE + '/hub/', wait_until='load')
        expect(page.locator('#hub-grid .hub-card')).to_have_count(2)
        page.locator('#btn-editar').click()
        page.locator('#hub-grid [data-acao="descer"]').first.click()
        page.locator('#btn-salvar').click()
        expect(page.locator('#btn-editar')).to_be_visible()
        assert saved and saved[-1]['widgets'][0]['id'] == 'pedidos'

        page.route('**/pedido/clientes/buscar?*', lambda route: route.fulfill(json={'clientes': [
            {'id': 10, 'nome': 'Cliente Exemplo', 'documento': '12345678000190'}]}))
        page.route('**/pedido/produtos/buscar?*', lambda route: route.fulfill(json={
            'pagina': 1, 'tem_proxima': False, 'itens': [
                {'id': 20, 'nome': 'Camiseta', 'codigo': 'CAM', 'foto': None,
                 'variacoes': [{'id': 21, 'codigo': 'CAM-M', 'tamanho': 'M', 'preco': 99.9}]}]}))
        orders = []
        def order(route):
            orders.append(route.request.post_data_json)
            route.fulfill(json={'id': 999})
        page.route('**/pedido/criar', order)
        page.on('dialog', lambda dialog: dialog.accept())
        page.goto(BASE + '/pedido/novo', wait_until='load')
        page.locator('#input-busca-cliente').fill('Cliente')
        page.locator('#btn-buscar-cliente').click()
        page.locator('.cliente-card').click()
        expect(page.locator('#etapa-produtos')).to_be_visible()
        page.locator('#input-busca-produto').fill('Camiseta')
        page.locator('#btn-buscar-produto').click()
        page.locator('.input-quantidade').fill('2')
        page.locator('.btn-adicionar-produto').click()
        expect(page.locator('#badge-carrinho')).to_have_text('2')
        page.locator('#btn-finalizar').click()
        page.wait_for_url('**/area-vendedor/')
        assert orders and orders[0]['cliente']['id'] == 10
        assert orders[0]['itens'][0]['quantidade'] == 2
        assert orders[0]['itens'][0]['id_variacao'] == '21'

        browser.close()
    report = {'rendered_views': tested, 'failures': failures, 'interactions': 'theme, menu, keyboard, hidden navbar, modal, invoice form, price form, assistant, hub save, new order'}
    (ARTIFACTS / 'report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    assert not failures


if __name__ == '__main__':
    main()
