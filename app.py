import os
import pandas as pd
import psycopg2
import streamlit as st
from datetime import datetime

st.set_page_config(
    page_title="Radar A S Engenharia | Gestão de Licitações",
    page_icon="🏗️",
    layout="wide",
)

STATUS_OPCOES = [
    "Nova",
    "Em Análise / Vistoria",
    "Proposta Enviada",
    "Ganha",
    "Descartada",
]

CORES_STATUS = {
    "Nova": "🔵",
    "Em Análise / Vistoria": "🟡",
    "Proposta Enviada": "🟣",
    "Ganha": "🟢",
    "Descartada": "⚪",
}


def get_db_url():
    if "DATABASE_URL" in st.secrets:
        return st.secrets["DATABASE_URL"].strip()
    return os.environ.get("DATABASE_URL", "").strip()


def get_connection():
    db_url = get_db_url()
    if not db_url:
        st.error("DATABASE_URL não configurada nos Secrets do Streamlit.")
        st.stop()
    return psycopg2.connect(db_url)


@st.cache_data(ttl=60)
def carregar_editais():
    conn = get_connection()
    query = """
        SELECT
            id_pncp, processo, uasg, orgao, local_cidade_uf, uf, modalidade,
            nicho, objeto, valor_estimado, data_publicacao, data_abertura,
            data_encerramento, palavras_chave, link_pncp, link_pdf,
            COALESCE(status_triagem, 'Nova') AS status_triagem,
            proposta_inicial, piso_lance, parceiro_local, observacoes, criado_em
        FROM editais_radar
        ORDER BY data_abertura ASC NULLS LAST, criado_em DESC;
    """
    df = pd.read_sql(query, conn)
    conn.close()
    return df


def atualizar_edital(id_pncp, status, proposta, piso, parceiro, obs):
    conn = get_connection()
    sql = """
        UPDATE editais_radar
        SET
            status_triagem = %s,
            proposta_inicial = %s,
            piso_lance = %s,
            parceiro_local = %s,
            observacoes = %s,
            atualizado_em = NOW()
        WHERE id_pncp = %s;
    """
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                sql,
                (
                    status,
                    proposta if proposta > 0 else None,
                    piso if piso > 0 else None,
                    parceiro.strip() or None,
                    obs.strip() or None,
                    id_pncp,
                ),
            )
    conn.close()
    st.cache_data.clear()


def fmt_brl(val):
    if pd.isna(val) or val is None:
        return "Sigiloso / N/D"
    return f"R$ {float(val):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


# ==============================================================================
# CABEÇALHO E INDICADORES
# ==============================================================================
st.title("🏗️ Radar A S Engenharia — Inteligência & Gestão de Licitações")
st.caption("Base sincronizada em tempo real com PNCP + PostgreSQL (Supabase)")

df = carregar_editais()

col_m1, col_m2, col_m3, col_m4, col_m5 = st.columns(5)
col_m1.metric("Total Capturado", len(df))
col_m2.metric("🔵 Novas (Triagem)", int((df["status_triagem"] == "Nova").sum()))
col_m3.metric("🟡 Em Análise / Vistoria", int((df["status_triagem"] == "Em Análise / Vistoria").sum()))
col_m4.metric("🟣 Proposta Enviada", int((df["status_triagem"] == "Proposta Enviada").sum()))
col_m5.metric("🟢 Ganhas", int((df["status_triagem"] == "Ganha").sum()))

st.divider()

# ==============================================================================
# BARRA LATERAL DE FILTROS
# ==============================================================================
with st.sidebar:
    st.header("🔎 Filtros de Pesquisa")
    if st.button("🔄 Atualizar Dados Agora", use_container_width=True):
        st.cache_data.clear()
        st.rerun()

    busca_texto = st.text_input("Buscar no objeto ou órgão", placeholder="Ex: NBR 14653, insalubridade, PPCI...")

    nichos_disp = sorted(df["nicho"].dropna().unique().tolist())
    filtro_nicho = st.multiselect("Nicho Técnico", nichos_disp, default=[])

    ufs_disp = sorted([u for u in df["uf"].dropna().unique().tolist() if u])
    filtro_uf = st.multiselect("Estado (UF)", ufs_disp, default=[])

    filtro_status = st.multiselect("Status no Pipeline", STATUS_OPCOES, default=[])

    valor_min = st.number_input("Valor Estimado Mínimo (R$)", min_value=0.0, step=1000.0, value=0.0)

df_filtrado = df.copy()

if busca_texto:
    termo = busca_texto.lower()
    df_filtrado = df_filtrado[
        df_filtrado["objeto"].fillna("").str.lower().str.contains(termo)
        | df_filtrado["orgao"].fillna("").str.lower().str.contains(termo)
        | df_filtrado["local_cidade_uf"].fillna("").str.lower().str.contains(termo)
    ]

if filtro_nicho:
    df_filtrado = df_filtrado[df_filtrado["nicho"].isin(filtro_nicho)]

if filtro_uf:
    df_filtrado = df_filtrado[df_filtrado["uf"].isin(filtro_uf)]

if filtro_status:
    df_filtrado = df_filtrado[df_filtrado["status_triagem"].isin(filtro_status)]

if valor_min > 0:
    df_filtrado = df_filtrado[df_filtrado["valor_estimado"].fillna(0) >= valor_min]

