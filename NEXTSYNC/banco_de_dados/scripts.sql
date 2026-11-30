-- NextSYNC — instalação PostgreSQL em banco NOVO de desenvolvimento.
-- Não execute em produção. Não contém dados, tokens ou credenciais.
-- A aplicação também inicializa tabelas e sincroniza permissões no startup.
BEGIN;
CREATE TABLE IF NOT EXISTS public.empresas (
 id SERIAL PRIMARY KEY, nome_empresa VARCHAR(200) NOT NULL,
 cnpj VARCHAR(18) NOT NULL UNIQUE, schema_name VARCHAR(63) NOT NULL UNIQUE,
 data_cad TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS public.bling_apps (
 id SERIAL PRIMARY KEY, empresa_id INTEGER NOT NULL UNIQUE REFERENCES public.empresas(id) ON DELETE CASCADE,
 client_id VARCHAR(255) NOT NULL, client_secret VARCHAR(255) NOT NULL,
 redirect_uri VARCHAR(255) NOT NULL, configurado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS public.cadastros_pendentes (
 id SERIAL PRIMARY KEY, token VARCHAR(100) NOT NULL UNIQUE, nome_empresa VARCHAR(255) NOT NULL,
 cnpj VARCHAR(14) NOT NULL, nome VARCHAR(255) NOT NULL, email VARCHAR(255) NOT NULL,
 senha_hash VARCHAR(255) NOT NULL, criado_em TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
 expira_em TIMESTAMP NOT NULL
);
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
    $$ LANGUAGE plpgsql;;
-- O schema abaixo é um exemplo isolado para estudo, não cadastra empresa ou usuário.
SELECT public.criar_schema_tenant('empresa_exemplo');
SET LOCAL search_path TO empresa_exemplo;
CREATE TABLE IF NOT EXISTS securitizadoras (
            id SERIAL PRIMARY KEY,
            nome VARCHAR(150) NOT NULL,
            email VARCHAR(255) NOT NULL,
            taxa_padrao NUMERIC(8,4) NOT NULL DEFAULT 0,
            ativo BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

CREATE TABLE IF NOT EXISTS operacoes_securitizacao (
            id SERIAL PRIMARY KEY,
            securitizadora_id INTEGER NOT NULL REFERENCES securitizadoras(id),
            usuario_id INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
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
        );

CREATE TABLE IF NOT EXISTS operacao_itens (
            id SERIAL PRIMARY KEY,
            operacao_id INTEGER NOT NULL REFERENCES operacoes_securitizacao(id) ON DELETE CASCADE,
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
        );

CREATE TABLE IF NOT EXISTS prorrogacoes (
            id SERIAL PRIMARY KEY,
            item_id INTEGER REFERENCES operacao_itens(id) ON DELETE SET NULL,
            nf_id_bling VARCHAR(50),
            cliente_nome VARCHAR(200),
            vencimento_original DATE NOT NULL,
            novo_vencimento DATE NOT NULL,
            mensagem TEXT NOT NULL,
            enviado_para VARCHAR(255) NOT NULL,
            usuario_id INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
ALTER TABLE operacao_itens ADD COLUMN IF NOT EXISTS numero_boleto VARCHAR(30);
ALTER TABLE operacoes_pedidos_nfs ADD COLUMN IF NOT EXISTS operacao_id INTEGER REFERENCES operacoes_securitizacao(id) ON DELETE SET NULL;
CREATE TABLE IF NOT EXISTS usuario_preferencias (
 usuario_id INTEGER PRIMARY KEY REFERENCES usuarios(id) ON DELETE CASCADE,
 navbar_visivel BOOLEAN NOT NULL DEFAULT TRUE, hub_widgets JSONB,
 updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS pedido_situacao_operacional (
 pedido_id_bling VARCHAR(50) PRIMARY KEY, situacao VARCHAR(40) NOT NULL,
 usuario_id INTEGER REFERENCES usuarios(id) ON DELETE SET NULL, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO permissoes (chave, descricao) VALUES
('dashboard.visualizar', 'Acessar o dashboard principal'),
('nfs.visualizar', 'Ver pedidos e histórico de NFs'),
('nfs.emitir', 'Emitir notas fiscais em massa'),
('produtos.visualizar', 'Ver produtos e categorias'),
('produtos.atualizar', 'Atualizar preços em massa'),
('configuracoes.gerenciar', 'Gerenciar configurações da empresa (SMTP, etc.)'),
('usuarios.gerenciar', 'Criar, editar, resetar senha e ativar/inativar usuários'),
('pedidos.criar', 'Montar pedidos selecionando cliente e produtos'),
('pedidos.visualizar_area_vendedor', 'Acessar a Área do Vendedor (acompanhar pedidos e, se aplicável, filtrar por vendedor)'),
('expedicao.visualizar', 'Ver a tela de expedição (selecionar NFs, acompanhar romaneio)'),
('expedicao.processar', 'Gerar texto de CC-e, PDFs de expedição e romaneios'),
('operacoes.visualizar', 'Ver o relatório interativo de acompanhamento'),
('operacoes.criar', 'Sincronizar dados com o Bling e gerar operações'),
('pedidos.visualizar', 'Ver pedidos sincronizados e seus detalhes'),
('pedidos.editar', 'Editar dados operacionais do pedido (observações, cancelamento)'),
('produtos.acompanhamento', 'Ver status operacional dos produtos e a lista consolidada'),
('produtos.status', 'Alterar o status operacional dos itens do pedido'),
('lotes.visualizar', 'Ver lotes e prioridades'),
('lotes.criar', 'Criar lotes'),
('lotes.editar', 'Alterar lote, prioridade e posição dos pedidos'),
('entregas.visualizar', 'Ver entregas e canhotos'),
('entregas.registrar', 'Registrar entrega e anexar canhoto'),
('securitizacao.visualizar', 'Ver securitizadoras e operações'),
('securitizacao.criar', 'Simular e criar operações de securitização'),
('prorrogacoes.visualizar', 'Ver prorrogações de vencimento'),
('prorrogacoes.criar', 'Registrar prorrogações de vencimento'),
('assistente.visualizar', 'Usar o assistente de IA (somente leitura)'),
('pedidos.atualizar_situacao', 'Alterar a situação operacional do pedido na Área do Vendedor')
ON CONFLICT (chave) DO UPDATE SET descricao=EXCLUDED.descricao;
COMMIT;
-- Cadastre a empresa pela interface para criar seu schema e administrador reais.
