import os
import csv
import io
import json
import time
import html
import smtplib
import unicodedata
import requests
import psycopg2
import fitz  # PyMuPDF
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders

PAINEL_URL = os.environ.get("PAINEL_URL", "").strip()
# ==============================================================================
# CONFIGURAÇÕES DO RADAR E GESTÃO - A S ENGENHARIA
# ==============================================================================
HISTORICO_FILE = "historico_editais.json"
DIAS_RETROATIVOS = 1  # Janela diária (para testes amplos, altere para 7)

# 4 = Concorrência Eletrônica, 6 = Pregão Eletrônico, 8 = Dispensa, 12 = Credenciamento
MODALIDADES = [4, 6, 8, 12]

NICHOS_PALAVRAS = {
    "Avaliação de Imóveis": [
        "avaliacoes de imoveis",
        "avaliacao de imoveis",
        "avaliacao de imovel",
        "servicos de avaliacoes dos imoveis",
        "servico de avaliacao de imoveis",
        "avaliacao mercadologica de imoveis",
        "avaliacao mercadologica",
        "elaboracao de laudos de avaliacoes de imoveis",
        "elaboracao de laudo de avaliacao",
        "laudos de avaliacoes de imoveis",
        "laudo de avaliacao",
        "engenharia de avaliacoes",
        "nbr 14653",
    ],
    "Segurança do Trabalho (Insalubridade / Periculosidade)": [
        "insalubridade",
        "periculosidade",
        "ltcat",
        "nr-15",
        "nr 15",
        "nr-16",
        "nr 16",
    ],
    "Incêndio (PPCI / PSCIP)": [
        "projetos de combate a incendio",
        "projeto de combate a incendio",
        "prevencao e combate a incendio",
        "seguranca contra incendio",
        "ppci",
        "pscip",
        "avcb",
        "clcb",
    ],
    "Laudo de Reforma / Engenharia": [
        "laudo de reforma",
        "laudos de reforma",
        "nbr 16280",
        "plano de reforma",
        "laudo tecnico de reforma",
    ],
}

# Gatilhos que disparam a abertura e leitura interna dos PDFs (TR / Edital)
GATILHOS_LEITURA_PDF = [
    "avaliacao",
    "avaliacoes",
    "laudo",
    "laudos",
    "incendio",
    "reforma",
    "insalubridade",
    "periculosidade",
    "servicos de engenharia",
    "servico de engenharia",
    "consultoria de engenharia",
    "engenharia consultiva",
    "pericia tecnica",
    "elaboracao de projeto",
    "elaboracao de projetos",
]

PALAVRAS_NEGATIVAS = [
    "avaliacao de desempenho",
    "avaliacao psicologica",
    "avaliacao medica",
    "avaliacao escolar",
    "avaliacao educacional",
    "avaliacao nutricional",
    "avaliacao fisica",
    "avaliacao de bens moveis",
    "leilao de veiculos",
    "veiculos inserviveis",
    "sucata",
    "recarga de extintor",
    "recarga de extintores",
    "aquisicao de extintor",
    "aquisicao de extintores",
    "compra de extintores",
    "fornecimento de epi",
    "aquisicao de epi",
    "medicamentos",
    "merenda escolar",
    "material de expediente",
    "plano de saude veterinario",
    "caes operacionais",
    "brigada de incendio",
    "banheiros quimicos",
    "festividades",
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json",
}


def normalizar_texto(texto):
    if not texto:
        return ""
    nfkd = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(c for c in nfkd if not unicodedata.combining(c))
    return sem_acento.lower()


def carregar_historico():
    if os.path.exists(HISTORICO_FILE):
        try:
            with open(HISTORICO_FILE, "r", encoding="utf-8") as f:
                return set(json.load(f))
        except Exception:
            return set()
    return set()


def salvar_historico(historico_set):
    lista_recente = list(historico_set)[-5000:]
    with open(HISTORICO_FILE, "w", encoding="utf-8") as f:
        json.dump(lista_recente, f, ensure_ascii=False, indent=2)


