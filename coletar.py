"""Coleta dados das ações do Ibovespa para o Radar B3.

Gera radar.json com preço, preço-alvo e nota dos analistas (Yahoo Finance)
e as métricas de 3 anos (volatilidade, pior queda, janelas de 3 meses).

Uso:
  python coletar.py                 coleta completa (ações, analistas, indicadores macro)
  python coletar.py --precos        só o preço atual de cada ação (rápido, para o pregão)
  --firebase                        também grava no Firebase do site (precisa da conta de
                                    serviço em FIREBASE_SA, conteúdo do JSON, ou no arquivo
                                    apontado por GOOGLE_APPLICATION_CREDENTIALS)
"""
import json, os, sys, time, warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np, pandas as pd, yfinance as yf

warnings.filterwarnings("ignore")
AQUI = Path(__file__).parent

SETORES = {
    "Banco": "BBAS3 BBDC3 BBDC4 ITUB4 ITSA4 SANB11 BPAC11 B3SA3",
    "Seguros": "BBSE3 CXSE3 PSSA3 IRBR3",
    "Petróleo e gás": "PETR3 PETR4 PRIO3 BRAV3 RECV3 UGPA3 VBBR3 CSAN3 RAIZ4",
    "Mineração e siderurgia": "VALE3 BRAP4 CMIN3 GGBR4 GOAU4 CSNA3 USIM5",
    "Papel e celulose": "SUZB3 KLBN11",
    "Energia": "AXIA3 CPLE3 CMIG4 CPFE3 EGIE3 ENEV3 ENGI11 EQTL3 ISAE4 TAEE11 AURE3",
    "Saneamento": "SBSP3",
    "Indústria": "WEGE3 EMBJ3 POMO4 BRKM5",
    "Shopping": "ALOS3 IGTI11 MULT3",
    "Saúde": "RDOR3 HAPV3 FLRY3 RADL3 HYPE3",
    "Varejo e consumo": "ABEV3 ASAI3 PCAR3 LREN3 MGLU3 AZZA3 VIVA3 NATU3 CVCB3",
    "Alimentos e agro": "BEEF3 MBRF3 SLCE3 SMTO3",
    "Telecom e tecnologia": "VIVT3 TIMS3 TOTS3",
    "Construção": "CYRE3 DIRR3 MRVE3",
    "Transporte e logística": "RAIL3 MOTV3 RENT3 VAMO3",
    "Educação": "COGN3 YDUQ3",
}
SETOR = {t: s for s, ts in SETORES.items() for t in ts.split()}

NOTICIAS = {  # levantadas em 15/11/2026
    "VALE3": "Dólar alto ajuda; minério andando de lado",
    "SUZB3": "Dólar alto ajuda",
    "GGBR4": "Dólar alto ajuda",
    "WEGE3": "Lucro abaixo do esperado; caiu até 7% no dia do balanço",
    "PETR4": "Lucro +21,5%; dividendos de R$ 15,3 bi, abaixo do esperado",
    "PETR3": "Mesma empresa da PETR4, ação ordinária",
    "PRIO3": "Lucro e produção recordes; depende do Brent",
    "SBSP3": "Subiu ~7% após o balanço; BB-BI passou a recomendar compra",
    "CPLE3": "Setor visto como defensivo",
    "AXIA3": "Voltou ao lucro, abaixo do esperado; ação pressionada",
    "ITUB4": "Lucro de R$ 12,6 bi (+6,7%); BTG o vê como o mais preparado",
    "ITSA4": "Holding que controla o Itaú",
    "ALOS3": "Sensível à Selic alta",
    "MULT3": "Sensível à Selic alta",
    "IGTI11": "Sensível à Selic alta",
    "RDOR3": "Sensível à Selic alta",
}


try:  # traduções das notícias para a versão em inglês da página
    NOTICIAS_EN = json.loads((AQUI / "noticias_en.json").read_text(encoding="utf-8"))
except FileNotFoundError:
    NOTICIAS_EN = {}


