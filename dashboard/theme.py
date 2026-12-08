"""StreamFlow look and feel: a light, ocean-themed system.

One colour theme per tab (Overview = deep-sea blue, Actions = crystal teal, Finance = moss, Analysis = twilight
indigo). Chart colours come from one validated categorical set (scripts/check_palette.py), so every chart reads
the same way: identity is never colour alone (legends, titles, arrows next to deltas).
"""
import html

import altair as alt
import pandas as pd
import streamlit as st

# ---- palette ------------------------------------------------------------------------------------------------
# Fixed categorical order, validated (lightness band, chroma, colour-blind separation of adjacent slots, contrast
# on white). Multi-series charts use only pairs validated on their own: blue+coral, blue+sand, blue+moss,
# coral+teal, indigo+coral, indigo+teal, indigo+sand, indigo+moss, teal+sand. Never combine blue+indigo, blue+teal,
# coral+sand, moss+coral, moss+teal or moss+sand in one chart. Do not re-order.
BLUE, CORAL, TEAL, SAND, INDIGO, MOSS = "#1a66b0", "#e2705a", "#0e93a6", "#b87a0f", "#6a4fc2", "#4f8a3c"
SERIES = [BLUE, CORAL, TEAL, SAND, INDIGO, MOSS]
INK, MUTED, FAINT, GRID, SURFACE, PAGE = "#10324a", "#5b7083", "#8aa0b1", "#e3edf3", "#ffffff", "#f3f8fb"
FONT = "'Segoe UI', Inter, system-ui, -apple-system, 'Helvetica Neue', Arial, sans-serif"

THEMES = {
    "overview": dict(name="Deep sea", primary=BLUE, dark="#0e4a86", soft="#e7f1fa", wash="#d9eaf8"),
    "actions": dict(name="Crystal", primary=TEAL, dark="#0a6572", soft="#e2f4f6", wash="#d2eef1"),
    "finance": dict(name="Moss", primary=MOSS, dark="#34622a", soft="#e9f3e5", wash="#dcebd5"),
    "analysis": dict(name="Twilight", primary=INDIGO, dark="#47348f", soft="#eeebfa", wash="#e2dcf6"),
    "predict": dict(name="Coral reef", primary=CORAL, dark="#a8402c", soft="#fcede9", wash="#f8dcd5"),
}


def money(x):
    return f"-${abs(x):,.0f}" if x < 0 else f"${x:,.0f}"


# ---- global CSS ---------------------------------------------------------------------------------------------
def _tab_vars():
    out = []
    for i, key in enumerate(("overview", "actions", "finance", "analysis", "predict")):
        t = THEMES[key]
        out.append(f'[id$="tabpanel-{i}"]{{--accent:{t["primary"]};--dark:{t["dark"]};--soft:{t["soft"]};'
                   f'--wash:{t["wash"]};}}')
        out.append(f'[data-baseweb="tab-list"] button[data-baseweb="tab"]:nth-of-type({i + 1})'
                   f'[aria-selected="true"]{{color:{t["dark"]} !important;border-bottom:3px solid {t["primary"]} !important;'
                   f'background:{t["soft"]};}}')
        out.append(f'[data-baseweb="tab-list"] button[data-baseweb="tab"]:nth-of-type({i + 1}):hover{{color:{t["dark"]};}}')
    return "\n".join(out)


