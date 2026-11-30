"""
db/models.py — Models SQLAlchemy para arquitetura multi-tenant (schema-per-tenant).

COMO FUNCIONA O ROTEAMENTO DE SCHEMA AQUI:
  As tabelas de tenant (Usuario, Cargo, etc.) NÃO declaram
  schema="algumacoisa" no __table_args__. Isso é proposital: o Postgres resolve
  "usuarios" dentro do schema que estiver no search_path da sessão ativa
  (setado em database.py via get_db_for_tenant). Isso permite usar a MESMA
  classe Python Usuario para consultar qualquer empresa, sem precisar de
  metadata/Base separado por tenant.

  A ÚNICA exceção é Empresa, que mora fisicamente em "public" sempre —
  ela é a tabela mestra que sabe quais tenants existem, então schema="public"
  é explícito e fixo.

IMPORTANTE — Alembic/migrations:
  Como as 11 tabelas de tenant são criadas pela função SQL
  public.criar_schema_tenant() (não pelo Base.metadata.create_all), o Alembic
  autogenerate não deve gerenciar essas tabelas normalmente — mudanças de
  schema nelas exigem atualizar a função SQL E rodar migração manual em cada
  schema de tenant existente. Fora do escopo deste arquivo, mas fique ciente.
"""

import enum

