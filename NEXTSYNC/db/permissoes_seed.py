"""
db/permissoes_seed.py — Fonte ÚNICA das permissões do sistema.

Antes, as permissões ficavam hardcoded dentro do SQL de criar_schema_tenant()
(db/init_db.py). Isso significava que uma permissão nova só existia em
empresas criadas DEPOIS dela, e que o Administrador nunca a recebia sozinho.

Agora:
  - PERMISSOES_PADRAO é a lista oficial. Toda parte nova do roadmap só
    adiciona linhas aqui.
  - sincronizar_schema() insere/atualiza as permissões de UM schema e
    garante que o cargo "Administrador" tenha TODAS elas.
  - sincronizar_todos_tenants() roda no startup (main.py) e aplica isso em
    todas as empresas já cadastradas.
  - database.criar_schema_tenant() chama sincronizar_schema() logo após
    criar o schema novo, então empresa nova já nasce com tudo.

As queries usam o schema qualificado ("schema".tabela) em vez de search_path,
então funcionam com qualquer sessão (inclusive a de public).
"""

import logging
import re

from sqlalchemy import text

logger = logging.getLogger(__name__)

_SCHEMA_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")

PERMISSOES_PADRAO: list[tuple[str, str]] = [
    # ── Já existentes ────────────────────────────────────────────────────
    ("dashboard.visualizar",  "Acessar o dashboard principal"),
    ("nfs.visualizar",        "Ver pedidos e histórico de NFs"),
    ("nfs.emitir",            "Emitir notas fiscais em massa"),
    ("produtos.visualizar",   "Ver produtos e categorias"),
    ("produtos.atualizar",    "Atualizar preços em massa"),
    ("configuracoes.gerenciar", "Gerenciar configurações da empresa (SMTP, etc.)"),
    ("usuarios.gerenciar",    "Criar, editar, resetar senha e ativar/inativar usuários"),
    ("pedidos.criar",         "Montar pedidos selecionando cliente e produtos"),
    ("pedidos.visualizar_area_vendedor",
     "Acessar a Área do Vendedor (acompanhar pedidos e, se aplicável, filtrar por vendedor)"),
    ("expedicao.visualizar",  "Ver a tela de expedição (selecionar NFs, acompanhar romaneio)"),
    ("expedicao.processar",   "Gerar texto de CC-e, PDFs de expedição e romaneios"),
    # ── Roadmap (Fase 27) ────────────────────────────────────────────────
    ("operacoes.visualizar",  "Ver o relatório interativo de acompanhamento"),
    ("operacoes.criar",       "Sincronizar dados com o Bling e gerar operações"),
    ("pedidos.visualizar",    "Ver pedidos sincronizados e seus detalhes"),
    ("pedidos.editar",        "Editar dados operacionais do pedido (observações, cancelamento)"),
    ("produtos.acompanhamento", "Ver status operacional dos produtos e a lista consolidada"),
    ("produtos.status",       "Alterar o status operacional dos itens do pedido"),
    ("lotes.visualizar",      "Ver lotes e prioridades"),
    ("lotes.criar",           "Criar lotes"),
    ("lotes.editar",          "Alterar lote, prioridade e posição dos pedidos"),
    ("entregas.visualizar",   "Ver entregas e canhotos"),
    ("entregas.registrar",    "Registrar entrega e anexar canhoto"),
    ("securitizacao.visualizar", "Ver securitizadoras e operações"),
    ("securitizacao.criar",   "Simular e criar operações de securitização"),
    ("prorrogacoes.visualizar", "Ver prorrogações de vencimento"),
    ("prorrogacoes.criar",    "Registrar prorrogações de vencimento"),
    ("assistente.visualizar", "Usar o assistente de IA (somente leitura)"),
    ("pedidos.atualizar_situacao", "Alterar a situação operacional do pedido na Área do Vendedor"),
]

