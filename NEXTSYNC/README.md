# NextSYNC — Automação integrada ao ERP Bling

Trabalho de Conclusão de Curso (2026). Plataforma web de automação de processos administrativos e fiscais para empresas, com foco no atacado têxtil B2B. Integra a API v3 do Bling por OAuth 2.0 e utiliza PostgreSQL multi-tenant.

> [!WARNING]
> **Ambiente de produção:** o sistema hospedado utiliza integrações e dados operacionais. Não utilize o ambiente publicado para testes de emissão fiscal, alteração de preços, envio de e-mails ou outras operações reais sem autorização da empresa responsável. Para testes, utilize uma instância local com banco e credenciais próprios de homologação. Não compartilhe senhas, tokens ou dados de clientes.

**Acesso:** [NextSYNC no Render](https://projeto-tcc-3onz.onrender.com/auth/login). Autenticação por conta autorizada e integração Bling configurada pela empresa.

## Funcionalidades do TCC

- Cadastro, autenticação e vinculação ao Bling.
- Dashboard, alertas e hub personalizável.
- Emissão de NF-e em lote, validação de pedidos e histórico de sucesso/erro.
- Atualização de preços em massa e catálogo B2B.
- Área do vendedor, expedição e geração de documentos.
- Operações com securitizadoras, entregas, registro de canhotos e prorrogações por e-mail.
- Configurações fiscais, SMTP, usuários, setores e permissões.

## Estrutura da entrega

```text
README.md
artigo_TCC.pdf
documentacao/
  requisitos.pdf
  manual_usuario.pdf
  manual_desenvolvedor.pdf
  diagramas/
    ER.png
    UML.png
  DESIGN.md
  Caso_de_teste.md
  referencia_tecnica.md
codigo_fonte/
  backend/
  frontend/
banco_de_dados/
  scripts.sql
demonstracao/
  README.md
```

| Material | Acesso |
|---|---|
| Artigo científico | [artigo_TCC.pdf](artigo_TCC.pdf) |
| Requisitos | [PDF](documentacao/requisitos.pdf) |
| Manual do usuário | [PDF](documentacao/manual_usuario.pdf) |
| Manual do desenvolvedor | [PDF](documentacao/manual_desenvolvedor.pdf) |
| Diagramas | [ER](documentacao/diagramas/ER.png) e [UML](documentacao/diagramas/UML.png) |
| Código-fonte | [Backend](codigo_fonte/backend/) e [Frontend](codigo_fonte/frontend/) |
| Banco de dados | [Scripts SQL](banco_de_dados/scripts.sql) |
| Demonstração | [Informações](demonstracao/README.md) |
| Referência técnica | [Documentação detalhada](documentacao/referencia_tecnica.md) |

**Compatibilidade de implantação:** as pastas operacionais originais e o comando do Render foram preservados. A pasta `codigo_fonte/` é um espelho da versão entregue para avaliação acadêmica; mantenha-a sincronizada se fizer alterações futuras. O código executado em produção continua na raiz. 

## Dependências

Python (projeto desenvolvido com 3.14), FastAPI, Uvicorn, SQLAlchemy assíncrono, asyncpg, PostgreSQL, httpx, python-jose, bcrypt, cryptography, Jinja2, ReportLab e pypdf. Consulte [requirements.txt](requirements.txt) para a lista efetiva. Frontend em HTML, CSS, JavaScript, Bootstrap, Bootstrap Icons e Jinja2; assets distribuídos no repositório, sem necessidade de npm ou servidor Node separado.

## Configuração local

Clone o repositório (acesso autorizado necessário):
```bash
git clone https://github.com/kauebdev/PROJETO-TCC.git
cd PROJETO-TCC
python -m venv .venv
```
Ative o ambiente virtual: Windows CMD: `.venv\Scripts\activate.bat`; Linux/macOS: `source .venv/bin/activate`.

```bash
pip install -r requirements.txt
```

Crie um banco PostgreSQL **exclusivo para desenvolvimento**. Opcionalmente importe o esquema de referência:
```bash
psql -d nextsync_dev -f banco_de_dados/scripts.sql
```
O startup da aplicação também cria as tabelas públicas e funções e sincroniza os tenants. O cadastro pela interface cria o schema e administrador da empresa.

Crie um arquivo `.env` local a partir de `.env.example`. Configure `DATABASE_URL` (conexão direta PostgreSQL, não pooler), `JWT_SECRET_KEY` (segredo forte exclusivo), `BLING_REDIRECT_URI` (mesma URL registrada no aplicativo Bling) e, opcionalmente, `JWT_ALGORITHM` e `JWT_EXPIRE_MINUTES`. Não versione o arquivo real.

### Backend e frontend
Na raiz:
```bash
uvicorn main:app --reload --port 8000
```
Acesse http://localhost:8000/auth/login. O FastAPI renderiza os templates Jinja2 e serve os arquivos estáticos; não há segundo processo de frontend. O espelho acadêmico também inclui instruções para execução.

## Render

Preserve a raiz do repositório como diretório de trabalho e o comando existente:
```bash
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips="*"
```
Configure os segredos no painel do Render. Não altere o banco de produção para testar o script acadêmico. A configuração de hospedagem existente não precisa mudar com a organização documental.

## Testes

```bash
pip install -r requirements-dev.txt
python -m pytest -q tests
```
Use dados fictícios e configurações de homologação. O teste acadêmico registrado em vídeo comparou a emissão individual de uma NF pelo Bling em 75 s e a emissão em lote de 10 NFs pelo NextSYNC em aproximadamente 23 s: redução estimada de 96,9% no tempo médio por nota. Trata-se de uma comparação inicial, não garantia de desempenho.

## Equipe

Anthony Marcondes, Gabrielle Cascone, Carlos Daniel, Gabriel Ananias e Kauê Baptista. Orientação: professora Debora Batista.
