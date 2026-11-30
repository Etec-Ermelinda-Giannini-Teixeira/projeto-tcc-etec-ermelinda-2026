# 1. Objetivo

Validar as funcionalidades novas implementadas no NextSYNC, garantindo que atendam aos requisitos definidos, funcionem corretamente nos fluxos esperados e não prejudiquem as funcionalidades existentes.

O plano contempla testes funcionais, testes negativos, permissões, isolamento de dados entre empresas, integrações externas, persistência no banco de dados e regressão.

# 2. Escopo dos testes

## 2.1. Funcionalidades contempladas

1. Cadastro de empresas, login e integração OAuth2 com o Bling.
2. Permissões, setores e gerenciamento de usuários.
3. Dashboard e indicadores.
4. Emissão de notas fiscais em lote.
5. Histórico de notas fiscais.
6. Atualização de preços e remanejamento de categorias.
7. Criação de pedidos.
8. Área do vendedor.
9. Expedição, romaneios, etiquetas, PDFs e CSV.
10. Cadastro de securitizadoras e operações de securitização.
11. Registro e acompanhamento de entregas.
12. Prorrogação de vencimentos.
13. Assistente de IA.
14. Configurações SMTP e dados fiscais.
15. Isolamento multiempresa e segurança das sessões.

## 2.2. Tipos de teste

- **Funcional:** verifica se a funcionalidade produz o resultado esperado.
- **Negativo:** verifica o comportamento diante de dados inválidos ou situações inesperadas.
- **Integração:** verifica a comunicação entre o sistema, o banco, o Bling, o SMTP e a IA.
- **Regressão:** verifica se as alterações não quebraram funcionalidades existentes.
- **Permissões e segurança:** verifica acesso autorizado, isolamento de dados e proteção de operações.
- **Persistência:** verifica se os dados continuam corretos após salvar, atualizar a página ou entrar novamente no sistema.

# 3. Preparação do ambiente

Antes de iniciar os testes:

- Utilizar um ambiente de homologação, preferencialmente com uma empresa de teste e dados fictícios.
- Confirmar que o banco está acessível e que as tabelas e permissões foram sincronizadas.
- Verificar a configuração do OAuth2 e das credenciais de teste do Bling.
- Preparar usuários de teste com diferentes setores e permissões.
- Configurar um SMTP de teste para verificar envios de e-mail.
- Separar pedidos, produtos, clientes e notas fiscais adequados para os cenários.
- Registrar a versão do sistema, a data, o responsável e o ambiente utilizados.

**Atenção:** a emissão de NF-e e a alteração de dados no Bling podem produzir efeitos reais. Não utilizar pedidos de produção nem transmitir notas fiscais reais sem autorização expressa. Priorizar simulações, dados de homologação e operações controladas.

# 4. Casos de teste

## CT-001 — Cadastro de empresa

**Objetivo:** validar o fluxo de cadastro em duas etapas.

**Pré-condições:** empresa de teste ainda não cadastrada.

**Passos:**
1. Acessar a tela de cadastro.
2. Informar nome da empresa, CNPJ, nome do usuário, e-mail e senha válidos.
3. Avançar para a configuração do Bling.
4. Verificar se a empresa já foi criada antes da conclusão da segunda etapa.
5. Informar as credenciais do aplicativo Bling e concluir o fluxo.

**Resultado esperado:**
- O primeiro passo cria apenas um cadastro pendente.
- A senha é armazenada em hash.
- A empresa e seu schema são criados somente após a conclusão da configuração do Bling.
- O primeiro usuário recebe o setor Administrador.
- O login é realizado conforme o fluxo previsto.

**Cenários negativos:** CNPJ inválido, e-mail inválido, CNPJ duplicado, senha inválida, credenciais Bling incorretas e cadastro pendente expirado.

## CT-002 — Login e sessão

**Objetivo:** validar autenticação e controle de sessão.

**Passos:**
1. Realizar login com CNPJ, e-mail e senha válidos.
2. Encerrar a sessão.
3. Tentar entrar com senha incorreta.
4. Tentar entrar com usuário inativo.
5. Acessar uma rota protegida sem autenticação.

**Resultado esperado:**
- O usuário válido acessa o sistema.
- Credenciais inválidas apresentam mensagem genérica.
- Usuários inativos não conseguem entrar.
- Rotas protegidas não ficam acessíveis sem autenticação.

## CT-003 — Isolamento entre empresas

**Objetivo:** verificar o isolamento dos dados entre tenants.

**Passos:**
1. Criar duas empresas de teste.
2. Cadastrar usuários e dados distintos em cada empresa.
3. Entrar na primeira empresa e consultar os registros.
4. Repetir o processo na segunda.
5. Tentar acessar dados da primeira empresa por uma sessão da segunda.

