"""Robôs de notícias: jogam na carteira simulada das salas do Radar B3 (dinheiro de mentira).

São dois robôs, com as regras gravadas na carteira para a página mostrar:
- Cada notícia traz uma nota de impacto de 1 a 5 (campo impacto do noticias.json, dada por quem pesquisa).
  O robô compra R$ 600 da ação com notícia positiva de nota alta o bastante, da maior nota para a menor.
- Compra metade do valor quando o Ibovespa está abaixo da média de 20 pregões, e limita ações do mesmo setor.
- Com 5 ações, troca a de menor nota se a notícia nova tiver nota maior.
- Vende tudo da ação no que acontecer primeiro: notícia negativa dela com nota 3 ou mais (ou sem nota),
  queda de 8% sobre o preço pago, recuo desde o pico depois de um bom ganho, ou 10 pregões desde a compra.
- O cauteloso exige nota maior, só aceita fato novo e realiza o lucro antes; o apressado arrisca mais.
- Dividendos e JCP entram no caixa na data ex (valor bruto, sem imposto) e contam no resultado da ação.
- Só opera no pregão (10h às 17h55 em Brasília), pelo último preço coletado, e só se a coleta
  trouxe preço de hoje: em feriado não há preço novo e o robô fica parado.

Uso:
  python robo.py            grava no Firebase (precisa de FIREBASE_SA e ROBO_SALAS)
  python robo.py --seco     só mostra o que faria, sem gravar (lê os dados públicos)
ROBO_SALAS: códigos das salas separados por vírgula (fica num segredo do GitHub, não no código).
"""
import json, os, re, sys, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from coletar import SETOR, firebase_db

AQUI = Path(__file__).parent
DB_URL = "https://radar-b3-ibov-default-rtdb.firebaseio.com"
BRT = timezone(timedelta(hours=-3))
# trava: depois de ganhar `ativa`%, vende se o ganho recuar `recuo` pontos desde o pico
REGRAS = dict(valorCompra=600, maxPosicoes=5, stop=-8, maxPregoes=10, janelaHoras=24, minNegativa=3)
ROBOS = [
    dict(id="robonoticias01", tipo="cauteloso", nome="Robô cauteloso",
         regras={**REGRAS, "minImpacto": 4, "tipos": ["fato"], "maxAltaNoticia": 2, "maxSetor": 1, "trava": dict(ativa=6, recuo=3)}),
    dict(id="robonoticias02", tipo="apressado", nome="Robô apressado",
         regras={**REGRAS, "minImpacto": 3, "tipos": ["fato", "provento"], "maxAltaNoticia": 5, "maxSetor": 2, "trava": dict(ativa=10, recuo=5)}),
]


def ler(caminho):
    """Leitura pública (dados/ e salas/<codigo> podem ser lidos sem login)."""
    with urllib.request.urlopen(f"{DB_URL}/{caminho}.json", timeout=30) as r:
        return json.load(r)


def pregao_aberto(agora):
    a = agora.astimezone(BRT)
    h = a.hour + a.minute / 60
    return a.weekday() < 5 and 10 <= h < 17 + 55 / 60


def dia(ms_):
    return f"{datetime.fromtimestamp(ms_ / 1000, BRT):%Y-%m-%d}"


def pregoes_entre(ms_ini, ms_fim, pregoes):
    """Quantos pregões houve depois do dia da compra, até hoje."""
    return sum(dia(ms_ini) < d <= dia(ms_fim) for d in pregoes)


# Título que começa contando a alta da ação ("Vale sobe 3%..."), e não a de um resultado ("Lucro da Vale sobe 10%")
SO_PRECO = re.compile(r"^(?!.*\b(lucro|receita|produção|vendas|ebitda)\b.*\b(sobe|sobem|subir)\b)"
                      r"[^;,]{0,40}\b(sobe|sobem|passa a subir|lidera as altas)\b", re.I)
PROVENTO = re.compile(r"\b(dividendos?|jcp)\b", re.I)


