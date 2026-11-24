import os
import json
import time
import smtplib
import requests
import fitz  # PyMuPDF
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

# ==============================================================================
# CONFIGURAÇÕES DO RADAR - A S ENGENHARIA
# ==============================================================================
HISTORICO_FILE = "historico_editais.json"
DIAS_RETROATIVOS = 1  # Janela diária (para testes manuais amplos, altere para 7)

# Modalidades PNCP:
# 4 = Concorrência Eletrônica, 6 = Pregão Eletrônico, 8 = Dispensa, 12 = Credenciamento
MODALIDADES = [4, 6, 8, 12]

# Palavras-chave estratégicas do escopo da A S Engenharia
PALAVRAS_CHAVE = [
    "avaliação de imóveis",
    "avaliacao de imoveis",
    "avaliação de imóvel",
    "avaliacao de imovel",
    "laudo de avaliação",
    "laudo de avaliacao",
    "engenharia de avaliações",
    "engenharia de avaliacoes",
    "nbr 14653",
    "insalubridade",
    "periculosidade",
    "ltcat",
    "pgr",
    "pcmso",
    "segurança do trabalho",
    "seguranca do trabalho",
    "engenharia de segurança",
    "engenharia de seguranca",
    "prevenção e combate a incêndio",
    "prevencao e combate a incendio",
    "ppci",
    "avcb",
    "clcb",
    "projeto de incêndio",
    "projeto de incendio",
    "georreferenciamento",
    "levantamento planialtimétrico",
    "levantamento planialtimetrico",
    "topografia",
    "perícia de engenharia",
    "pericia de engenharia",
    "laudo técnico de engenharia",
    "laudo tecnico de engenharia",
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json",
}


def carregar_historico():
    if os.path.exists(HISTORICO_FILE):
        try:
            with open(HISTORICO_FILE, "r", encoding="utf-8") as f:
                return set(json.load(f))
        except Exception:
            return set()
    return set()


def salvar_historico(historico_set):
    # Mantém os últimos 5.000 registros para evitar crescimento infinito do arquivo
    lista_recente = list(historico_set)[-5000:]
    with open(HISTORICO_FILE, "w", encoding="utf-8") as f:
        json.dump(lista_recente, f, ensure_ascii=False, indent=2)


def texto_contem_palavra_chave(texto):
    if not texto:
        return []
    texto_lower = texto.lower()
    encontradas = [kw for kw in PALAVRAS_CHAVE if kw in texto_lower]
    return list(set(encontradas))


def verificar_anexos_pdf(cnpj, ano, sequencial):
    """Consulta arquivos anexos da contratação no PNCP e busca palavras-chave nos PDFs."""
    url_arquivos = (
        f"https://pncp.gov.br/api/pncp/v1/orgaos/{cnpj}/compras/{ano}/{sequencial}/arquivos"
    )
    palavras_pdf = set()
    try:
        resp = requests.get(url_arquivos, headers=HEADERS, timeout=20)
        if resp.status_code != 200:
            return []
        arquivos = resp.json()
        if not isinstance(arquivos, list):
            return []

        for arq in arquivos[:3]:  # Analisa até os 3 primeiros documentos (Edital/TR)
            uri = arq.get("uri") or arq.get("url")
            titulo = (arq.get("titulo") or "").lower()
            if not uri:
                continue
            if not (uri.lower().endswith(".pdf") or "edital" in titulo or "termo" in titulo):
                continue

            time.sleep(1.0)
            pdf_resp = requests.get(uri, headers=HEADERS, timeout=25)
            if pdf_resp.status_code == 200 and pdf_resp.content[:4] == b"%PDF":
                with fitz.open(stream=pdf_resp.content, filetype="pdf") as doc:
                    texto_paginas = ""
                    for page in doc[:15]:  # Lê as primeiras 15 páginas do edital/TR
                        texto_paginas += page.get_text("text") + "\n"
                    achados = texto_contem_palavra_chave(texto_paginas)
                    palavras_pdf.update(achados)
    except Exception:
        pass
    return list(palavras_pdf)


