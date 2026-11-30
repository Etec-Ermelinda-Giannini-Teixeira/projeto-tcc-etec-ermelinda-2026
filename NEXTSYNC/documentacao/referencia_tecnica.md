# NextSYNC — Plataforma de Automação Bling

Sistema web **multi-empresa (multi-tenant)** integrado ao **Bling ERP (API v3)** para uma operação de vendas B2B: emissão de NF-e em massa, atualização de preços, montagem de pedidos, expedição, operações com securitizadora, entregas, prorrogações de vencimento e um assistente de IA somente leitura.

## Sumário

- [NextSYNC — Plataforma de Automação Bling](#nextsync--plataforma-de-automação-bling)
  - [Sumário](#sumário)
  - [1. Módulos](#1-módulos)
  - [2. Tecnologias](#2-tecnologias)
  - [3. Arquitetura](#3-arquitetura)
  - [4. Multi-tenant](#4-multi-tenant)
  - [5. Cadastro, login e OAuth Bling](#5-cadastro-login-e-oauth-bling)
  - [6. Permissões, setores e usuários](#6-permissões-setores-e-usuários)
  - [7. Telas e regras](#7-telas-e-regras)
    - [Emitir NFs (`/pedidos/`)](#emitir-nfs-pedidos)
    - [Preços](#preços)
    - [Remanejar categoria](#remanejar-categoria)
    - [Novo pedido](#novo-pedido)
    - [Área do Vendedor](#área-do-vendedor)
    - [Expedição](#expedição)
    - [Operações de securitização (`/securitizacao/`)](#operações-de-securitização-securitizacao)
    - [Entregas](#entregas)
    - [Prorrogações](#prorrogações)
    - [Assistente (`/assistente/`)](#assistente-assistente)
    - [Configurações](#configurações)
  - [8. Banco de dados](#8-banco-de-dados)
  - [9. Variáveis de ambiente](#9-variáveis-de-ambiente)
  - [10. Como rodar](#10-como-rodar)
  - [11. Deploy (Render)](#11-deploy-render)
  - [12. Testes](#12-testes)
  - [13. Segurança](#13-segurança)
  - [14. Pendências conhecidas](#14-pendências-conhecidas)
  - [15. Estrutura de pastas](#15-estrutura-de-pastas)
  - [16. Como adicionar uma funcionalidade](#16-como-adicionar-uma-funcionalidade)

---

## 1. Módulos

| Módulo | Rota | Para que serve |
|---|---|---|
| Hub | `/hub/` | Widgets editáveis (ordem, visibilidade, navbar) com indicadores; atualiza a cada 30 s |
| Dashboard | `/dashboard` | Status do Bling, contadores, alerta de entregas atrasadas |
| Emitir NFs | `/pedidos/` | Emite NF-e em massa de pedidos em aberto e envia DANFE + XML por e-mail |
| Histórico de NFs | `/nfs/historico` | Emissões (sucesso/erro) com busca, filtro e paginação |
| Preços | `/produtos/`, `/produtos/manual` | Ajuste percentual por categoria ou por produtos escolhidos |
| Remanejar categoria | `/produtos/remanejar` | Move produtos pai (com variações) de categoria |
| Novo pedido | `/pedido/novo` | Cliente + produtos por grade de tamanhos → pedido no Bling |
| Área do Vendedor | `/area-vendedor/` | Pedidos com status Bling e situação operacional interna |
| Expedição | `/expedicao/` | Texto de CC-e, PDF (DANFE + etiquetas de romaneio), endereços e CSV |
| Operações (securitização) | `/securitizacao/` | Simula deságio, emite as NFs em segundo plano, envia à securitizadora |
| Entregas | `/entregas/` | Painel entregue/pendente/atrasada com canhoto |
| Prorrogações | `/prorrogacoes/` | Prorroga vencimento por NF e envia e-mail à securitizadora |
| Assistente | `/assistente/` | Chat de IA (Gemini), somente leitura |
| Configurações | `/configuracoes/...` | SMTP, dados fiscais, usuários, setores |

---

## 2. Tecnologias

- **Python 3.14**, **FastAPI** assíncrono, **Uvicorn**
- **PostgreSQL** (Neon) com **SQLAlchemy 2 async** + **asyncpg**
- **Jinja2** + **Bootstrap 5** + `static/css/style.css` (tema escuro)
- **httpx** (Bling e Gemini), **python-jose** (JWT), **bcrypt**, **cryptography/Fernet**
- **ReportLab** + **pypdf** (romaneio e PDF de expedição), **smtplib** (e-mail)
- **Google Gemini** (assistente, com fallback entre modelos)
- Hospedagem: **Render**

---

## 3. Arquitetura

```
Navegador → routers/ → services/ → banco (db/)  ou  Bling API (services/bling_client.py)
            (HTTP)     (regras)
```

- **routers/**: recebem a requisição, validam o básico, devolvem tela/redirect. Sem regra de negócio.
- **services/**: regra de negócio e acesso a dados.
- **services/bling_client.py**: **único** arquivo que chama a API do Bling.
- **dependencies.py**: JWT, sessão por tenant, guards (`get_db`, `requer_permissao`, `usuario_pode`).
- **services/paginacao.py**: busca/filtro/paginação em memória (10 por página) usados nas listagens.

---

## 4. Multi-tenant

Cada empresa tem um **schema próprio** no Postgres (`empresa_<cnpj>`).

- **`public`**: `empresas`, `bling_apps`, `cadastros_pendentes`.
- **Schema da empresa**: todo o resto.

Fluxo por requisição:

1. O login grava no JWT: `sub` (usuário), `schema` e `empresa_id`.
2. `get_db` abre a sessão e executa `SET search_path TO "<schema>", public`.
3. Os models (exceto `Empresa`, `BlingApp`, `CadastroPendente`) não declaram schema; o Postgres resolve pelo `search_path`.
4. O nome do schema é validado por regex antes de ir ao SQL.

Tabelas do tenant **não** vêm do `create_all`: vêm de `db/init_db.py` (função SQL `criar_schema_tenant`) e de `db/permissoes_seed.py` (`sincronizar_schema`, idempotente, roda no startup para todas as empresas).

---

## 5. Cadastro, login e OAuth Bling

**Cadastro em 2 passos**
1. `/auth/cadastro`: dados da empresa e do admin viram um `cadastros_pendentes` (30 min, senha em hash).
2. `/auth/bling/configurar`: Client ID/Secret do app Bling. Só aqui são criados empresa, schema, `bling_apps`, cargo **Administrador** e o primeiro usuário, com login automático.

**Login**: CNPJ + e-mail + senha. Erro genérico (anti-enumeração). Usuário inativo não entra.

**OAuth Bling**: `/auth/bling/conectar` usa o `client_id` da empresa; o callback confere o `state` e salva os tokens. O access token é renovado automaticamente; se o refresh falhar, a integração fica inativa e é preciso reconectar.

**Guards em `get_db`**
- Empresa sem app Bling → `/auth/bling/configurar`.
- Vendedor com cadastro pendente → `/vendedor/completar-cadastro`.

**Demo**: `/auth/demo` entra numa empresa de demonstração configurada por `DEMO_*`.

---

## 6. Permissões, setores e usuários

Cada rota exige uma chave de permissão (bloqueio binário, 403 sem ela). A lista oficial está em `db/permissoes_seed.py` (`PERMISSOES_PADRAO`).

| Grupo | Chaves |
|---|---|
| Geral | `dashboard.visualizar` (sempre ativa), `configuracoes.gerenciar`, `usuarios.gerenciar` |
| NFs | `nfs.visualizar`, `nfs.emitir` |
| Produtos | `produtos.visualizar`, `produtos.atualizar`, `produtos.acompanhamento`, `produtos.status` |
| Pedidos | `pedidos.criar`, `pedidos.visualizar`, `pedidos.editar`, `pedidos.visualizar_area_vendedor`, `pedidos.atualizar_situacao` |
| Expedição | `expedicao.visualizar`, `expedicao.processar` |
| Securitização | `securitizacao.visualizar`, `securitizacao.criar`, `operacoes.visualizar`, `operacoes.criar` |
| Entregas / Prorrogações | `entregas.visualizar`, `entregas.registrar`, `prorrogacoes.visualizar`, `prorrogacoes.criar` |
| Lotes | `lotes.visualizar`, `lotes.criar`, `lotes.editar` |
| Assistente | `assistente.visualizar` |

**Setores (cargos)**
- **Administrador**: criado no cadastro, sempre com todas as permissões, não pode ser excluído.
- **Setor Vendedor** (`eh_vendedor`): permissões fixas (Dashboard, Criar Pedido, Área do Vendedor); não pode deixar de ser Vendedor.
- Dependências (`routers/setores.py`, `DEPENDENCIAS`): marcar "criar/emitir/atualizar" marca "visualizar" junto, aplicado no servidor.
- Setor com usuários vinculados não é excluído.

**Usuários**: criar, editar, resetar senha, ativar/inativar, excluir. Nunca fica sem administrador ativo. Usuário de setor Vendedor é vinculado a um vendedor do Bling na criação e completa nome/contato/comissão no primeiro login (sincronizado ao Bling via `PUT /contatos/{id}`).

---

## 7. Telas e regras

### Emitir NFs (`/pedidos/`)
1. Lista pedidos "Em aberto" (situação 6).
2. Exige SMTP configurado antes de começar.
3. Por pedido (erro em um não para os outros): valida (CPF/CNPJ de 11/14 dígitos, itens, valor > 0) → busca contato → monta payload → `POST /nfe` → `POST /nfe/{id}/enviar` → baixa DANFE e XML → grava histórico → muda o pedido para Faturado (9).
4. Um único e-mail com todos os anexos; relatório com sucessos, erros e aviso de e-mail.

### Preços
- **Por categoria**: aplica o percentual nos produtos da categoria; variações com preço próprio são ajustadas, as de preço 0 herdam do pai.
- **Manual**: busca por nome/código, marca e aplica.
- Falha em um produto não para os demais; um registro em `atualizacoes_lote` (`preco`).

### Remanejar categoria
Escolhe origem, marca produtos pai, escolhe destino; busca o detalhe de cada um e faz `PUT`. Registra em `atualizacoes_lote` (`categoria`).

### Novo pedido
1. Busca e seleção do cliente. 2. Produtos por busca (nome/código) ou categoria, com grade de tamanhos. 3. Envio: pedido "Em aberto", parcela única à vista (hoje), vendedor vinculado quando o usuário é vendedor.
O servidor busca a categoria inteira, agrupa pai + variações e só então pagina de 10 em 10; a foto grande vem do detalhe do produto (máx. 5 chamadas em paralelo).

### Área do Vendedor
- Usuário vinculado a vendedor: vê só os pedidos dele.
- Demais: filtro por vendedor.
- Mostra o status do Bling e a **situação operacional interna** (Em separação, Em corte, Em costura, Em acabamento, Pronto para expedição, Expedido), editável com `pedidos.atualizar_situacao`.

### Expedição
1. Filtra NFs Autorizadas/Emitidas DANFE por período (padrão 7 dias).
2. Marca NFs, informa volumes e se precisa de CC-e.
3. Confirmação: texto da CC-e para copiar (`CARTA DE CORREÇÃO: VOLUMES: CONSIDERAR 00 VOLUMES 00KGS (1VOL=5KGS)`), PDF completo (DANFE + etiquetas por NF), endereços na tela e CSV (`;`, UTF-8 com BOM).
4. Romaneio: 1 etiqueta por volume, 2 por folha A4; NFs diferentes nunca dividem a folha.

### Operações de securitização (`/securitizacao/`)
Cadastro de securitizadoras (nome, e-mail, taxa % ao dia) em `/securitizacao/securitizadoras`.

**Nova operação**
1. **Escolher** pedidos em aberto (busca e paginação; a seleção persiste entre páginas), securitizadora, taxa e **data base**.
2. **Simulação** (nada é emitido).
3. **Confirmar**: modal de confirmação, cria a operação e emite as NFs em segundo plano.

**Regras de cálculo** (`services/securitizacao_service.py`)
- Deságio do item = `valor × (taxa_dia ÷ 100) × dias`.
- `dias = data_base − data_emissao_da_NF` (mínimo 0). Todas as parcelas de um pedido compartilham a data de emissão.
- Um item por parcela; uma NF por pedido.
- `prazo_entrega = vencimento − 5 dias` (`PRAZO_ENTREGA_DIAS_ANTES_VENCIMENTO`).
- `Decimal` com arredondamento ROUND_HALF_UP em 2 casas.
- Boleto: `<número da NF>-<nn>` por parcela.

**Emissão em segundo plano**
- Operação nasce `processando`; a tela recarrega a cada 5 s.
- Teto de 240 s por pedido; status final `concluida`, `parcial` ou `erro`; `inicio_em`/`fim_em` medem a duração.
- E-mail final com DANFEs/XMLs para a securitizadora; falha de e-mail não desfaz NFs.
- Trava contra duplicidade: pedidos com NF emitida ou em operação `processando` não entram em nova operação.
- No startup, operações `processando` viram `erro` (o app reiniciou no meio).

### Entregas
Itens com NF emitida, agrupados por NF. **Entregue** (registro feito), **Pendente** (prazo no futuro), **Atrasada** (prazo vencido e sem entrega, calculado na hora). Registro: data, quem recebeu, meio e canhoto (JPG/PNG/PDF até 3 MB, guardado em `bytea`).

### Prorrogações
Lista títulos não entregues (atrasados primeiro), por NF com vários boletos.
1. Informa a **nova data de entrega**; o novo vencimento é entrega + 5 dias e deve ser posterior ao atual.
2. Rascunho de e-mail editável; `{NOVA_ENTREGA}`, `{VENC_<id>}` e `{DIAS_<id>}` são preenchidos sozinhos.
3. O e-mail vai para a securitizadora; **só se sair**, grava a prorrogação, atualiza `vencimento` e `prazo_entrega`. O deságio não é recalculado. Histórico completo.

### Assistente (`/assistente/`)
Pergunta independente (sem memória). Ferramentas fixas: `notas_emitidas`, `pedidos_em_aberto`, `entregas_atrasadas`, `vendedor_com_mais_pedidos`, cada uma com permissão própria. O modelo só escolhe ferramenta e parâmetros; empresa e usuário vêm da sessão. Limites: 5 rodadas, 800 tokens, 30 linhas. Fallback entre modelos em 404/429/500/503.

### Configurações
- **SMTP**: uma configuração ativa por empresa, STARTTLS, senha cifrada (Fernet), botão de teste; senha em branco mantém a atual.
- **Dados fiscais**: nome editável; CNPJ somente leitura (é a chave do tenant).

---

## 8. Banco de dados

**`public`**: `empresas`, `bling_apps`, `cadastros_pendentes`.

**Tenant**: `cargos`, `permissoes`, `cargo_permissoes`, `usuarios`, `bling_tokens`, `operacoes_pedidos_nfs`, `atualizacoes_lote` (JSONB), `configuracoes_smtp`, `vendedores_bling`, `securitizadoras`, `operacoes_securitizacao`, `operacao_itens`, `prorrogacoes`, `usuario_preferencias`, `pedido_situacao_operacional`.

> Alterou uma coluna em `db/models.py`? Altere também o SQL (`init_db.py` ou `permissoes_seed.py`) e, para tenants existentes, adicione `ALTER TABLE ... IF NOT EXISTS` em `sincronizar_schema`.

---

## 9. Variáveis de ambiente

| Variável | Obrig. | Uso |
|---|---|---|
| `DATABASE_URL` | Sim | Postgres (formato Neon; ajustado para asyncpg) |
| `JWT_SECRET_KEY` | Sim | Assina o JWT e deriva a chave da senha SMTP |
| `JWT_ALGORITHM` | Não | Padrão `HS256` |
| `JWT_EXPIRE_MINUTES` | Não | Padrão `480` |
| `BLING_REDIRECT_URI` | Sim | URL pública de `/auth/bling/callback` |
| `GEMINI_API_KEY` | Assistente | Chave do Google AI Studio |
| `GEMINI_MODELS` | Não | Ordem dos modelos |
| `DEMO_*` | Não | Empresa/usuário/Bling da demonstração |

Nunca versione o `.env`.

---

## 10. Como rodar

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
# crie o .env com as variáveis da seção 9
uvicorn main:app --reload --port 8000
```

No primeiro start o app cria as tabelas públicas, a função `criar_schema_tenant` e sincroniza permissões em todas as empresas. Cada empresa precisa de um app no Bling com a URL de redirecionamento igual a `BLING_REDIRECT_URI`.

---

## 11. Deploy (Render)

- Start: `uvicorn main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips="*"`
- Configure as variáveis da seção 9.
- Processo contínuo: `BackgroundTasks` funciona.
- Plano free dorme após ~15 min; deploy/restart no meio de uma operação a derruba (vira `erro` no startup).
- Disco não persiste: canhoto fica no banco.
- Use a conexão **direta** do Neon (não o endpoint pooler): o roteamento depende de `SET search_path` por sessão.

---

## 12. Testes

```bash
pip install pytest
python -m pytest -q
```
`tests/test_simulacao.py` cobre a função pura `simular` (deságio, data base anterior à emissão, prazo de entrega, totais). `tests/test_frontend.py` renderiza as 36 telas com cenários vazios e preenchidos, verifica os assets locais e os campos dos formulários. Os testes usam configurações locais fictícias e não precisam acessar Neon ou Bling.

Para testar a interface no Chromium:

```bash
pip install -r requirements-dev.txt
playwright install chromium
# terminal 1: servidor de teste isolado, com dados fictícios
uvicorn preview_frontend:app --app-dir tests --port 8765
# terminal 2
python tests/check_frontend_browser.py
```

O teste de navegador cobre as telas em desktop/celular e nos dois temas, persistência de tema, navegação por teclado, menu oculto, modal de confirmação e envios de formulários interceptados localmente. Não emite NFs nem altera dados reais. Capturas e relatório são gravados em `/tmp/nextsync-browser` (ou em `FRONTEND_ARTIFACTS`). O roteiro manual das integrações reais continua em `Caso_de_teste.md`.

### Front-end NextSYNC

O refinamento visual segue a referência Supabase fornecida para o projeto, preservando a marca NextSYNC. A direção, as decisões de hierarquia e as fontes da pesquisa estão em [docs/DESIGN.md](docs/DESIGN.md). A interface usa Inter local, superfícies neutras e verde reservado aos pontos de destaque. O tema claro e os fluxos do sistema continuam disponíveis.

O visual de `frontzin_completo` está em `static/front/`, aplicado por `templates/_front_styles.html` conforme a rota. `integracao.css` adapta os componentes Jinja existentes, enquanto `tema.js` e `interface.js` compartilham tema e navegação. Os dados, permissões, nomes de campos, ações de formulários e scripts de negócio continuam no fluxo original do backend.

Bootstrap 5.3.3 e Bootstrap Icons 1.11.3 são servidos em `static/vendor/`, com suas licenças. A preferência de tema usa `nextsync-tema` no navegador; o menu respeita `navbar_visivel` do Hub. O dashboard mostra o estado real do Bling e os contadores fornecidos pelo servidor.

O deploy continua com o mesmo comando do Render e as mesmas variáveis de ambiente. Esta integração não requer migração, alteração de schema ou ajuste de configuração no Neon. O módulo `tests/preview_frontend.py` serve apenas para testes locais; o serviço de produção continua usando `main:app`.

---

## 13. Segurança

- Isolamento por schema + `search_path`, com validação do nome do schema.
- Senhas com bcrypt; cookie JWT `httponly`, `samesite=lax`.
- Senha SMTP cifrada (Fernet, chave derivada por PBKDF2 do `JWT_SECRET_KEY`; se o segredo mudar, reconfigurar o SMTP).
- `client_secret` do Bling em texto puro (decisão de MVP; ideal cifrar).
- Permissões checadas no servidor em cada rota.
- Assistente somente leitura, identidade vinda da sessão. O plano gratuito do Gemini pode usar os dados enviados; para produção, usar chave paga.

---

## 14. Pendências conhecidas

**Corrigir antes de produção**
- `.gitignore` malformado (o `.env` não é ignorado).
- `/auth/demo` público com senha padrão no código.
- Preço e quantidade do pedido vêm do navegador (`/pedido/criar`).
- Botão "Pular cadastro de vendedor" (`/vendedor/pular-temporario`) ainda existe.
- Cookie sem `secure=True`; sem rate limit no login.
- Atualização de preços por categoria só processa os 100 primeiros produtos.
- Excluir usuário apaga histórico e tokens Bling por `ON DELETE CASCADE`.
- Prints de depuração em `bling_client.py` e `pedido_novo_service.py`.

**Limitações**
- `get_pedidos_abertos`/`get_pedidos_all`/`get_nfs_para_expedicao` trazem no máximo 100 registros.
- `/pedidos/emitir` é síncrono (pausas por nota); a securitização roda em segundo plano.
- Sem agendador: alertas de atraso aparecem ao abrir o sistema.
- Canhotos no Postgres podem encher o plano gratuito do Neon.
- CC-e é só texto para colar no Bling.
- Deságio não é recalculado ao prorrogar.
- O romaneio não imprime endereço do remetente (`empresas` não tem endereço).
- `mock_server.py` está desatualizado em relação à estrutura de templates.

---

## 15. Estrutura de pastas

```
.
├── main.py  dependencies.py  mock_server.py  requirements.txt
├── db/        database.py  models.py  init_db.py  permissoes_seed.py
├── routers/   auth  nfs_emissao  nfs  produtos  pedido_novo  vendedor  vendedor_area
│              expedicao  securitizacao  entregas  prorrogacoes  assistente  hub
│              smtp  usuarios  setores  configuracoes_fiscais
├── services/  bling_client  token_service  bling_app_service  nf_service  email_service
│              smtp_config_service  crypto_service  permissao_service  setor_service
│              usuario_service  vendedor_service  pedido_novo_service
│              pedido_area_vendedor_service  expedicao_service  cce_service
│              romaneio_service  pdf_merge_service  securitizacao_service
│              entrega_service  prorrogacao_service  assistente_service
│              hub_service  paginacao
├── schemas/   schemas.py  usuarios.py
├── templates/ (uma pasta por módulo + base.html, _nav_links.html, _filtros.html, _paginacao.html)
├── static/css/style.css
└── tests/     test_simulacao.py
```

---

## 16. Como adicionar uma funcionalidade

1. **Permissão**: adicione em `PERMISSOES_PADRAO` (`db/permissoes_seed.py`); vira disponível em todos os tenants no próximo startup (e o Administrador a recebe).
2. **Tabela**: `CREATE TABLE IF NOT EXISTS` em `permissoes_seed.py` (incluir em `sincronizar_schema`) **e** a classe em `db/models.py`.
3. **Chamada ao Bling**: só em `services/bling_client.py`.
4. **Regra de negócio**: em `services/*.py`; o router só orquestra.
5. **Rota**: `routers/<nome>.py` com `Depends(requer_permissao("..."))` e `include_router` em `main.py`.
6. **Tela**: `templates/<nome>/...` estendendo `base.html`; adicione o link em `_nav_links.html`.
7. **Dependências entre permissões**: dicionário `DEPENDENCIAS` em `routers/setores.py`.