def _ddl_securitizacao(s: str) -> list[str]:
    """DDL idempotente das tabelas de securitização/entregas (um statement por item)."""
    return [
        f'''CREATE TABLE IF NOT EXISTS "{s}".securitizadoras (
            id SERIAL PRIMARY KEY,
            nome VARCHAR(150) NOT NULL,
            email VARCHAR(255) NOT NULL,
            taxa_padrao NUMERIC(8,4) NOT NULL DEFAULT 0,
            ativo BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )''',
        f'''CREATE TABLE IF NOT EXISTS "{s}".operacoes_securitizacao (
            id SERIAL PRIMARY KEY,
            securitizadora_id INTEGER NOT NULL REFERENCES "{s}".securitizadoras(id),
            usuario_id INTEGER REFERENCES "{s}".usuarios(id) ON DELETE SET NULL,
            data_operacao DATE NOT NULL,
            taxa_dia NUMERIC(8,4) NOT NULL,
            valor_bruto NUMERIC(14,2) NOT NULL DEFAULT 0,
            valor_desagio NUMERIC(14,2) NOT NULL DEFAULT 0,
            valor_liquido NUMERIC(14,2) NOT NULL DEFAULT 0,
            status VARCHAR(20) NOT NULL DEFAULT 'processando',
            inicio_em TIMESTAMP,
            fim_em TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT ck_op_sec_status CHECK (status IN ('processando','concluida','parcial','erro'))
        )''',
        f'''CREATE TABLE IF NOT EXISTS "{s}".operacao_itens (
            id SERIAL PRIMARY KEY,
            operacao_id INTEGER NOT NULL REFERENCES "{s}".operacoes_securitizacao(id) ON DELETE CASCADE,
            pedido_id_bling VARCHAR(50) NOT NULL,
            nf_id_bling VARCHAR(50),
            numero_nf VARCHAR(50),
            cliente_nome VARCHAR(200),
            valor NUMERIC(14,2) NOT NULL,
            vencimento DATE NOT NULL,
            prazo_entrega DATE NOT NULL,
            desagio NUMERIC(14,2) NOT NULL DEFAULT 0,
            status_nf VARCHAR(10) NOT NULL DEFAULT 'pendente',
            erro_descricao TEXT,
            status_entrega VARCHAR(10) NOT NULL DEFAULT 'pendente',
            entregue_em TIMESTAMP,
            recebido_por VARCHAR(150),
            meio_entrega VARCHAR(100),
            canhoto BYTEA,
            canhoto_tipo VARCHAR(50),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT ck_item_status_nf CHECK (status_nf IN ('pendente','sucesso','erro')),
            CONSTRAINT ck_item_entrega CHECK (status_entrega IN ('pendente','entregue'))
        )''',
    ]

def _ddl_prorrogacoes(s: str) -> list[str]:
    return [
        f'''CREATE TABLE IF NOT EXISTS "{s}".prorrogacoes (
            id SERIAL PRIMARY KEY,
            item_id INTEGER REFERENCES "{s}".operacao_itens(id) ON DELETE SET NULL,
            nf_id_bling VARCHAR(50),
            cliente_nome VARCHAR(200),
            vencimento_original DATE NOT NULL,
            novo_vencimento DATE NOT NULL,
            mensagem TEXT NOT NULL,
            enviado_para VARCHAR(255) NOT NULL,
            usuario_id INTEGER REFERENCES "{s}".usuarios(id) ON DELETE SET NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )''',
    ]

# DDL das tabelas de operações. {s} vira o schema já validado e entre aspas.
# Fica aqui (e não em criar_schema_tenant) para alcançar também os tenants
# existentes no startup, igual a usuario_preferencias.
_DDL_OPERACOES: list[str] = [
    """CREATE TABLE IF NOT EXISTS {s}.securitizadoras (
        id SERIAL PRIMARY KEY,
        nome VARCHAR(150) NOT NULL,
        taxa_padrao NUMERIC(10, 6) NOT NULL DEFAULT 0,
        ativo BOOLEAN NOT NULL DEFAULT TRUE,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS {s}.operacoes (
        id SERIAL PRIMARY KEY,
        usuario_id INTEGER REFERENCES {s}.usuarios(id) ON DELETE SET NULL,
        securitizadora_id INTEGER REFERENCES {s}.securitizadoras(id) ON DELETE SET NULL,
        data_base DATE NOT NULL,
        taxa_desagio NUMERIC(10, 6) NOT NULL DEFAULT 0,
        total_nfs NUMERIC(14, 2) NOT NULL DEFAULT 0,
        total_desagio NUMERIC(14, 2) NOT NULL DEFAULT 0,
        email_destino VARCHAR(255),
        status VARCHAR(20) NOT NULL DEFAULT 'processando',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT ck_operacoes_status CHECK (status IN ('processando','sucesso','parcial','erro'))
    )""",
    """CREATE TABLE IF NOT EXISTS {s}.operacao_itens (
        id SERIAL PRIMARY KEY,
        operacao_id INTEGER NOT NULL REFERENCES {s}.operacoes(id) ON DELETE CASCADE,
        pedido_id_bling VARCHAR(50) NOT NULL,
        numero_pedido VARCHAR(50),
        cliente_nome VARCHAR(255),
        nf_id_bling VARCHAR(50),
        valor_nf NUMERIC(14, 2) NOT NULL DEFAULT 0,
        data_emissao DATE,
        dias INTEGER NOT NULL DEFAULT 0,
        desagio NUMERIC(14, 2) NOT NULL DEFAULT 0,
        status VARCHAR(10) NOT NULL DEFAULT 'pendente',
        erro_descricao TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT ck_operacao_itens_status CHECK (status IN ('pendente','sucesso','erro'))
    )""",
    # Um pedido só pode ter UM item com sucesso — trava duplicidade de NF no banco.
    """CREATE UNIQUE INDEX IF NOT EXISTS ux_operacao_itens_pedido_sucesso
        ON {s}.operacao_itens (pedido_id_bling) WHERE status = 'sucesso'""",
    """CREATE INDEX IF NOT EXISTS ix_operacao_itens_operacao
        ON {s}.operacao_itens (operacao_id)""",
]