def buscar_contratacoes_pncp():
    historico = carregar_historico()
    novos_resultados = []

    data_final = datetime.now()
    data_inicial = data_final - timedelta(days=DIAS_RETROATIVOS)

    dt_ini_str = data_inicial.strftime("%Y%m%d")
    dt_fim_str = data_final.strftime("%Y%m%d")

    print(f"Iniciando varredura PNCP de {dt_ini_str} até {dt_fim_str}...")

    for modalidade in MODALIDADES:
        pagina = 1
        while True:
            url = (
                f"https://pncp.gov.br/api/consulta/v1/contratacoes/publicacao"
                f"?dataInicial={dt_ini_str}&dataFinal={dt_fim_str}"
                f"&codigoModalidadeContratacao={modalidade}&pagina={pagina}&tamanhoPagina=50"
            )

            sucesso = False
            dados = None
            for tentativa in range(3):
                try:
                    time.sleep(1.5)
                    resp = requests.get(url, headers=HEADERS, timeout=30)
                    if resp.status_code == 429:
                        espera = 5 * (tentativa + 1)
                        print(f"[AVISO] 429 na modalidade {modalidade}, pág {pagina}. Aguardando {espera}s...")
                        time.sleep(espera)
                        continue
                    if resp.status_code == 204:
                        sucesso = True
                        dados = {"data": [], "totalPaginas": 0}
                        break
                    resp.raise_for_status()
                    dados = resp.json()
                    sucesso = True
                    break
                except Exception as e:
                    print(f"[AVISO] Erro na modalidade {modalidade}, página {pagina}: {e}")
                    time.sleep(3)

            if not sucesso or not dados:
                break

            lista_itens = dados.get("data", [])
            if not lista_itens:
                break

            for item in lista_itens:
                numero_controle = item.get("numeroControlePNCP")
                if not numero_controle or numero_controle in historico:
                    continue

                objeto = item.get("objetoCompra", "") or ""
                informacao_comp = item.get("informacaoComplementar", "") or ""
                texto_base = f"{objeto} {informacao_comp}"

                palavras_encontradas = texto_contem_palavra_chave(texto_base)

                # Se houver indício parcial de engenharia/laudo/projeto, verifica também o PDF
                if not palavras_encontradas and any(
                    termo in texto_base.lower()
                    for termo in ["engenharia", "laudo", "perícia", "pericia", "avaliação", "avaliacao", "incêndio", "incendio"]
                ):
                    orgao_ent = item.get("orgaoEntidade", {})
                    cnpj = orgao_ent.get("cnpj")
                    ano = item.get("anoCompra")
                    seq = item.get("sequencialCompra")
                    if cnpj and ano and seq:
                        palavras_encontradas = verificar_anexos_pdf(cnpj, ano, seq)

                if palavras_encontradas:
                    orgao = item.get("orgaoEntidade", {}).get("razaoSocial", "Órgão não informado")
                    unidade = item.get("unidadeOrgao", {})
                    municipio = unidade.get("municipioNome", "")
                    uf = unidade.get("ufSigla", "")
                    valor_est = item.get("valorTotalEstimado")
                    data_abertura = item.get("dataAberturaProposta") or item.get("dataPublicacaoPncp") or ""
                    modalidade_nome = item.get("modalidadeNome", f"Modalidade {modalidade}")

                    orgao_cnpj = item.get("orgaoEntidade", {}).get("cnpj", "")
                    ano_compra = item.get("anoCompra", "")
                    seq_compra = item.get("sequencialCompra", "")
                    link_pncp = (
                        f"https://pncp.gov.br/app/editais/{orgao_cnpj}/{ano_compra}/{seq_compra}"
                        if orgao_cnpj and ano_compra and seq_compra
                        else "https://pncp.gov.br/app/editais"
                    )

                    novos_resultados.append(
                        {
                            "id": numero_controle,
                            "orgao": orgao,
                            "local": f"{municipio}/{uf}".strip("/"),
                            "modalidade": modalidade_nome,
                            "objeto": objeto,
                            "valor": valor_est,
                            "data_abertura": data_abertura,
                            "palavras": ", ".join(sorted(palavras_encontradas)),
                            "link": link_pncp,
                        }
                    )
                    historico.add(numero_controle)

            total_paginas = dados.get("totalPaginas", 1)
            if pagina >= total_paginas or pagina >= 20:
                break
            pagina += 1

    salvar_historico(historico)
    return novos_resultados


def formatar_moeda(valor):
    if valor is None:
        return "Sigiloso / Não informado"
    try:
        return f"R$ {float(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:
        return str(valor)


