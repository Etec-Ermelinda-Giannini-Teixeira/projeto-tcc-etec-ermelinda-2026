"""Offline preview for browser checks; never import this from the real app."""
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from NEXTSYNC.codigo_fonte.backend.tests.test_frontend import ROOT, ENV, PAGES, context_for

app = FastAPI()
app.mount('/static', StaticFiles(directory=ROOT / 'static'), name='static')


@app.get('/{path:path}', response_class=HTMLResponse)
def preview(request: Request, path: str):
    template = next((t for t, url in PAGES.items() if url == '/' + path), None)
    if template is None:
        return HTMLResponse('No preview fixture for this route', status_code=404)
    ctx = context_for(template, request.query_params.get('populated') != '0', request)
    if request.query_params.get('erro'):
        ctx['erro'] = request.query_params['erro']
    return HTMLResponse(ENV.get_template(template).render(**ctx))
