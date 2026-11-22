import os
import json
import time
import smtplib
import unicodedata
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import requests

# ==============================================================================
# 1. CONFIGURAÇÕES DE BUSCA E FILTROS (A S ENGENHARIA)
# ==============================================================================

# Modalidades no PNCP:
# 4 = Concorrência - Eletrônica | 6 = Pregão - Eletrônico
# 8 = Dispensa de Licitação     | 12 = Credenciamento
MODALIDADES = [4, 6, 8, 12]

# Termos que aprovam imediatamente se aparecerem no objeto (alta especificidade)
TERMOS_DIRETOS = [
    "avaliacao de imovel",
    "avaliacao de imoveis",
    "avaliacao imobiliaria",
    "avaliacoes imobiliarias",
    "laudo de avaliacao",
    "laudos de avaliacao",
    "nbr 14653",
    "georreferenciamento",
    "levantamento planialtimetrico",
    "levantamento topografico",
    "topografia",
    "insalubridade",
    "periculosidade",
    "ltcat",
    "pgr",
    "pcmso",
    "seguranca do trabalho",
    "engenharia de seguranca",
    "pericia de engenharia",
    "pericia judicial",
    "vistoria cautelar",
    "inspecao predial",
]

# Regras combinadas: exige pelo menos 1 termo do Grupo A + 1 termo do Grupo B
GRUPO_A_ACAO = [
    "avaliacao",
    "laudo",
    "laudos",
    "vistoria",
    "pericia",
    "parecer tecnico",
    "planta",
    "memorial descritivo",
]

GRUPO_B_CONTEXTO = [
    "imovel",
    "imoveis",
    "terreno",
    "terrenos",
    "gleba",
    "lote",
    "edificacao",
    "predio",
    "galpao",
    "patrimonio",
    "engenharia",
    "urbanistico",
    "rural",
]

# Palavras negativas para bloquear ruídos (veículos, TI, saúde clínica, etc.)
TERMOS_EXCLUSAO = [
    "veiculo",
    "veiculos",
    "frota",
    "automovel",
    "motocicleta",
    "caminhao",
    "software",
    "sistema informatizado",
    "licenca de uso",
    "desempenho escolar",
    "aprendizagem",
    "merenda",
    "medicamento",
    "exame laboratorial",
    "mobiliario",
    "equipamento de informatica",
]

ARQUIVO_HISTORICO = "historico_enviados.json"
BASE_URL_API = "https://pncp.gov.br/api/consulta/v1/contratacoes/publicacao"


# ==============================================================================
# 2. FUNÇÕES AUXILIARES
# ==============================================================================

def normalizar_texto(texto: str) -> str:
    """Remove acentos e converte para minúsculas."""
    if not texto:
        return ""
    nfkd = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(c for c in nfkd if not unicodedata.combining(c))
    return sem_acento.lower().strip()


def carregar_historico() -> set:
    if os.path.exists(ARQUIVO_HISTORICO):
        try:
            with open(ARQUIVO_HISTORICO, "r", encoding="utf-8") as f:
                dados = json.load(f)
                return set(dados.get("enviados", []))
        except Exception:
            return set()
    return set()


def salvar_historico(ids_enviados: set):
    # Mantém os últimos 5.000 registros para o arquivo não crescer indefinidamente
    lista_limitada = list(ids_enviados)[-5000:]
    with open(ARQUIVO_HISTORICO, "w", encoding="utf-8") as f:
        json.dump(
            {
                "ultima_atualizacao": datetime.now(timezone.utc).isoformat(),
                "enviados": lista_limitada,
            },
            f,
            indent=2,
            ensure_ascii=False,
        )


def objeto_relevante(objeto_bruto: str) -> tuple[bool, str]:
    """Verifica se o objeto da licitação corresponde ao perfil da A S Engenharia."""
    texto = normalizar_texto(objeto_bruto)

    # 1. Bloqueia se contiver termo de exclusão
    for neg in TERMOS_EXCLUSAO:
        if neg in texto:
            return False, ""

    # 2. Verifica termos diretos de alta precisão
    for termo in TERMOS_DIRETOS:
        if termo in texto:
            return True, termo.upper()

    # 3. Verifica combinação (Ação + Contexto Imobiliário/Engenharia)
    acao_encontrada = next((a for a in GRUPO_A_ACAO if a in texto), None)
    contexto_encontrado = next((c for c in GRUPO_B_CONTEXTO if c in texto), None)

    if acao_encontrada and contexto_encontrado:
        return True, f"{acao_encontrada.upper()} + {contexto_encontrado.upper()}"

    return False, ""


