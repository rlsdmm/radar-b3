"""Testes das regras dos robôs. Rodar: python test_robo.py"""
from datetime import datetime
from robo import BRT, ROBOS, decidir, nova_carteira, pregoes_entre, tipo_noticia

CAUT, APR = ROBOS
t = lambda s: int(datetime.fromisoformat(s).replace(tzinfo=BRT).timestamp() * 1000)
PREGOES = ["2026-12-22", "2026-12-23", "2026-12-28", "2026-12-29", "2026-12-30"]


def noticia(titulo, tk="VALE3", ref=10):
    return dict(tk=tk, data="2026-12-28T09:00:00-03:00", tom="positiva", titulo=titulo, precoRef=ref)


def rodar(robo, noticias, precos, quando="2026-12-28T10:30", cart=None, div={}):
    cart = cart or nova_carteira(t("2026-12-28T08:00"), robo, 100000)
    return decidir(cart, noticias, precos, t(quando), robo["regras"], PREGOES, div)


# Natal (24 e 25/12) e fim de semana não contam como pregão
assert pregoes_entre(t("2026-12-23T11:00"), t("2026-12-28T11:00"), PREGOES) == 1

assert tipo_noticia(noticia("Vale sobe 3% e fecha a R$ 60")) == "preco"
assert tipo_noticia(noticia("Petrobras passa a subir mais de 1,3% no começo da tarde")) == "preco"
assert tipo_noticia(noticia("Lucro da Vale sobe 10% no trimestre")) == "fato"
assert tipo_noticia(noticia("Vale aprova R$ 1 bilhão em JCP")) == "provento"
assert tipo_noticia(noticia("Vale vende mina por R$ 1 bilhão; a ação sobe 5%")) == "fato"

FATO, ALTA = noticia("Vale vende mina"), noticia("Vale sobe 3%")
assert rodar(CAUT, [FATO], {"VALE3": 10.1})[1][0]["acao"] == "compra"
assert rodar(CAUT, [FATO], {"VALE3": 10.3})[1][0]["motivo"] == "ja_subiu"
assert rodar(CAUT, [ALTA], {"VALE3": 10.1})[1][0]["motivo"] == "tipo_preco"
assert rodar(APR, [ALTA], {"VALE3": 11})[1][0]["acao"] == "compra"

# dividendo entra uma vez só, e a queda da data ex não dispara o stop
c, _ = rodar(CAUT, [FATO], {"VALE3": 10})
div = {"VALE3": {"2026-12-28": 5, "2026-12-29": 1}}  # comprou no próprio dia 28: não recebe o de 28
c, d = rodar(CAUT, [FATO], {"VALE3": 9}, "2026-12-29T11:00", c, div)
assert [x["acao"] for x in d] == ["dividendo"] and c["caixa"] == 2460
c, d = rodar(CAUT, [FATO], {"VALE3": 9}, "2026-12-29T11:15", c, div)
assert d == [] and c["caixa"] == 2460
print("tudo certo")