from sqlalchemy import (
    Boolean, CheckConstraint, Column, Date, DateTime, DECIMAL,
    ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint    
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship
from sqlalchemy.ext.associationproxy import association_proxy
from sqlalchemy.sql import func

from NEXTSYNC.db.database import Base


# ===========================================================================
# SCHEMA PUBLIC — Tabela mestra de tenants
# ===========================================================================

class Empresa(Base):
    """
    Tabela mestra: uma linha por empresa (tenant).
    Sempre em public — é consultada ANTES de sabermos o schema do tenant
    (ex: no login, pra descobrir schema_name a partir do e-mail/CNPJ).
    """
    __tablename__ = "empresas"
    __table_args__ = {"schema": "public"}

    id            = Column(Integer, primary_key=True, autoincrement=True)
    nome_empresa  = Column(String(200), nullable=False)
    cnpj          = Column(String(18), nullable=False, unique=True)
    schema_name   = Column(String(63), nullable=False, unique=True)
    data_cad      = Column(DateTime, server_default=func.now())

    # 1-para-1 com BlingApp — cascade delete pra não deixar credencial órfã se a empresa sumir
    bling_app     = relationship("BlingApp", back_populates="empresa", uselist=False, cascade="all, delete-orphan")


class BlingApp(Base):
    """
    Credenciais do app Bling (client_id/secret) de CADA empresa/tenant.
    Fica em public, 1-para-1 com Empresa — tabela separada (não coluna em
    Empresa) para poder evoluir sozinha depois (ex: adicionar criptografia
    do client_secret sem tocar na tabela mestra).

    SEM CRIPTOGRAFIA por enquanto (MVP/TCC) — client_secret em texto puro.
    Ponto de melhoria óbvio pro relatório do TCC: cifrar com Fernet antes de gravar.
    """
    __tablename__ = "bling_apps"
    __table_args__ = {"schema": "public"}

    id             = Column(Integer, primary_key=True, autoincrement=True)
    empresa_id     = Column(Integer, ForeignKey("public.empresas.id", ondelete="CASCADE"), nullable=False, unique=True)
    client_id      = Column(String(255), nullable=False)
    client_secret  = Column(String(255), nullable=False)
    redirect_uri   = Column(String(255), nullable=False)  # geralmente igual pra todos os tenants, mas fica salvo explicitamente
    configurado_em = Column(DateTime, server_default=func.now())

    empresa = relationship("Empresa", back_populates="bling_app")


# ===========================================================================
# TABELAS DE TENANT — sem schema fixo (resolvido via search_path)
# ===========================================================================





# ── 12. configuracoes_smtp ────────────────────────────────────────────────

# Regra "só 1 config ativa por empresa" é garantida no service (desativa a
# anterior antes de salvar a nova) — igual ao padrão já usado em
# token_service.save_token(). Não usamos UniqueConstraint no banco pra isso
# porque um unique simples em 'ativo' bloquearia até múltiplas linhas com
# ativo=False, o que não é o que queremos.

class ConfiguracaoSmtp(Base):
    """
    Config SMTP por EMPRESA (schema) — uma linha vale pra todos os usuários
    do tenant. Sem usuario_id: é global dentro do schema.

    senha_criptografada guarda a senha/senha de app do SMTP cifrada com Fernet
    (services/crypto_service.py) — reversível, pois o smtplib precisa da
    senha em texto puro pra autenticar a cada envio. NUNCA logar esse campo.
    """
    __tablename__ = "configuracoes_smtp"

    id                    = Column(Integer, primary_key=True, autoincrement=True)
    smtp_host             = Column(String(255), nullable=False)
    smtp_port             = Column(Integer, nullable=False, default=587)
    smtp_usuario          = Column(String(255), nullable=False)   # e-mail/login usado no login SMTP
    senha_criptografada   = Column(Text, nullable=False)          # Fernet — reversível, nunca logar em claro
    email_remetente       = Column(String(255), nullable=False)   # aparece no campo "De:" do e-mail
    ativo                 = Column(Boolean, nullable=False, default=True)
    criado_por_id         = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    created_at            = Column(DateTime, server_default=func.now())
    updated_at            = Column(DateTime, server_default=func.now(), onupdate=func.now())

# ── 13. vendedores_bling ──────────────────────────────────────────────────

class VendedorVinculo(Base):
    """
    Vínculo 1-para-1 entre um Usuario do tenant e um vendedor cadastrado no
    Bling (ERP). Só existe para usuários de setor eh_vendedor=True (Cargo) —
    a regra de "quem precisa ter vínculo" é decidida em usuario_service.py,
    não aqui; este model só guarda o dado.

    id_vendedor_bling: ID do vendedor no Bling — usado para sincronizar
    (GET/PUT) as informações desta tabela com o cadastro real na Bling API.

    nome/contato/comissao: cópia local dos dados do vendedor Bling, editável
    pelo próprio usuário no formulário de primeiro login (ver Parte 6).
    Guardamos aqui (em vez de sempre consultar a Bling ao vivo) porque:
      1. Exibição rápida na tela de edição de usuário sem chamada extra à API
      2. Permite detectar "primeiro login pendente" sem depender da Bling
         estar acessível no momento do login.
    Fonte da verdade continua sendo o Bling — toda gravação aqui dispara um
    PUT correspondente lá (ver services/vendedor_service.py, Parte 5/6).

    cadastro_completo: False até o usuário preencher o formulário de
    primeiro login (Parte 6). Controla se a tela pede o form ou não.
    """
    __tablename__ = "vendedores_bling"

    id                  = Column(Integer, primary_key=True, autoincrement=True)
    usuario_id          = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, unique=True)
    id_vendedor_bling   = Column(String(50), nullable=False)
    nome                = Column(String(150), nullable=True)
    contato             = Column(String(100), nullable=True)   # telefone ou e-mail — formato livre por ora
    comissao            = Column(DECIMAL(5, 2), nullable=True)  # percentual, ex: 5.00 = 5%
    cadastro_completo   = Column(Boolean, nullable=False, default=False)
    created_at          = Column(DateTime, server_default=func.now())
    updated_at          = Column(DateTime, server_default=func.now(), onupdate=func.now())

    usuario = relationship("Usuario")
    
class CadastroPendente(Base):
    __tablename__ = "cadastros_pendentes"
    __table_args__ = {"schema": "public"}

    id = Column(Integer, primary_key=True, autoincrement=True)

    token = Column(String(100), unique=True, nullable=False, index=True)

    nome_empresa = Column(String(255), nullable=False)
    cnpj = Column(String(14), nullable=False)
    nome = Column(String(255), nullable=False)
    email = Column(String(255), nullable=False)
    senha_hash = Column(String(255), nullable=False)

    criado_em = Column(DateTime, server_default=func.now(), nullable=False)
    expira_em = Column(DateTime, nullable=False)

