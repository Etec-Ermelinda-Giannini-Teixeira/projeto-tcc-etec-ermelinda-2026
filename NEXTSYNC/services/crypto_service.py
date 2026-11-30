"""
crypto_service.py — Criptografia reversível para dados sensíveis salvos no banco
(hoje só a senha SMTP, mas serve pra qualquer outro segredo futuro).

DECISÃO: não criamos uma variável nova no .env pra chave de criptografia.
Em vez disso, derivamos a Fernet key a partir do JWT_SECRET_KEY que já existe
e já é secreto por ambiente. Usamos PBKDF2 (mesmo princípio de hash de senha,
mas aqui é só pra "esticar" o secret em 32 bytes válidos pra Fernet).

TRADE-OFF (importante avisar o usuário, não é bug):
Se o JWT_SECRET_KEY for rotacionado/trocado no .env, toda senha SMTP salva
anteriormente fica ilegível (decrypt falha). Não é um problema grave — o
usuário só precisa reconfigurar o SMTP na página de configurações. Isso é
proposital: preferimos zero infra nova a mais uma env var pra gerenciar.
"""

import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv

load_dotenv()

JWT_SECRET = os.getenv("JWT_SECRET_KEY")

# Salt fixo só para diferenciar este uso do PBKDF2 de outros usos do mesmo
# secret (ex: se um dia o JWT_SECRET_KEY for usado em outro derive). Não
# precisa ser segredo — o que protege é o JWT_SECRET_KEY em si.
_SALT = b"bling-automacao-smtp-crypto-v1"


def _gerar_fernet() -> Fernet:
    """
    PBKDF2-HMAC-SHA256 com 480_000 iterações (padrão OWASP 2023) transforma
    o JWT_SECRET_KEY em uma chave de 32 bytes, depois codifica em
    urlsafe-base64 — formato exigido pelo Fernet.
    """
    if not JWT_SECRET:
        raise RuntimeError(
            "JWT_SECRET_KEY não definido no .env — necessário para criptografar dados SMTP."
        )

    chave_derivada = hashlib.pbkdf2_hmac(
        "sha256",
        JWT_SECRET.encode("utf-8"),
        _SALT,
        480_000,
        dklen=32,
    )
    fernet_key = base64.urlsafe_b64encode(chave_derivada)
    return Fernet(fernet_key)


def criptografar(texto_plano: str) -> str:
    """Cifra uma string e retorna o token Fernet como string (pronto pra salvar em coluna Text)."""
    fernet = _gerar_fernet()
    return fernet.encrypt(texto_plano.encode("utf-8")).decode("utf-8")


def descriptografar(token_cifrado: str) -> str:
    """
    Decifra o token Fernet salvo no banco.
    Levanta ValueError (não a exception interna da lib) se o token for
    inválido ou se o JWT_SECRET_KEY mudou desde que foi cifrado — assim quem
    chama trata com um except genérico sem precisar importar cryptography.
    """
    fernet = _gerar_fernet()
    try:
        return fernet.decrypt(token_cifrado.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        raise ValueError(
            "Não foi possível decifrar a senha SMTP — o JWT_SECRET_KEY pode ter mudado. "
            "Reconfigure o SMTP na página de Configurações."
        )