# db/init_db.py
import logging
from sqlalchemy import text
from NEXTSYNC.db.database import engine

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def garantir_funcoes_banco():
    """
    Roda na inicialização do app para garantir que a função PL/pgSQL
    public.criar_schema_tenant exista no Postgres.

    IMPORTANTE: as tabelas aqui dentro precisam bater EXATAMENTE com as
    colunas/tipos/constraints definidas em db/models.py — se você alterar um
    Column lá, tem que replicar aqui manualmente.

    MUDANÇAS DA PARTE 1:
      - Removidas as 4 tabelas sem uso: rotinas_tarefas, expedicao_lalamove,
        relatorios_desempenho_marketplace e logs_auditoria_sistema.
      - O seed de permissões SAIU daqui. Agora vive em
        db/permissoes_seed.py (fonte única) e é aplicado por
        database.criar_schema_tenant() e no startup (todos os tenants).
      - Tabelas novas das próximas partes entram aqui. Como o banco será
        resetado, não há migração de tenants antigos.
    """

    sql_criar_funcao = text("""
    CREATE OR REPLACE FUNCTION public.criar_schema_tenant(p_schema_name TEXT)
    RETURNS VOID AS $$
    BEGIN
        -- 1. Cria o schema para a nova empresa
        EXECUTE format('CREATE SCHEMA IF NOT EXISTS %I', p_schema_name);

        -- 2. Redireciona a sessão atual temporariamente para o novo schema
        EXECUTE format('SET LOCAL search_path TO %I', p_schema_name);

        -- =========================================================
        -- 3. TABELAS DO TENANT (9 tabelas — espelham db/models.py)
        -- =========================================================

        -- 1. cargos
        EXECUTE '
            CREATE TABLE IF NOT EXISTS cargos (
                id SERIAL PRIMARY KEY,
                nome VARCHAR(100) NOT NULL,
                descricao TEXT,
                eh_vendedor BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ';

        -- 2. permissoes (o conteúdo é preenchido por db/permissoes_seed.py)
        EXECUTE '
            CREATE TABLE IF NOT EXISTS permissoes (
                id SERIAL PRIMARY KEY,
                chave VARCHAR(100) NOT NULL UNIQUE,
                descricao VARCHAR(255)
            )
        ';

        -- 3. cargo_permissoes (N:N, PK composta)
        EXECUTE '
            CREATE TABLE IF NOT EXISTS cargo_permissoes (
                cargo_id INTEGER NOT NULL REFERENCES cargos(id) ON DELETE CASCADE,
                permissao_id INTEGER NOT NULL REFERENCES permissoes(id) ON DELETE CASCADE,
                PRIMARY KEY (cargo_id, permissao_id)
            )
        ';

        -- 4. usuarios
        EXECUTE '
            CREATE TABLE IF NOT EXISTS usuarios (
                id SERIAL PRIMARY KEY,
                cargo_id INTEGER REFERENCES cargos(id) ON DELETE SET NULL,
                nome VARCHAR(150) NOT NULL,
                email VARCHAR(255) NOT NULL UNIQUE,
                senha_hash VARCHAR(255) NOT NULL,
                status VARCHAR(20) DEFAULT ''ativo'' NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT ck_usuarios_status CHECK (status IN (''ativo'', ''inativo''))
            )
        ';

        -- 5. bling_tokens
        EXECUTE '
            CREATE TABLE IF NOT EXISTS bling_tokens (
                id SERIAL PRIMARY KEY,
                usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                access_token TEXT NOT NULL,
                refresh_token TEXT NOT NULL,
                expires_at TIMESTAMP NOT NULL,
                ativo BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ';

        -- 6. operacoes_pedidos_nfs
        EXECUTE '
            CREATE TABLE IF NOT EXISTS operacoes_pedidos_nfs (
                id SERIAL PRIMARY KEY,
                usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                pedido_id_bling VARCHAR(50),
                numero_pedido VARCHAR(50),
                nf_id_bling VARCHAR(50),
                numero_nf VARCHAR(50),
                status_operacao VARCHAR(10) NOT NULL,
                erro_descricao TEXT,
                email_enviado VARCHAR(255),
                arquivo_canhoto_url VARCHAR(255),
                data_faturamento TIMESTAMP,
                data_baixa_canhoto TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT ck_operacoes_status CHECK (status_operacao IN (''sucesso'',''erro'',''pendente''))
            )
        ';

        -- 7. atualizacoes_lote (JSONB nativo do Postgres)
        EXECUTE '
            CREATE TABLE IF NOT EXISTS atualizacoes_lote (
                id SERIAL PRIMARY KEY,
                usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                tipo_operacao VARCHAR(10) NOT NULL,
                total_itens_processados INTEGER NOT NULL DEFAULT 0,
                status VARCHAR(10) NOT NULL,
                detalhes_json JSONB,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT ck_lote_tipo CHECK (tipo_operacao IN (''preco'',''produto'',''categoria'',''estoque'')),
                CONSTRAINT ck_lote_status CHECK (status IN (''sucesso'',''parcial'',''erro''))
            )
        ';

        -- 8. configuracoes_smtp
        EXECUTE '
            CREATE TABLE IF NOT EXISTS configuracoes_smtp (
                id SERIAL PRIMARY KEY,
                smtp_host VARCHAR(255) NOT NULL,
                smtp_port INTEGER NOT NULL DEFAULT 587,
                smtp_usuario VARCHAR(255) NOT NULL,
                senha_criptografada TEXT NOT NULL,
                email_remetente VARCHAR(255) NOT NULL,
                ativo BOOLEAN NOT NULL DEFAULT TRUE,
                criado_por_id INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ';

        -- 9. vendedores_bling
        EXECUTE '
            CREATE TABLE IF NOT EXISTS vendedores_bling (
                id SERIAL PRIMARY KEY,
                usuario_id INTEGER NOT NULL UNIQUE REFERENCES usuarios(id) ON DELETE CASCADE,
                id_vendedor_bling VARCHAR(50) NOT NULL,
                nome VARCHAR(150),
                contato VARCHAR(100),
                comissao NUMERIC(5, 2),
                cadastro_completo BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ';

    END;
    $$ LANGUAGE plpgsql;
    """)

    async with engine.begin() as conn:
        await conn.execute(sql_criar_funcao)
        logger.info("Função public.criar_schema_tenant verificada/atualizada (9 tabelas).")


async def garantir_tabela_cadastros_pendentes():
    """
    Cria public.cadastros_pendentes se ainda não existir.
    (main.py já inclui CadastroPendente no create_all do startup, então esta
    função é redundante — mantida só como utilitário avulso.)
    """
    from NEXTSYNC.db.models import CadastroPendente

    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: CadastroPendente.__table__.create(sync_conn, checkfirst=True)
        )
        logger.info("Tabela public.cadastros_pendentes verificada/criada com sucesso.")