CSS = """
<style>
:root{--accent:%(blue)s;--dark:#0e4a86;--soft:#e7f1fa;--wash:#d9eaf8;--ink:%(ink)s;--muted:%(muted)s;--grid:%(grid)s;}
html, body, .stApp, [data-testid="stAppViewContainer"], button, input, textarea, select{font-family:%(font)s !important;}
.stApp{background:linear-gradient(180deg,#f6fafc 0%%,#eef5f9 55%%,#e9f2f7 100%%);color:var(--ink);}
header[data-testid="stHeader"]{background:transparent;height:2.2rem;}
[data-testid="stDecoration"], [data-testid="stToolbarActions"], [data-testid="stMainMenu"], .stAppDeployButton, [data-testid="stStatusWidget"]{display:none !important;}
[data-testid="stToolbar"]{background:transparent;}
[data-testid="stExpandSidebarButton"], [data-testid="stSidebarCollapsedControl"], [data-testid="collapsedControl"]{display:flex !important;visibility:visible !important;}
.block-container{padding-top:1.4rem;padding-bottom:3rem;max-width:1320px;}
h1,h2,h3,h4{color:var(--ink);letter-spacing:-0.01em;}

/* ---- sidebar ---- */
section[data-testid="stSidebar"]{background:linear-gradient(180deg,#e4f1f7 0%%,#d8eaf2 100%%);border-right:1px solid #cfe2ec;}
section[data-testid="stSidebar"] .block-container{padding-top:1rem;}
.sf-brand{display:flex;align-items:center;gap:.6rem;margin:.2rem 0 1rem 0;}
.sf-brand svg{flex:none;}
.sf-brand b{font-size:1.35rem;letter-spacing:-0.02em;color:#0e4a86;line-height:1.1;display:block;}
.sf-brand span{font-size:.72rem;color:var(--muted);letter-spacing:.06em;text-transform:uppercase;}
section[data-testid="stSidebar"] label, section[data-testid="stSidebar"] p{color:var(--ink);}

/* ---- tabs ---- */
[data-baseweb="tab-list"]{gap:.35rem;border-bottom:1px solid #cfe2ec;}
[data-baseweb="tab-highlight"], [data-baseweb="tab-border"]{display:none !important;}
button[data-baseweb="tab"]{height:2.7rem;padding:0 1.25rem;border-radius:12px 12px 0 0;color:var(--muted);
  font-weight:600;font-size:.95rem;border-bottom:3px solid transparent !important;background:transparent;}
button[data-baseweb="tab"]:hover{background:rgba(255,255,255,.6);}
[data-baseweb="tab-panel"]{padding-top:1.1rem;}
%(tabvars)s

/* ---- hero banner ---- */
.sf-hero{position:relative;overflow:hidden;border-radius:18px;padding:1.15rem 1.5rem 1.2rem 1.5rem;margin:0 0 1.1rem 0;
  background:linear-gradient(115deg,var(--soft) 0%%,var(--wash) 100%%);border:1px solid rgba(16,50,74,.06);
  box-shadow:0 1px 2px rgba(16,50,74,.04);}
.sf-hero:after{content:"";position:absolute;right:-30px;bottom:-34px;width:420px;height:120px;opacity:.55;
  background:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 420 120'><path fill='none' stroke='%%23ffffff' stroke-width='3' d='M0 70 C 40 40, 80 40, 120 70 S 200 100, 240 70 S 320 40, 360 70 S 420 90, 460 60'/><path fill='none' stroke='%%23ffffff' stroke-width='2' opacity='.7' d='M0 95 C 40 65, 80 65, 120 95 S 200 125, 240 95 S 320 65, 360 95 S 420 115, 460 85'/><path fill='none' stroke='%%23ffffff' stroke-width='2' opacity='.5' d='M0 45 C 40 15, 80 15, 120 45 S 200 75, 240 45 S 320 15, 360 45 S 420 65, 460 35'/></svg>") no-repeat right bottom/contain;}
.sf-hero .eyebrow{font-size:.72rem;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:var(--dark);opacity:.85;}
.sf-hero h2{margin:.15rem 0 .1rem 0;font-size:1.55rem;font-weight:700;color:var(--ink);padding:0;}
.sf-hero p{margin:0;color:var(--muted);font-size:.92rem;max-width:46rem;}
.sf-chip{display:inline-block;margin:.5rem .4rem 0 0;padding:.18rem .7rem;border-radius:999px;font-size:.78rem;font-weight:600;
  background:rgba(255,255,255,.8);color:var(--dark);border:1px solid rgba(16,50,74,.08);}
.sf-chip.run{background:var(--dark);color:#fff;border-color:transparent;}

/* ---- section headers ---- */
.sf-section{display:flex;align-items:baseline;gap:.7rem;margin:1.5rem 0 .6rem 0;}
.sf-section h3{margin:0;padding:0;font-size:1.08rem;font-weight:700;color:var(--ink);}
.sf-section:before{content:"";width:.28rem;height:1.05rem;border-radius:4px;background:var(--accent);align-self:center;}
.sf-section span{color:var(--muted);font-size:.85rem;}

/* ---- KPI cards ---- */
.sf-kpis{display:grid;grid-template-columns:repeat(var(--n,5),minmax(0,1fr));gap:.85rem;margin:0 0 1.1rem 0;}
.sf-kpi{position:relative;overflow:hidden;background:%(surface)s;border-radius:14px;padding:.95rem 1rem .85rem 1rem;border:1px solid #e1ebf1;
  box-shadow:0 1px 2px rgba(16,50,74,.05),0 6px 16px -10px rgba(16,50,74,.18);min-height:5.6rem;}
.sf-kpi:before{content:"";position:absolute;left:0;right:0;top:0;height:4px;background:var(--accent);}
.sf-kpi-label{font-size:.72rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.sf-kpi-value{font-size:1.6rem;font-weight:700;color:var(--ink);line-height:1.2;margin-top:.15rem;letter-spacing:-0.02em;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.sf-kpi-value.sm{font-size:1.15rem;line-height:1.75rem;}
.sf-kpi-delta{font-size:.78rem;margin-top:.1rem;color:var(--muted);font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.sf-kpi-delta.up{color:#2f6b2a;} .sf-kpi-delta.down{color:#b3402b;}

/* ---- chart cards ---- */
[class*="st-key-card_"]{background:%(surface)s;border-radius:16px;border:1px solid #e1ebf1;padding:.95rem 1.1rem .8rem 1.1rem;
  box-shadow:0 1px 2px rgba(16,50,74,.05),0 8px 22px -14px rgba(16,50,74,.25);margin-bottom:.35rem;}
.sf-ct{font-size:.98rem;font-weight:700;color:var(--ink);line-height:1.25;}
.sf-cs{font-size:.8rem;color:var(--muted);line-height:1.3;min-height:2.1rem;margin:.1rem 0 .5rem 0;}
.sf-cs.one{min-height:1.05rem;}
.sf-note{font-size:.8rem;color:var(--muted);margin:.3rem 0 0 0;line-height:1.35;}
.sf-pill{display:flex;align-items:center;gap:.55rem;padding:.55rem .9rem;border-radius:12px;font-size:.86rem;font-weight:600;margin:0 0 1rem 0;}
.sf-pill.ok{background:#e7f4ea;color:#245a2c;border:1px solid #cfe7d4;}
.sf-pill.bad{background:#fdeceb;color:#9c2f22;border:1px solid #f5cdc7;}
.sf-pill.info{background:var(--soft);color:var(--dark);border:1px solid rgba(16,50,74,.08);}

/* ---- forms as cards ---- */
[data-testid="stForm"]{position:relative;overflow:hidden;background:%(surface)s;border-radius:16px;border:1px solid #e1ebf1 !important;
  padding:1.2rem 1.15rem 1rem 1.15rem;box-shadow:0 1px 2px rgba(16,50,74,.05),0 8px 22px -14px rgba(16,50,74,.25);}
[data-testid="stForm"]:before{content:"";position:absolute;left:0;right:0;top:0;height:4px;background:var(--accent);}
.sf-ft{font-size:1.02rem;font-weight:700;color:var(--ink);margin:0;}
.sf-fd{font-size:.8rem;color:var(--muted);line-height:1.35;min-height:3.3rem;margin:.1rem 0 .55rem 0;}
[data-testid="stForm"] label p{font-size:.78rem;font-weight:600;color:var(--muted);}
[data-baseweb="input"], [data-baseweb="select"] > div, [data-baseweb="base-input"]{border-radius:10px !important;}
[data-testid="stFormSubmitButton"] button, .stButton button{border-radius:10px;font-weight:600;border:1px solid #cfdfe8;background:#fff;
  color:var(--ink);transition:all .15s ease;min-height:2.4rem;}
[data-testid="stFormSubmitButton"] button:hover, .stButton button:hover{border-color:var(--accent);color:var(--dark);background:var(--soft);}
[data-testid="stFormSubmitButton"] button[kind="primaryFormSubmit"], .stButton button[kind="primary"]{background:var(--accent);color:#fff;border-color:var(--accent);}
[data-testid="stFormSubmitButton"] button[kind="primaryFormSubmit"]:hover{filter:brightness(1.08);color:#fff;}
[data-testid="stFormSubmitButton"] button:disabled, .stButton button:disabled{opacity:.45;}
[data-testid="stSlider"] [role="slider"]{background:var(--accent) !important;box-shadow:0 0 0 4px rgba(16,50,74,.08);}
[data-testid="stSlider"] [class*="e13xtgje3"]{background-color:var(--accent) !important;}
[data-testid="stSliderThumbValue"]{color:var(--dark) !important;}
[data-testid="stSlider"] [class*="e13xtgje5"]{filter:hue-rotate(-24deg);}
[data-testid="stSlider"] [data-testid="stThumbValue"]{color:var(--dark) !important;}
[data-testid="stSlider"] [data-testid="stThumbValue"], [data-testid="stSliderTickBarMin"], [data-testid="stSliderTickBarMax"]{color:var(--dark);font-weight:600;}
[data-testid="stDataFrame"]{border-radius:12px;overflow:hidden;border:1px solid #e1ebf1;}
[data-testid="stExpander"]{border-radius:12px;border:1px solid #d3e3ec;background:rgba(255,255,255,.55);}
[data-testid="stAlert"]{border-radius:12px;}
section[data-testid="stSidebar"] .stButton button{padding:0 .35rem;}
</style>
"""