# ── 14-16. Securitização ──────────────────────────────────────────────────

class Securitizadora(Base):
    __tablename__ = "securitizadoras"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    nome        = Column(String(150), nullable=False)
    email       = Column(String(255), nullable=False)
    taxa_padrao = Column(DECIMAL(8, 4), nullable=False, default=0)  # % ao dia
    ativo       = Column(Boolean, nullable=False, default=True)
    created_at  = Column(DateTime, server_default=func.now())


class OperacaoSecuritizacao(Base):
    __tablename__ = "operacoes_securitizacao"

    id                = Column(Integer, primary_key=True, autoincrement=True)
    securitizadora_id = Column(Integer, ForeignKey("securitizadoras.id"), nullable=False)
    usuario_id        = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    data_operacao     = Column(Date, nullable=False)
    taxa_dia          = Column(DECIMAL(8, 4), nullable=False)
    valor_bruto       = Column(DECIMAL(14, 2), nullable=False, default=0)
    valor_desagio     = Column(DECIMAL(14, 2), nullable=False, default=0)
    valor_liquido     = Column(DECIMAL(14, 2), nullable=False, default=0)
    status            = Column(String(20), nullable=False, default="processando")
    inicio_em         = Column(DateTime, nullable=True)
    fim_em            = Column(DateTime, nullable=True)
    created_at        = Column(DateTime, server_default=func.now())

    securitizadora = relationship("Securitizadora")
    itens = relationship("OperacaoItem", back_populates="operacao", cascade="all, delete-orphan")


class OperacaoItem(Base):
    __tablename__ = "operacao_itens"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    operacao_id     = Column(Integer, ForeignKey("operacoes_securitizacao.id", ondelete="CASCADE"), nullable=False)
    pedido_id_bling = Column(String(50), nullable=False)
    nf_id_bling     = Column(String(50))
    numero_nf       = Column(String(50))
    numero_boleto   = Column(String(30))
    cliente_nome    = Column(String(200))
    valor           = Column(DECIMAL(14, 2), nullable=False)
    vencimento      = Column(Date, nullable=False)
    prazo_entrega   = Column(Date, nullable=False)
    desagio         = Column(DECIMAL(14, 2), nullable=False, default=0)
    status_nf       = Column(String(10), nullable=False, default="pendente")
    erro_descricao  = Column(Text)
    status_entrega  = Column(String(10), nullable=False, default="pendente")
    entregue_em     = Column(DateTime)
    recebido_por    = Column(String(150))
    meio_entrega    = Column(String(100))
    canhoto         = Column(LargeBinary)
    canhoto_tipo    = Column(String(50))
    created_at      = Column(DateTime, server_default=func.now())

    operacao = relationship("OperacaoSecuritizacao", back_populates="itens")

class Prorrogacao(Base):
    __tablename__ = "prorrogacoes"

    id                  = Column(Integer, primary_key=True, autoincrement=True)
    item_id             = Column(Integer, ForeignKey("operacao_itens.id", ondelete="SET NULL"))
    nf_id_bling         = Column(String(50))
    cliente_nome        = Column(String(200))
    vencimento_original = Column(Date, nullable=False)
    novo_vencimento     = Column(Date, nullable=False)
    mensagem            = Column(Text, nullable=False)
    enviado_para        = Column(String(255), nullable=False)
    usuario_id          = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"))
    created_at          = Column(DateTime, server_default=func.now())

# ── Tabelas base do tenant (espelham db/init_db.py) ───────────────────────

class Cargo(Base):
    __tablename__ = "cargos"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    nome        = Column(String(100), nullable=False)
    descricao   = Column(Text)
    eh_vendedor = Column(Boolean, nullable=False, default=False)
    created_at  = Column(DateTime, server_default=func.now())

    permissoes = relationship("CargoPermissao", back_populates="cargo", cascade="all, delete-orphan")

    @property
    def chaves_permissao(self) -> set[str]:
        return {cp.permissao.chave for cp in self.permissoes}