def analistas(t):
    try:
        i = yf.Ticker(t + ".SA").info
    except Exception:
        return t, {}
    return t, dict(
        alvo=i.get("targetMeanPrice"), alvoMin=i.get("targetLowPrice"), alvoMax=i.get("targetHighPrice"),
        nota=i.get("recommendationMean"), n=i.get("numberOfAnalystOpinions"),
        nome=i.get("shortName") or i.get("longName"),
    )


def metricas(s):
    """Mesmas contas que o botão da página faz no navegador."""
    s = s.dropna()
    if len(s) < 600:
        return None
    r = s.pct_change().dropna()
    w = (s.shift(-63) / s - 1).dropna() * 100
    return dict(
        preco=round(float(s.iloc[-1]), 2),
        vol=round(float(r.std() * np.sqrt(252) * 100), 1),
        queda=round(float(((s / s.cummax()) - 1).min() * 100), 1),
        pos3m=round(float((w > 0).mean() * 100), 1),
        med3m=round(float(w.median()), 1),
        pior3m=round(float(w.min()), 1),
    )


MERCADO = {"ibov": "^BVSP", "dolar": "BRL=X", "brent": "BZ=F", "juros10": "^TNX"}


def bcb(serie):
    import requests
    j = requests.get(f"https://api.bcb.gov.br/dados/serie/bcdata.sgs.{serie}/dados/ultimos/1?formato=json", timeout=30).json()[0]
    return dict(valor=float(j["valor"]), data=j["data"])


def focus(indicador, ano):
    import requests
    url = ("https://olinda.bcb.gov.br/olinda/servico/Expectativas/versao/v1/odata/ExpectativasMercadoAnuais"
           f"?$top=1&$filter=Indicador eq '{indicador}' and DataReferencia eq '{ano}' and baseCalculo eq 0"
           "&$orderby=Data desc&$format=json&$select=Data,Mediana")
    v = requests.get(url, timeout=30).json()["value"][0]
    return dict(valor=round(v["Mediana"], 2), ano=ano, data=v["Data"])


def macro():
    """Os 8 indicadores do cenário macro; um que falhar fica de fora sem parar o resto."""
    itens = {}
    for k, t in MERCADO.items():
        try:
            s = yf.download(t, period="3mo", auto_adjust=True, progress=False)["Close"].squeeze().dropna()
            itens[k] = dict(valor=round(float(s.iloc[-1]), 2), var1m=round(float((s.iloc[-1] / s.iloc[-22] - 1) * 100), 1),
                            serie=[round(float(v), 2) for v in s.iloc[-63:]])
        except Exception as e:
            print("indicador sem dados:", k, e)
    ano = time.localtime().tm_year
    for k, f in [("selic", lambda: bcb(432)), ("ipca12", lambda: bcb(13522)),
                 ("focusIpca", lambda: focus("IPCA", ano)), ("focusSelic", lambda: focus("Selic", ano + 1))]:
        try:
            itens[k] = f()
        except Exception as e:
            print("indicador sem dados:", k, e)
    dados = dict(itens=itens, em=int(time.time() * 1000))
    (AQUI / "macro.json").write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
    print(len(itens), "indicadores macro gravados em macro.json")
    return dados


