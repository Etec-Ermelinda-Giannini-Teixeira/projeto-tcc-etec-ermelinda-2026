"""paginacao.py — helper único de filtro/paginação em memória (?q=&status=&pagina=)."""

from math import ceil
from urllib.parse import urlencode

POR_PAGINA = 10


def contem(q: str | None, *campos) -> bool:
    """True se q vazio ou se qualquer campo contém q (sem diferenciar maiúsculas)."""
    termo = (q or "").strip().lower()
    if not termo:
        return True
    return any(termo in str(c or "").lower() for c in campos)


def paginar(lista: list, pagina: int = 1, por_pagina: int = POR_PAGINA) -> dict:
    total = len(lista)
    paginas = max(1, ceil(total / por_pagina))
    pagina = min(max(1, pagina), paginas)
    ini = (pagina - 1) * por_pagina
    return {"itens": lista[ini:ini + por_pagina], "pagina": pagina, "paginas": paginas, "total": total}


def montar_qs(**filtros) -> str:
    """Querystring dos filtros ativos (sem 'pagina'), para os links de paginação."""
    return urlencode({k: v for k, v in filtros.items() if v})