def classificar_texto(texto):
    texto_norm = normalizar_texto(texto)
    if not texto_norm:
        return [], []

    if any(neg in texto_norm for neg in PALAVRAS_NEGATIVAS):
        return [], []

    nichos_encontrados = set()
    palavras_encontradas = set()

    for nicho, lista_kw in NICHOS_PALAVRAS.items():
        for kw in lista_kw:
            if kw in texto_norm:
                nichos_encontrados.add(nicho)
                palavras_encontradas.add(kw)

    return sorted(nichos_encontrados), sorted(palavras_encontradas)


def verificar_anexos_pdf(cnpj, ano, sequencial):
    """Inspeciona os PDFs (TR/Edital) do PNCP e retorna (nichos, palavras, link_pdf)."""
    url_arquivos = (
        f"https://pncp.gov.br/api/pncp/v1/orgaos/{cnpj}/compras/{ano}/{sequencial}/arquivos"
    )
    nichos_pdf = set()
    palavras_pdf = set()
    link_pdf_encontrado = ""

    try:
        resp = requests.get(url_arquivos, headers=HEADERS, timeout=20)
        if resp.status_code != 200:
            return [], [], ""
        arquivos = resp.json()
        if not isinstance(arquivos, list):
            return [], [], ""

        # Prioriza Termo de Referência, Edital e Projeto Básico
        arquivos_ordenados = sorted(
            arquivos,
            key=lambda a: 0
            if any(
                k in normalizar_texto(a.get("titulo") or "")
                for k in ["termo", "referencia", "edital", "projeto", "anexo"]
            )
            else 1,
        )

        for arq in arquivos_ordenados[:3]:
            uri = arq.get("uri") or arq.get("url")
            titulo = normalizar_texto(arq.get("titulo") or "")
            if not uri:
                continue
            if not (
                uri.lower().endswith(".pdf")
                or any(k in titulo for k in ["edital", "termo", "referencia", "projeto"])
            ):
                continue

            time.sleep(0.8)
            pdf_resp = requests.get(uri, headers=HEADERS, timeout=25)
            if pdf_resp.status_code == 200 and pdf_resp.content[:4] == b"%PDF":
                if not link_pdf_encontrado:
                    link_pdf_encontrado = uri
                with fitz.open(stream=pdf_resp.content, filetype="pdf") as doc:
                    texto_paginas = ""
                    for page in doc[:20]:
                        texto_paginas += page.get_text("text") + "\n"
                    n_achados, p_achados = classificar_texto(texto_paginas)
                    if p_achados:
                        nichos_pdf.update(n_achados)
                        palavras_pdf.update([f"{p} (PDF)" for p in p_achados])
                        link_pdf_encontrado = uri
    except Exception:
        pass

    return sorted(nichos_pdf), sorted(palavras_pdf), link_pdf_encontrado


def parse_data_iso(data_str):
    if not data_str:
        return datetime.max
    try:
        limpa = data_str.strip()[:19]
        return datetime.strptime(limpa, "%Y-%m-%dT%H:%M:%S")
    except Exception:
        try:
            return datetime.strptime(data_str.strip()[:10], "%Y-%m-%d")
        except Exception:
            return datetime.max