async def sincronizar_schema(db, schema_name: str) -> None:
    """
    Garante, dentro de UM schema de tenant:
      1. todas as permissões de PERMISSOES_PADRAO existem (e com a descrição atual);
      2. o cargo "Administrador" (se já existir) tem todas elas.

    Idempotente — pode rodar quantas vezes quiser. NÃO faz commit: quem
    chama decide (assim cabe dentro de uma transação maior, se precisar).
    """
    if not _SCHEMA_RE.fullmatch(schema_name or ""):
        raise ValueError(f"schema_name inválido: {schema_name!r}")
    
    for ddl in _ddl_securitizacao(schema_name) + _ddl_prorrogacoes(schema_name):
        await db.execute(text(ddl))

    # Lote 2: número do boleto e vínculo NF ↔ operação (idempotente)
    await db.execute(text(
        f'ALTER TABLE "{schema_name}".operacao_itens ADD COLUMN IF NOT EXISTS numero_boleto VARCHAR(30)'
    ))
    await db.execute(text(
        f'ALTER TABLE "{schema_name}".operacoes_pedidos_nfs ADD COLUMN IF NOT EXISTS operacao_id INTEGER '
        f'REFERENCES "{schema_name}".operacoes_securitizacao(id) ON DELETE SET NULL'
    ))

    # Tabela de preferências do hub — criada aqui (e não em criar_schema_tenant)
    # para alcançar também os tenants já existentes no startup.
    await db.execute(
        text(
            f'CREATE TABLE IF NOT EXISTS "{schema_name}".usuario_preferencias ('
            f'usuario_id INTEGER PRIMARY KEY REFERENCES "{schema_name}".usuarios(id) ON DELETE CASCADE, '
            "navbar_visivel BOOLEAN NOT NULL DEFAULT TRUE, "
            "hub_widgets JSONB, "
            "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
    )
    await db.execute(text(
        f'CREATE TABLE IF NOT EXISTS "{schema_name}".pedido_situacao_operacional ('
        "pedido_id_bling VARCHAR(50) PRIMARY KEY, "
        "situacao VARCHAR(40) NOT NULL, "
        f'usuario_id INTEGER REFERENCES "{schema_name}".usuarios(id) ON DELETE SET NULL, '
        "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
    ))
    for chave, descricao in PERMISSOES_PADRAO:
        await db.execute(
            text(
                f'INSERT INTO "{schema_name}".permissoes (chave, descricao) '
                "VALUES (:chave, :descricao) "
                "ON CONFLICT (chave) DO UPDATE SET descricao = EXCLUDED.descricao"
            ),
            {"chave": chave, "descricao": descricao},
        )

    await db.execute(
        text(
            f'INSERT INTO "{schema_name}".cargo_permissoes (cargo_id, permissao_id) '
            f'SELECT c.id, p.id FROM "{schema_name}".cargos c '
            f'CROSS JOIN "{schema_name}".permissoes p '
            "WHERE c.nome = 'Administrador' "
            "ON CONFLICT DO NOTHING"
        )
    )


async def sincronizar_todos_tenants() -> None:
    """
    Roda no startup: aplica sincronizar_schema() em todas as empresas.
    Falha em um tenant é logada e NÃO derruba o app nem os outros tenants.
    """
    # Import local: db.database importa este módulo (criar_schema_tenant),
    # então importar no topo criaria um ciclo.
    from NEXTSYNC.db.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        resultado = await db.execute(text("SELECT schema_name FROM public.empresas"))
        schemas = [linha[0] for linha in resultado.all()]

    for schema in schemas:
        try:
            async with AsyncSessionLocal() as db:
                await sincronizar_schema(db, schema)
                await db.commit()
        except Exception as exc:
            logger.warning("Falha ao sincronizar permissões do schema %s: %s", schema, exc)

    logger.info("Permissões sincronizadas em %d tenant(s).", len(schemas))
