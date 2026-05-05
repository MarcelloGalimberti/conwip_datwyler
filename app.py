import io
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="WIP Monitor – Datwyler",
    layout="wide",
)

LABEL_MAP = {
    "numero_bobine_pistoni": "Pistoni",
    "numero_bobine_para": "Para",
    "numero_prime_fasi": "Prime fasi",
}
TIPO_COLS = list(LABEL_MAP.keys())
DW_RED  = "#D01010"   # Datwyler rosso
DW_CYAN = "#0090B0"   # Datwyler cyan
DW_DARK = "#3D3D3D"   # grigio scuro neutro

COLORS = {
    "Pistoni":    DW_RED,
    "Para":       DW_CYAN,
    "Prime fasi": DW_DARK,
}
DEFAULT_FILE  = Path(__file__).parent / "data_raw" / "db_numero.xlsx"
SITM_DEFAULT  = Path(__file__).parent / "data_raw" / "SITM 2026.xlsx"
LOGO          = Path(__file__).parent / "datwyler.png"

# ---------------------------------------------------------------------------
# Data loading & processing
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner="Caricamento dati…")
def load_raw(file_bytes: bytes) -> tuple[pd.DataFrame, pd.DataFrame]:
    buf = io.BytesIO(file_bytes)
    df_num = pd.read_excel(buf, sheet_name="numero", parse_dates=["Data"])
    buf.seek(0)
    df_attr = pd.read_excel(buf, sheet_name="attributi")
    df_num = df_num.sort_values("Data").reset_index(drop=True)
    return df_num, df_attr


def build_long(df_num: pd.DataFrame, df_attr: pd.DataFrame) -> pd.DataFrame:
    df = df_num.melt(id_vars="Data", value_vars=TIPO_COLS, var_name="tipo", value_name="numero")
    df["Tipologia"] = df["tipo"].map(LABEL_MAP)
    attr = df_attr.set_index("tipo")
    df["costo_per_kg"] = df["tipo"].map(attr["costo"])
    df["peso_unit"] = df["tipo"].map(attr["peso"])       # kg/bobina
    df["peso_kg"] = df["numero"] * df["peso_unit"]       # kg totali
    df["valore"] = df["peso_kg"] * df["costo_per_kg"]
    return df


@st.cache_data(show_spinner="Caricamento SITM…")
def load_sitm(file_bytes: bytes) -> pd.DataFrame:
    buf = io.BytesIO(file_bytes)
    df = pd.read_excel(buf, sheet_name="DB Dati", header=5, usecols="A,I,O,Z")
    df.columns = ["data", "stp_actual", "kg_actual", "stp_target"]
    df["data"] = pd.to_datetime(df["data"], errors="coerce")
    df = df[df["data"].notna() & df["stp_actual"].notna() & (df["stp_actual"] > 0)].copy()
    return df.sort_values("data").reset_index(drop=True)