def inject_css():
    css = CSS % dict(blue=BLUE, ink=INK, muted=MUTED, grid=GRID, font=FONT, surface=SURFACE, tabvars=_tab_vars())
    st.markdown(css, unsafe_allow_html=True)


# ---- html building blocks -----------------------------------------------------------------------------------
def esc(x):
    return html.escape(str(x), quote=True)


def brand():
    st.sidebar.markdown(
        """<div class="sf-brand"><svg width="38" height="38" viewBox="0 0 38 38"><defs><linearGradient id="g" x1="0" x2="1" y1="0" y2="1">
        <stop offset="0" stop-color="#1a66b0"/><stop offset="1" stop-color="#0e93a6"/></linearGradient></defs>
        <rect width="38" height="38" rx="11" fill="url(#g)"/>
        <path d="M5 21c4-6 8-6 12 0s8 6 12 0 4-3 4-3" fill="none" stroke="#fff" stroke-width="2.6" stroke-linecap="round"/>
        <path d="M5 27c4-6 8-6 12 0s8 6 12 0 4-3 4-3" fill="none" stroke="#fff" stroke-width="2" opacity=".6" stroke-linecap="round"/>
        </svg><div><b>StreamFlow</b><span>SaaS decision simulator</span></div></div>""",
        unsafe_allow_html=True)