def calcular_urgencia(dt_abertura):
    if dt_abertura == datetime.max:
        return ("Sem data definida", "#57606a", "#f6f8fa")
    agora = datetime.now()
    diff = dt_abertura - agora
    horas = diff.total_seconds() / 3600
    if horas < 0:
        return ("Sessão iniciada / Encerrada", "#57606a", "#eaeef2")
    elif horas <= 48:
        return (f"URGENTE ({int(horas)}h restantes)", "#cf222e", "#ffebe9")
    elif diff.days <= 5:
        return (f"Em {diff.days} dia(s)", "#9a6700", "#fff8c5")
    else:
        return (f"Em {diff.days} dia(s)", "#1a7f37", "#dafbe1")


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
                texto_norm = normalizar_texto(texto_base)

                if any(neg in texto_norm for neg in PALAVRAS_NEGATIVAS):
                    continue

                nichos, palavras = classificar_texto(texto_base)
                link_pdf = ""

                if not palavras and any(termo in texto_norm for termo in GATILHOS_LEITURA_PDF):
                    orgao_ent = item.get("orgaoEntidade", {})
                    cnpj = orgao_ent.get("cnpj")
                    ano = item.get("anoCompra")
                    seq = item.get("sequencialCompra")
                    if cnpj and ano and seq:
                        nichos, palavras, link_pdf = verificar_anexos_pdf(cnpj, ano, seq)

                if palavras:
                    orgao = item.get("orgaoEntidade", {}).get("razaoSocial", "Órgão não informado")
                    unidade = item.get("unidadeOrgao", {})
                    municipio = unidade.get("municipioNome", "")
                    uf = unidade.get("ufSigla", "")
                    uasg = unidade.get("codigoUnidade", "")
                    valor_est = item.get("valorTotalEstimado")
                    data_abertura_raw = item.get("dataAberturaProposta") or ""
                    data_encerramento_raw = item.get("dataEncerramentoProposta") or ""
                    data_pub_raw = item.get("dataPublicacaoPncp") or ""
                    modalidade_nome = item.get("modalidadeNome", f"Modalidade {modalidade}")
                    numero_compra = item.get("numeroCompra", "")
                    ano_compra = item.get("anoCompra", "")
                    orgao_cnpj = item.get("orgaoEntidade", {}).get("cnpj", "")
                    seq_compra = item.get("sequencialCompra", "")

                    dt_ref = parse_data_iso(data_abertura_raw or data_encerramento_raw)

                    link_pncp = (
                        f"https://pncp.gov.br/app/editais/{orgao_cnpj}/{ano_compra}/{seq_compra}"
                        if orgao_cnpj and ano_compra and seq_compra
                        else "https://pncp.gov.br/app/editais"
                    )

                    novos_resultados.append(
                        {
                            "id": numero_controle,
                            "processo": f"{numero_compra}/{ano_compra}".strip("/"),
                            "uasg": uasg,
                            "orgao": orgao,
                            "local": f"{municipio}/{uf}".strip("/"),
                            "uf": uf,
                            "modalidade": modalidade_nome,
                            "nicho": " | ".join(nichos) if nichos else "Engenharia Geral",
                            "objeto": objeto.replace("\n", " ").strip(),
                            "valor": valor_est,
                            "data_publicacao": data_pub_raw[:16].replace("T", " "),
                            "data_abertura": data_abertura_raw[:16].replace("T", " "),
                            "data_encerramento": data_encerramento_raw[:16].replace("T", " "),
                            "dt_ordenacao": dt_ref,
                            "palavras": ", ".join(palavras),
                            "link": link_pncp,
                            "link_pdf": link_pdf,
                        }
                    )
                    historico.add(numero_controle)

            total_paginas = dados.get("totalPaginas", 1)
            if pagina >= total_paginas or pagina >= 20:
                break
            pagina += 1

    salvar_historico(historico)
    novos_resultados.sort(key=lambda x: x["dt_ordenacao"])
    return novos_resultados


def formatar_moeda(valor):
    if valor is None:
        return "Sigiloso / Não informado"
    try:
        return f"R$ {float(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:
        return str(valor)


def gerar_csv_planilha(resultados):
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\n")
    writer.writerow([
        "Status Triagem",
        "Nicho A S Engenharia",
        "Data/Hora Abertura",
        "Data/Hora Encerramento",
        "Modalidade",
        "Processo",
        "UASG",
        "Órgão",
        "Cidade/UF",
        "Valor Estimado (R$)",
        "Proposta Inicial (R$)",
        "Piso Robô de Lances (R$)",
        "Parceiro Vistoria Local",
        "Objeto",
        "Palavras-chave",
        "Link PNCP",
        "ID PNCP"
    ])
    for item in resultados:
        valor_num = f"{float(item['valor']):.2f}".replace(".", ",") if item["valor"] is not None else ""
        writer.writerow([
            "Triagem",
            item["nicho"],
            item["data_abertura"],
            item["data_encerramento"],
            item["modalidade"],
            item["processo"],
            item["uasg"],
            item["orgao"],
            item["local"],
            valor_num,
            "",
            "",
            "",
            item["objeto"],
            item["palavras"],
            item["link"],
            item["id"]
        ])
    return buffer.getvalue().encode("utf-8-sig")


