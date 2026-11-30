"""
routers/expedicao.py — Parte 3: seleção de NFs para expedição.

Guard "expedicao.visualizar" (GET) — a permissão "expedicao.processar"
(mais sensível, dispara o robô) só entra na Parte 4, quando o POST desta
tela alimentar a criação de ExecucaoRobo.
"""

from NEXTSYNC.services import expedicao_service, pdf_merge_service, romaneio_service
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Form
from typing import List

import csv
import io

from functools import partial

from fastapi import BackgroundTasks
from sqlalchemy import select

from NEXTSYNC.db.database import get_db_for_tenant, get_db_public

from fastapi.responses import StreamingResponse, JSONResponse
from NEXTSYNC.dependencies import get_db, get_tenant_context, requer_permissao
from NEXTSYNC.services import token_service

router = APIRouter(dependencies=[Depends(requer_permissao("expedicao.visualizar"))])
templates = Jinja2Templates(directory="templates")


@router.get("/", response_class=HTMLResponse)
async def tela_expedicao(
    request: Request,
    data_inicial: str = None,
    data_final: str = None,
    db: AsyncSession = Depends(get_db),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not access_token:
        return templates.TemplateResponse(
            request=request,
            name="expedicao/listar.html",
            context={
                "nfs": [],
                "data_inicial": data_inicial or "",
                "data_final": data_final or "",
                "erro": "Integração com Bling inativa. Conecte na dashboard.",
            },
        )

    # Primeira carga da tela (sem query params) já vem com período padrão
    # preenchido — evita a tela nascer vazia esperando o usuário filtrar.
    if not data_inicial or not data_final:
        data_inicial, data_final = expedicao_service.periodo_padrao()

    try:
        nfs = await expedicao_service.listar_nfs_para_expedicao(access_token, data_inicial, data_final)
        erro = None
    except ValueError as exc:
        nfs = []
        erro = str(exc)

    return templates.TemplateResponse(
        request=request,
        name="expedicao/listar.html",
        context={
            "nfs": nfs,
            "data_inicial": data_inicial,
            "data_final": data_final,
            "erro": erro,
        },
    )
    
@router.post("/processar", dependencies=[Depends(requer_permissao("expedicao.processar"))])
async def processar_expedicao(
    request: Request,
    nf_ids: List[str] = Form(default=[]),
    db: AsyncSession = Depends(get_db),
):
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    if not nf_ids:
        return RedirectResponse("/expedicao/?erro=nenhuma_nf_selecionada", status_code=303)

    form = await request.form()

    itens: list[dict] = []
    for nf_id in nf_ids:
        volumes_raw = form.get(f"volumes_{nf_id}")
        try:
            volumes = int(volumes_raw) if volumes_raw else 1
        except ValueError:
            volumes = 1
        itens.append({
            "nf_id_bling": nf_id,
            "volumes": volumes,
            "precisa_cce": form.get(f"cce_{nf_id}") == "true",
        })

    resultado = await expedicao_service.processar_itens(itens)

    return templates.TemplateResponse(
        request=request,
        name="expedicao/confirmacao.html",
        context={"itens": resultado.itens_processados},
    )
    
@router.post("/romaneio", dependencies=[Depends(requer_permissao("expedicao.processar"))])
async def gerar_romaneio(
    request: Request,
    nf_ids: List[str] = Form(...),
    db: AsyncSession = Depends(get_db),
):
    """
    Gera o PDF de romaneio (1 página por NF, mesmo arquivo) e devolve como
    download direto — não fica salvo em disco/banco, é gerado sob demanda
    a partir dos dados atuais da Bling.
    """
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not access_token:
        return RedirectResponse("/dashboard?erro=sem_integracao")

    form = await request.form()
    volumes_por_nf = {
        nf_id: int(form.get(f"volumes_{nf_id}") or 1)
        for nf_id in nf_ids
    }

    async for db_public in get_db_public():
        dados_empresa, itens_nf = await expedicao_service.montar_dados_romaneio(
            db_public, access_token, ctx.empresa_id, nf_ids,
        )

    # Injeta o volume informado pelo usuário no form (a Bling não sabe disso)
    for item in itens_nf:
        item["volumes"] = volumes_por_nf.get(item["nf_id_bling"], 1)

    pdf_bytes = romaneio_service.gerar_romaneios_pdf(dados_empresa, itens_nf)

    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=romaneio_expedicao.pdf"},
    )
    