def formatar_moeda(valor) -> str:
    if valor is None:
        return "Sigiloso / Não informado"
    try:
        v = float(valor)
        return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except (ValueError, TypeError):
        return "Não informado"


def formatar_data(data_iso: str) -> str:
    if not data_iso:
        return "Não informada"
    try:
        dt = datetime.fromisoformat(data_iso.replace("Z", "+00:00"))
        return dt.strftime("%d/%m/%Y %H:%M")
    except Exception:
        return data_iso[:10]


def montar_link_pncp(item: dict) -> str:
    """Gera o link direto para a página do edital no PNCP."""
    cnpj = item.get("orgaoEntidade", {}).get("cnpj", "")
    ano = item.get("anoCompra", "")
    sequencial = item.get("sequencialCompra", "")
    if cnpj and ano and sequencial:
        return f"https://pncp.gov.br/app/editais/{cnpj}/{ano}/{sequencial}"
    return "https://pncp.gov.br/app/editais"


# ==============================================================================
# 3. CONSULTA À API DO PNCP (VARREDURA NACIONAL)
# ==============================================================================

def buscar_licitacoes() -> list[dict]:
    fuso_br = timezone(timedelta(hours=-3))
    agora_br = datetime.now(fuso_br)
    ontem_br = agora_br - timedelta(days=1)

    data_inicial = ontem_br.strftime("%Y%m%d")
    data_final = agora_br.strftime("%Y%m%d")

    historico = carregar_historico()
    novos_ids = set(historico)
    achados = []

    headers = {
        "User-Agent": "RadarLicitacoes-ASEngenharia/1.0",
        "Accept": "application/json",
    }

    for mod in MODALIDADES:
        pagina = 1
        total_paginas = 1

        while pagina <= total_paginas:
            params = {
                "dataInicial": data_inicial,
                "dataFinal": data_final,
                "codigoModalidadeContratacao": mod,
                "pagina": pagina,
                "tamanhoPagina": 500,
            }

            try:
                resp = requests.get(
                    BASE_URL_API, params=params, headers=headers, timeout=45
                )
                if resp.status_code == 204:
                    break
                resp.raise_for_status()
                payload = resp.json()
            except Exception as e:
                print(f"[AVISO] Erro na modalidade {mod}, página {pagina}: {e}")
                break

            dados = payload.get("data", [])
            total_paginas = payload.get("totalPaginas", 1)

            for item in dados:
                id_pncp = item.get("numeroControlePNCP")
                if not id_pncp or id_pncp in novos_ids:
                    continue

                objeto = item.get("objetoCompra", "")
                relevante, tag = objeto_relevante(objeto)

                if relevante:
                    novos_ids.add(id_pncp)
                    unidade = item.get("unidadeOrgao", {})
                    orgao = item.get("orgaoEntidade", {})

                    achados.append(
                        {
                            "id": id_pncp,
                            "tag": tag,
                            "orgao": orgao.get("razaoSocial", "Órgão não informado"),
                            "municipio": unidade.get("municipioNome", "-"),
                            "uf": unidade.get("ufSigla", "-"),
                            "modalidade": item.get("modalidadeNome", f"Mod. {mod}"),
                            "numero": f"{item.get('numeroCompra', '')}/{item.get('anoCompra', '')}",
                            "objeto": objeto,
                            "valor": formatar_moeda(item.get("valorTotalEstimado")),
                            "abertura": formatar_data(item.get("dataAberturaProposta")),
                            "encerramento": formatar_data(item.get("dataEncerramentoProposta")),
                            "link": montar_link_pncp(item),
                        }
                    )

            pagina += 1
            time.sleep(0.4)  # Pausa leve para evitar bloqueio por excesso de requisições

    salvar_historico(novos_ids)
    # Ordena por UF (colocando MG no topo se houver) e depois por órgão
    achados.sort(key=lambda x: (0 if x["uf"] == "MG" else 1, x["uf"], x["orgao"]))
    return achados


# ==============================================================================
# 4. ENVIO DO E-MAIL EM HTML
# ==============================================================================