def hero(tab_key, title, subtitle, chips=()):
    t = THEMES[tab_key]
    chip_html = "".join(f'<span class="sf-chip{" run" if i == 0 and c.startswith("run:") else ""}">{esc(c[4:] if c.startswith("run:") else c)}</span>'
                        for i, c in enumerate(chips))
    st.markdown(f'<div class="sf-hero"><div class="eyebrow">{esc(t["name"])}</div><h2>{esc(title)}</h2>'
                f'<p>{esc(subtitle)}</p>{chip_html}</div>', unsafe_allow_html=True)


def section(title, sub=""):
    st.markdown(f'<div class="sf-section"><h3>{esc(title)}</h3>{f"<span>{esc(sub)}</span>" if sub else ""}</div>',
                unsafe_allow_html=True)


def kpis(items, small=False):
    """items: (label, value, delta_text|None, 'up'|'down'|'flat'|None, help|None)."""
    cells = []
    for label, value, delta, direction, help_ in items:
        arrow = {"up": "▲ ", "down": "▼ ", "flat": ""}.get(direction or "flat", "")
        d = f'<div class="sf-kpi-delta {direction or ""}">{arrow}{esc(delta)}</div>' if delta else '<div class="sf-kpi-delta">&nbsp;</div>'
        tip = f' title="{esc(help_)}"' if help_ else ""
        cells.append(f'<div class="sf-kpi"{tip}><div class="sf-kpi-label">{esc(label)}</div>'
                     f'<div class="sf-kpi-value{" sm" if small else ""}">{esc(value)}</div>{d}</div>')
    st.markdown(f'<div class="sf-kpis" style="--n:{len(items)}">{"".join(cells)}</div>', unsafe_allow_html=True)


def pill(text, kind="info"):
    icon = {"ok": "✓", "bad": "!", "info": "i"}[kind]
    st.markdown(f'<div class="sf-pill {kind}"><span>{icon}</span><span>{esc(text)}</span></div>', unsafe_allow_html=True)


def card(key, title, subtitle="", one_line=False):
    """Returns a container styled as a chart card, with its title and subtitle already written."""
    c = st.container(key=f"card_{key}")
    c.markdown(f'<div class="sf-ct">{esc(title)}</div><div class="sf-cs{" one" if one_line else ""}">{esc(subtitle)}</div>',
               unsafe_allow_html=True)
    return c


# ---- charts -------------------------------------------------------------------------------------------------
def style(chart, h=250):
    return (chart.properties(height=h, padding={"left": 6, "right": 14, "top": 6, "bottom": 4})
            .configure(background="transparent", font=FONT)
            .configure_axis(grid=True, gridColor=GRID, gridDash=[], domain=False, tickColor=GRID,
                            labelColor=MUTED, labelFontSize=11, titleColor=MUTED, titleFontSize=11,
                            titleFontWeight=600, titlePadding=10, labelPadding=4)
            .configure_axisX(grid=False, labelAngle=0, labelOverlap=True)
            .configure_view(stroke=None)
            .configure_legend(orient="top", direction="horizontal", title=None, labelColor=INK, labelFontSize=11.5,
                              symbolStrokeWidth=3, symbolSize=140, padding=2, offset=4, labelLimit=260)
            .configure_title(color=INK))