**Resultado esperado:**
- Cada empresa visualiza apenas os próprios dados.
- As consultas e gravações utilizam o schema correto.
- A troca de sessão ou o reaproveitamento de conexões não expõe dados de outra empresa.

## CT-004 — Permissões e setores

**Objetivo:** validar as regras de autorização.

**Passos:**
1. Criar um setor com permissão de visualização, mas sem permissão de alteração.
2. Entrar com um usuário desse setor.
3. Tentar acessar a funcionalidade de alteração pela interface.
4. Tentar acessar diretamente a rota protegida.
5. Tentar remover ou inativar o último administrador ativo.

**Resultado esperado:**
- O usuário acessa somente as funcionalidades autorizadas.
- A API bloqueia operações sem permissão, mesmo em requisições diretas.
- As dependências entre permissões são aplicadas no servidor.
- O sistema impede que a empresa fique sem administrador ativo.

## CT-005 — Conexão com o Bling

**Objetivo:** verificar a autorização OAuth2 e a manutenção da conexão.

**Passos:**
1. Iniciar a conexão com o Bling.
2. Autorizar o aplicativo de teste.
3. Verificar o retorno ao callback.
4. Confirmar o armazenamento dos tokens.
5. Testar a renovação do token expirado ou próximo da expiração.
6. Simular falha na renovação.

**Resultado esperado:**
- O parâmetro `state` é validado.
- Os tokens são associados à empresa correta.
- A renovação funciona quando possível.
- Falhas são tratadas e a integração é marcada como inativa quando necessário.

## CT-006 — Emissão de notas fiscais em lote

**Objetivo:** validar o fluxo de emissão, tratamento de erros e relatório final.

**Passos:**
1. Preparar pedidos de teste em aberto.
2. Selecionar um ou mais pedidos.
3. Informar o e-mail de destino e, se necessário, a data da nota.
4. Confirmar a emissão.
5. Acompanhar os resultados individuais.
6. Consultar o histórico de emissão.

**Resultado esperado:**
- O sistema verifica a configuração SMTP antes de iniciar o lote.
- Cada pedido é validado quanto a documento do cliente, itens e valores.
- A NF é criada e transmitida conforme o fluxo implementado.
- DANFE e XML são obtidos quando a emissão é concluída.
- Os pedidos faturados recebem o status correspondente.
- Um erro individual não interrompe o processamento dos demais pedidos.
- O relatório identifica sucessos, falhas e problemas de envio de e-mail.

**Cenários negativos:** pedido sem itens, documento inválido, item com valor zero, contato incompleto, falha na API, falha na transmissão e erro no SMTP.

**Critério adicional:** verificar se uma repetição após falha não gera notas duplicadas nem resultados inconsistentes.

## CT-007 — Histórico de notas fiscais

**Objetivo:** validar o registro das operações de emissão.

**Passos:**
1. Realizar uma emissão de teste bem-sucedida.
2. Realizar uma tentativa que resulte em erro controlado.
3. Abrir o histórico.
4. Atualizar a página e consultar novamente.

**Resultado esperado:**
- Os registros exibem data, pedido, nota, status, e-mail e motivo do erro, conforme aplicável.
- Os dados permanecem disponíveis após recarregar a tela.
- Os registros correspondem às operações efetivamente realizadas.

## CT-008 — Atualização de preços

**Objetivo:** validar alterações percentuais em produtos e variações.

**Passos:**
1. Selecionar uma categoria de teste.
2. Aplicar um percentual positivo.
3. Conferir os preços dos produtos e das variações.
4. Repetir em um produto de teste com percentual negativo.
5. Consultar o relatório do lote.

**Resultado esperado:**
- Percentuais positivos aumentam os preços e percentuais negativos os reduzem.
- Variações com preço próprio são atualizadas.
- Variações com preço zero continuam herdando o preço do produto pai.
- Uma falha individual não interrompe os demais produtos.
- O relatório registra os resultados do lote.

## CT-009 — Remanejamento de categoria

**Objetivo:** verificar a mudança de categoria dos produtos selecionados.

**Passos:**
1. Selecionar a categoria de origem.
2. Marcar produtos pai.
3. Escolher a categoria de destino.
4. Confirmar a operação.
5. Conferir os produtos e suas variações no Bling.
6. Consultar o relatório do lote.

**Resultado esperado:**
- Somente os produtos selecionados são remanejados.
- As variações acompanham o produto pai.
- O relatório registra sucessos e falhas.

## CT-010 — Criação de pedidos