def enviar_email(licitacoes: list[dict]):
    smtp_server = os.environ["SMTP_SERVER"]
    smtp_port = int(os.environ.get("SMTP_PORT", 587))
    email_remetente = os.environ["EMAIL_REMETENTE"]
    email_senha = os.environ["EMAIL_SENHA"]
    email_destino = os.environ["EMAIL_DESTINO"]

    fuso_br = timezone(timedelta(hours=-3))
    data_hoje = datetime.now(fuso_br).strftime("%d/%m/%Y")

    if not licitacoes:
        print("Nenhuma nova licitação encontrada hoje. Nenhum e-mail enviado.")
        return

    assunto = f"[Radar PNCP] {len(licitacoes)} nova(s) oportunidade(s) de Engenharia/Avaliação - {data_hoje}"

    cards_html = ""
    for lic in licitacoes:
        destaque_mg = (
            "background-color:#eef6ff; border-left:5px solid #0b5ed7;"
            if lic["uf"] == "MG"
            else "background-color:#ffffff; border-left:5px solid #198754;"
        )
        cards_html += f"""
        <div style="{destaque_mg} border-top:1px solid #dee2e6; border-right:1px solid #dee2e6; border-bottom:1px solid #dee2e6; padding:14px; margin-bottom:14px; border-radius:4px;">
            <div style="font-size:12px; color:#555; margin-bottom:4px;">
                <span style="background:#212529; color:#fff; padding:2px 6px; border-radius:3px; font-weight:bold;">{lic['uf']}</span>
                &nbsp;<strong>{lic['municipio']}</strong> &bull; {lic['modalidade']} ({lic['numero']})
                &bull; <span style="color:#0d6efd; font-weight:bold;">Filtro: {lic['tag']}</span>
            </div>
            <div style="font-size:15px; font-weight:bold; color:#111; margin-bottom:6px;">
                {lic['orgao']}
            </div>
            <div style="font-size:13px; color:#333; line-height:1.45; margin-bottom:10px;">
                {lic['objeto']}
            </div>
            <table style="width:100%; font-size:12px; color:#444; border-collapse:collapse;">
                <tr>
                    <td><strong>Valor Estimado:</strong> {lic['valor']}</td>
                    <td><strong>Fim Propostas:</strong> {lic['encerramento']}</td>
                    <td style="text-align:right;">
                        <a href="{lic['link']}" target="_blank" style="background:#0d6efd; color:#ffffff; text-decoration:none; padding:6px 12px; border-radius:4px; font-weight:bold;">
                            Abrir Edital no PNCP
                        </a>
                    </td>
                </tr>
            </table>
        </div>
        """

    html_completo = f"""
    <html>
    <body style="font-family: Arial, Helvetica, sans-serif; background-color:#f4f6f9; padding:20px; margin:0;">
        <div style="max-width:820px; margin:0 auto; background:#ffffff; padding:24px; border-radius:6px; border:1px solid #e0e0e0;">
            <h2 style="margin-top:0; color:#1a202c; border-bottom:2px solid #0d6efd; padding-bottom:10px;">
                Radar Nacional de Licitações — A S Engenharia
            </h2>
            <p style="font-size:14px; color:#4a5568;">
                Foram encontradas <strong>{len(licitacoes)}</strong> novas licitações publicadas no PNCP nas últimas 24 horas compatíveis com avaliação de imóveis, laudos técnicos, georreferenciamento e segurança do trabalho.
            </p>
            {cards_html}
            <p style="font-size:11px; color:#888; margin-top:20px; border-top:1px solid #eee; padding-top:10px;">
                Varredura automática via API oficial do PNCP. Processos em Minas Gerais aparecem destacados no topo.
            </p>
        </div>
    </body>
    </html>
    """

    msg = MIMEMultipart("alternative")
    msg["Subject"] = assunto
    msg["From"] = email_remetente
    msg["To"] = email_destino
    msg.attach(MIMEText(html_completo, "html", "utf-8"))

    with smtplib.SMTP(smtp_server, smtp_port) as server:
        server.starttls()
        server.login(email_remetente, email_senha)
        server.sendmail(email_remetente, email_destino, msg.as_string())

    print(f"E-mail enviado com sucesso contendo {len(licitacoes)} oportunidade(s).")


if __name__ == "__main__":
    resultados = buscar_licitacoes()
    enviar_email(resultados)