class Permissao(Base):
    __tablename__ = "permissoes"

    id        = Column(Integer, primary_key=True, autoincrement=True)
    chave     = Column(String(100), nullable=False, unique=True)
    descricao = Column(String(255))


class CargoPermissao(Base):
    __tablename__ = "cargo_permissoes"

    cargo_id     = Column(Integer, ForeignKey("cargos.id", ondelete="CASCADE"), primary_key=True)
    permissao_id = Column(Integer, ForeignKey("permissoes.id", ondelete="CASCADE"), primary_key=True)

    cargo     = relationship("Cargo", back_populates="permissoes")
    permissao = relationship("Permissao")


class Usuario(Base):
    __tablename__ = "usuarios"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    cargo_id   = Column(Integer, ForeignKey("cargos.id", ondelete="SET NULL"))
    nome       = Column(String(150), nullable=False)
    email      = Column(String(255), nullable=False, unique=True)
    senha_hash = Column(String(255), nullable=False)
    status     = Column(String(20), nullable=False, default="ativo")
    created_at = Column(DateTime, server_default=func.now())

    cargo = relationship("Cargo")


class BlingToken(Base):
    __tablename__ = "bling_tokens"

    id            = Column(Integer, primary_key=True, autoincrement=True)
    usuario_id    = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False)
    access_token  = Column(Text, nullable=False)
    refresh_token = Column(Text, nullable=False)
    expires_at    = Column(DateTime, nullable=False)
    ativo         = Column(Boolean, nullable=False, default=True)
    created_at    = Column(DateTime, server_default=func.now())
    updated_at    = Column(DateTime, server_default=func.now(), onupdate=func.now())


class OperacaoPedidoNF(Base):
    __tablename__ = "operacoes_pedidos_nfs"

    id                  = Column(Integer, primary_key=True, autoincrement=True)
    usuario_id          = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False)
    operacao_id         = Column(Integer, ForeignKey("operacoes_securitizacao.id", ondelete="SET NULL"), nullable=True)
    pedido_id_bling     = Column(String(50))
    numero_pedido       = Column(String(50))
    nf_id_bling         = Column(String(50))
    numero_nf           = Column(String(50))
    status_operacao     = Column(String(10), nullable=False)
    erro_descricao      = Column(Text)
    email_enviado       = Column(String(255))
    arquivo_canhoto_url = Column(String(255))
    data_faturamento    = Column(DateTime)
    data_baixa_canhoto  = Column(DateTime)
    created_at          = Column(DateTime, server_default=func.now())


class AtualizacaoLote(Base):
    __tablename__ = "atualizacoes_lote"

    id                      = Column(Integer, primary_key=True, autoincrement=True)
    usuario_id              = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False)
    tipo_operacao           = Column(String(10), nullable=False)
    total_itens_processados = Column(Integer, nullable=False, default=0)
    status                  = Column(String(10), nullable=False)
    detalhes_json           = Column(JSONB) 
    created_at              = Column(DateTime, server_default=func.now())

# ── 14. pedido_situacao_operacional ───────────────────────────────────────

class PedidoSituacaoOperacional(Base):
    """Situação interna do pedido (separação, corte...), separada do status do Bling."""
    __tablename__ = "pedido_situacao_operacional"

    pedido_id_bling = Column(String(50), primary_key=True)
    situacao        = Column(String(40), nullable=False)
    usuario_id      = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    updated_at      = Column(DateTime, server_default=func.now(), onupdate=func.now())


# ── 15. usuario_preferencias ──────────────────────────────────────────────

class UsuarioPreferencias(Base):
    """Layout do hub e preferência de navbar, por usuário (schema do tenant)."""
    __tablename__ = "usuario_preferencias"

    usuario_id      = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    navbar_visivel  = Column(Boolean, nullable=False, default=True)
    hub_widgets     = Column(JSONB, nullable=True)   # [{"id": "nfs", "visivel": true}, ...] na ordem exibida
    updated_at      = Column(DateTime, server_default=func.now(), onupdate=func.now())