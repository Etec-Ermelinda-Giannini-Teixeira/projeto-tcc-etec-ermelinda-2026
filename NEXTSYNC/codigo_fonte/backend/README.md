# Backend — espelho acadêmico

A versão operacional permanece na raiz para manter o Render funcionando. Para executar este espelho isolado, copie as pastas `templates` e `static` de `../frontend/` para o diretório do backend, configure um `.env` local com banco de desenvolvimento e instale `requirements.txt`. Execute `uvicorn main:app --reload --port 8000` neste diretório. Não utilize credenciais de produção. Para testes e deploy oficiais, siga o README da raiz.