def enviar_email(resultados):
    if not resultados:
        print("Nenhum edital novo encontrado nesta varredura. E-mail não enviado.")
        return

    smtp_server = os.environ.get("SMTP_SERVER", "").strip()
    smtp_port = int(os.environ.get("SMTP_PORT", "587").strip())
    email_remetente = os.environ.get("EMAIL_REMETENTE", "").strip()
    email_senha = os.environ.get("EMAIL_SENHA", "").strip().replace(" ", "")
    email_destino = os.environ.get("EMAIL_DESTINO", "").strip()

    destinatarios = [e.strip() for e in email_destino.split(",") if e.strip()]

    if not all([smtp_server, email_remetente, email_senha, destinatarios]):
        raise ValueError("Variáveis SMTP (SMTP_SERVER, EMAIL_REMETENTE, EMAIL_SENHA, EMAIL_DESTINO) incompletas.")

    data_hoje = datetime.now().strftime("%d/%m/%Y %H:%M")
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Radar PNCP ({data_hoje}) - {len(resultados)} oportunidade(s) A S Engenharia"
    msg["From"] = email_remetente
    msg["To"] = ", ".join(destinatarios)

    blocos_html = ""
    for idx, item in enumerate(resultados, start=1):
        blocos_html += f"""
        <div style="border: 1px solid #d0d7de; border-radius: 8px; padding: 16px; margin-bottom: 16px; background-color: #ffffff;">
            <div style="font-size: 12px; color: #57606a; margin-bottom: 4px;">
                <strong>#{idx}</strong> | {item['modalidade']} | <strong>{item['local']}</strong>
            </div>
            <h3 style="margin: 0 0 8px 0; color: #0969da; font-size: 16px;">{item['orgao']}</h3>
            <p style="margin: 0 0 10px 0; color: #24292f; font-size: 14px; line-height: 1.4;">
                <strong>Objeto:</strong> {item['objeto']}
            </p>
            <div style="font-size: 13px; color: #24292f; margin-bottom: 10px;">
                <strong>Valor Estimado:</strong> {formatar_moeda(item['valor'])} &nbsp;|&nbsp;
                <strong>Data/Abertura:</strong> {item['data_abertura'][:16].replace('T', ' ')}
            </div>
            <div style="font-size: 12px; color: #1a7f37; background-color: #dafbe1; padding: 4px 8px; border-radius: 4px; display: inline-block; margin-bottom: 12px;">
                <strong>Palavras-chave:</strong> {item['palavras']}
            </div>
            <div>
                <a href="{item['link']}" target="_blank" style="background-color: #0969da; color: #ffffff; text-decoration: none; padding: 8px 14px; border-radius: 6px; font-size: 13px; font-weight: bold; display: inline-block;">
                    Abrir Edital no PNCP
                </a>
            </div>
        </div>
        """

    corpo_html = f"""
    <html>
    <body style="font-family: Arial, sans-serif; background-color: #f6f8fa; padding: 20px; color: #24292f;">
        <div style="max-width: 760px; margin: 0 auto;">
            <div style="background-color: #1f2328; color: #ffffff; padding: 18px 22px; border-radius: 8px 8px 0 0;">
                <h2 style="margin: 0; font-size: 20px;">Radar de Licitações - A S Engenharia</h2>
                <p style="margin: 4px 0 0 0; font-size: 13px; color: #d0d7de;">
                    Varredura Nacional PNCP ({data_hoje}) • {len(resultados)} nova(s) oportunidade(s)
                </p>
            </div>
            <div style="padding: 18px 0;">
                {blocos_html}
            </div>
        </div>
    </body>
    </html>
    """

    msg.attach(MIMEText(corpo_html, "html", "utf-8"))

    with smtplib.SMTP(smtp_server, smtp_port, timeout=30) as server:
        server.ehlo()
        server.starttls()
        server.ehlo()
        smtp_user = "resend" if "resend.com" in smtp_server else email_remetente
        server.login(smtp_user, email_senha)
        server.sendmail(email_remetente, destinatarios, msg.as_string())

    print(f"E-mail enviado com sucesso para: {', '.join(destinatarios)}")


if __name__ == "__main__":
    encontrados = buscar_contratacoes_pncp()
    print(f"Total de novos editais filtrados: {len(encontrados)}")
    enviar_email(encontrados)