# ==============================================================================
# ABAS PRINCIPAIS: BUSCADOR DETALHADO | QUADRO KANBAN | TABELA EXPORTÁVEL
# ==============================================================================
aba_lista, aba_kanban, aba_tabela = st.tabs([
    f"📋 Buscador & Triagem ({len(df_filtrado)})",
    "🗂️ Quadro Kanban (Pipeline)",
    "📊 Planilha Geral",
])

with aba_lista:
    if df_filtrado.empty:
        st.info("Nenhuma licitação encontrada com os filtros atuais.")
    else:
        for _, row in df_filtrado.iterrows():
            icone = CORES_STATUS.get(row["status_triagem"], "🔵")
            abertura_txt = (
                row["data_abertura"].strftime("%d/%m/%Y %H:%M")
                if pd.notna(row["data_abertura"])
                else "Ver edital"
            )
            titulo_card = (
                f"{icone} [{row['status_triagem']}] {row['nicho']} | "
                f"{row['orgao']} ({row['local_cidade_uf']}) — "
                f"{fmt_brl(row['valor_estimado'])} | Abertura: {abertura_txt}"
            )

            with st.expander(titulo_card, expanded=(row["status_triagem"] == "Nova")):
                c1, c2 = st.columns([2, 1])

                with c1:
                    st.markdown(f"**Processo:** `{row['modalidade']} {row['processo']}` | **UASG:** `{row['uasg'] or 'N/D'}`")
                    st.markdown(f"**Objeto:** {row['objeto']}")
                    st.caption(f"🏷️ Gatilhos: {row['palavras_chave']} | ID PNCP: {row['id_pncp']}")

                    b1, b2 = st.columns(2)
                    b1.link_button("🔗 Abrir Edital no PNCP", row["link_pncp"], use_container_width=True)
                    if row.get("link_pdf"):
                        b2.link_button("📄 Baixar Anexo PDF", row["link_pdf"], use_container_width=True)

                with c2:
                    with st.form(key=f"form_{row['id_pncp']}"):
                        novo_status = st.selectbox(
                            "Status",
                            STATUS_OPCOES,
                            index=STATUS_OPCOES.index(row["status_triagem"])
                            if row["status_triagem"] in STATUS_OPCOES
                            else 0,
                        )
                        prop_val = st.number_input(
                            "Proposta Inicial (R$)",
                            min_value=0.0,
                            step=500.0,
                            value=float(row["proposta_inicial"]) if pd.notna(row["proposta_inicial"]) else 0.0,
                        )
                        piso_val = st.number_input(
                            "Piso Robô de Lances (R$)",
                            min_value=0.0,
                            step=250.0,
                            value=float(row["piso_lance"]) if pd.notna(row["piso_lance"]) else 0.0,
                        )
                        parceiro_val = st.text_input(
                            "Parceiro Vistoria Local",
                            value=row["parceiro_local"] or "",
                            placeholder="Nome / CREA-CAU / WhatsApp",
                        )
                        obs_val = st.text_area(
                            "Observações Técnicas",
                            value=row["observacoes"] or "",
                            height=68,
                            placeholder="Ex: Exige CAT, vistoria facultativa...",
                        )
                        if st.form_submit_button("💾 Salvar Alterações", use_container_width=True):
                            atualizar_edital(
                                row["id_pncp"],
                                novo_status,
                                prop_val,
                                piso_val,
                                parceiro_val,
                                obs_val,
                            )
                            st.success("Atualizado!")
                            st.rerun()

with aba_kanban:
    colunas_kanban = st.columns(len(STATUS_OPCOES))
    for idx_col, st_nome in enumerate(STATUS_OPCOES):
        with colunas_kanban[idx_col]:
            itens_col = df_filtrado[df_filtrado["status_triagem"] == st_nome]
            st.subheader(f"{CORES_STATUS[st_nome]} {st_nome} ({len(itens_col)})")
            for _, item in itens_col.iterrows():
                ab_k = (
                    item["data_abertura"].strftime("%d/%m %H:%M")
                    if pd.notna(item["data_abertura"])
                    else "N/D"
                )
                with st.container(border=True):
                    st.markdown(f"**{item['orgao'][:45]}**")
                    st.caption(f"📍 {item['local_cidade_uf']} • {item['nicho']}")
                    st.markdown(f"💰 **{fmt_brl(item['valor_estimado'])}** | ⏰ `{ab_k}`")
                    if pd.notna(item["piso_lance"]):
                        st.caption(f"🤖 Piso: {fmt_brl(item['piso_lance'])}")
                    if item["parceiro_local"]:
                        st.caption(f"👷 Parceiro: {item['parceiro_local']}")
                    st.markdown(f"[🔗 Abrir no PNCP]({item['link_pncp']})")

with aba_tabela:
    colunas_exibir = [
        "status_triagem",
        "nicho",
        "data_abertura",
        "modalidade",
        "processo",
        "orgao",
        "local_cidade_uf",
        "valor_estimado",
        "proposta_inicial",
        "piso_lance",
        "parceiro_local",
        "link_pncp",
    ]
    st.dataframe(
        df_filtrado[colunas_exibir],
        use_container_width=True,
        hide_index=True,
        column_config={
            "link_pncp": st.column_config.LinkColumn("Link PNCP"),
            "valor_estimado": st.column_config.NumberColumn("Valor Estimado", format="R$ %.2f"),
            "proposta_inicial": st.column_config.NumberColumn("Proposta Inicial", format="R$ %.2f"),
            "piso_lance": st.column_config.NumberColumn("Piso Lances", format="R$ %.2f"),
        },
    )