def gerar_ics_calendario(resultados):
    linhas = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//A S Engenharia//Radar Licitacoes PNCP//PT",
        "CALSCALE:GREGORIAN"
    ]
    agora_utc = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    for item in resultados:
        dt = item["dt_ordenacao"]
        if dt == datetime.max:
            continue
        dt_inicio = dt.strftime("%Y%m%dT%H%M%S")
        dt_fim = (dt + timedelta(hours=1)).strftime("%Y%m%dT%H%M%S")
        resumo = f"[{item['nicho']}] {item['modalidade']} {item['processo']} - {item['orgao']} ({item['local']})"
        descricao = f"Valor Estimado: {formatar_moeda(item['valor'])}\\nObjeto: {item['objeto'][:300]}\\nLink: {item['link']}"
        linhas.extend([
            "BEGIN:VEVENT",
            f"UID:{item['id']}@asengenharia",
            f"DTSTAMP:{agora_utc}",
            f"DTSTART:{dt_inicio}",
            f"DTEND:{dt_fim}",
            f"SUMMARY:{resumo}",
            f"DESCRIPTION:{descricao}",
            "BEGIN:VALARM",
            "TRIGGER:-PT60M",
            "ACTION:DISPLAY",
            "DESCRIPTION:Sessão PNCP em 1 hora",
            "END:VALARM",
            "END:VEVENT"
        ])
    linhas.append("END:VCALENDAR")
    return "\r\n".join(linhas).encode("utf-8")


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
        raise ValueError("Variáveis SMTP incompletas.")

    data_hoje = datetime.now().strftime("%d/%m/%Y %H:%M")
    data_arquivo = datetime.now().strftime("%Y-%m-%d_%Hh%M")

    msg = MIMEMultipart("mixed")
    msg["Subject"] = f"Radar PNCP ({data_hoje}) - {len(resultados)} oportunidade(s) | A S Engenharia"
    msg["From"] = f"Radar AS Engenharia <{email_remetente}>"
    msg["To"] = ", ".join(destinatarios)

    linhas_tabela = ""
    blocos_html = ""

    for idx, item in enumerate(resultados, start=1):
        texto_urg, cor_txt, cor_bg = calcular_urgencia(item["dt_ordenacao"])
        data_exibicao = item["data_abertura"] or item["data_encerramento"] or "Ver no edital"

        linhas_tabela += f"""
        <tr style="border-bottom: 1px solid #d0d7de;">
            <td style="padding: 8px; font-weight: bold;">#{idx}</td>
            <td style="padding: 8px;">{data_exibicao}</td>
            <td style="padding: 8px;"><span style="background:{cor_bg}; color:{cor_txt}; padding:2px 6px; border-radius:4px; font-weight:bold; font-size:11px;">{texto_urg}</span></td>
            <td style="padding: 8px;">{item['nicho']}</td>
            <td style="padding: 8px;">{item['local']}</td>
            <td style="padding: 8px; font-weight: bold;">{formatar_moeda(item['valor'])}</td>
        </tr>
        """

        blocos_html += f"""
        <div style="border: 1px solid #d0d7de; border-radius: 8px; padding: 16px; margin-bottom: 16px; background-color: #ffffff;">
            <div style="font-size: 12px; color: #57606a; margin-bottom: 6px;">
                <strong>#{idx}</strong> | <span style="background:#ddf4ff; color:#0969da; padding:2px 6px; border-radius:4px; font-weight:bold;">{item['nicho']}</span> | {item['modalidade']} {item['processo']} | <strong>{item['local']}</strong> (UASG: {item['uasg'] or 'N/D'})
            </div>
            <h3 style="margin: 0 0 8px 0; color: #0969da; font-size: 16px;">{item['orgao']}</h3>
            <p style="margin: 0 0 10px 0; color: #24292f; font-size: 14px; line-height: 1.4;">
                <strong>Objeto:</strong> {item['objeto']}
            </p>
            <div style="font-size: 13px; color: #24292f; margin-bottom: 10px; background-color: #f6f8fa; padding: 8px 10px; border-radius: 6px;">
                <strong>Valor Estimado:</strong> {formatar_moeda(item['valor'])} &nbsp;|&nbsp;
                <strong>Abertura/Proposta:</strong> {data_exibicao} &nbsp;|&nbsp;
                <span style="color:{cor_txt}; font-weight:bold;">{texto_urg}</span>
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
        <div style="max-width: 820px; margin: 0 auto;">
            <div style="background-color: #1f2328; color: #ffffff; padding: 18px 22px; border-radius: 8px 8px 0 0;">
                <h2 style="margin: 0; font-size: 20px;">Radar de Gestão de Licitações - A S Engenharia</h2>
                <p style="margin: 4px 0 0 0; font-size: 13px; color: #d0d7de;">
                    Varredura Nacional PNCP ({data_hoje}) • {len(resultados)} oportunidade(s) ordenadas por urgência de abertura
                </p>
            </div>

            <div style="background-color: #ffffff; padding: 16px; border: 1px solid #d0d7de; border-top: none; margin-bottom: 18px;">
                <h3 style="margin: 0 0 10px 0; font-size: 15px; color: #24292f;">Resumo Cronológico de Prazos e Propostas</h3>
                <table style="width: 100%; border-collapse: collapse; font-size: 12px; text-align: left;">
                    <thead>
                        <tr style="background-color: #f6f8fa; border-bottom: 2px solid #d0d7de;">
                            <th style="padding: 8px;">#</th>
                            <th style="padding: 8px;">Data/Hora Abertura</th>
                            <th style="padding: 8px;">Prazo</th>
                            <th style="padding: 8px;">Nicho</th>
                            <th style="padding: 8px;">Local</th>
                            <th style="padding: 8px;">Valor Estimado</th>
                        </tr>
                    </thead>
                    <tbody>
                        {linhas_tabela}
                    </tbody>
                </table>
                <p style="margin: 10px 0 0 0; font-size: 11px; color: #57606a;">
                    Anexos incluídos: <strong>Planilha CSV</strong> (para controle de proposta e piso no Excel) e <strong>Agenda ICS</strong> (para importar alertas no Google Agenda/Outlook).
                </p>
            </div>

            {blocos_html}
        </div>
    </body>
    </html>
    """

    parte_html = MIMEMultipart("alternative")
    parte_html.attach(MIMEText(corpo_html, "html", "utf-8"))
    msg.attach(parte_html)

    anexo_csv = MIMEBase("text", "csv", charset="utf-8")
    anexo_csv.set_payload(gerar_csv_planilha(resultados))
    encoders.encode_base64(anexo_csv)
    anexo_csv.add_header("Content-Disposition", f'attachment; filename="Radar_Gestao_{data_arquivo}.csv"')
    msg.attach(anexo_csv)

    anexo_ics = MIMEBase("text", "calendar", method="PUBLISH")
    anexo_ics.set_payload(gerar_ics_calendario(resultados))
    encoders.encode_base64(anexo_ics)
    anexo_ics.add_header("Content-Disposition", f'attachment; filename="Prazos_PNCP_{data_arquivo}.ics"')
    msg.attach(anexo_ics)

    with smtplib.SMTP(smtp_server, smtp_port, timeout=30) as server:
        server.ehlo()
        server.starttls()
        server.ehlo()
        smtp_user = "resend" if "resend.com" in smtp_server else email_remetente
        server.login(smtp_user, email_senha)
        server.sendmail(email_remetente, destinatarios, msg.as_string())

    print(f"E-mail de gestão enviado com sucesso para: {', '.join(destinatarios)}")


