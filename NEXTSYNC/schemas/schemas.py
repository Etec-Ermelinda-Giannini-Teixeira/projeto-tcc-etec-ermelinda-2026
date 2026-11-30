"""
schemas/schemas.py — Contratos de dados da aplicação (Pydantic v2).

Dividido em quatro blocos:
  1. Auth          — inputs de cadastro e login
  2. Bling API     — shapes das respostas do ERP (pedidos, NFs, produtos)
  3. Services      — tipos de retorno dos services (relatórios, status)
  4. Dashboard     — contexto passado aos templates Jinja2

Os formulários HTML usam Form(...) nos routers — os schemas de input abaixo
servem para validação manual nos services e como documentação de contrato.
No futuro (quando o front virar SPA), esses schemas viram o Body() dos endpoints.
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, EmailStr, Field, field_validator


# ===========================================================================
# 1. AUTH
# ===========================================================================

class UsuarioCadastroInput(BaseModel):
    """Validação do form de cadastro antes de salvar no banco."""
    email: EmailStr
    senha: str = Field(min_length=6, max_length=128)


class UsuarioLoginInput(BaseModel):
    """Validação do form de login."""
    email: EmailStr
    senha: str = Field(min_length=1)


class UsuarioOut(BaseModel):
    """Dados do usuário que podem ser exibidos no template (sem senha_hash)."""
    id: int
    email: EmailStr
    created_at: datetime

    # from_attributes = True: permite criar o schema a partir de um ORM object
    # equivalente ao antigo orm_mode = True do Pydantic v1
    model_config = {"from_attributes": True}


# ===========================================================================
# 2. BLING API — shapes das respostas do ERP
#    Usados nos services para acessar campos com type safety e evitar KeyError.
# ===========================================================================

# ---------------------------------------------------------------------------
# 2a. Pedidos de venda
# ---------------------------------------------------------------------------

class BlingContato(BaseModel):
    """Dados do cliente dentro de um pedido Bling."""
    nome: Optional[str] = None
    numeroDocumento: Optional[str] = None  # CPF ou CNPJ — obrigatório para NF-e


class BlingEnderecoEntrega(BaseModel):
    """Endereço de entrega do pedido — obrigatório para NF-e de produto."""
    endereco: Optional[str] = None
    cep: Optional[str] = None
    municipio: Optional[str] = None
    uf: Optional[str] = None


class BlingItemPedido(BaseModel):
    """Item de linha dentro de um pedido de venda."""
    id: Optional[int] = None
    descricao: Optional[str] = None
    quantidade: Optional[float] = None
    valor: Optional[float] = None  # valor unitário


class BlingPedidoDetalhe(BaseModel):
    """
    Detalhes completos de um pedido de venda.
    Retornado por GET /pedidos/vendas/{id} no bling_client.
    Campos opcionais porque a Bling pode omitir campos não preenchidos.
    """
    id: Optional[int] = None
    numero: Optional[str] = None          # número do pedido visível ao usuário
    data: Optional[str] = None            # data de criação (YYYY-MM-DD)
    contato: Optional[BlingContato] = None
    enderecoEntrega: Optional[BlingEnderecoEntrega] = None
    itens: Optional[List[BlingItemPedido]] = Field(default_factory=list)
    totalProdutos: Optional[float] = None
    totalVenda: Optional[float] = None


class BlingPedidoListagem(BaseModel):
    """
    Shape reduzido dos pedidos retornados na listagem (GET /pedidos/vendas).
    Tem menos campos que BlingPedidoDetalhe — a Bling retorna objetos diferentes
    na listagem vs no detalhe individual.
    """
    id: int
    numero: Optional[str] = None
    data: Optional[str] = None
    contato: Optional[BlingContato] = None
    totalVenda: Optional[float] = None


# ---------------------------------------------------------------------------
# 2b. NF-e
# ---------------------------------------------------------------------------

class BlingNFEmitidaData(BaseModel):
    """
    Dados retornados pelo Bling após emitir uma NF-e (POST /nfe).
    Só o 'id' é garantido — os demais campos dependem do regime tributário.
    """
    id: int                               # ID da NF no Bling — usado para baixar DANFE/XML
    numero: Optional[str] = None          # número da NF-e
    serie: Optional[str] = None
    chaveAcesso: Optional[str] = None     # chave 44 dígitos — útil para rastreio


# ---------------------------------------------------------------------------
# 2c. Produtos e categorias
# ---------------------------------------------------------------------------

class BlingCategoria(BaseModel):
    """Item retornado por GET /categorias/produtos."""
    id: int
    descricao: str


class BlingProduto(BaseModel):
    """
    Shape dos produtos retornados por GET /produtos.
    O campo 'preco' é o que será atualizado no PUT.

    ATENÇÃO: o PUT /produtos/{id} exige o objeto COMPLETO — o router usa
    {**produto_raw, "preco": novo_preco} com o dict original da Bling,
    não este schema, para não perder campos não mapeados aqui.
    """
    id: int
    nome: Optional[str] = None
    codigo: Optional[str] = None          # SKU / código interno
    preco: Optional[float] = None
    unidade: Optional[str] = None
    situacao: Optional[str] = "A"         # A = Ativo, I = Inativo


# ===========================================================================
# 3. SERVICES — tipos de retorno (contratos entre service e router)
# ===========================================================================

# ---------------------------------------------------------------------------
# 3a. Relatório de emissão de NFs
# ---------------------------------------------------------------------------

class NfSucessoItem(BaseModel):
    """Uma NF emitida com sucesso."""
    pedido_id: str
    nf_id: str


class NfErroItem(BaseModel):
    """Um pedido que falhou durante a emissão."""
    pedido_id: str
    motivo: str


class RelatorioNFOut(BaseModel):
    """
    Retorno de nf_service.emitir_nfs_massa().
    Passado diretamente como contexto para relatorio_nf.html.
    """
    sucesso: List[NfSucessoItem] = Field(default_factory=list)
    erros: List[NfErroItem] = Field(default_factory=list)
    # Preenchido apenas se as NFs foram emitidas mas o SMTP falhou
    aviso_email: Optional[str] = None

    @property
    def total_emitidas(self) -> int:
        return len(self.sucesso)

    @property
    def total_erros(self) -> int:
        return len(self.erros)

    @property
    def total(self) -> int:
        return self.total_emitidas + self.total_erros


# ---------------------------------------------------------------------------
# 3b. Relatório de atualização de preços
# ---------------------------------------------------------------------------

class ResultadoPrecoItem(BaseModel):
    """Uma linha da tabela de resultado da atualização de preços."""
    nome: str
    preco_anterior: float
    preco_novo: float

    @property
    def variacao_reais(self) -> float:
        """Diferença absoluta — útil no template: {{ item.variacao_reais | round(2) }}"""
        return round(self.preco_novo - self.preco_anterior, 2)


class RelatorioPrecoOut(BaseModel):
    """
    Retorno do router produtos.atualizar_precos().
    Passado como contexto para relatorio_preco.html.
    """
    resultados: List[ResultadoPrecoItem] = Field(default_factory=list)  # sucesso
    erros: List[ResultadoPrecoItem] = Field(default_factory=list)        # falha no PUT
    percentual: float
    total: int  # total de produtos tentados (sucesso + erro)

    @property
    def total_atualizados(self) -> int:
        return len(self.resultados)


# ---------------------------------------------------------------------------
# 3c. Status da integração Bling (token)
# ---------------------------------------------------------------------------

class TokenStatusOut(BaseModel):
    """
    Retorno de token_service.get_token_status().
    Renderizado no badge do dashboard: "Integração Ativa" vs "Desconectada".
    """
    ativo: bool
    expires_at: Optional[datetime] = None  # None quando desconectado

    @property
    def expira_em_breve(self) -> bool:
        """
        True se o token expira em menos de 10 minutos.
        Permite exibir alerta no dashboard antes de o usuário perder a sessão Bling.
        """
        if not self.expires_at:
            return False
        return (self.expires_at - datetime.utcnow()).total_seconds() < 600


# ===========================================================================
# 4. DASHBOARD — contexto consolidado do painel principal
# ===========================================================================

class DashboardContext(BaseModel):
    """
    Contexto passado para dashboard.html.
    Agrupa status da integração + contadores para exibir no painel.

    Uso no router:
        status = await token_service.get_token_status(db, usuario_id)
        ctx = DashboardContext(
            usuario_email=usuario.email,
            token_status=TokenStatusOut(**status),
            total_nfs_emitidas=42,
            total_atualizacoes=10,
            erro=request.query_params.get("erro"),
        )
        return templates.TemplateResponse("dashboard.html", {
            "request": request,
            **ctx.model_dump(),
        })
    """
    usuario_email: EmailStr
    token_status: TokenStatusOut

    # Contadores exibidos nos cards do dashboard
    total_nfs_emitidas: int = 0
    total_atualizacoes: int = 0

    # Mensagem de erro vinda de query param (ex: ?erro=oauth_state_invalido)
    erro: Optional[str] = None

    model_config = {"arbitrary_types_allowed": True}


# ===========================================================================
# 5. INPUTS DE FORMULÁRIOS — validação manual nos services
#    Os routers usam Form(...) do FastAPI; estes schemas servem para validar
#    os dados antes de passar para os services, e viram Body() quando o
#    front migrar para SPA.
# ===========================================================================

class EmitirNFInput(BaseModel):
    """Dados do form POST /pedidos/emitir."""
    pedido_ids: List[str] = Field(min_length=1)   # pelo menos 1 pedido selecionado
    email_destino: EmailStr
    data_base: Optional[str] = None               # YYYY-MM-DD ou None

    @field_validator("data_base", mode="before")
    @classmethod
    def data_base_vazia_vira_none(cls, v: str | None) -> str | None:
        """Form HTML envia string vazia quando campo opcional não é preenchido."""
        return v if v else None


class AtualizarPrecosInput(BaseModel):
    """Dados do form POST /produtos/atualizar."""
    categoria_id: str
    percentual: float = Field(ge=-99.99, le=1000.0)

    @field_validator("percentual", mode="before")
    @classmethod
    def percentual_para_float(cls, v) -> float:
        """Garante conversão de string do form ('10.5') para float."""
        try:
            return float(str(v).replace(",", "."))
        except (ValueError, TypeError):
            raise ValueError("Percentual inválido — use formato numérico (ex: 10.5)")

# ===========================================================================
# 6. ROBÔ (Playwright) — configuração e execuções
# ===========================================================================

class ConfiguracaoRoboInput(BaseModel):
    """
    Validação do form POST /configuracoes/robo.
    bling_senha só é obrigatória quando o usuário está ATIVANDO o robô pela
    primeira vez ou trocando a senha — se ele só estiver desligando o toggle
    (ativo=False), o router não deve exigir senha nem reenviar usuário.
    """
    ativo: bool
    bling_usuario: Optional[EmailStr] = None
    bling_senha: Optional[str] = Field(default=None, min_length=1, max_length=255)

    @field_validator("bling_usuario", "bling_senha", mode="before")
    @classmethod
    def vazio_vira_none(cls, v: str | None) -> str | None:
        """Form HTML envia string vazia quando campo não é preenchido — normaliza pra None."""
        return v if v else None


class ConfiguracaoRoboOut(BaseModel):
    """
    Retorno de robo_config_service.get_config_ativa(), já SEM a senha —
    a senha cifrada nunca deve chegar ao template (mesmo cifrada, não tem
    motivo de trafegar pro contexto Jinja). Se precisar decifrar pra rodar
    o Playwright, isso é feito direto no service que orquestra a execução,
    igual ao padrão de smtp_config_service.get_credenciais_decifradas().
    """
    ativo: bool
    bling_usuario: Optional[EmailStr] = None

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# 6b. Execução do robô — status consultável pela tela de acompanhamento
# ---------------------------------------------------------------------------

class ExecucaoRoboInput(BaseModel):
    """
    Dados para CRIAR uma execução (POST que dispara o BackgroundTask).
    Vem da tela de expedição: NF selecionada + quantidade de volumes
    informada pelo usuário (é o que o robô vai digitar no form de CC-e).
    """
    nf_id_bling: str = Field(min_length=1, max_length=50)
    volumes: int = Field(ge=1, le=999)


class ExecucaoRoboOut(BaseModel):
    """
    Retorno consultado via polling pela tela de acompanhamento (JS fazendo
    fetch a cada N segundos em GET /expedicao/robo/{id}/status).
    status early-returns pro frontend decidir se continua o polling
    (pendente/rodando) ou já mostra o resultado final (sucesso/erro).
    """
    id: int
    tipo_operacao: str
    nf_id_bling: Optional[str] = None
    volumes: Optional[int] = None
    status: str
    log_saida: Optional[str] = None
    erro_descricao: Optional[str] = None
    iniciado_em: Optional[datetime] = None
    finalizado_em: Optional[datetime] = None

    model_config = {"from_attributes": True}

    @property
    def em_andamento(self) -> bool:
        """Atalho pro JS de polling: True = continua consultando; False = para e mostra resultado."""
        return self.status in ("pendente", "rodando")