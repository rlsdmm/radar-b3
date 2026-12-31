"""Testes das regras dos robôs. Rodar: python test_robo.py"""
from datetime import datetime
from robo import BRT, ROBOS, decidir, nova_carteira, pregoes_entre, texto_aviso, tipo_noticia

CAUT, APR = ROBOS
t = lambda s: int(datetime.fromisoformat(s).replace(tzinfo=BRT).timestamp() * 1000)
PREGOES = ["2026-12-22", "2026-12-23", "2026-12-28", "2026-12-29", "2026-12-30"]
SETORES = dict(VALE3="mina", GGBR4="mina", A="a", B="b", C="c", D="d", E="e", F="f")


def noticia(titulo, tk="VALE3", nota=4, tom="positiva", data="2026-12-28T09:00:00-03:00"):
    n = dict(tk=tk, data=data, tom=tom, titulo=titulo, precoRef=10, impacto=nota)
    return {k: v for k, v in n.items() if v is not None}


def rodar(robo, noticias, precos, quando="2026-12-28T10:30", cart=None, div={}, baixa=False):
    cart = cart or nova_carteira(t("2026-12-28T08:00"), robo, 100000)
    c, d = decidir(cart, noticias, precos, t(quando), robo["regras"], PREGOES, div, SETORES, baixa)
    for x in d:
        if x["acao"] in ("compra", "venda"):
            texto_aviso(x, robo["regras"], robo["nome"])  # todo motivo precisa ter texto
    return c, d


motivo = lambda r: r[1][0]["motivo"]

# Natal (24 e 25/12) e fim de semana não contam como pregão
assert pregoes_entre(t("2026-12-23T11:00"), t("2026-12-28T11:00"), PREGOES) == 1

assert tipo_noticia(noticia("Vale sobe 3% e fecha a R$ 60")) == "preco"
assert tipo_noticia(noticia("Lucro da Vale sobe 10% no trimestre")) == "fato"
assert tipo_noticia(noticia("Vale aprova R$ 1 bilhão em JCP")) == "provento"
assert tipo_noticia(noticia("Vale vende mina por R$ 1 bilhão; a ação sobe 5%")) == "fato"
assert tipo_noticia({**noticia("Vale sobe 3%"), "tipo": "fato"}) == "fato"

# nota, tipo e alta desde a notícia
FATO = noticia("Vale vende mina")
assert motivo(rodar(CAUT, [FATO], {"VALE3": 10.1})) == "noticia_positiva"
assert motivo(rodar(CAUT, [FATO], {"VALE3": 10.3})) == "ja_subiu"
assert motivo(rodar(CAUT, [noticia("x", nota=3)], {"VALE3": 10})) == "nota_baixa"
assert motivo(rodar(APR, [noticia("x", nota=3)], {"VALE3": 10.3})) == "noticia_positiva"
assert motivo(rodar(CAUT, [noticia("x", nota=None)], {"VALE3": 10})) == "sem_nota"
assert motivo(rodar(APR, [noticia("Vale sobe 3%")], {"VALE3": 10})) == "tipo_preco"

# mercado em baixa: metade do valor
assert rodar(CAUT, [FATO], {"VALE3": 10}, baixa=True)[0]["caixa"] == 2700

# limite por setor: fica a de nota maior, mesmo que venha depois na lista
c, _ = rodar(CAUT, [FATO, noticia("y", "GGBR4", 5)], {"VALE3": 10, "GGBR4": 10})
assert list(c["posicoes"]) == ["GGBR4"]

# cheio: nota igual não entra, nota maior troca a pior
P = dict.fromkeys("ABCDEF", 10)
cheia, _ = rodar(CAUT, [noticia("x", k) for k in "ABCDE"], P)
nova = lambda nota: noticia("y", "F", nota, data="2026-12-29T09:00:00-03:00")
assert motivo(rodar(CAUT, [nova(4)], P, "2026-12-29T11:00", cheia)) == "limite"
c, d = rodar(CAUT, [nova(5)], {**P, "C": 9.5}, "2026-12-29T11:00", cheia)
assert [x["motivo"] for x in d] == ["troca", "noticia_positiva"] and "C" not in c["posicoes"] and "F" in c["posicoes"]

# trava de lucro: sobe 8%, recua para 4%
c0, _ = rodar(CAUT, [FATO], {"VALE3": 10})
c, d = rodar(CAUT, [], {"VALE3": 10.8}, cart=c0)
assert d == []
assert motivo(rodar(CAUT, [], {"VALE3": 10.4}, cart=c)) == "trava"

# notícia negativa: fraca não vende; forte ou sem nota vende
neg = lambda nota: noticia("z", nota=nota, tom="negativa", data="2026-12-29T09:00:00-03:00")
assert rodar(CAUT, [neg(2)], {"VALE3": 10}, "2026-12-29T11:00", c0)[1] == []
assert motivo(rodar(CAUT, [neg(3)], {"VALE3": 10}, "2026-12-29T11:00", c0)) == "noticia_negativa"
assert motivo(rodar(CAUT, [neg(None)], {"VALE3": 10}, "2026-12-29T11:00", c0)) == "noticia_negativa"

# dividendo entra uma vez só, e a queda da data ex não dispara o stop
div = {"VALE3": {"2026-12-28": 5, "2026-12-29": 1}}  # comprou no próprio dia 28: não recebe o de 28
c, d = rodar(CAUT, [], {"VALE3": 9}, "2026-12-29T11:00", c0, div)
assert [x["acao"] for x in d] == ["dividendo"] and c["caixa"] == 2460
c, d = rodar(CAUT, [], {"VALE3": 9}, "2026-12-29T11:15", c, div)
assert d == [] and c["caixa"] == 2460
print("tudo certo")