def enviar_telegram(resultados):
    if not resultados:
        return

    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

    if not token or not chat_id:
        print("Variáveis do Telegram não configuradas. Pulando envio.")
        return

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data_hoje = datetime.now().strftime("%d/%m %H:%M")

   link_painel = f"\n📊 <a href='{PAINEL_URL}'>Abrir Painel Kanban (A S Engenharia)</a>" if PAINEL_URL else ""
    cabecalho = (
        f"📡 <b>RADAR PNCP - A S ENGENHARIA</b> ({data_hoje})\n"
        f"🔎 <b>{len(resultados)}</b> nova(s) oportunidade(s) encontrada(s):"
        f"{link_painel}"
    )
    try:
        requests.post(
            url,
            json={"chat_id": chat_id, "text": cabecalho, "parse_mode": "HTML"},
            timeout=15,
        )
    except Exception as e:
        print(f"[AVISO] Erro ao enviar cabeçalho no Telegram: {e}")

    for idx, item in enumerate(resultados, start=1):
        texto_urg, _, _ = calcular_urgencia(item["dt_ordenacao"])
        abertura = html.escape(item["data_abertura"] or item["data_encerramento"] or "Ver no edital")
        nicho = html.escape(item["nicho"])
        orgao = html.escape(item["orgao"])
        local = html.escape(item["local"])
        modalidade = html.escape(f"{item['modalidade']} {item['processo']}".strip())
        uasg = html.escape(str(item["uasg"] or "N/D"))
        palavras = html.escape(item["palavras"])
        urgencia_esc = html.escape(texto_urg)

        obj_bruto = item["objeto"]
        objeto = html.escape(obj_bruto[:320] + ("..." if len(obj_bruto) > 320 else ""))

        card = (
            f"📌 <b>#{idx} • {nicho}</b>\n"
            f"🏛️ <b>Órgão:</b> {orgao}\n"
            f"📍 <b>Local:</b> {local} (UASG: {uasg})\n"
            f"⚖️ <b>Modalidade:</b> {modalidade}\n"
            f"💰 <b>Valor Estimado:</b> {formatar_moeda(item['valor'])}\n"
            f"⏰ <b>Abertura:</b> {abertura} ({urgencia_esc})\n"
            f"📝 <b>Objeto:</b> {objeto}\n"
            f"🏷️ <i>Gatilho: {palavras}</i>"
        )

        botoes = [[{"text": "🔗 Abrir Edital no PNCP", "url": item["link"]}]]
        if item.get("link_pdf"):
            botoes[0].append({"text": "📄 Baixar Anexo PDF", "url": item["link_pdf"]})

        payload = {
            "chat_id": chat_id,
            "text": card,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": {"inline_keyboard": botoes},
        }

        try:
            resp = requests.post(url, json=payload, timeout=20)
            if resp.status_code != 200:
                print(f"[AVISO] Falha no card #{idx} Telegram (HTTP {resp.status_code}): {resp.text}")
            time.sleep(0.4)
        except Exception as e:
            print(f"[AVISO] Erro ao enviar card #{idx} para o Telegram: {e}")

    print("Cards enviados com sucesso para o Telegram!")