**Objetivo:** validar a montagem e o envio de pedidos.

**Passos:**
1. Buscar e selecionar um cliente.
2. Pesquisar produtos por nome, código e categoria.
3. Informar quantidades por tamanho.
4. Adicionar os produtos.
5. Revisar e confirmar o pedido.
6. Consultar o pedido criado no sistema e no Bling.

**Resultado esperado:**
- O cliente selecionado é utilizado no pedido.
- As quantidades por tamanho correspondem aos itens enviados.
- Produtos com variações são agrupados corretamente na interface.
- O pedido é criado em aberto.
- A parcela à vista possui vencimento conforme a regra documentada.
- Quando aplicável, o vendedor vinculado é associado ao pedido.

## CT-011 — Área do vendedor

**Objetivo:** validar a visualização e o filtro de pedidos.

**Passos:**
1. Entrar com um usuário vinculado a um vendedor.
2. Consultar os pedidos.
3. Comparar os resultados com os pedidos do vendedor no Bling.
4. Entrar com um usuário autorizado a filtrar por vendedor.
5. Aplicar filtros diferentes.

**Resultado esperado:**
- O vendedor visualiza apenas os próprios pedidos.
- Usuários autorizados conseguem filtrar por vendedor.
- Os status apresentados correspondem às situações identificadas no Bling.

## CT-012 — Expedição e documentos

**Objetivo:** validar a geração dos materiais de expedição.

**Passos:**
1. Consultar notas fiscais autorizadas no período.
2. Selecionar notas para expedição.
3. Informar os volumes e indicar se é necessária uma CC-e.
4. Gerar o texto da carta de correção.
5. Gerar o PDF completo.
6. Gerar o CSV de endereços.
7. Conferir as etiquetas e a organização das páginas.

**Resultado esperado:**
- A listagem respeita os filtros e os tipos de nota previstos.
- O texto da CC-e segue o formato documentado.
- O PDF reúne o DANFE e as etiquetas correspondentes.
- O CSV utiliza o separador `;`.
- As etiquetas respeitam a regra de duas por folha A4.
- Notas diferentes não compartilham a mesma folha de etiquetas.

## CT-013 — Simulação e securitização

**Objetivo:** verificar cálculos e processamento das operações.

**Passos:**
1. Cadastrar uma securitizadora com taxa padrão.
2. Selecionar pedidos em aberto.
3. Conferir a taxa aplicada.
4. Simular a operação sem confirmar.
5. Comparar os valores calculados com os valores esperados.
6. Confirmar a operação em ambiente controlado.
7. Acompanhar o processamento até o status final.

**Resultado esperado:**
- A simulação não emite notas nem grava uma operação definitiva.
- O deságio segue a fórmula documentada.
- Vencimentos passados não geram deságio negativo.
- Cada parcela gera um item de operação.
- A emissão de NF permanece vinculada ao pedido.
- O status final distingue sucesso total, sucesso parcial e falha total.
- Erros de e-mail são registrados sem desfazer notas já emitidas.

## CT-014 — Registro de entregas

**Objetivo:** validar os estados e o registro de comprovantes.

**Passos:**
1. Consultar operações com notas emitidas.
2. Identificar itens pendentes, entregues e atrasados.
3. Registrar uma entrega de teste.
4. Informar os dados de recebimento.
5. Anexar um arquivo permitido.
6. Consultar novamente o item.

**Resultado esperado:**
- O estado da entrega corresponde às regras de prazo e registro.
- Os dados de recebimento são persistidos.
- Arquivos JPG, PNG e PDF dentro do limite de 3 MB são aceitos.
- Arquivos inválidos ou acima do limite são rejeitados.
- O comprovante continua disponível após atualizar a página.

## CT-015 — Prorrogação de vencimento

**Objetivo:** verificar a solicitação e o histórico de prorrogação.

**Passos:**
1. Selecionar um título ainda não entregue.
2. Informar um novo vencimento posterior ao atual.
3. Gerar o rascunho de e-mail.
4. Conferir a substituição de `{NOVA_DATA}`.
5. Enviar em ambiente de teste.
6. Consultar o título e o histórico.

**Resultado esperado:**
- O sistema rejeita datas que não sejam posteriores ao vencimento atual.
- O rascunho apresenta os dados corretos.
- O vencimento e o prazo de entrega são atualizados somente após o envio bem-sucedido.
- Falhas no envio não registram uma prorrogação concluída.
- O histórico registra as operações realizadas.
- O deságio existente não é recalculado, conforme a regra atual.

## CT-016 — Assistente de IA

**Objetivo:** verificar consultas, permissões e limites do assistente.

