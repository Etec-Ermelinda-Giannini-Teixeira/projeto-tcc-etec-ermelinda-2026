# Identidade visual NextSYNC

O refinamento usa a referência Supabase fornecida pelo usuário como direção de composição: superfícies escuras, linhas discretas, tipografia regular e cor aplicada com intenção. A marca NextSYNC, o verde original do logotipo, os módulos e o tema claro continuam presentes.

## Decisões aplicadas

- O fundo escuro conserva uma nuance azul do produto e usa superfícies próximas entre si. Bordas definem os componentes, sem brilho, gradientes ou sombras decorativas.
- Inter local é a fonte de toda a interface. Texto regular e ênfase em peso 500 definem a hierarquia; o logotipo mantém seu peso e desenho próprios.
- O verde mais vivo fica no logotipo, no indicador ativo e no foco. A ação principal usa um verde mais sóbrio, com texto branco. Ações auxiliares ficam neutras. No ajuste de preços, o filtro perde o destaque quando o usuário chega à etapa de aplicar o percentual.
- Vermelho e âmbar continuam disponíveis para erros e atrasos operacionais. Mensagens e ícones também informam o estado, sem depender só da cor.
- O dashboard prioriza dados que o servidor já entrega: notas emitidas, atualizações de preços e estado da conexão. Não há barras decorativas ou gráficos sem dados. Rotinas aparecem como uma lista; a configuração inicial concluída fica recolhida, disponível quando necessária.
- A tela de acesso mantém os três campos do login e coloca a identificação do produto no cabeçalho. O formulário tem título próprio e não depende de um cartão flutuante.
- Menus, formulários, modais, rotas, permissões e ações de negócio permanecem no fluxo existente.
- O foco de teclado é visível, mesmo onde a referência visual sugeria apenas uma mudança de borda. O tema claro usa o mesmo sistema de espaçamento e de prioridade do tema escuro.

## Base da pesquisa

Estas referências orientam a clareza e a consistência da interface. Não existe um critério técnico que determine se um visual tem “cara de IA”; o diagnóstico visual é uma avaliação deste projeto.

- [NN/g — Aesthetic and Minimalist Design](https://www.nngroup.com/articles/aesthetic-minimalist-design/): reduzir elementos que competem com a informação necessária, sem remover recursos úteis.
- [NN/g — Principles of Visual Design](https://www.nngroup.com/articles/principles-visual-design/): estabelecer hierarquia por escala, contraste, posição e proximidade.
- [IBM Carbon — Button usage](https://carbondesignsystem.com/components/button/usage/): distinguir a ação principal das demais ações do fluxo.
- [W3C — Contrast Minimum](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html): contraste mínimo de texto, inclusive dicas e placeholders.
- [W3C — Focus Visible](https://www.w3.org/WAI/WCAG22/Understanding/focus-visible.html): preservar a indicação de foco para navegação por teclado.

## Manutenção

Os tokens e componentes de adaptação ficam em `static/front/integracao.css`; os estilos dos módulos continuam separados. O dashboard novo e as páginas de autenticação não carregam o CSS do dashboard estático antigo. A fonte Inter é servida em `static/vendor/inter/`, junto da licença OFL, sem dependência do Google Fonts.

A validação de navegador usa o servidor isolado descrito no README e APIs simuladas. Ela verifica os temas, desktop/celular e os fluxos existentes sem emitir notas ou alterar dados reais.
