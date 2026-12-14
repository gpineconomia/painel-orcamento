"""Módulo de conciliação: IPOFs com DAOF emitida (aba 'Indicacoes' 2026) × Empenhos 2026 no SIAFIC
(SAP BO — ConsultaEmpenhadoLiquidadoPagoProjeto, ID: 34365871, Report: 21).
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

import data_source
import indicacoes_data
import liquidado_mensal_data
import teste_sap_bo

BASE_DIR = Path(__file__).parent
CSV_EMP_PROJETO_PATH = BASE_DIR / "data" / "empenhado_projeto_sap.csv"

FAIXAS_AGING_ORDEM = ["0–15 dias", "16–30 dias", "31–60 dias", "> 60 dias", "Sem data"]


def _parse_ptbr_float(v: object) -> float:
    """Converte string numérica PT-BR ('3.684.748,35') ou float para float de forma segura."""
    if v is None or pd.isna(v):
        return 0.0
    if isinstance(v, (int, float)):
        return float(v) if not pd.isna(v) else 0.0
    s = str(v).strip()
    if not s or s.lower() in ("nan", "none", "<na>", "-"):
        return 0.0
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except Exception:
        return 0.0


def _extract_procs(val: object) -> set[str]:
    """Extrai todos os números de processo SEI (>= 10 dígitos) de uma célula."""
    if val is None or pd.isna(val):
        return set()
    s = re.sub(r"\.0\b", "", str(val))
    return set(re.findall(r"\d{10,}", s))


def _extract_ipofs(val: object) -> list[str]:
    """Extrai números de IPOF válidos (separados por quebra de linha, vírgula ou espaço)."""
    if val is None or pd.isna(val):
        return []
    s = str(val).replace("_x000D_", " ").replace("\xa0", " ").strip()
    if not s or s in ("-", "nan", "None"):
        return []
    found = re.findall(r"\b20\d{11,13}\b", s)
    if found:
        return found
    parts = [p.strip() for p in re.split(r"[\n,;/]+", s) if p.strip() and p.strip() not in ("-", "nan", "None")]
    return parts


def _summarize_daof_obs(obs_list: list[str]) -> str:
    """Resume de forma limpa os números de DAOF / Declaração a partir do campo Observação."""
    cleaned: list[str] = []
    for raw in obs_list:
        s = re.sub(r"\s+", " ", str(raw or "")).strip()
        if not s or s in ("-", "nan", "None"):
            continue
        # Encurta o prefixo padrão para facilitar leitura na tabela
        s = re.sub(
            r"Declara[çc][ãa]o\s+de\s+Adequa[çc][ãa]o\s+Or[çc]ament[áa]ria\s+e\s+Financeira",
            "DAOF",
            s,
            flags=re.IGNORECASE,
        )
        if s not in cleaned:
            cleaned.append(s)
    joined = " | ".join(cleaned)
    return joined if joined else "-"


def _classificar_aging(dias: float | int | None) -> str:
    if dias is None or pd.isna(dias):
        return "Sem data"
    d = int(dias)
    if d <= 15:
        return "0–15 dias"
    if d <= 30:
        return "16–30 dias"
    if d <= 60:
        return "31–60 dias"
    return "> 60 dias"


def download_empenhado_projeto_csv(timeout: int = 60) -> bool:
    """Baixa o CSV atualizado do SAP BO (ID: 34365871, Report: 21) ou do GitHub (Streamlit Cloud)."""
    if os.name != "nt":
        try:
            import time
            import requests

            url = (
                "https://raw.githubusercontent.com/gpineconomia/painel-orcamento/main/"
                f"data/empenhado_projeto_sap.csv?_t={int(time.time())}"
            )
            resp = requests.get(url, timeout=15, headers={"Cache-Control": "no-cache"})
            if resp.status_code == 200 and len(resp.content) > 200:
                CSV_EMP_PROJETO_PATH.parent.mkdir(parents=True, exist_ok=True)
                CSV_EMP_PROJETO_PATH.write_bytes(resp.content)
                return True
        except Exception:
            pass
        return False

    user = os.getenv("SAP_BO_USER", "joao-pbv")
    pwd = os.getenv("SAP_BO_PASS", "3J9h8w3d$")

    client = teste_sap_bo.SapBoClient()
    try:
        if not client.login(user, pwd):
            return False
    except Exception as e_login:
        print(f"Aviso ao conectar ao SAP BO (34365871): {e_login}")
        return False

    try:
        doc_id = 34365871
        rep_id = 21
        target_id = doc_id

        try:
            url_meta = f"{client.base_url}/raylight/v1/documents/{doc_id}"
            r_meta = client.session.get(url_meta, headers={"Accept": "application/json"}, timeout=15)
            if r_meta.status_code == 200:
                doc_info = r_meta.json().get("document", {})
                last_inst = doc_info.get("lastSuccessfulInstanceId")
                if last_inst:
                    target_id = int(last_inst)
                    print(
                        f"Baixando ConsultaEmpenhadoLiquidadoPagoProjeto "
                        f"(instância {target_id}, report {rep_id})"
                    )
        except Exception as e_meta:
            print(f"Aviso ao consultar instância mais recente de {doc_id}: {e_meta}")

        url = f"{client.base_url}/raylight/v1/documents/{target_id}/reports/{rep_id}"
        resp = client.session.get(url, headers={"Accept": "text/csv"}, timeout=timeout)
        if resp.status_code == 200 and len(resp.content) > 200:
            CSV_EMP_PROJETO_PATH.parent.mkdir(parents=True, exist_ok=True)
            CSV_EMP_PROJETO_PATH.write_bytes(resp.content)
            return True
        return False
    except Exception as e:
        print(f"Erro ao baixar ConsultaEmpenhadoLiquidadoPagoProjeto do SAP BO: {e}")
        return False
    finally:
        client.logout()


def load_sap_empenhado_2026(auto_download_if_missing: bool = True) -> tuple[pd.DataFrame, datetime | None]:
    """Carrega os empenhos/liquidações de 2026 por Número de Processo do relatório SAP BO 34365871."""
    if os.name != "nt":
        try:
            import time
            import requests

            url = (
                "https://raw.githubusercontent.com/gpineconomia/painel-orcamento/main/"
                f"data/empenhado_projeto_sap.csv?_t={int(time.time())}"
            )
            resp = requests.get(url, timeout=15, headers={"Cache-Control": "no-cache"})
            if resp.status_code == 200 and len(resp.content) > 200:
                CSV_EMP_PROJETO_PATH.parent.mkdir(parents=True, exist_ok=True)
                CSV_EMP_PROJETO_PATH.write_bytes(resp.content)
        except Exception:
            pass
    elif not CSV_EMP_PROJETO_PATH.exists() and auto_download_if_missing:
        download_empenhado_projeto_csv()

    if not CSV_EMP_PROJETO_PATH.exists():
        return pd.DataFrame(), None

    try:
        df_raw = pd.read_csv(CSV_EMP_PROJETO_PATH, sep=";", skiprows=3, encoding="utf-8")
    except Exception:
        df_raw = pd.read_csv(CSV_EMP_PROJETO_PATH, sep=";", skiprows=3, encoding="latin1")

    df_raw = df_raw.dropna(how="all").copy()
    if df_raw.shape[1] < 10:
        return pd.DataFrame(), None

    # Colunas oficiais (por índice posicional para resiliência a encoding):
    # 0: Empenho (Número do Processo)
    # 1: Período (Ano)
    # 2: Situação IPOF (Nome)
    # 3: Grupo Despesa (Codigo/Nome)
    # 4: Ação (Codigo/Nome)
    # 5: Projeto Gomap (Código)
    # 6: IPOF (Valor Parcela)
    # 7: Valor Saldo do Empenho
    # 8: Valor Saldo Liquidado
    # 9: Valor Saldo Pago
    df = pd.DataFrame({
        "proc_norm": df_raw.iloc[:, 0].astype(str).apply(lambda x: re.sub(r"\D", "", x.replace(".0", ""))),
        "ano": df_raw.iloc[:, 1].astype(str).str.replace(".", "", regex=False).str.strip(),
        "sit_ipof_sap": df_raw.iloc[:, 2].fillna("").astype(str).str.strip(),
        "valor_ipof_sap": df_raw.iloc[:, 6].apply(_parse_ptbr_float),
        "empenhado_sap": df_raw.iloc[:, 7].apply(_parse_ptbr_float),
        "liquidado_sap": df_raw.iloc[:, 8].apply(_parse_ptbr_float),
        "pago_sap": df_raw.iloc[:, 9].apply(_parse_ptbr_float),
    })

    df = df[(df["ano"] == "2026") & (df["proc_norm"] != "")].copy()

    tz_brasilia = timezone(timedelta(hours=-3))
    updated_at = (
        datetime.fromtimestamp(CSV_EMP_PROJETO_PATH.stat().st_mtime, tz=timezone.utc)
        .astimezone(tz_brasilia)
        .replace(tzinfo=None)
    )
    return df, updated_at


def load_daofs_vs_empenho_2026(
    auto_download_if_missing: bool = True,
) -> tuple[pd.DataFrame, pd.DataFrame, datetime | None, datetime | None]:
    """Cruza as DAOFs ativas da aba 'Indicacoes' 2026 (enriquecidas com processos da aba 'Contratos')
    com os empenhos oficiais de 2026 do SIAFIC (SAP BO 34365871 + Liquidação Mensal 32115483).

    Retorna: (df_consolidado_por_processo, df_lancamentos_daof, updated_sap, updated_planilha)
    """
    df_sap26, updated_sap = load_sap_empenhado_2026(auto_download_if_missing=auto_download_if_missing)
    df_ind, updated_plan = indicacoes_data.load_aba_indicacoes_2026()

    if df_ind.empty or df_sap26.empty:
        return pd.DataFrame(), pd.DataFrame(), updated_sap, updated_plan

    # Mapas de Empenhado e Liquidado por Processo SEI no SIAFIC 2026
    sap_emp_map = df_sap26.groupby("proc_norm")["empenhado_sap"].sum().to_dict()
    sap_liq_map = df_sap26.groupby("proc_norm")["liquidado_sap"].sum().to_dict()

    # Fallback secundário de Liquidado (32115483) para máxima segurança contra falso positivo
    lm_liq_map: dict[str, float] = {}
    try:
        df_lm, _ = liquidado_mensal_data.load_liquidado_mensal_data(auto_download_if_missing=False)
        if not df_lm.empty and "Exercicio_Ano" in df_lm.columns and "Processo_SEI_Raw" in df_lm.columns:
            df_lm26 = df_lm[df_lm["Exercicio_Ano"] == 2026].copy()
            df_lm26["proc_norm"] = (
                df_lm26["Processo_SEI_Raw"].astype(str).apply(lambda x: re.sub(r"\D", "", x.replace(".0", "")))
            )
            lm_liq_map = df_lm26.groupby("proc_norm")["Valor_Liquidado_Saldo"].sum().to_dict()
    except Exception:
        lm_liq_map = {}

    # Carrega aba Contratos (2026) para mapear TODOS os processos SEI e metadados vinculados a cada Item
    item_procs: dict[str, set[str]] = {}
    item_sit_ipof: dict[str, str] = {}
    item_grupo_nome: dict[str, str] = {}
    try:
        df_contratos, _, _ = data_source.load_data(ano=2026)
        if not df_contratos.empty and "Item" in df_contratos.columns:
            col_proc = next((c for c in df_contratos.columns if str(c).startswith("Nº Processo")), None)
            col_sislog = next((c for c in df_contratos.columns if "Sislog" in str(c)), None)
            col_sit_ipof = next((c for c in df_contratos.columns if str(c).startswith("Situação IPOF")), None)
            col_grupo = next((c for c in df_contratos.columns if str(c) == "Grupo de Despesa"), None)

            for _, rc in df_contratos.iterrows():
                it = str(rc.get("Item", "")).replace(".0", "").strip()
                if not it or it.lower() == "nan":
                    continue
                ps: set[str] = set()
                if col_proc:
                    ps |= _extract_procs(rc.get(col_proc))
                if col_sislog:
                    ps |= _extract_procs(rc.get(col_sislog))
                if ps:
                    item_procs.setdefault(it, set()).update(ps)
                if col_sit_ipof and it not in item_sit_ipof:
                    s_v = str(rc.get(col_sit_ipof, "")).strip()
                    if s_v and s_v.lower() != "nan":
                        item_sit_ipof[it] = "Liberado" if s_v == "Libberado" else s_v
                if col_grupo and it not in item_grupo_nome:
                    g_v = str(rc.get(col_grupo, "")).strip()
                    if g_v and g_v.lower() != "nan":
                        item_grupo_nome[it] = g_v
    except Exception:
        pass

    # Filtra apenas indicações/DAOFs ATIVAS
    df_at = df_ind[df_ind["Situacao_Clean"].str.lower() == "ativo"].copy()
    if df_at.empty:
        return pd.DataFrame(), pd.DataFrame(), updated_sap, updated_plan

    # Para cada lançamento de indicação, associa o conjunto canônico de processos SEI do item
    # (se vários itens compartilham o mesmo processo SEI, agrupa pelo conjunto conectado de processos)
    proc_sets_per_row: list[set[str]] = []
    for _, r in df_at.iterrows():
        it = str(r.get("Item Aba Contratos", "")).strip()
        ps = _extract_procs(r.get("Processo")) | item_procs.get(it, set())
        proc_sets_per_row.append(ps)

    # União-Busca (Union-Find) sobre processos para agrupar itens que compartilham qualquer processo SEI
    parent: dict[str, str] = {}

    def find_root(x: str) -> str:
        while parent.get(x, x) != x:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find_root(a), find_root(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    for ps in proc_sets_per_row:
        ps_list = sorted(ps)
        for p in ps_list:
            parent.setdefault(p, p)
        for p in ps_list[1:]:
            union(ps_list[0], p)

    # Mapeia cada componente conectado ao conjunto completo de processos
    comp_procs: dict[str, set[str]] = {}
    for p in list(parent.keys()):
        root = find_root(p)
        comp_procs.setdefault(root, set()).add(p)

    # Constrói DataFrame de lançamentos enriquecidos
    group_keys: list[str] = []
    procs_fmt_list: list[str] = []
    sit_ipof_list: list[str] = []
    grupo_fmt_list: list[str] = []

    for idx_i, (_, r) in enumerate(df_at.iterrows()):
        ps = proc_sets_per_row[idx_i]
        it = str(r.get("Item Aba Contratos", "")).strip()
        if ps:
            root = find_root(next(iter(ps)))
            full_ps = sorted(comp_procs[root])
            gkey = "|".join(full_ps)
            procs_fmt = ", ".join(full_ps)
        else:
            gkey = f"SEM_PROC_ITEM_{it}"
            procs_fmt = str(r.get("Processo", "-"))
        group_keys.append(gkey)
        procs_fmt_list.append(procs_fmt)
        sit_ipof_list.append(item_sit_ipof.get(it, "-"))

        g_cod = int(r.get("Grupo_Cod", 0) or 0)
        g_name = item_grupo_nome.get(it, "")
        if g_name:
            grupo_fmt_list.append(g_name)
        elif g_cod == 3:
            grupo_fmt_list.append("Custeio")
        elif g_cod == 4:
            grupo_fmt_list.append("Investimento")
        else:
            grupo_fmt_list.append("Outros")

    df_at["Group_Key"] = group_keys
    df_at["Processos_SEI"] = procs_fmt_list
    df_at["Sit_IPOF_Planilha"] = sit_ipof_list
    df_at["Grupo_Nome"] = grupo_fmt_list
    df_at["DAOF_Resumo"] = df_at["Observação"].map(lambda x: _summarize_daof_obs([str(x)]))

    hoje = pd.Timestamp.now(tz="America/Sao_Paulo").tz_localize(None).normalize()

    # Consolida por Group_Key (processo SEI / conjunto de processos do contrato)
    records: list[dict] = []
    for gkey, grp in df_at.groupby("Group_Key", sort=False):
        val_daof = float(grp["Valor_Indicado_2026"].sum())
        if val_daof <= 0.01:
            continue

        # Processos do grupo para somar Empenho/Liquidado do SIAFIC sem duplicidade
        if gkey.startswith("SEM_PROC_"):
            procs_set: set[str] = set()
        else:
            procs_set = set(gkey.split("|"))

        emp_sap = sum(sap_emp_map.get(p, 0.0) for p in procs_set)
        liq_sap = max(
            sum(sap_liq_map.get(p, 0.0) for p in procs_set),
            sum(lm_liq_map.get(p, 0.0) for p in procs_set),
        )
        saldo = val_daof - emp_sap

        # Status do Empenho
        if emp_sap <= 0.01 and liq_sap <= 0.01:
            status_emp = "🔴 Sem Empenho"
        elif saldo > 0.01:
            status_emp = "🟠 Empenho Parcial"
        else:
            status_emp = "🟢 Empenhado"

        # IPOFs únicos
        ipofs_all: list[str] = []
        for v in grp["IPOF"]:
            for ip in _extract_ipofs(v):
                if ip not in ipofs_all:
                    ipofs_all.append(ip)
        ipofs_str = ", ".join(sorted(ipofs_all)) if ipofs_all else "-"

        # Datas da DAOF e Aging
        datas_validas = grp["Data_Indicacao"].dropna()
        prim_data = datas_validas.min() if not datas_validas.empty else pd.NaT
        ult_data = datas_validas.max() if not datas_validas.empty else pd.NaT

        # Para Sem Empenho (R$ 0), a referência de atraso é a data da primeira DAOF emitida;
        # para Empenho Parcial, é a data da DAOF mais recente (reforço/aditivo ainda não empenhado).
        data_ref = prim_data if status_emp == "🔴 Sem Empenho" else ult_data
        dias_aberto = int((hoje - data_ref.normalize()).days) if pd.notna(data_ref) else None
        if dias_aberto is not None and dias_aberto < 0:
            dias_aberto = 0

        # Campos descritivos consolidados
        contratos = [
            str(v).strip()
            for v in grp["Contrato"].dropna()
            if str(v).strip() not in ("", "-", "nan", "None")
        ]
        contratos_uniq = list(dict.fromkeys(contratos))
        contrato_str = ", ".join(contratos_uniq) if contratos_uniq else "-"

        resumos = [
            str(v).strip()
            for v in grp["Resumo"].dropna()
            if str(v).strip() not in ("", "-", "nan", "None")
        ]
        resumo_str = " / ".join(list(dict.fromkeys(resumos))[:2]) if resumos else "-"

        unidades = [
            str(v).strip()
            for v in grp["Unidade"].dropna()
            if str(v).strip() not in ("", "-", "nan", "None", "Não Vinculada")
        ]
        unidade_str = " / ".join(list(dict.fromkeys(unidades))) if unidades else "Não Vinculada"

        grupos = list(dict.fromkeys([str(v).strip() for v in grp["Grupo_Nome"] if str(v).strip()]))
        grupo_str = " / ".join(grupos) if grupos else "Outros"

        fontes = list(dict.fromkeys([str(v).strip() for v in grp["Fonte_Cod"] if str(v).strip()]))
        fonte_str = ", ".join(fontes) if fontes else "-"
        is_profisco = any("17540111" in f for f in fontes)

        itens = list(dict.fromkeys([str(v).strip() for v in grp["Item Aba Contratos"] if str(v).strip() not in ("", "-")]))
        itens_str = ", ".join(itens) if itens else "-"

        sit_ipofs = list(dict.fromkeys([str(v).strip() for v in grp["Sit_IPOF_Planilha"] if str(v).strip() not in ("", "-")]))
        sit_ipof_str = ", ".join(sit_ipofs) if sit_ipofs else "-"

        daof_obs_str = _summarize_daof_obs(grp["Observação"].tolist())
        empresas = [
            str(v).strip()
            for v in grp["Empresa_Contratada"].dropna()
            if str(v).strip() not in ("", "-", "nan", "None")
        ]
        empresa_str = ", ".join(list(dict.fromkeys(empresas))[:2]) if empresas else "-"

        records.append({
            "Group_Key": gkey,
            "Status": status_emp,
            "IPOFs": ipofs_str,
            "Qtd_IPOFs": len(ipofs_all) if ipofs_all else 1,
            "Qtd_DAOFs": int(len(grp)),
            "DAOF_Observacao": daof_obs_str,
            "Primeira_Data_DAOF": prim_data,
            "Ultima_Data_DAOF": ult_data,
            "Data_Ref_DAOF": data_ref,
            "Dias_Em_Aberto": dias_aberto,
            "Faixa_Aging": _classificar_aging(dias_aberto),
            "Processos_SEI": grp["Processos_SEI"].iloc[0],
            "Itens_Planilha": itens_str,
            "Contrato": contrato_str,
            "Resumo": resumo_str,
            "Empresa": empresa_str,
            "Unidade": unidade_str,
            "Grupo": grupo_str,
            "Fonte": fonte_str,
            "Is_PROFISCO": is_profisco,
            "Sit_IPOF": sit_ipof_str,
            "Valor_DAOF": round(val_daof, 2),
            "Empenhado_SAP": round(emp_sap, 2),
            "Liquidado_SAP": round(liq_sap, 2),
            "Saldo_A_Empenhar": round(max(saldo, 0.0), 2),
            "Pct_Empenhado": round(min(emp_sap / val_daof * 100, 100.0), 1) if val_daof > 0 else 0.0,
        })

    df_cons = pd.DataFrame(records)
    if not df_cons.empty:
        df_cons = df_cons.sort_values(
            by=["Saldo_A_Empenhar", "Valor_DAOF"],
            ascending=[False, False],
        ).reset_index(drop=True)

    return df_cons, df_at, updated_sap, updated_plan


def _fmt_brl(v: float | int | None, prefix: bool = True) -> str:
    if v is None or pd.isna(v):
        return "R$ 0,00" if prefix else "0,00"
    val = float(v)
    sign = "-" if val < -0.004 else ""
    a = abs(val) if abs(val) >= 0.004 else 0.0
    s = f"{a:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {sign}{s}" if prefix else f"{sign}{s}"


def _fmt_pct(v: float | int | None) -> str:
    if v is None or pd.isna(v):
        return "0,0%"
    return f"{float(v):.1f}%".replace(".", ",")


def _fmt_short(v: float | int | None) -> str:
    if v is None or pd.isna(v):
        return "R$ 0"
    val = float(v)
    a = abs(val)
    sign = "-" if val < 0 else ""
    if a >= 1e6:
        s = f"{a / 1e6:,.2f} Mi".replace(",", "X").replace(".", ",").replace("X", ".")
    elif a >= 1e3:
        s = f"{a / 1e3:,.1f} mil".replace(",", "X").replace(".", ",").replace("X", ".")
    else:
        s = f"{a:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {sign}{s}"


def render_daofs_sem_empenho_tab(key_prefix: str = "daof_emp_") -> None:
    """Renderiza a aba '📌 DAOFs sem Empenho' na Visão Analítica 2026."""
    import plotly.express as px
    import streamlit as st
    from common import style

    @st.cache_data(ttl=300, show_spinner="Cruzando DAOFs 2026 com empenhos oficiais do SIAFIC...")
    def _cached_load():
        return load_daofs_vs_empenho_2026(auto_download_if_missing=True)

    df_all, df_det_all, dt_sap, dt_plan = _cached_load()

    if df_all.empty:
        st.warning(
            "Não foi possível carregar os dados de cruzamento DAOF × Empenho (SIAFIC 34365871 / aba Indicações). "
            "Clique em **🔄 Atualizar Painel** na barra lateral para sincronizar."
        )
        return

    dt_sap_str = dt_sap.strftime("%d/%m/%Y às %H:%M") if dt_sap else "N/D"
    dt_plan_str = dt_plan.strftime("%d/%m/%Y às %H:%M") if dt_plan else "N/D"

    st.markdown(
        f"<div style='font-size:0.82rem; color:#475569; margin-bottom:0.8rem;'>"
        f"<strong>Conciliação Oficial 2026:</strong> Aba <code>Indicacoes</code> (DAOFs ativas · {dt_plan_str}) "
        f"× SIAFIC <code>ConsultaEmpenhadoLiquidadoPagoProjeto</code> (ID 34365871 · {dt_sap_str})"
        f"</div>",
        unsafe_allow_html=True,
    )

    # ------------------------------------------------------------------ CONTROLES E FILTROS
    fc1, fc2, fc3, fc4 = st.columns([2.2, 1.4, 1.1, 1.3])
    with fc1:
        modo = st.segmented_control(
            "Modo de visualização",
            options=["🔴 Sem Empenho (R$ 0)", "🟠 Empenho Parcial", "📋 Todos os Pendentes"],
            default="🔴 Sem Empenho (R$ 0)",
            key=f"{key_prefix}modo",
        )
        if not modo:
            modo = "🔴 Sem Empenho (R$ 0)"

    tol_opts = {
        "≥ R$ 500,00 (padrão)": 500.0,
        "≥ R$ 100,00": 100.0,
        "≥ R$ 1.000,00": 1000.0,
        "≥ R$ 0,01 (todos)": 0.01,
    }
    with fc2:
        tol_label = st.selectbox(
            "Tolerância p/ Empenho Parcial",
            options=list(tol_opts.keys()),
            index=0,
            key=f"{key_prefix}tol",
            help="Ignora resíduos/centavos abaixo deste valor na categoria Empenho Parcial. Itens com Empenho = R$ 0 são sempre exibidos.",
        )
        tol_parcial = tol_opts[tol_label]

    # Base de pendentes (respeitando a tolerância no parcial)
    mask_sem_base = df_all["Status"] == "🔴 Sem Empenho"
    mask_par_base = (df_all["Status"] == "🟠 Empenho Parcial") & (df_all["Saldo_A_Empenhar"] >= tol_parcial)
    df_pend_base = df_all[mask_sem_base | mask_par_base].copy()

    unidades_disp = sorted(df_pend_base["Unidade"].dropna().unique().tolist())
    grupos_disp = sorted(df_pend_base["Grupo"].dropna().unique().tolist())

    with fc3:
        sel_grupos = st.multiselect(
            "Grupo de Despesa",
            options=grupos_disp,
            default=[],
            placeholder="Todos...",
            key=f"{key_prefix}grupos",
        )

    with fc4:
        sel_unidades = st.multiselect(
            "Unidade",
            options=unidades_disp,
            default=[],
            placeholder="Todas...",
            key=f"{key_prefix}unidades",
        )

    sb1, sb2 = st.columns([3.5, 1.5])
    with sb1:
        busca = st.text_input(
            "Buscar por IPOF, Processo SEI, Contrato, Resumo ou Nº da DAOF",
            value="",
            placeholder="Ex.: 2026170100078, Comando Volante, 058/2025, DAOF 163...",
            key=f"{key_prefix}busca",
        ).strip()
    with sb2:
        has_profisco = bool(df_pend_base["Is_PROFISCO"].any()) if not df_pend_base.empty else False
        incluir_profisco = st.checkbox(
            "Incluir PROFISCO (17540111)",
            value=False,
            disabled=not has_profisco,
            key=f"{key_prefix}profisco",
            help="Desmarcado por padrão, seguindo o critério da execução 2026.",
        )

    # Aplica filtros comuns (Unidade, Grupo, Busca, PROFISCO) antes de separar os KPIs
    df_filt = df_pend_base.copy()
    if not incluir_profisco and "Is_PROFISCO" in df_filt.columns:
        df_filt = df_filt[~df_filt["Is_PROFISCO"]].copy()
    if sel_unidades:
        df_filt = df_filt[df_filt["Unidade"].isin(sel_unidades)].copy()
    if sel_grupos:
        df_filt = df_filt[df_filt["Grupo"].isin(sel_grupos)].copy()
    if busca:
        b_low = busca.lower()
        search_cols = ["IPOFs", "Processos_SEI", "Contrato", "Resumo", "DAOF_Observacao", "Empresa", "Itens_Planilha"]
        mask_b = pd.Series(False, index=df_filt.index)
        for sc in search_cols:
            if sc in df_filt.columns:
                mask_b |= df_filt[sc].astype(str).str.lower().str.contains(b_low, regex=False, na=False)
        df_filt = df_filt[mask_b].copy()

    df_sem = df_filt[df_filt["Status"] == "🔴 Sem Empenho"].copy()
    df_par = df_filt[df_filt["Status"] == "🟠 Empenho Parcial"].copy()

    if modo == "🔴 Sem Empenho (R$ 0)":
        df_view = df_sem.copy()
    elif modo == "🟠 Empenho Parcial":
        df_view = df_par.copy()
    else:
        df_view = df_filt.copy()

    # ------------------------------------------------------------------ CARDS KPI
    val_sem = float(df_sem["Saldo_A_Empenhar"].sum())
    qtd_sem_grupos = int(len(df_sem))
    qtd_sem_ipofs = int(df_sem["Qtd_IPOFs"].sum()) if not df_sem.empty else 0

    val_par = float(df_par["Saldo_A_Empenhar"].sum())
    qtd_par_grupos = int(len(df_par))
    qtd_par_ipofs = int(df_par["Qtd_IPOFs"].sum()) if not df_par.empty else 0

    val_total_pend = val_sem + val_par
    qtd_total_grupos = qtd_sem_grupos + qtd_par_grupos

    dias_validos = df_view["Dias_Em_Aberto"].dropna() if not df_view.empty else pd.Series(dtype=float)
    max_dias = int(dias_validos.max()) if not dias_validos.empty else 0
    med_dias = int(round(float(dias_validos.mean()))) if not dias_validos.empty else 0

    k1, k2, k3, k4 = st.columns(4)
    card_css = (
        "border-radius:14px; padding:16px 18px; color:#FFFFFF; text-align:left; "
        "min-height:132px; height:100%; display:flex; flex-direction:column; justify-content:space-between;"
    )

    with k1:
        st.html(
            f"""<div class="notranslate" translate="no" style="background: linear-gradient(135deg, #991B1B 0%, #7F1D1D 100%);
                        box-shadow: 0 6px 16px rgba(153,27,27,0.25); border: 1.5px solid rgba(252,165,165,0.4); {card_css}">
              <div>
                <div style="font-size:1.70rem; font-weight:800; line-height:1.1; color:#FFFFFF;">
                  {_fmt_short(val_sem)}
                </div>
                <div style="font-size:0.72rem; text-transform:uppercase; letter-spacing:0.05em; color:#FECACA; margin-top:6px; font-weight:700;">
                  🔴 Sem Empenho (R$ 0)
                </div>
              </div>
              <div style="font-size:0.70rem; color:#FEE2E2; opacity:0.9;">
                {qtd_sem_grupos} processo(s) · {qtd_sem_ipofs} IPOF(s) sem empenho
              </div>
            </div>"""
        )

    with k2:
        st.html(
            f"""<div class="notranslate" translate="no" style="background: linear-gradient(135deg, #B45309 0%, #92400E 100%);
                        box-shadow: 0 6px 16px rgba(180,83,9,0.22); border: 1.5px solid rgba(253,230,138,0.35); {card_css}">
              <div>
                <div style="font-size:1.70rem; font-weight:800; line-height:1.1; color:#FFFFFF;">
                  {_fmt_short(val_par)}
                </div>
                <div style="font-size:0.72rem; text-transform:uppercase; letter-spacing:0.05em; color:#FDE68A; margin-top:6px; font-weight:700;">
                  🟠 Saldo Empenho Parcial
                </div>
              </div>
              <div style="font-size:0.70rem; color:#FEF3C7; opacity:0.9;">
                {qtd_par_grupos} processo(s) · {qtd_par_ipofs} IPOF(s) c/ saldo a empenhar
              </div>
            </div>"""
        )

    with k3:
        st.html(
            f"""<div class="notranslate" translate="no" style="background: linear-gradient(135deg, #065F46 0%, #064E3B 100%);
                        box-shadow: 0 6px 16px rgba(6,95,70,0.24); border: 1.5px solid rgba(110,231,183,0.35); {card_css}">
              <div>
                <div style="font-size:1.70rem; font-weight:800; line-height:1.1; color:#FFFFFF;">
                  {_fmt_short(val_total_pend)}
                </div>
                <div style="font-size:0.72rem; text-transform:uppercase; letter-spacing:0.05em; color:#A7F3D0; margin-top:6px; font-weight:700;">
                  📌 Total Pendente (2026)
                </div>
              </div>
              <div style="font-size:0.70rem; color:#D1FAE5; opacity:0.9;">
                {qtd_total_grupos} grupo(s) consolidados no recorte
              </div>
            </div>"""
        )

    with k4:
        st.html(
            f"""<div class="notranslate" translate="no" style="background: linear-gradient(135deg, #1E3A8A 0%, #1E293B 100%);
                        box-shadow: 0 6px 16px rgba(30,58,138,0.22); border: 1.5px solid rgba(191,219,254,0.3); {card_css}">
              <div>
                <div style="font-size:1.70rem; font-weight:800; line-height:1.1; color:#FFFFFF;">
                  {max_dias} dias
                </div>
                <div style="font-size:0.72rem; text-transform:uppercase; letter-spacing:0.05em; color:#BFDBFE; margin-top:6px; font-weight:700;">
                  ⏱️ Maior Tempo em Aberto
                </div>
              </div>
              <div style="font-size:0.70rem; color:#DBEAFE; opacity:0.9;">
                Média no modo atual: {med_dias} dias desde a DAOF
              </div>
            </div>"""
        )

    st.markdown("<div style='height:14px;'></div>", unsafe_allow_html=True)

    if df_view.empty:
        st.success(f"Nenhuma pendência encontrada para o modo **{modo}** com os filtros selecionados.")
        return

    # ------------------------------------------------------------------ GRÁFICOS
    g1, g2 = st.columns((1.15, 1.0))

    with g1:
        by_uni = (
            df_view.groupby("Unidade", as_index=False)
            .agg(Saldo=("Saldo_A_Empenhar", "sum"), Qtd=("Group_Key", "count"))
            .sort_values("Saldo", ascending=True)
        )
        by_uni["Rotulo"] = by_uni.apply(lambda r: f"{_fmt_short(r['Saldo'])} ({int(r['Qtd'])})", axis=1)
        by_uni["Saldo_BRL"] = by_uni["Saldo"].apply(_fmt_brl)
        bar_color = "#DC2626" if modo == "🔴 Sem Empenho (R$ 0)" else ("#D97706" if modo == "🟠 Empenho Parcial" else "#0A6B56")
        fig_u = px.bar(
            by_uni,
            y="Unidade",
            x="Saldo",
            orientation="h",
            text="Rotulo",
            custom_data=["Saldo_BRL", "Qtd"],
            title=f"Saldo a Empenhar por Unidade — {modo}",
            labels={"Saldo": "Saldo a Empenhar (R$)", "Unidade": ""},
            color_discrete_sequence=[bar_color],
        )
        fig_u.update_traces(
            textposition="outside",
            cliponaxis=False,
            hovertemplate="<b>%{y}</b><br>Saldo a Empenhar: %{customdata[0]}<br>Processos: %{customdata[1]}<extra></extra>",
        )
        fig_u.update_xaxes(range=[0, max(float(by_uni["Saldo"].max()) * 1.32, 1.0)])
        st.plotly_chart(style(fig_u, height=340), width="stretch", key=f"{key_prefix}chart_uni")

    with g2:
        by_age = (
            df_view.groupby("Faixa_Aging", as_index=False)
            .agg(Saldo=("Saldo_A_Empenhar", "sum"), Qtd=("Group_Key", "count"))
        )
        by_age["Ordem"] = by_age["Faixa_Aging"].map(lambda x: FAIXAS_AGING_ORDEM.index(x) if x in FAIXAS_AGING_ORDEM else 99)
        by_age = by_age.sort_values("Ordem")
        by_age["Rotulo"] = by_age.apply(lambda r: f"{_fmt_short(r['Saldo'])} ({int(r['Qtd'])})", axis=1)
        by_age["Saldo_BRL"] = by_age["Saldo"].apply(_fmt_brl)
        aging_colors = {
            "0–15 dias": "#10B981",
            "16–30 dias": "#3B82F6",
            "31–60 dias": "#F59E0B",
            "> 60 dias": "#DC2626",
            "Sem data": "#94A3B8",
        }
        fig_a = px.bar(
            by_age,
            x="Faixa_Aging",
            y="Saldo",
            color="Faixa_Aging",
            color_discrete_map=aging_colors,
            text="Rotulo",
            custom_data=["Saldo_BRL", "Qtd"],
            category_orders={"Faixa_Aging": FAIXAS_AGING_ORDEM},
            title="Tempo em Aberto desde a Emissão da DAOF (Aging)",
            labels={"Saldo": "Saldo a Empenhar (R$)", "Faixa_Aging": "Faixa de Dias"},
        )
        fig_a.update_traces(
            textposition="outside",
            cliponaxis=False,
            hovertemplate="<b>%{x}</b><br>Saldo a Empenhar: %{customdata[0]}<br>Processos: %{customdata[1]}<extra></extra>",
        )
        fig_a.update_yaxes(range=[0, max(float(by_age["Saldo"].max()) * 1.25, 1.0)])
        fig_a.update_layout(showlegend=False)
        st.plotly_chart(style(fig_a, height=340), width="stretch", key=f"{key_prefix}chart_aging")

    # ------------------------------------------------------------------ TABELA CONSOLIDADA
    st.subheader(f"Relação de IPOFs / Processos — {modo} ({len(df_view)})")

    df_export = df_view[[
        "Status",
        "IPOFs",
        "DAOF_Observacao",
        "Data_Ref_DAOF",
        "Dias_Em_Aberto",
        "Processos_SEI",
        "Contrato",
        "Resumo",
        "Unidade",
        "Grupo",
        "Valor_DAOF",
        "Empenhado_SAP",
        "Saldo_A_Empenhar",
        "Pct_Empenhado",
    ]].rename(columns={
        "IPOFs": "IPOF(s)",
        "DAOF_Observacao": "Nº DAOF / Observação",
        "Data_Ref_DAOF": "Data DAOF",
        "Dias_Em_Aberto": "Dias em Aberto",
        "Processos_SEI": "Processo(s) SEI",
        "Valor_DAOF": "Valor DAOF (R$)",
        "Empenhado_SAP": "Empenhado SIAFIC (R$)",
        "Saldo_A_Empenhar": "Saldo a Empenhar (R$)",
        "Pct_Empenhado": "% Empenhado",
    }).copy()

    df_table = df_export.copy()
    df_table["Data DAOF"] = pd.to_datetime(df_table["Data DAOF"], errors="coerce").dt.strftime("%d/%m/%Y").fillna("-")
    df_table["Dias em Aberto"] = df_table["Dias em Aberto"].apply(lambda v: f"{int(v)} d" if pd.notna(v) else "-")
    for col_val in ("Valor DAOF (R$)", "Empenhado SIAFIC (R$)", "Saldo a Empenhar (R$)"):
        df_table[col_val] = df_table[col_val].apply(lambda v: _fmt_brl(v, prefix=False))
    df_table["% Empenhado"] = df_table["% Empenhado"].apply(_fmt_pct)

    st.dataframe(
        df_table,
        hide_index=True,
        width="stretch",
        height=min(560, max(220, 42 * len(df_table) + 52)),
    )

    # ------------------------------------------------------------------ DETALHAMENTO INDIVIDUAL (EXPANDER)
    keys_visiveis = set(df_view["Group_Key"].tolist())
    df_det_vis = df_det_all[df_det_all["Group_Key"].isin(keys_visiveis)].copy()
    if not df_det_vis.empty:
        with st.expander(f"🔎 Ver lançamentos individuais na aba Indicações ({len(df_det_vis)} registros)"):
            cols_det = [
                c for c in (
                    "Item Aba Contratos",
                    "IPOF",
                    "DAOF_Resumo",
                    "Data_Indicacao",
                    "Processo",
                    "Contrato",
                    "Resumo",
                    "Unidade",
                    "Seq",
                    "Valor_Indicado_2026",
                    "Responsável pelo Preenchimento",
                )
                if c in df_det_vis.columns
            ]
            det_disp = df_det_vis[cols_det].sort_values(
                by=["Data_Indicacao", "Valor_Indicado_2026"], ascending=[False, False]
            ).rename(columns={
                "Item Aba Contratos": "Item",
                "DAOF_Resumo": "DAOF / Observação",
                "Data_Indicacao": "Data DAOF",
                "Seq": "Sequencial",
                "Valor_Indicado_2026": "Valor Indicado (R$)",
                "Responsável pelo Preenchimento": "Responsável",
            }).copy()
            if "Data DAOF" in det_disp.columns:
                det_disp["Data DAOF"] = pd.to_datetime(det_disp["Data DAOF"], errors="coerce").dt.strftime("%d/%m/%Y").fillna("-")
            if "Valor Indicado (R$)" in det_disp.columns:
                det_disp["Valor Indicado (R$)"] = det_disp["Valor Indicado (R$)"].apply(lambda v: _fmt_brl(v, prefix=False))
            st.dataframe(
                det_disp,
                hide_index=True,
                width="stretch",
                height=360,
            )

    # ------------------------------------------------------------------ EXPORTAÇÃO CSV + NOTA METODOLÓGICA
    dl_col1, dl_col2 = st.columns([1.4, 3.6])
    with dl_col1:
        st.download_button(
            "⬇️ Baixar CSV (DAOFs sem Empenho)",
            df_table.to_csv(index=False, sep=";").encode("utf-8-sig"),
            "daofs_sem_empenho_2026.csv",
            "text/csv",
            key=f"{key_prefix}btn_csv",
            width="stretch",
        )
    with dl_col2:
        st.caption(
            "ℹ️ **Nota técnica:** O cruzamento com o SIAFIC é feito pela chave **Número do Processo SEI**, reunindo todos os processos "
            "vinculados ao contrato nas abas `Indicacoes` e `Contratos`. Em **Sem Empenho**, o tempo em aberto conta desde a 1ª DAOF emitida; "
            "em **Empenho Parcial**, conta desde a DAOF mais recente (reforço/aditivo pendente de empenho)."
        )