def compute_sitm(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    valid = df[df["kg_actual"].notna() & df["stp_actual"].notna()]
    avg_kg_per_stp = valid["kg_actual"].sum() / valid["stp_actual"].sum()
    df["target_kg"]  = df["stp_target"] * avg_kg_per_stp
    df["stp_delta"]  = df["stp_actual"] - df["stp_target"]   # + over, − under
    df["kg_delta"]   = df["kg_actual"]  - df["target_kg"]
    return df


def compute_ma(df_long: pd.DataFrame) -> pd.DataFrame:
    """Compute daily totals and MA5/MA10 for each metric from filtered long-format data."""
    totals = (
        df_long.groupby("Data")[["numero", "peso_kg", "valore"]]
        .sum()
        .reset_index()
        .sort_values("Data")
    )
    for col in ["numero", "peso_kg", "valore"]:
        totals[f"MA5_{col}"] = totals[col].rolling(5, min_periods=1).mean()
        totals[f"MA10_{col}"] = totals[col].rolling(10, min_periods=1).mean()
    return totals


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
with st.sidebar:
    st.header("Impostazioni")

    uploaded = st.file_uploader("Carica file Excel", type=["xlsx", "xls"])
    if uploaded:
        file_bytes = uploaded.read()
    elif DEFAULT_FILE.exists():
        file_bytes = DEFAULT_FILE.read_bytes()
    else:
        st.warning("Carica il file WIP (db_numero.xlsx) per avviare l'app.")
        st.stop()

    df_num_all, df_attr = load_raw(file_bytes)

    min_d = df_num_all["Data"].min().date()
    max_d = df_num_all["Data"].max().date()

    date_range = st.date_input(
        "Periodo",
        value=(min_d, max_d),
        min_value=min_d,
        max_value=max_d,
    )

    all_labels = list(LABEL_MAP.values())
    selected_types = st.multiselect("Tipologie", all_labels, default=all_labels)

    st.divider()
    st.subheader("Produzione Stamperia")
    uploaded_sitm = st.file_uploader(
        "File SITM (xlsx)", type=["xlsx", "xls"], key="sitm"
    )

# ---------------------------------------------------------------------------
# Filter
# ---------------------------------------------------------------------------
if len(date_range) == 2:
    d0, d1 = date_range
    mask = (df_num_all["Data"].dt.date >= d0) & (df_num_all["Data"].dt.date <= d1)
    df_num = df_num_all[mask].copy()
else:
    df_num = df_num_all.copy()

df_long = build_long(df_num, df_attr)
df_long = df_long[df_long["Tipologia"].isin(selected_types)]

df_ma = compute_ma(df_long)

# WIP giornaliero aggregato (usato anche nella sezione SITM)
df_wip_daily = (
    df_long.groupby("Data")[["peso_kg"]]
    .sum()
    .reset_index()
    .rename(columns={"Data": "data"})
    .sort_values("data")
    .reset_index(drop=True)
)
df_wip_daily["wip_delta"]      = df_wip_daily["peso_kg"].diff()
df_wip_daily["wip_delta_next"] = df_wip_daily["wip_delta"].shift(-1)

# Caricamento SITM
_sitm_bytes = (uploaded_sitm.read() if uploaded_sitm
               else SITM_DEFAULT.read_bytes() if SITM_DEFAULT.exists()
               else None)
df_sitm = compute_sitm(load_sitm(_sitm_bytes)) if _sitm_bytes else None

# ---------------------------------------------------------------------------
# Header & KPI cards
# ---------------------------------------------------------------------------
title_col, logo_col = st.columns([7, 1])
with title_col:
    st.title("Monitor WIP – Mixer | Stamperia")
with logo_col:
    if LOGO.exists():
        st.image(str(LOGO), width=300)

last_date = df_num["Data"].max()
prev_dates = df_num[df_num["Data"] < last_date]["Data"]
prev_date = prev_dates.max() if not prev_dates.empty else last_date

latest = df_long[df_long["Data"] == last_date]
prev = df_long[df_long["Data"] == prev_date]

tot_bob = int(latest["numero"].sum())
tot_peso = latest["peso_kg"].sum()
tot_val = latest["valore"].sum()
d_bob = int(latest["numero"].sum() - prev["numero"].sum())
d_peso = latest["peso_kg"].sum() - prev["peso_kg"].sum()
d_val = latest["valore"].sum() - prev["valore"].sum()

st.caption(
    f"Aggiornato al **{last_date.strftime('%d/%m/%Y')}** "
    f"— delta rispetto al {prev_date.strftime('%d/%m/%Y')}"
)

c1, c2, c3 = st.columns(3)
c1.metric("Bobine in WIP", f"{tot_bob:,}", f"{d_bob:+,}")
c2.metric("Peso WIP", f"{tot_peso:,.0f} kg", f"{d_peso:+,.0f} kg")
c3.metric("Valore WIP", f"€ {tot_val:,.0f}", f"€ {d_val:+,.0f}")

st.divider()

# ---------------------------------------------------------------------------
# Helper: crossover detection and MA overlays
# ---------------------------------------------------------------------------
def find_crossovers(df_ma: pd.DataFrame, metric: str):
    diff = df_ma[f"MA5_{metric}"] - df_ma[f"MA10_{metric}"]
    sign = np.sign(diff)
    prev = sign.shift(1).fillna(0)
    up   = df_ma[(sign > 0) & (prev <= 0)]   # MA5 incrocia sopra MA10
    down = df_ma[(sign < 0) & (prev >= 0)]   # MA5 incrocia sotto MA10
    return up, down


def add_ma_traces(fig: go.Figure, df_ma: pd.DataFrame, metric: str) -> go.Figure:
    fig.add_trace(
        go.Scatter(
            x=df_ma["Data"],
            y=df_ma[f"MA5_{metric}"],
            mode="lines",
            name="MA 5gg",
            line=dict(color="#888888", dash="dash", width=1.5),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=df_ma["Data"],
            y=df_ma[f"MA10_{metric}"],
            mode="lines",
            name="MA 10gg",
            line=dict(color="#444444", dash="dot", width=1.5),
        )
    )

    up, down = find_crossovers(df_ma, metric)
    y_col = f"MA5_{metric}"

    if not up.empty:
        fig.add_trace(go.Scatter(
            x=up["Data"],
            y=up[y_col],
            mode="markers",
            name="Incrocio rialzo",
            marker=dict(
                symbol="arrow-up",
                size=14,
                color=DW_CYAN,
                line=dict(color="white", width=1),
            ),
            hovertemplate="%{x|%d/%m/%Y}<br>MA5 incrocia sopra MA10<extra></extra>",
        ))

    if not down.empty:
        fig.add_trace(go.Scatter(
            x=down["Data"],
            y=down[y_col],
            mode="markers",
            name="Incrocio ribasso",
            marker=dict(
                symbol="arrow-down",
                size=14,
                color=DW_RED,
                line=dict(color="white", width=1),
            ),
            hovertemplate="%{x|%d/%m/%Y}<br>MA5 incrocia sotto MA10<extra></extra>",
        ))

    return fig


def show_stats(series: pd.Series, fmt: str = ",.0f",
               prefix: str = "", suffix: str = "",
               compact: bool = False) -> None:
    s = series.dropna()
    labels = ["Media", "Mediana", "Dev. std", "Min", "Max"]
    values = [s.mean(), s.median(), s.std(), s.min(), s.max()]
    if compact:
        row = {lbl: f"{prefix}{val:{fmt}}{suffix}" for lbl, val in zip(labels, values)}
        st.dataframe(pd.DataFrame([row]), hide_index=True, use_container_width=True)
    else:
        for col, (lbl, val) in zip(st.columns(5), zip(labels, values)):
            col.metric(lbl, f"{prefix}{val:{fmt}}{suffix}")


def area_figure(
    df_sorted: pd.DataFrame,
    y_col: str,
    title: str,
    y_label: str,
    tick_fmt: str = "",
    df_ma: pd.DataFrame | None = None,
) -> go.Figure:
    fig = go.Figure()

    for tipo in selected_types:
        sub = df_sorted[df_sorted["Tipologia"] == tipo]
        fig.add_trace(
            go.Scatter(
                x=sub["Data"],
                y=sub[y_col],
                name=tipo,
                stackgroup="one",
                mode="lines",
                line=dict(width=0.5, color=COLORS[tipo]),
                fillcolor=COLORS[tipo],
                hovertemplate=f"<b>{tipo}</b><br>%{{x|%d/%m/%Y}}<br>{y_label}: %{{y:,.1f}}<extra></extra>",
            )
        )

    if df_ma is not None:
        fig = add_ma_traces(fig, df_ma, y_col)

    fig.update_layout(
        title=title,
        xaxis_title="",
        yaxis_title=y_label,
        yaxis_tickformat=tick_fmt,
        legend_title_text="Tipologia",
        hovermode="x unified",
        margin=dict(t=50, b=20),
    )
    return fig


df_sorted = df_long.sort_values(["Data", "Tipologia"])

# ---------------------------------------------------------------------------
# Chart 1: Numero bobine
# ---------------------------------------------------------------------------
fig1 = area_figure(
    df_sorted,
    y_col="numero",
    title="Andamento numero bobine WIP",
    y_label="N° bobine",
    df_ma=df_ma,
)
st.plotly_chart(fig1, use_container_width=True)
show_stats(df_ma["numero"])

# ---------------------------------------------------------------------------
# Chart 2 & 3: Peso e Valore (affiancati)
# ---------------------------------------------------------------------------
col_a, col_b = st.columns(2)

with col_a:
    fig2 = area_figure(
        df_sorted,
        y_col="peso_kg",
        title="Peso WIP (kg)",
        y_label="Peso (kg)",
        tick_fmt=",.0f",
        df_ma=df_ma,
    )
    st.plotly_chart(fig2, use_container_width=True)
    show_stats(df_ma["peso_kg"], suffix=" kg", compact=True)

with col_b:
    fig3 = area_figure(
        df_sorted,
        y_col="valore",
        title="Valore WIP (€)",
        y_label="Valore (€)",
        tick_fmt=",.0f",
        df_ma=df_ma,
    )
    st.plotly_chart(fig3, use_container_width=True)
    show_stats(df_ma["valore"], prefix="€ ", compact=True)

# ---------------------------------------------------------------------------
# Chart 4: Delta giornaliero
# ---------------------------------------------------------------------------
fig4 = go.Figure()

for tipo_col in TIPO_COLS:
    label = LABEL_MAP[tipo_col]
    if label not in selected_types:
        continue
    delta = df_num[tipo_col].diff()
    fig4.add_trace(
        go.Bar(
            x=df_num["Data"],
            y=delta,
            name=label,
            marker_color=COLORS[label],
            hovertemplate=f"<b>{label}</b><br>%{{x|%d/%m/%Y}}<br>Δ: %{{y:+,.0f}}<extra></extra>",
        )
    )

fig4.add_hline(y=0, line_dash="dash", line_color="gray", line_width=1)
fig4.update_layout(
    title="Delta giornaliero WIP (variazione rispetto al giorno precedente)",
    barmode="relative",
    xaxis_title="",
    yaxis_title="Δ N° bobine",
    legend_title_text="Tipologia",
    hovermode="x unified",
    margin=dict(t=50, b=20),
)
st.plotly_chart(fig4, use_container_width=True)

# ---------------------------------------------------------------------------
# Data table
# ---------------------------------------------------------------------------
with st.expander("Dati grezzi"):
    df_table = df_num[["Data"] + TIPO_COLS].copy()
    df_table = df_table.rename(columns=LABEL_MAP)
    df_table["Data"] = df_table["Data"].dt.strftime("%d/%m/%Y")
    st.dataframe(df_table.iloc[::-1], use_container_width=True, hide_index=True)

# ---------------------------------------------------------------------------
# Sezione Produzione Stamperia (solo se SITM caricato)
# ---------------------------------------------------------------------------
if df_sitm is not None:
    st.divider()

    # --- Card: copertura WIP ---
    _last_wip_kg  = df_ma["peso_kg"].iloc[-1]
    _avg_5d_kg    = df_sitm.sort_values("data")["kg_actual"].tail(5).mean()
    _coverage     = _last_wip_kg / _avg_5d_kg if _avg_5d_kg > 0 else float("nan")
    st.metric(
        "Copertura WIP stimata",
        f"{_coverage:.1f} giorni",
        help="WIP attuale (kg) / media consumo giornaliero stamperia ultimi 5 giorni di produzione",
    )

    st.subheader("Produzione Stamperia")

    # --- Chart A: actual vs target stampings ---
    fig_a = go.Figure()
    fig_a.add_trace(go.Bar(
        x=df_sitm["data"], y=df_sitm["stp_actual"],
        name="Actual",
        marker_color=DW_CYAN,
        hovertemplate="%{x|%d/%m/%Y}<br>Actual: %{y:,.0f}<extra></extra>",
    ))
    tgt = df_sitm.dropna(subset=["stp_target"])
    fig_a.add_trace(go.Scatter(
        x=tgt["data"], y=tgt["stp_target"],
        name="Target",
        mode="lines+markers",
        line=dict(color=DW_RED, dash="dash", width=2),
        marker=dict(size=5),
        hovertemplate="%{x|%d/%m/%Y}<br>Target: %{y:,.0f}<extra></extra>",
    ))
    fig_a.update_layout(
        title="Stampate giornaliere: actual vs target",
        xaxis_title="", yaxis_title="N° stampate",
        hovermode="x unified", margin=dict(t=50, b=20),
        legend_title_text="",
    )
    st.plotly_chart(fig_a, use_container_width=True)
    show_stats(df_sitm["stp_actual"])

    # --- Chart B: deviation from plan ---
    dev = df_sitm.dropna(subset=["stp_delta"])
    fig_b = go.Figure(go.Bar(
        x=dev["data"],
        y=dev["stp_delta"],
        marker_color=np.where(dev["stp_delta"] >= 0, DW_CYAN, DW_RED),
        hovertemplate="%{x|%d/%m/%Y}<br>Scarto: %{y:+,.0f}<extra></extra>",
        name="Scarto",
    ))
    fig_b.add_hline(y=0, line_dash="dot", line_color="gray", line_width=1)
    fig_b.update_layout(
        title="Scarto dal piano (actual − target stampate)",
        xaxis_title="", yaxis_title="Δ stampate",
        hovermode="x unified", margin=dict(t=50, b=20),
        showlegend=False,
    )
    st.plotly_chart(fig_b, use_container_width=True)

    # --- Chart C: dual-axis WIP kg vs consumo stamperia ---
    fig_c = make_subplots(specs=[[{"secondary_y": True}]])

    fig_c.add_trace(go.Scatter(
        x=df_wip_daily["data"], y=df_wip_daily["peso_kg"],
        name="WIP (kg)",
        fill="tozeroy",
        line=dict(color=DW_DARK, width=1),
        fillcolor="rgba(61,61,61,0.25)",
        hovertemplate="%{x|%d/%m/%Y}<br>WIP: %{y:,.0f} kg<extra></extra>",
    ), secondary_y=False)

    fig_c.add_trace(go.Bar(
        x=df_sitm["data"], y=df_sitm["kg_actual"],
        name="Consumo (kg)",
        marker_color=DW_CYAN, opacity=0.75,
        hovertemplate="%{x|%d/%m/%Y}<br>Consumo: %{y:,.0f} kg<extra></extra>",
    ), secondary_y=True)

    tgt_kg = df_sitm.dropna(subset=["target_kg"])
    fig_c.add_trace(go.Scatter(
        x=tgt_kg["data"], y=tgt_kg["target_kg"],
        name="Target consumo",
        mode="lines",
        line=dict(color=DW_RED, dash="dash", width=1.5),
        hovertemplate="%{x|%d/%m/%Y}<br>Target: %{y:,.0f} kg<extra></extra>",
    ), secondary_y=True)

    fig_c.update_layout(
        title="WIP vs consumo giornaliero stamperia",
        hovermode="x unified", margin=dict(t=50, b=20),
        legend_title_text="",
        barmode="overlay",
    )
    fig_c.update_yaxes(title_text="WIP (kg)", secondary_y=False)
    fig_c.update_yaxes(title_text="Consumo stamperia (kg)", secondary_y=True)
    st.plotly_chart(fig_c, use_container_width=True)

    # --- Chart D: scatter scarto vs ΔWIP giorno dopo ---
    scatter_data = (
        df_sitm.dropna(subset=["stp_delta"])
        .merge(df_wip_daily[["data", "wip_delta_next"]], on="data", how="inner")
        .dropna(subset=["wip_delta_next"])
    )

    if not scatter_data.empty:
        s_colors = np.where(scatter_data["stp_delta"] >= 0, DW_CYAN, DW_RED)
        fig_d = go.Figure()
        fig_d.add_trace(go.Scatter(
            x=scatter_data["stp_delta"],
            y=scatter_data["wip_delta_next"],
            mode="markers",
            name="Giorni",
            marker=dict(color=s_colors, size=9, line=dict(color="white", width=0.5)),
            customdata=scatter_data["data"].dt.strftime("%d/%m/%Y"),
            hovertemplate=(
                "<b>%{customdata}</b><br>"
                "Δ stampate: %{x:+,.0f}<br>"
                "ΔWIP giorno dopo: %{y:+,.0f} kg<extra></extra>"
            ),
        ))

        if len(scatter_data) >= 3:
            m, b = np.polyfit(scatter_data["stp_delta"], scatter_data["wip_delta_next"], 1)
            x_fit = np.linspace(scatter_data["stp_delta"].min(),
                                scatter_data["stp_delta"].max(), 60)
            fig_d.add_trace(go.Scatter(
                x=x_fit, y=m * x_fit + b,
                mode="lines",
                name=f"Trend lineare (m={m:.1f} kg/stp)",
                line=dict(color=DW_DARK, dash="dash", width=1.5),
            ))

        fig_d.add_vline(x=0, line_dash="dot", line_color="gray", line_width=1)
        fig_d.add_hline(y=0, line_dash="dot", line_color="gray", line_width=1)
        fig_d.update_layout(
            title="Correlazione: scarto dal piano → ΔWIP giorno successivo",
            xaxis_title="Δ stampate (actual − target)",
            yaxis_title="ΔWIP giorno successivo (kg)",
            hovermode="closest", margin=dict(t=50, b=20),
        )
        st.plotly_chart(fig_d, use_container_width=True)