def salvar_editais_postgres(resultados):
    db_url = os.environ.get("DATABASE_URL", "").strip()
    if not db_url or not resultados:
        return

    sql = """
        INSERT INTO editais_radar (
            id_pncp, processo, uasg, orgao, local_cidade_uf, uf, modalidade,
            nicho, objeto, valor_estimado, data_publicacao, data_abertura,
            data_encerramento, palavras_chave, link_pncp, link_pdf
        ) VALUES (
            %s, %s, %s, %s, %s, %s, %s,
            %s, %s, %s, NULLIF(%s, '')::timestamp, NULLIF(%s, '')::timestamp,
            NULLIF(%s, '')::timestamp, %s, %s, %s
        )
        ON CONFLICT (id_pncp) DO UPDATE SET
            data_abertura = EXCLUDED.data_abertura,
            data_encerramento = EXCLUDED.data_encerramento,
            valor_estimado = EXCLUDED.valor_estimado,
            link_pdf = COALESCE(NULLIF(EXCLUDED.link_pdf, ''), editais_radar.link_pdf),
            atualizado_em = NOW();
    """

    try:
        conn = psycopg2.connect(db_url)
        with conn:
            with conn.cursor() as cur:
                for item in resultados:
                    cur.execute(sql, (
                        item["id"],
                        item["processo"],
                        str(item["uasg"] or ""),
                        item["orgao"],
                        item["local"],
                        item["uf"],
                        item["modalidade"],
                        item["nicho"],
                        item["objeto"],
                        item["valor"],
                        item["data_publicacao"],
                        item["data_abertura"],
                        item["data_encerramento"],
                        item["palavras"],
                        item["link"],
                        item.get("link_pdf", "")
                    ))
        conn.close()
        print(f"{len(resultados)} edital(is) gravado(s) no PostgreSQL com sucesso!")
    except Exception as e:
        print(f"[AVISO] Erro ao gravar no PostgreSQL: {e}")


if __name__ == "__main__":
    encontrados = buscar_contratacoes_pncp()
    print(f"Total de novos editais filtrados: {len(encontrados)}")
    salvar_editais_postgres(encontrados)
    enviar_email(encontrados)
    enviar_telegram(encontrados)
