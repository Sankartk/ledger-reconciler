"""
Streamlit dashboard — Ledger Reconciler monitoring.
Redesigned with Plotly charts, custom KPI cards, and a clean professional theme.
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

DB_PATH = str(Path(__file__).parent.parent / "reconciler.db")

st.set_page_config(
    page_title="Ledger Reconciler",
    page_icon="⚖",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ------------------------------------------------------------------ #
#  Global CSS                                                          #
# ------------------------------------------------------------------ #

st.markdown("""
<style>
/* ---- page background ---- */
[data-testid="stAppViewContainer"] {
    background: #0f1117;
    color: #e2e8f0;
}
[data-testid="stSidebar"] {
    background: #161b27;
    border-right: 1px solid #1e2535;
}

/* ---- KPI cards ---- */
.kpi-card {
    background: #1a2035;
    border: 1px solid #2a3550;
    border-radius: 12px;
    padding: 18px 20px 14px;
    text-align: center;
}
.kpi-label {
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: #64748b;
    margin-bottom: 6px;
}
.kpi-value {
    font-size: 32px;
    font-weight: 800;
    line-height: 1;
    color: #f1f5f9;
}
.kpi-value.green  { color: #34d399; }
.kpi-value.red    { color: #f87171; }
.kpi-value.yellow { color: #fbbf24; }
.kpi-value.blue   { color: #60a5fa; }
.kpi-value.purple { color: #a78bfa; }
.kpi-sub {
    font-size: 11px;
    color: #475569;
    margin-top: 6px;
}

/* ---- section headers ---- */
.section-title {
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: #475569;
    margin: 28px 0 14px;
    padding-bottom: 8px;
    border-bottom: 1px solid #1e2535;
}

/* ---- badge pills ---- */
.badge {
    display: inline-block;
    font-size: 10px;
    font-weight: 700;
    padding: 2px 8px;
    border-radius: 99px;
    letter-spacing: 0.05em;
    text-transform: uppercase;
}
.badge-green  { background: #052e16; color: #34d399; border: 1px solid #065f46; }
.badge-red    { background: #450a0a; color: #f87171; border: 1px solid #991b1b; }
.badge-yellow { background: #422006; color: #fbbf24; border: 1px solid #92400e; }
.badge-blue   { background: #0c1a3a; color: #60a5fa; border: 1px solid #1e3a5f; }
.badge-purple { background: #2e1065; color: #c084fc; border: 1px solid #5b21b6; }
.badge-gray   { background: #1e2535; color: #94a3b8; border: 1px solid #334155; }

/* ---- hide default streamlit chrome ---- */
#MainMenu, footer, header { visibility: hidden; }
.block-container { padding-top: 2rem; }
</style>
""", unsafe_allow_html=True)

# ------------------------------------------------------------------ #
#  Plotly base theme                                                   #
# ------------------------------------------------------------------ #

PLOTLY_LAYOUT = dict(
    paper_bgcolor="#1a2035",
    plot_bgcolor="#1a2035",
    font=dict(family="Inter, sans-serif", color="#94a3b8", size=12),
    margin=dict(l=20, r=20, t=30, b=20),
    xaxis=dict(gridcolor="#1e2535", linecolor="#2a3550", zeroline=False),
    yaxis=dict(gridcolor="#1e2535", linecolor="#2a3550", zeroline=False),
)

# ------------------------------------------------------------------ #
#  Helpers                                                             #
# ------------------------------------------------------------------ #

@st.cache_resource
def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    return pd.read_sql_query(sql, get_conn(), params=params)


CATEGORY_COLORS = {
    "exact":              "#34d399",
    "amount_date":        "#60a5fa",
    "ref_amount":         "#fbbf24",
    "fuzzy_amount":       "#a78bfa",
    "timing":             "#60a5fa",
    "amount_mismatch":    "#fbbf24",
    "missing_internal":   "#f87171",
    "missing_external":   "#fb923c",
    "duplicate_internal": "#a78bfa",
    "duplicate_external": "#c084fc",
    "unresolved":         "#94a3b8",
}

# ------------------------------------------------------------------ #
#  Sidebar                                                             #
# ------------------------------------------------------------------ #

st.sidebar.markdown("""
<div style="padding:8px 0 16px">
  <div style="font-size:18px;font-weight:800;color:#f1f5f9;letter-spacing:-0.02em">
    ⚖ Ledger Reconciler
  </div>
  <div style="font-size:11px;color:#475569;margin-top:2px;font-family:monospace">
    bank recon engine v0.1
  </div>
</div>
""", unsafe_allow_html=True)

accounts_df = query("SELECT DISTINCT account_id FROM transactions ORDER BY 1")
account_options = accounts_df["account_id"].tolist() if not accounts_df.empty else ["no-data"]
account_id = st.sidebar.selectbox("Account", account_options)

today = date.today()
period_start = st.sidebar.date_input("From", today - timedelta(days=30))
period_end   = st.sidebar.date_input("To",   today)

st.sidebar.markdown("<div style='margin-top:24px'></div>", unsafe_allow_html=True)

# Latest runs
runs_df = query(
    "SELECT id, run_date, matched_count, break_count, status FROM reconciliation_runs "
    "WHERE account_id=? ORDER BY id DESC LIMIT 5",
    (account_id,),
)
if not runs_df.empty:
    st.sidebar.markdown(
        "<div style='font-size:11px;font-weight:700;text-transform:uppercase;"
        "letter-spacing:.08em;color:#475569;margin-bottom:8px'>Recent Runs</div>",
        unsafe_allow_html=True,
    )
    for _, r in runs_df.iterrows():
        color = "#34d399" if r["status"] == "completed" else "#f87171"
        st.sidebar.markdown(
            f"<div style='font-size:11px;color:#94a3b8;padding:4px 0;border-bottom:1px solid #1e2535'>"
            f"<span style='color:{color};font-weight:700'>#{int(r['id'])}</span> "
            f"&nbsp;{r['run_date']}&nbsp;&nbsp;"
            f"<span style='color:#34d399'>{int(r['matched_count'] or 0)} matched</span> · "
            f"<span style='color:#f87171'>{int(r['break_count'] or 0)} breaks</span>"
            f"</div>",
            unsafe_allow_html=True,
        )

# ------------------------------------------------------------------ #
#  Page header                                                         #
# ------------------------------------------------------------------ #

st.markdown(f"""
<div style="margin-bottom:24px">
  <div style="font-size:26px;font-weight:800;color:#f1f5f9;letter-spacing:-0.03em">
    {account_id}
    <span style="font-size:14px;font-weight:400;color:#475569;
                 font-family:monospace;margin-left:10px">
      {period_start} → {period_end}
    </span>
  </div>
</div>
""", unsafe_allow_html=True)

# ------------------------------------------------------------------ #
#  KPI data                                                            #
# ------------------------------------------------------------------ #

kpi = query("""
SELECT
    COUNT(*)                                                     AS total_txns,
    SUM(CASE WHEN status='matched'   THEN 1 ELSE 0 END)         AS matched,
    SUM(CASE WHEN status='unmatched' THEN 1 ELSE 0 END)         AS unmatched,
    SUM(CASE WHEN status='duplicate' THEN 1 ELSE 0 END)         AS duplicates,
    SUM(ABS(amount))                                             AS total_volume,
    ROUND(100.0 * SUM(CASE WHEN status='matched' THEN 1 ELSE 0 END)
          / MAX(COUNT(*), 1), 2)                                 AS match_rate_pct
FROM transactions
WHERE account_id = ?
  AND value_date BETWEEN ? AND ?
""", (account_id, str(period_start), str(period_end)))

if kpi.empty or kpi["total_txns"].iloc[0] == 0:
    st.warning("⚠ No transaction data found for this account and period. Run a reconciliation first.")
    st.stop()

row = kpi.iloc[0]
total    = int(row["total_txns"])
matched  = int(row["matched"])
unmatched = int(row["unmatched"])
dupes    = int(row["duplicates"])
rate     = float(row["match_rate_pct"])
volume   = float(row["total_volume"] or 0)

# ------------------------------------------------------------------ #
#  KPI cards                                                           #
# ------------------------------------------------------------------ #

st.markdown('<div class="section-title">Summary</div>', unsafe_allow_html=True)

c1, c2, c3, c4, c5 = st.columns(5)
for col, label, value, cls, sub in [
    (c1, "Total Transactions", f"{total:,}",       "blue",   "both sides"),
    (c2, "Matched",            f"{matched:,}",      "green",  "across 4 passes"),
    (c3, "Open Breaks",        f"{unmatched:,}",    "red",    "need investigation"),
    (c4, "Duplicates",         f"{dupes:,}",        "yellow", "flagged"),
    (c5, "Match Rate",         f"{rate:.1f}%",      "purple", f"${volume:,.0f} total vol"),
]:
    col.markdown(
        f'<div class="kpi-card">'
        f'<div class="kpi-label">{label}</div>'
        f'<div class="kpi-value {cls}">{value}</div>'
        f'<div class="kpi-sub">{sub}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )

# ------------------------------------------------------------------ #
#  Row 2: Match rate trend + Break donut                               #
# ------------------------------------------------------------------ #

st.markdown('<div class="section-title">Trend & Distribution</div>', unsafe_allow_html=True)

left, right = st.columns([3, 2])

with left:
    daily_df = query("""
    SELECT
        value_date,
        COUNT(*)                                                    AS total,
        SUM(CASE WHEN status='matched' THEN 1 ELSE 0 END)          AS matched,
        ROUND(100.0 * SUM(CASE WHEN status='matched' THEN 1 ELSE 0 END)
              / MAX(COUNT(*), 1), 2)                                AS match_rate
    FROM transactions
    WHERE account_id = ?
      AND value_date BETWEEN ? AND ?
    GROUP BY value_date ORDER BY value_date
    """, (account_id, str(period_start), str(period_end)))

    if not daily_df.empty:
        daily_df["value_date"] = pd.to_datetime(daily_df["value_date"])
        fig = go.Figure()
        fig.add_trace(go.Scatter(
            x=daily_df["value_date"], y=daily_df["match_rate"],
            mode="lines", name="Match Rate %",
            line=dict(color="#60a5fa", width=2.5),
            fill="tozeroy", fillcolor="rgba(96,165,250,0.10)",
            hovertemplate="<b>%{x|%b %d}</b><br>Match rate: %{y:.1f}%<extra></extra>",
        ))
        fig.add_hline(y=95, line_dash="dot", line_color="#34d399",
                      annotation_text="95% target", annotation_font_color="#34d399",
                      annotation_position="bottom right")
        fig.update_layout(
            paper_bgcolor=PLOTLY_LAYOUT["paper_bgcolor"],
            plot_bgcolor=PLOTLY_LAYOUT["plot_bgcolor"],
            font=PLOTLY_LAYOUT["font"],
            margin=PLOTLY_LAYOUT["margin"],
            title=dict(text="Daily Match Rate", font=dict(color="#94a3b8", size=13)),
            yaxis=dict(**PLOTLY_LAYOUT["yaxis"], range=[0, 105],
                       ticksuffix="%", tickfont=dict(size=11)),
            xaxis=dict(**PLOTLY_LAYOUT["xaxis"], tickformat="%b %d",
                       tickfont=dict(size=11)),
            showlegend=False, height=300,
        )
        st.plotly_chart(fig, use_container_width=True)

with right:
    cat_df = query("""
    SELECT category, COUNT(*) AS cnt, ROUND(SUM(ABS(amount)),2) AS total_amt
    FROM breaks
    WHERE account_id = ? AND resolved = 0
      AND value_date BETWEEN ? AND ?
    GROUP BY category ORDER BY cnt DESC
    """, (account_id, str(period_start), str(period_end)))

    if not cat_df.empty:
        colors = [CATEGORY_COLORS.get(c, "#64748b") for c in cat_df["category"]]
        fig2 = go.Figure(go.Pie(
            labels=cat_df["category"], values=cat_df["cnt"],
            hole=0.55,
            marker=dict(colors=colors, line=dict(color="#0f1117", width=2)),
            textinfo="percent", textfont=dict(color="#f1f5f9", size=11),
            hovertemplate="<b>%{label}</b><br>Count: %{value}<br>%{percent}<extra></extra>",
        ))
        fig2.add_annotation(
            text=f"<b>{int(cat_df['cnt'].sum())}</b><br><span style='font-size:10px'>breaks</span>",
            x=0.5, y=0.5, showarrow=False,
            font=dict(color="#f1f5f9", size=16),
        )
        fig2.update_layout(
            paper_bgcolor=PLOTLY_LAYOUT["paper_bgcolor"],
            plot_bgcolor=PLOTLY_LAYOUT["plot_bgcolor"],
            font=PLOTLY_LAYOUT["font"],
            margin=PLOTLY_LAYOUT["margin"],
            title=dict(text="Break Categories", font=dict(color="#94a3b8", size=13)),
            showlegend=True,
            legend=dict(font=dict(color="#94a3b8", size=10),
                        bgcolor="rgba(0,0,0,0)", x=1.0, y=0.5),
            height=300,
        )
        st.plotly_chart(fig2, use_container_width=True)
    else:
        st.success("✅ No open breaks in this period.")

# ------------------------------------------------------------------ #
#  Row 3: Match method bars + Aging heatmap                            #
# ------------------------------------------------------------------ #

st.markdown('<div class="section-title">Match Methods & Aging</div>', unsafe_allow_html=True)

ml, mr = st.columns(2)

with ml:
    method_df = query("""
    SELECT
        rm.match_method,
        COUNT(*)                        AS matches,
        ROUND(AVG(ABS(rm.amount_delta)),4) AS avg_delta,
        ROUND(AVG(rm.date_delta_days),2)   AS avg_days
    FROM reconciliation_matches rm
    JOIN transactions t ON t.id = rm.internal_txn_id
    WHERE t.account_id = ?
      AND t.value_date BETWEEN ? AND ?
    GROUP BY rm.match_method ORDER BY matches DESC
    """, (account_id, str(period_start), str(period_end)))

    if not method_df.empty:
        colors_m = [CATEGORY_COLORS.get(m, "#64748b") for m in method_df["match_method"]]
        fig3 = go.Figure(go.Bar(
            x=method_df["match_method"], y=method_df["matches"],
            marker=dict(color=colors_m, line=dict(color="#0f1117", width=1)),
            text=method_df["matches"], textposition="outside",
            textfont=dict(color="#f1f5f9", size=12),
            hovertemplate="<b>%{x}</b><br>%{y} matches<br>Avg Δamt: %{customdata[0]}<br>Avg Δdays: %{customdata[1]}<extra></extra>",
            customdata=list(zip(method_df["avg_delta"].round(4), method_df["avg_days"].round(2))),
        ))
        fig3.update_layout(
            paper_bgcolor=PLOTLY_LAYOUT["paper_bgcolor"],
            plot_bgcolor=PLOTLY_LAYOUT["plot_bgcolor"],
            font=PLOTLY_LAYOUT["font"],
            margin=PLOTLY_LAYOUT["margin"],
            title=dict(text="Match Method Breakdown", font=dict(color="#94a3b8", size=13)),
            xaxis=dict(**PLOTLY_LAYOUT["xaxis"]),
            yaxis=dict(**PLOTLY_LAYOUT["yaxis"], title="Matches"),
            height=300,
        )
        st.plotly_chart(fig3, use_container_width=True)

with mr:
    aging_df = query("""
    SELECT
        category,
        SUM(CASE WHEN aging_days = 0             THEN 1 ELSE 0 END) AS "Same day",
        SUM(CASE WHEN aging_days BETWEEN 1 AND 3 THEN 1 ELSE 0 END) AS "1–3 days",
        SUM(CASE WHEN aging_days BETWEEN 4 AND 7 THEN 1 ELSE 0 END) AS "4–7 days",
        SUM(CASE WHEN aging_days > 7             THEN 1 ELSE 0 END) AS ">7 days"
    FROM breaks
    WHERE account_id = ? AND resolved = 0
    GROUP BY category
    """, (account_id,))

    if not aging_df.empty:
        buckets = ["Same day", "1–3 days", "4–7 days", ">7 days"]
        bucket_colors = ["#34d399", "#60a5fa", "#fbbf24", "#f87171"]
        fig4 = go.Figure()
        for bucket, color in zip(buckets, bucket_colors):
            fig4.add_trace(go.Bar(
                name=bucket,
                x=aging_df["category"],
                y=aging_df[bucket],
                marker_color=color,
                hovertemplate=f"<b>%{{x}}</b><br>{bucket}: %{{y}}<extra></extra>",
            ))
        fig4.update_layout(
            paper_bgcolor=PLOTLY_LAYOUT["paper_bgcolor"],
            plot_bgcolor=PLOTLY_LAYOUT["plot_bgcolor"],
            font=PLOTLY_LAYOUT["font"],
            margin=PLOTLY_LAYOUT["margin"],
            xaxis=dict(**PLOTLY_LAYOUT["xaxis"]),
            yaxis=dict(**PLOTLY_LAYOUT["yaxis"]),
            title=dict(text="Break Aging by Category", font=dict(color="#94a3b8", size=13)),
            barmode="stack",
            legend=dict(font=dict(color="#94a3b8", size=10),
                        bgcolor="rgba(0,0,0,0)", orientation="h", y=-0.2),
            height=300,
        )
        st.plotly_chart(fig4, use_container_width=True)

# ------------------------------------------------------------------ #
#  Open breaks table                                                   #
# ------------------------------------------------------------------ #

st.markdown('<div class="section-title">Open Breaks — Drill Down</div>', unsafe_allow_html=True)

fc1, fc2 = st.columns([3, 1])
with fc1:
    cat_filter = st.multiselect(
        "Filter by category",
        options=["timing", "amount_mismatch", "missing_internal", "missing_external",
                 "duplicate_internal", "duplicate_external", "unresolved"],
        default=[],
    )
with fc2:
    aging_filter = st.selectbox("Min aging (days)", [0, 1, 3, 7, 14], index=0)

breaks_q = """
SELECT
    b.reference, b.side, b.value_date, b.currency,
    ROUND(b.amount, 2) AS amount,
    b.category, b.aging_days, b.notes
FROM breaks b
WHERE b.account_id = ?
  AND b.resolved = 0
  AND b.value_date BETWEEN ? AND ?
  AND b.aging_days >= ?
"""
params: list = [account_id, str(period_start), str(period_end), aging_filter]

if cat_filter:
    placeholders = ",".join("?" * len(cat_filter))
    breaks_q += f" AND b.category IN ({placeholders})"
    params.extend(cat_filter)

breaks_q += " ORDER BY b.aging_days DESC, ABS(b.amount) DESC LIMIT 500"

breaks_df = query(breaks_q, tuple(params))

if not breaks_df.empty:
    # Color-code category and aging
    def _style_row(row: pd.Series) -> list[str]:  # type: ignore[type-arg]
        styles = [""] * len(row)
        try:
            age = int(row["aging_days"])
            age_style = (
                "background-color:#450a0a;color:#fca5a5" if age > 7
                else "background-color:#422006;color:#fcd34d" if age > 3
                else ""
            )
            idx = list(row.index).index("aging_days")
            styles[idx] = age_style
        except (ValueError, KeyError):
            pass
        return styles

    def _cat_color(val: str) -> str:
        colors_map = {
            "timing":             "color:#60a5fa",
            "amount_mismatch":    "color:#fbbf24",
            "missing_external":   "color:#fb923c",
            "missing_internal":   "color:#f87171",
            "duplicate_internal": "color:#a78bfa",
            "duplicate_external": "color:#c084fc",
            "unresolved":         "color:#94a3b8",
        }
        return colors_map.get(val, "")

    styled = (
        breaks_df.style
        .apply(_style_row, axis=1)
        .map(_cat_color, subset=["category"])
        .format({"amount": "{:,.2f}"})
        .set_properties(**{"background-color": "#1a2035", "color": "#e2e8f0",
                           "border-color": "#2a3550"})
        .set_table_styles([
            {"selector": "th", "props": [
                ("background-color", "#0f1117"),
                ("color", "#64748b"),
                ("font-size", "11px"),
                ("text-transform", "uppercase"),
                ("letter-spacing", "0.06em"),
                ("border-bottom", "1px solid #2a3550"),
            ]},
        ])
    )
    st.dataframe(styled, width="stretch", hide_index=True)
    st.caption(f"{len(breaks_df)} breaks shown · sorted by aging ↓")
else:
    st.success("✅ No open breaks matching the current filters.")