**Passos:**
1. Consultar a quantidade de notas emitidas em um período.
2. Consultar pedidos em aberto há determinado número de dias.
3. Consultar entregas atrasadas.
4. Consultar o vendedor com mais pedidos.
5. Repetir consultas com usuários sem as permissões necessárias.
6. Simular indisponibilidade ou limite de uso do provedor de IA.

**Resultado esperado:**
- As respostas correspondem aos dados disponíveis.
- As ferramentas exigem as permissões apropriadas.
- A empresa e o usuário são determinados pela sessão autenticada.
- O assistente não executa operações de escrita.
- A ausência de dados é tratada sem inventar resultados.
- A indisponibilidade do provedor apresenta mensagem apropriada ou utiliza o fallback previsto.

## CT-017 — Configurações SMTP e fiscais

**Objetivo:** validar a configuração e a manutenção dos dados.

**Passos:**
1. Cadastrar uma configuração SMTP de teste.
2. Utilizar a função de testar envio.
3. Editar a configuração sem preencher novamente a senha.
4. Consultar os dados fiscais.
5. Tentar alterar o CNPJ.

**Resultado esperado:**
- O envio de teste funciona com credenciais válidas.
- Senhas SMTP são armazenadas criptografadas.
- Deixar a senha em branco durante a edição mantém a senha existente.
- O nome da empresa pode ser editado conforme as regras.
- O CNPJ permanece somente leitura.

## CT-018 — Regressão após funcionalidade nova

**Objetivo:** identificar efeitos colaterais de alterações recentes.

**Passos:**
1. Executar os casos relacionados à funcionalidade alterada.
2. Repetir os fluxos que dependem dela.
3. Testar login, permissões e isolamento multiempresa.
4. Conferir o banco de dados e os registros de auditoria disponíveis.
5. Comparar os resultados com a versão anterior ou com o comportamento esperado documentado.

**Resultado esperado:**
- A funcionalidade nova atende aos critérios de aceite.
- As funcionalidades relacionadas continuam operando corretamente.
- Não há perda, duplicação ou exposição indevida de dados.
- Não há erros novos que impeçam os fluxos principais.

# 5. Modelo de registro de execução

Para cada caso, preencher:

- **ID do teste:** identificador único.
- **Funcionalidade:** módulo testado.
- **Responsável:** nome do testador.
- **Data:** data da execução.
- **Ambiente e versão:** local, homologação ou produção; versão testada.
- **Pré-condições:** dados e acessos necessários.
- **Passos executados:** sequência realizada.
- **Resultado esperado:** comportamento previsto.
- **Resultado obtido:** comportamento observado.
- **Status:** aprovado, reprovado, bloqueado ou não executado.
- **Evidências:** capturas de tela, logs e identificadores das operações.
- **Defeito associado:** identificação do problema, se houver.
- **Observações:** informações complementares.

# 6. Critérios de prioridade

## P0 — Crítico
Falhas que permitem acesso indevido entre empresas, comprometem dados ou causam operações fiscais duplicadas ou incorretas.

## P1 — Alto
Falhas que impedem emissão de notas, criação de pedidos, processamento de operações ou outras funções essenciais do negócio.

## P2 — Médio
Falhas em filtros, relatórios, cálculos auxiliares, telas e funcionalidades com alternativas operacionais.

## P3 — Baixo
Problemas visuais, de texto ou de usabilidade que não impedem o fluxo principal.

# 7. Critérios de aprovação da entrega

A entrega poderá ser considerada aprovada quando:

1. Todos os casos críticos forem executados e aprovados.
2. Não existirem defeitos críticos ou altos em aberto que comprometam os fluxos essenciais.
3. As permissões e o isolamento multiempresa forem validados.
4. As integrações necessárias tiverem sido verificadas em ambiente controlado.
5. As funcionalidades alteradas e os fluxos relacionados tiverem passado pela regressão.
6. Os resultados e as evidências estiverem registrados.
7. Os responsáveis pela validação aprovarem eventuais limitações conhecidas.

# 8. Relatório final

Ao concluir a rodada, registrar:

- Total de casos planejados.
- Total de casos executados.
- Quantidade de aprovados, reprovados, bloqueados e não executados.
- Defeitos por prioridade.
- Funcionalidades que não puderam ser testadas.
- Riscos conhecidos.
- Decisão final: aprovado, aprovado com ressalvas ou reprovado.

**Observação:** este plano foi elaborado a partir da documentação funcional disponível. Os cenários devem ser ajustados quando os requisitos específicos das novas funcionalidades forem definidos. O plano não representa evidência de que os testes já foram executados ou de que o sistema está aprovado.