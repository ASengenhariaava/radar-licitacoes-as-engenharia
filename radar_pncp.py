import os
import json
import time
import requests
from datetime import datetime, timedelta

# ==============================================================================
# CONFIGURAÇÕES DA A S ENGENHARIA
# ==============================================================================
EMAIL_DESTINO = "asengenhariaavaliacoes@gmail.com"
ARQUIVO_HISTORICO = "historico_enviados.json"

# Modalidades principais na Lei 14.133/2021 (PNCP):
# 4 = Concorrência - Eletrônica | 6 = Pregão - Eletrônico | 8 = Dispensa | 12 = Credenciamento
MODALIDADES = [4, 6, 8, 12]

# Palavras-chave alinhadas aos serviços da A S Engenharia
PALAVRAS_CHAVE = [
    "avaliação de imóvel",
    "avaliação de imóveis",
    "avaliacao de imovel",
    "avaliacao de imoveis",
    "laudo de avaliação",
    "laudo de avaliacao",
    "engenharia de avaliações",
    "engenharia de avaliacoes",
    "nbr 14653",
    "planta genérica de valores",
    "planta generica de valores",
    "georreferenciamento",
    "levantamento topográfico",
    "levantamento topografico",
    "levantamento planialtimétrico",
    "levantamento planialtimetrico",
    "engenharia de segurança do trabalho",
    "seguranca do trabalho",
    "insalubridade",
    "periculosidade",
    "ltcat",
    "pgr",
    "pcmso",
    "ppci",
    "avcb",
    "clcb",
    "prevenção e combate a incêndio",
    "prevencao e combate a incendio",
    "laudo técnico de engenharia",
    "laudo tecnico de engenharia",
    "perícia de engenharia",
    "pericia de engenharia",
]

# Termos para descartar editais fora do escopo (ex.: compra de equipamentos ou obras pesadas)
PALAVRAS_NEGATIVAS = [
    "aquisição de medicamentos",
    "aquisicao de medicamentos",
    "gêneros alimentícios",
    "generos alimenticios",
    "merenda escolar",
    "fornecimento de combustível",
    "fornecimento de combustivel",
    "material de limpeza",
    "material de expediente",
    "locação de veículos",
    "locacao de veiculos",
]

HEADERS_PNCP = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}


# ==============================================================================
# GERENCIAMENTO DO HISTÓRICO (EVITA REPETIÇÃO DE EDITAIS)
# ==============================================================================
def carregar_historico() -> set:
    if not os.path.exists(ARQUIVO_HISTORICO):
        return set()
    try:
        with open(ARQUIVO_HISTORICO, "r", encoding="utf-8") as f:
            dados = json.load(f)
            return set(dados) if isinstance(dados, list) else set()
    except Exception as e:
        print(f"[AVISO] Erro ao ler histórico ({e}). Iniciando vazio.")
        return set()


def salvar_historico(historico: set):
    # Mantém os últimos 5.000 registros para o arquivo JSON não crescer indefinidamente
    lista_ordenada = sorted(list(historico))[-5000:]
    with open(ARQUIVO_HISTORICO, "w", encoding="utf-8") as f:
        json.dump(lista_ordenada, f, ensure_ascii=False, indent=2)


# ==============================================================================
# CONSULTA RESILIENTE À API DO PNCP (ANTI-ERRO 429)
# ==============================================================================
def requisitar_pagina_pncp(data_inicial: str, data_final: str, modalidade: int, pagina: int):
    url = "https://pncp.gov.br/api/consulta/v1/contratacoes/publicacao"
    params = {
        "dataInicial": data_inicial,
        "dataFinal": data_final,
        "codigoModalidadeContratacao": modalidade,
        "pagina": pagina,
        "tamanhoPagina": 50,
    }

    for tentativa in range(1, 5):
        try:
            resp = requests.get(url, params=params, headers=HEADERS_PNCP, timeout=30)

            if resp.status_code == 200:
                time.sleep(2.2)  # Pausa obrigatória para evitar bloqueio 429 no IP do GitHub
                return resp.json()
            elif resp.status_code == 204:
                return {"data": [], "totalPaginas": 0}
            elif resp.status_code == 429:
                espera = tentativa * 15  # 15s, 30s, 45s, 60s
                print(
                    f"[429] Limite atingido na modalidade {modalidade}, página {pagina}. "
                    f"Aguardando {espera}s (tentativa {tentativa}/4)..."
                )
                time.sleep(espera)
            else:
                print(
                    f"[AVISO] Status {resp.status_code} na modalidade {modalidade}, página {pagina}."
                )
                return None
        except requests.RequestException as e:
            print(f"[AVISO] Falha de conexão na modalidade {modalidade}, pág. {pagina}: {e}")
            time.sleep(5)

    print(f"[AVISO] Desistindo da modalidade {modalidade}, página {pagina} após 4 tentativas.")
    return None


def objeto_relevante(objeto: str) -> tuple[bool, list]:
    texto = (objeto or "").lower()
    if any(neg in texto for neg in PALAVRAS_NEGATIVAS):
        return False, []

    termos_encontrados = [kw for kw in PALAVRAS_CHAVE if kw in texto]
    return len(termos_encontrados) > 0, termos_encontrados