def _step(n_days):
    """Months between date labels, so the axis shows about 5-8 labels whatever the span."""
    if n_days is None:
        return 3
    return 1 if n_days <= 100 else (2 if n_days <= 400 else 3)


def xaxis(field="sim_date", title="Simulated date", monthly=False, n_days=None):
    return alt.X(f"{'yearmonth(' + field + ')' if monthly else field}:T", title=title,
                 axis=alt.Axis(format="%b %Y" if not monthly else "%b '%y",
                               tickCount=alt.TimeIntervalStep(interval="month", step=_step(n_days))))


def yaxis(title, kind="count", domain=None, zero=True):
    fmt = {"usd": "$,.0f", "count": ",.0f", "pct": ".0f", "ratio": ".1f", "dec": ",.1f"}[kind]
    scale = alt.Scale(domain=domain, nice=True, zero=zero) if domain else alt.Scale(nice=True, zero=zero)
    return alt.Y("v:Q", title=title, axis=alt.Axis(format=fmt), scale=scale)


def _tip(label, kind):
    fmt = {"usd": "$,.0f", "count": ",.0f", "pct": ".1f", "ratio": ".2f", "dec": ",.1f"}[kind]
    return alt.Tooltip("v:Q", title=label, format=fmt)


def tidy(df, x, mapping):
    """wide -> long with human series names. mapping: {column: label}."""
    d = df.melt(x, list(mapping), "series", "v")
    d["series"] = d["series"].map(mapping)
    d["v"] = pd.to_numeric(d["v"])
    return d


def lines(df, x, mapping, colors, *, y_title, kind="count", x_title="Simulated date", monthly=False, h=250,
          points=False, domain=None, zero=True, area=False, extra=None):
    d = tidy(df, x, mapping)
    names = list(mapping.values())
    span = (pd.to_datetime(df[x]).max() - pd.to_datetime(df[x]).min()).days if len(df) else None
    xa = xaxis(x, x_title, monthly, span)
    base = alt.Chart(d)
    mark = base.mark_area(opacity=.22, line={"strokeWidth": 2.4}) if area else base.mark_line(strokeWidth=2.4, point=points, strokeJoin="round")
    ch = mark.encode(
        x=xa, y=yaxis(y_title, kind, domain, zero),
        color=alt.Color("series:N", scale=alt.Scale(domain=names, range=colors), legend=alt.Legend()),
        tooltip=[alt.Tooltip(f"{x}:T", title="Date" if not monthly else "Month",
                             format="%d %b %Y" if not monthly else "%b %Y"),
                 alt.Tooltip("series:N", title="Series"), _tip("Value", kind)])
    if extra is not None:
        ch = ch + extra
    return style(ch, h)


def bars(df, x, col, *, y_title, kind="usd", x_title="Month", color=BLUE, neg_color=None, h=250, domain=None):
    d = df[[x, col]].rename(columns={col: "v"}).copy()
    d["v"] = pd.to_numeric(d["v"])
    enc_color = (alt.condition("datum.v >= 0", alt.value(color), alt.value(neg_color)) if neg_color
                 else alt.value(color))
    ch = alt.Chart(d).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, size=16).encode(
        x=xaxis(x, x_title, True, (pd.to_datetime(d[x]).max() - pd.to_datetime(d[x]).min()).days if len(d) else None),
        y=yaxis(y_title, kind, domain), color=enc_color,
        tooltip=[alt.Tooltip(f"{x}:T", title="Month", format="%b %Y"), _tip("Value", kind)])
    return style(ch, h)


def stacked(df, x, mapping, colors, *, y_title, kind="usd", x_title="Month", h=250):
    d = tidy(df, x, mapping)
    names = list(mapping.values())
    ch = alt.Chart(d).mark_bar(stroke="white", strokeWidth=1.2).encode(
        x=xaxis(x, x_title, True, (pd.to_datetime(d[x]).max() - pd.to_datetime(d[x]).min()).days if len(d) else None),
        y=yaxis(y_title, kind),
        color=alt.Color("series:N", sort=names, scale=alt.Scale(domain=names, range=colors), legend=alt.Legend(columns=5)),
        order=alt.Order("series:N"),
        tooltip=[alt.Tooltip(f"{x}:T", title="Month", format="%b %Y"), alt.Tooltip("series:N", title="Series"),
                 _tip("Value", kind)])
    return style(ch, h)
