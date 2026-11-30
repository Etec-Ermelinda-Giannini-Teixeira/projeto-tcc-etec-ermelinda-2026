from datetime import date
from decimal import Decimal
from NEXTSYNC.services.securitizacao_service import simular

def test_desagio_simples():
    r = simular([{"valor": 1000, "vencimento": date(2026, 11, 25), "data_emissao": date(2026, 10, 26)}], "0.1", data_base=date(2026, 11, 25))
    assert r["itens"][0]["dias"] == 30
    assert r["desagio"] == Decimal("30.00")
    assert r["liquido"] == Decimal("970.00")

def test_data_base_anterior_a_emissao_sem_desagio():
    r = simular([{"valor": 500, "vencimento": date(2026, 11, 25), "data_emissao": date(2026, 10, 26)}], "0.1", data_base=date(2026, 10, 1))
    assert r["desagio"] == Decimal("0.00")

from datetime import timedelta
from NEXTSYNC.services.securitizacao_service import PRAZO_ENTREGA_DIAS_ANTES_VENCIMENTO

def test_prazo_entrega_e_vencimento_menos_5():
    v = date(2026, 11, 25)
    r = simular([{"valor": 100, "vencimento": v, "data_emissao": date(2026, 10, 26)}], "0.1", data_base=date(2026, 11, 25))
    assert r["itens"][0]["prazo_entrega"] == v - timedelta(days=PRAZO_ENTREGA_DIAS_ANTES_VENCIMENTO)

def test_totais_somam_itens():
    itens = [{"valor": 1000, "vencimento": date(2026, 11, 25), "data_emissao": date(2026, 10, 26)},
             {"valor": 500, "vencimento": date(2026, 12, 25), "data_emissao": date(2026, 10, 26)}]
    r = simular(itens, "0.1", data_base=date(2026, 11, 25))
    assert r["bruto"] == Decimal("1500.00")
    assert r["bruto"] - r["desagio"] == r["liquido"]