def varrer_pncp(historico: set) -> list:
    hoje = datetime.now()
    ontem = hoje - timedelta(days=1)

    data_inicial = ontem.strftime("%Y%m%d")
    data_final = hoje.strftime("%Y%m%d")

    print(f"Iniciando varredura PNCP de {data_inicial} até {data_final}...")
    novos_editais = []

    for modalidade in MODALIDADES:
        pagina = 1
        total_paginas = 1

        while pagina <= total_paginas:
            dados = requisitar_pagina_pncp(data_inicial, data_final, modalidade, pagina)
            if not dados:
                break

            total_paginas = dados.get("totalPaginas", 0)
            itens = dados.get("data", [])

            if not itens:
                break

            for item in itens:
                id_pncp = item.get("numeroControlePNCP")
                if not id_pncp or id_pncp in historico:
                    continue

                objeto = item.get("objetoCompra", "")
                relevante, termos = objeto_relevante(objeto)

                if relevante:
                    orgao_info = item.get("orgaoEntidade", {})
                    unidade_info = item.get("unidadeOrgao", {})
                    cnpj = orgao_info.get("cnpj", "")
                    ano = item.get("anoCompra", "")
                    seq = item.get("sequencialCompra", "")

                    link_edital = (
                        f"https://pncp.gov.br/app/editais/{cnpj}/{ano}/{seq}"
                        if cnpj and ano and seq
                        else "https://pncp.gov.br/app/editais"
                    )

                    novos_editais.append(
                        {
                            "id": id_pncp,
                            "orgao": orgao_info.get("razaoSocial", "Órgão não informado"),
                            "uf": unidade_info.get("ufSigla", "N/I"),
                            "municipio": unidade_info.get("municipioNome", "N/I"),
                            "modalidade": item.get("modalidadeNome", f"Modalidade {modalidade}"),
                            "objeto": objeto,
                            "valor": item.get("valorTotalEstimado"),
                            "data_abertura": item.get("dataAberturaProposta", "Não informada"),
                            "link": link_edital,
                            "termos": termos,
                        }
                    )
                    historico.add(id_pncp)

            pagina += 1

    return novos_editais


# ==============================================================================
# ENVIO DE E-MAIL VIA API DO RESEND
# ==============================================================================
def formatar_moeda(valor) -> str:
    if valor is None:
        return "Sigiloso / Não informado"
    try:
        return f"R$ {float(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except (ValueError, TypeError):
        return str(valor)


def montar_html_email(resultados: list) -> str:
    data_hoje = datetime.now().strftime("%d/%m/%Y")
    cards = []

    for idx, ed in enumerate(resultados, start=1):
        tags = ", ".join(ed["termos"])
        cards.append(
            f"""
            <div style="border:1px solid #dcdcdc; border-left:5px solid #0d47a1; border-radius:6px; padding:14px; margin-bottom:16px; background:#ffffff;">
                <p style="margin:0 0 6px 0; font-size:12px; color:#555;">
                    <strong>#{idx} | {ed['uf']} - {ed['municipio']}</strong> | {ed['modalidade']}
                </p>
                <h3 style="margin:0 0 8px 0; font-size:15px; color:#111;">{ed['orgao']}</h3>
                <p style="margin:0 0 8px 0; font-size:14px; color:#333;"><strong>Objeto:</strong> {ed['objeto']}</p>
                <p style="margin:0 0 6px 0; font-size:13px; color:#0b5394;">
                    <strong>Valor Estimado:</strong> {formatar_moeda(ed['valor'])} &nbsp;|&nbsp;
                    <strong>Abertura:</strong> {ed['data_abertura']}
                </p>
                <p style="margin:0 0 10px 0; font-size:12px; color:#666;">
                    <strong>Palavras-chave:</strong> {tags}
                </p>
                <a href="{ed['link']}" target="_blank"
                   style="display:inline-block; background:#0d47a1; color:#ffffff; text-decoration:none; padding:8px 14px; border-radius:4px; font-size:13px; font-weight:bold;">
                   Abrir Edital no PNCP
                </a>
            </div>
            """
        )

    return f"""
    <html>
      <body style="font-family:Arial, sans-serif; background:#f4f6f9; padding:20px; color:#222;">
        <div style="max-width:760px; margin:0 auto;">
          <div style="background:#0d47a1; color:#fff; padding:16px 20px; border-radius:6px 6px 0 0;">
            <h2 style="margin:0; font-size:18px;">Radar de Licitações - A S Engenharia</h2>
            <p style="margin:4px 0 0 0; font-size:13px;">Varredura PNCP de {data_hoje} • {len(resultados)} nova(s) oportunidade(s)</p>
          </div>
          <div style="padding:16px 0;">
            {''.join(cards)}
          </div>
        </div>
      </body>
    </html>
    """


def enviar_email(resultados: list):
    if not resultados:
        print("Nenhum edital novo encontrado hoje. Nenhum e-mail será enviado.")
        return

    api_key = os.getenv("RESEND_API_KEY", "").strip()
    if not api_key:
        raise ValueError("Variável de ambiente RESEND_API_KEY não configurada no GitHub Secrets.")

    corpo_html = montar_html_email(resultados)

    resp = requests.post(
        "https://api.resend.com/emails",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "from": "Radar PNCP <onboarding@resend.dev>",
            "to": [EMAIL_DESTINO],
            "subject": f"Radar PNCP ({datetime.now().strftime('%d/%m')}) - {len(resultados)} novo(s) edital(is)",
            "html": corpo_html,
        },
        timeout=30,
    )

    if resp.status_code not in (200, 201):
        raise RuntimeError(f"Erro ao enviar e-mail via Resend ({resp.status_code}): {resp.text}")

    print(f"E-mail enviado com sucesso para {EMAIL_DESTINO} com {len(resultados)} edital(is)!")


# ==============================================================================
# EXECUÇÃO PRINCIPAL
# ==============================================================================
if __name__ == "__main__":
    historico_ids = carregar_historico()
    print(f"Editais já registrados no histórico: {len(historico_ids)}")

    encontrados = varrer_pncp(historico_ids)
    print(f"Total de novos editais relevantes encontrados: {len(encontrados)}")

    enviar_email(encontrados)
    salvar_historico(historico_ids)
    print("Histórico atualizado com sucesso.")