@router.post("/pdf-completo", dependencies=[Depends(requer_permissao("expedicao.processar"))])
async def gerar_pdf_completo(
    request: Request,
    nf_ids: List[str] = Form(...),
    db: AsyncSession = Depends(get_db),
):
    """
    Gera o PDF final mesclado: DANFE + Romaneio (2 etiquetas/folha) por NF,
    na ordem de nf_ids. Este é o arquivo que o colaborador manda pra
    impressão de uma vez só (a CC-e continua fora disso — só texto pra
    colar manualmente no Bling, ver cce_service.py).
    """
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not access_token:
        return RedirectResponse("/dashboard?erro=sem_integracao")

    form = await request.form()
    volumes_por_nf = {nf_id: int(form.get(f"volumes_{nf_id}") or 1) for nf_id in nf_ids}

    async for db_public in get_db_public():
        dados_empresa, itens_nf = await expedicao_service.montar_dados_romaneio(
            db_public, access_token, ctx.empresa_id, nf_ids,
        )

    for item in itens_nf:
        item["volumes"] = volumes_por_nf.get(item["nf_id_bling"], 1)

    pdf_bytes, erros = await pdf_merge_service.gerar_pdf_expedicao_completo(
        access_token, dados_empresa, itens_nf,
    )

    if erros and not pdf_bytes:
        # Todas as NFs falharam — não faz sentido devolver um PDF vazio
        mensagens = "; ".join(f"NF {e['nf_id_bling']}: {e['motivo']}" for e in erros)
        return RedirectResponse(f"/expedicao/?erro=falha_gerar_pdf", status_code=303)

    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=expedicao_completa.pdf"},
    )

@router.get("/enderecos", response_class=HTMLResponse)
async def tela_enderecos(
    request: Request,
    nf_ids: List[str] = Query(default=[]),
    db: AsyncSession = Depends(get_db),
):
    """
    Recebe as NFs via querystring (?nf_ids=123&nf_ids=456...), vindas do
    link na tela de confirmação. Se acessada direto sem nf_ids (ex: usuário
    salvou o link), mostra estado vazio orientando a voltar pra expedição.
    """
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    if not nf_ids:
        return templates.TemplateResponse(
            request=request,
            name="expedicao/enderecos.html",
            context={"enderecos": [], "nf_ids_query": ""},
        )

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not access_token:
        return templates.TemplateResponse(
            request=request,
            name="expedicao/enderecos.html",
            context={"enderecos": [], "nf_ids_query": "", "erro": "Integração com Bling inativa."},
        )

    enderecos = await expedicao_service.montar_enderecos_para_exportacao(access_token, nf_ids)

    return templates.TemplateResponse(
        request=request,
        name="expedicao/enderecos.html",
        context={
            "enderecos": enderecos,
            "nf_ids_query": "&".join(f"nf_ids={nf_id}" for nf_id in nf_ids),
        },
    )


@router.get("/enderecos/exportar")
async def exportar_enderecos_csv(
    request: Request,
    nf_ids: List[str] = Query(default=[]),
    db: AsyncSession = Depends(get_db),
):
    """
    Gera o mesmo conjunto de dados da tela /enderecos, mas como CSV para
    download — preparação para o futuro plug da API Lalamove: por ora o
    colaborador importa esse CSV manualmente em outro sistema/planilha.
    """
    ctx = get_tenant_context(request)
    if ctx is None:
        return RedirectResponse("/auth/login")

    if not nf_ids:
        return RedirectResponse("/expedicao/enderecos", status_code=303)

    access_token = await token_service.get_valid_access_token(db, ctx.usuario_id, ctx.empresa_id)
    if not access_token:
        return RedirectResponse("/dashboard?erro=sem_integracao")

    enderecos = await expedicao_service.montar_enderecos_para_exportacao(access_token, nf_ids)

    buffer_texto = io.StringIO()
    escritor = csv.writer(buffer_texto, delimiter=";")  # ; é mais amigável pro Excel PT-BR
    escritor.writerow([
        "NF", "Cliente", "Endereço", "Número", "Complemento",
        "Bairro", "Município", "UF", "CEP",
    ])
    for item in enderecos:
        escritor.writerow([
            item.get("numero") or "",
            item.get("cliente_nome") or "",
            item.get("endereco") or "",
            item.get("numero_endereco") or "",
            item.get("complemento") or "",
            item.get("bairro") or "",
            item.get("municipio") or "",
            item.get("uf") or "",
            item.get("cep") or "",
        ])

    buffer_bytes = io.BytesIO(buffer_texto.getvalue().encode("utf-8-sig"))  # BOM p/ acentos abrirem certo no Excel

    return StreamingResponse(
        buffer_bytes,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=enderecos_expedicao.csv"},
    )