def tipo_noticia(n):
    """'preco' (só conta que a ação subiu), 'provento' (dividendo/JCP) ou 'fato'."""
    if n.get("tipo"):  # quem pesquisou já classificou; o título só decide nas notícias antigas
        return n["tipo"]
    titulo = n.get("titulo", "")
    if SO_PRECO.search(titulo):
        return "preco"
    return "provento" if PROVENTO.search(titulo) else "fato"


def nid(n):
    return f"{n['tk']}|{n['data']}"


def ms(iso):
    return int(datetime.fromisoformat(iso).timestamp() * 1000)


def nova_carteira(agora_ms, robo, ibov):
    return dict(ibovIni=ibov, nome=robo["nome"], robo=True, roboTipo=robo["tipo"], inicial=3000, caixa=3000, cdiPct=100, criadaEm=agora_ms,
                posicoes={}, historico=[], log=[], vistas=[], regras=robo["regras"])


def decidir(cart, noticias, precos, agora_ms, regras, pregoes, div, setores, em_baixa, rever_desde_ms=None):
    """Aplica as regras. Devolve a carteira nova e as decisões desta rodada (sem gravar nada).
    pregoes: dias com pregão; div: {ação: {data ex: valor por ação}}; setores: {ação: setor};
    em_baixa: Ibovespa abaixo da média de 20 pregões.
    rever_desde_ms: olha de novo as notícias publicadas desde esse momento, mesmo as já vistas
    ou de antes do robô existir (usado uma vez, à mão, pelo workflow)."""
    c = json.loads(json.dumps(cart))
    for k, v in (("posicoes", {}), ("historico", []), ("log", []), ("vistas", [])):
        if not c.get(k):
            c[k] = v
    vistas = set() if rever_desde_ms else set(c["vistas"])
    corte = rever_desde_ms if rever_desde_ms else c["criadaEm"] - regras["janelaHoras"] * 3600_000
    decisoes = []

    def registrar(**d):
        d["t"] = agora_ms
        decisoes.append({k: v for k, v in d.items() if v is not None})

    novas = sorted((n for n in noticias if n.get("tk") and n.get("data") and nid(n) not in vistas
                    and ms(n["data"]) <= agora_ms), key=lambda n: ms(n["data"]))

    # 0) dividendos: recebe quem comprou antes da data ex (cada data só uma vez)
    for tk, p in c["posicoes"].items():
        for ex, valor in sorted(div.get(tk, {}).items()):
            if dia(p["desde"]) < ex <= dia(agora_ms) and ex not in p.get("divs", []):
                total = round(p["qtd"] * valor, 2)
                c["caixa"] = round(c["caixa"] + total, 2)
                p["div"] = round(p.get("div", 0) + total, 2)
                p["divs"] = p.get("divs", []) + [ex]
                registrar(acao="dividendo", motivo="provento_recebido", tk=tk, qtd=p["qtd"], valor=total)

    def retorno(tk):
        p = c["posicoes"][tk]
        return ((precos[tk] * p["qtd"] + p.get("div", 0)) / p["custo"] - 1) * 100

    def vender(tk, motivo, **extra):
        ret = retorno(tk)
        p = c["posicoes"].pop(tk)
        c["caixa"] = round(c["caixa"] + p["qtd"] * precos[tk], 2)
        c["historico"].append(dict(t=agora_ms, tipo="venda", tk=tk, qtd=p["qtd"], preco=precos[tk]))
        registrar(acao="venda", tk=tk, qtd=p["qtd"], preco=precos[tk], motivo=motivo, ret=round(ret, 1), **extra)

    # 1) vendas
    trava = regras["trava"]
    for tk, p in list(c["posicoes"].items()):
        if not precos.get(tk):
            continue
        ret = retorno(tk)
        p["pico"] = round(max(ret, p.get("pico", 0)), 2)
        neg = next((n for n in novas if n["tk"] == tk and n.get("tom") == "negativa" and ms(n["data"]) >= p["desde"]
                    and n.get("impacto", 5) >= regras["minNegativa"]), None)
        if neg:
            vender(tk, "noticia_negativa", titulo=neg.get("titulo"), titulo_en=neg.get("titulo_en"))
        elif ret <= regras["stop"]:
            vender(tk, "stop")
        elif p["pico"] >= trava["ativa"] and p["pico"] - ret >= trava["recuo"]:
            vender(tk, "trava", pico=round(p["pico"], 1))
        elif pregoes_entre(p["desde"], agora_ms, pregoes) >= regras["maxPregoes"]:
            vender(tk, "tempo")

    # 2) compras, da maior nota para a menor (cada notícia só é olhada uma vez)
    valor = regras["valorCompra"] / (2 if em_baixa else 1)
    for n in sorted(novas, key=lambda n: -n.get("impacto", 0)):
        vistas.add(nid(n))
        if n.get("tom") != "positiva":
            continue
        if ms(n["data"]) < corte:
            continue  # notícia de antes do robô existir (ou de antes do período revisto)
        tk, preco, nota = n["tk"], precos.get(n["tk"]), n.get("impacto")
        base = dict(tk=tk, titulo=n.get("titulo"), titulo_en=n.get("titulo_en"), nota=nota)
        alta = round((preco / n["precoRef"] - 1) * 100, 1) if preco and n.get("precoRef") else None
        tipo = tipo_noticia(n)
        cheio = len(c["posicoes"]) >= regras["maxPosicoes"]
        # a mais fraca: menor nota e, no empate, pior resultado
        fraca = min((t for t in c["posicoes"] if precos.get(t)), default=None,
                    key=lambda t: (c["posicoes"][t].get("nota", 0), retorno(t))) if cheio else None
        if fraca and c["posicoes"][fraca].get("nota", 0) >= (nota or 0):
            fraca = None
        mesmo_setor = sum(setores[t] == setores.get(tk) for t in c["posicoes"] if t != fraca)
        disponivel = c["caixa"] + (c["posicoes"][fraca]["qtd"] * precos[fraca] if fraca else 0)
        qtd = int(min(valor, disponivel) // preco) if preco else 0
        motivo = ("sem_preco" if not preco else
                  "tipo_" + tipo if tipo not in regras["tipos"] else
                  "sem_nota" if nota is None else
                  "nota_baixa" if nota < regras["minImpacto"] else
                  "ja_subiu" if alta is not None and alta > regras["maxAltaNoticia"] else
                  "ja_tem" if tk in c["posicoes"] else
                  "limite" if cheio and not fraca else
                  "setor" if mesmo_setor >= regras["maxSetor"] else
                  "sem_caixa" if qtd < 1 else None)
        if motivo:
            registrar(acao="ignorou", motivo=motivo, alta=alta, **base)
            continue
        if fraca:
            vender(fraca, "troca", por=tk)
        custo = round(qtd * preco, 2)
        c["caixa"] = round(c["caixa"] - custo, 2)
        c["posicoes"][tk] = dict(qtd=qtd, custo=custo, desde=agora_ms, nota=nota)
        c["historico"].append(dict(t=agora_ms, tipo="compra", tk=tk, qtd=qtd, preco=preco))
        registrar(acao="compra", motivo="noticia_positiva", qtd=qtd, preco=preco, alta=alta, **base)

    ids_atuais = {nid(n) for n in noticias if n.get("tk") and n.get("data")}
    c["vistas"] = sorted(v for v in vistas if v in ids_atuais)
    c["log"] = (c["log"] + decisoes)[-60:]
    c["historico"] = c["historico"][-200:]
    c["regras"] = regras
    c["rodouEm"] = agora_ms
    return c, decisoes


def brl(v):
    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def texto_aviso(d, regras, nome):
    """Título e mensagem do aviso no celular para uma compra ou venda do robô."""
    if d["acao"] == "compra":
        alta = d.get("alta")
        andou = f" A ação já tinha andado {alta:+.1f}% desde a notícia.".replace(".", ",", 1) if alta is not None else ""
        return (f"{nome} comprou {d['tk']}",
                f"Comprou {d['qtd']} {d['tk']} a R$ {brl(d['preco'])} (R$ {brl(d['qtd'] * d['preco'])}). "
                f"Notícia positiva, nota {d['nota']} de 5: {d.get('titulo', '')}.{andou} Carteira simulada, dinheiro de mentira.")
    motivos = dict(noticia_negativa=f"notícia negativa: {d.get('titulo', '')}", stop=f"caiu além do limite de {abs(regras['stop'])}%",
                   trava=f"o ganho chegou a {d.get('pico')}% e recuou", troca=f"trocou por {d.get('por')}, com notícia mais forte",
                   tempo=f"completou {regras['maxPregoes']} pregões")
    ret = f"{d['ret']:+.1f}%".replace(".", ",")
    return (f"{nome} vendeu {d['tk']} ({ret})",
            f"Vendeu {d['qtd']} {d['tk']} a R$ {brl(d['preco'])}. Motivo: {motivos.get(d['motivo'], d['motivo'])}. "
            f"Carteira simulada, dinheiro de mentira.")


def avisar(decisoes, sala, robo):
    """Manda um aviso no celular (app ntfy) para cada compra ou venda. O tópico fica no segredo NTFY_TOPIC."""
    topico = os.environ.get("NTFY_TOPIC", "").strip()
    if not topico:
        return
    for d in decisoes:
        if d["acao"] not in ("compra", "venda"):
            continue
        titulo, mensagem = texto_aviso(d, robo["regras"], robo["nome"])
        corpo = json.dumps(dict(topic=topico, title=titulo, message=mensagem, tags=["robot"],
                                click=f"https://rlsdmm.github.io/radar-b3/#{sala}")).encode("utf-8")
        req = urllib.request.Request("https://ntfy.sh/", data=corpo, headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=15).read()
            print("aviso enviado:", titulo)
        except Exception as e:  # aviso que falha não impede o robô de gravar a carteira
            print("aviso falhou:", e)


def main():
    seco = "--seco" in sys.argv
    salas = [s.strip() for s in os.environ.get("ROBO_SALAS", "").split(",") if s.strip()]
    if not salas:
        print("nenhuma sala em ROBO_SALAS")
        return
    agora = datetime.now(timezone.utc)
    agora_ms = int(agora.timestamp() * 1000)
    mercado = ler("dados/precos")
    # em feriado o último pregão da coleta não é o de hoje
    aberto = pregao_aberto(agora) and mercado["pregoes"][-1] == dia(agora_ms)
    rever = int(sys.argv[sys.argv.index("--rever") + 1]) if "--rever" in sys.argv else 0
    rever_desde = agora_ms - rever * 86400_000 if rever > 0 else None
    if rever_desde:
        print(f"revendo as notícias dos últimos {rever} dias")
    noticias = json.loads((AQUI / "noticias.json").read_text(encoding="utf-8")).get("itens", [])
    for i, sala in enumerate(salas, 1):
        for robo in ROBOS:
            quem = f"sala {i}, {robo['tipo']}"
            caminho = f"salas/{sala}/carteiras/{robo['id']}"
            cart = ler(caminho)
            if cart is None:
                cart, decisoes = nova_carteira(agora_ms, robo, mercado["ibov"]), []
                print(f"{quem}: robô criado com R$ 3.000")
            elif not aberto:
                print(f"{quem}: pregão fechado, nada a fazer")
                if cart.get("regras") != robo["regras"] and not seco:  # a página mostra as regras gravadas
                    firebase_db().reference(f"{caminho}/regras").set(robo["regras"])
                    print(f"{quem}: regras atualizadas")
                continue
            else:
                cart, decisoes = decidir(cart, noticias, mercado["p"], agora_ms, robo["regras"],
                                         mercado["pregoes"], mercado.get("div", {}), SETOR,
                                         mercado["ibov"] < mercado["ibovMm20"], rever_desde)
                cart["nome"], cart["roboTipo"] = robo["nome"], robo["tipo"]
            for d in decisoes:
                print(f"{quem}: {d['acao']} {d['tk']} ({d['motivo']})")
            if not decisoes:
                print(f"{quem}: nenhuma operação nesta rodada")
            if seco:
                print("(--seco) nada foi gravado")
                continue
            firebase_db().reference(caminho).set(cart)
            avisar(decisoes, sala, robo)


if __name__ == "__main__":
    main()