def precos_agora():
    """Preço atual das ações (para os preços ao vivo durante o pregão), mais o que os robôs usam:
    os dias que tiveram pregão, os dividendos/JCP por data ex e o Ibovespa."""
    bruto = yf.download([t + ".SA" for t in SETOR] + [MERCADO["ibov"]], period="3mo", interval="1d",
                        auto_adjust=False, actions=True, progress=False, threads=False)
    d = bruto["Close"]
    p, pa = {}, {}  # preço atual e fechamento do pregão anterior (para a variação do dia)
    for t in SETOR:
        col = t + ".SA"
        if col in d:
            s = d[col].dropna()
            if len(s):
                p[t] = round(float(s.iloc[-1]), 2)
            if len(s) > 1:
                pa[t] = round(float(s.iloc[-2]), 2)
    print(len(p), "preços ao vivo")
    # dia de pregão = dia em que pelo menos metade das ações tem preço (feriado não aparece aqui)
    acoes = d[[c for c in d.columns if c.endswith(".SA")]]
    pregoes = [f"{x:%Y-%m-%d}" for x in acoes.index[acoes.notna().sum(axis=1) >= len(SETOR) / 2]]
    div = {}
    for t in SETOR:
        if t + ".SA" in bruto["Dividends"]:
            s = bruto["Dividends"][t + ".SA"]
            s = s[s > 0]
            if len(s):
                div[t] = {f"{x:%Y-%m-%d}": round(float(v), 6) for x, v in s.items()}
    dados = dict(em=int(time.time() * 1000), p=p, pa=pa, pregoes=pregoes, div=div)
    ibov = d[MERCADO["ibov"]].dropna() if MERCADO["ibov"] in d else []
    if len(ibov):
        dados["ibov"] = round(float(ibov.iloc[-1]), 2)
        dados["ibovMm20"] = round(float(ibov.iloc[-20:].mean()), 2)  # média de 20 pregões: abaixo dela, mercado em baixa
    else:
        print("Ibovespa sem dados nesta coleta")
    return dados


def firebase_db():
    import firebase_admin
    from firebase_admin import credentials, db
    if not firebase_admin._apps:
        sa = os.environ.get("FIREBASE_SA")
        cred = credentials.Certificate(json.loads(sa)) if sa else credentials.ApplicationDefault()
        firebase_admin.initialize_app(cred, {"databaseURL": "https://radar-b3-ibov-default-rtdb.firebaseio.com"})
    return db


def main():
    if "--precos" in sys.argv:
        dados = precos_agora()
        if "--firebase" in sys.argv and dados["p"]:
            firebase_db().reference("dados/precos").set(dados)
            print("preços ao vivo gravados no Firebase")
        return
    dados_macro = macro()
    tickers = list(SETOR)
    precos = yf.download([t + ".SA" for t in tickers], period="3y", auto_adjust=True,
                         progress=False, threads=False)["Close"]
    with ThreadPoolExecutor(6) as ex:
        an = dict(ex.map(analistas, tickers))
    agora = int(time.time() * 1000)
    saida = []
    for t in tickers:
        col = t + ".SA"
        m = metricas(precos[col]) if col in precos else None
        if not m:
            print("sem histórico suficiente:", t)
            continue
        a = {k: v for k, v in an.get(t, {}).items() if v is not None}
        saida.append(dict(tk=t, setor=SETOR[t], noticia=NOTICIAS.get(t, ""), noticia_en=NOTICIAS_EN.get(t, ""), **m, **a,
                          precosEm=agora, analistasEm=agora))
    (AQUI / "radar.json").write_text(json.dumps(saida, ensure_ascii=False, indent=1), encoding="utf-8")
    # um arquivo por ação só com os campos que mudam (para o "update" no banco do Radar)
    campos = ["preco", "vol", "queda", "pos3m", "med3m", "pior3m", "alvo", "alvoMin", "alvoMax", "nota", "n", "precosEm", "analistasEm"]
    pasta = AQUI / "atualizar"
    pasta.mkdir(exist_ok=True)
    for f in pasta.glob("*.json"):
        f.unlink()
    for x in saida:
        (pasta / f"{x['tk']}.json").write_text(json.dumps({k: x[k] for k in campos if k in x}), encoding="utf-8")
    print(len(saida), "ações gravadas em radar.json e em atualizar/")
    if "--firebase" in sys.argv:
        db = firebase_db()
        if len(saida) >= 50:  # coleta que falhou no meio não apaga o que já está no site
            db.reference("dados/acoes").update({x["tk"]: {k: v for k, v in x.items() if k != "tk"} for x in saida})
            print(len(saida), "ações gravadas no Firebase")
        else:
            print("poucas ações coletadas; Firebase não foi alterado")
        if len(dados_macro["itens"]) >= 4:
            db.reference("dados/indicadores").set(dados_macro)
            print("indicadores gravados no Firebase")


if __name__ == "__main__":
    main()
