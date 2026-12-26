import json
import time
import urllib.request

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

st.set_page_config(layout="wide")
st.title("Мировой ВВП (1925–2026)")

# --- Источники данных подтягиваются по сети — в репозитории файлов нет ------
# Maddison Project Database 2023 (Bolt & van Zanden), официальный релиз GGDC,
# DOI: 10.34894/INZBF2; ссылка ведёт на оригинальный файл в DataverseNL.
MADDISON_URL = "https://dataverse.nl/api/access/datafile/421303"
# Официальный API IMF World Economic Outlook (DataMapper): реальный рост ВВП
# (NGDP_RPCH) из актуального релиза WEO.
WEO_API = "https://www.imf.org/external/datamapper/api/v1/NGDP_RPCH"
# Запасной канал: открытое зеркало WEO (релиз апрель 2025) в DBnomics —
# выручает, если IMF недоступен с текущей сети (бывает 403 по IP).
WEO_FALLBACK_API = ("https://api.db.nomics.world/v22/series/IMF/WEO:2025-04"
                    "?q=NGDP_RPCH&observations=1&limit=200&format=json")
# Последний рубеж: крошечный снапшот апрельского релиза в репозитории (5 КиБ,
# только годы 2023–2026). Гарантирует, что приложение не упадёт без сети.
WEO_SNAPSHOT = "weo_growth_2025-04.csv"
# Браузерный User-Agent: некоторые сервисы режут запросы дефолтных клиентов
HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "*/*",
}

# --- Бывшие федерации -------------------------------------------------------
# В Maddison есть и сам агрегат (SUN/CSK/YUG), и его республики — как отдельные
# серии. Агрегат доходит до 2022 года, поэтому без правила «агрегат до распада,
# республики после» одни и те же экономики считаются в сумме дважды, а на стыке
# 2022→2023 прогноз «теряет» целые макрорегионы.
FORMER_AGGREGATES = {
    'SUN': {  # Former USSR
        'until': 1991,
        'parts': ['ARM', 'AZE', 'BLR', 'EST', 'GEO', 'KAZ', 'KGZ', 'LTU', 'LVA',
                  'MDA', 'RUS', 'TJK', 'TKM', 'UKR', 'UZB'],
    },
    'CSK': {  # Czechoslovakia
        'until': 1992,
        'parts': ['CZE', 'SVK'],
    },
    'YUG': {  # Former Yugoslavia
        'until': 1991,
        'parts': ['BIH', 'HRV', 'MKD', 'MNE', 'SRB', 'SVN'],
    },
}

# Расхождения кодов Maddison и WEO
CODE_MAP = {'PSE': 'WBG'}  # Палестина в WEO — West Bank and Gaza

YEARS_FORECAST = [2023, 2024, 2025, 2026]


@st.cache_data()
def load_maddison():
    # pandas умеет читать Stata прямо по URL — скачивать файл не нужно
    df = pd.read_stata(MADDISON_URL)
    df = df[(df['year'] >= 1925) & (df['gdppc'].notna()) & (df['pop'].notna())].copy()
    # ВВП: gdppc (int-$ на душу) * pop (тысяч человек) * 1000
    df['gdp'] = df['gdppc'] * df['pop'] * 1000

    for agg, info in FORMER_AGGREGATES.items():
        df = df[~((df['countrycode'] == agg) & (df['year'] > info['until']))]
        df = df[~(df['countrycode'].isin(info['parts']) & (df['year'] <= info['until']))]
    return df


def _fetch_json(url, timeout=90, attempts=2):
    last_err = None
    for attempt in range(1, attempts + 1):
        try:
            req = urllib.request.Request(url, headers=HTTP_HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            last_err = e
            if attempt < attempts:
                time.sleep(3 * attempt)
    raise last_err # type: ignore


def _records_from_imf(data):
    records = []
    for iso, series in data["values"]["NGDP_RPCH"].items():
        for yr, val in series.items():
            records.append({"ISO": iso, "year": int(yr), "growth": val})
    return records


def _records_from_dbnomics(data):
    # пропуски в зеркале помечены строкой 'NA'
    records = []
    for s in data["series"]["docs"]:
        iso = s["series_code"].split(".")[0]
        for yr, val in zip(s["period"], s["value"]):
            if isinstance(val, str):
                continue
            records.append({"ISO": iso, "year": int(yr), "growth": val})
    return records


def _records_from_snapshot(path):
    records = []
    snap = pd.read_csv(path)
    for _, row in snap.iterrows():
        for yr in YEARS_FORECAST:
            val = row.get(str(yr))
            if pd.notna(val):
                records.append({"ISO": row["ISO"], "year": yr, "growth": float(val)})
    return records


@st.cache_data(ttl=86400)  # обновляем раз в сутки — WEO пересматривается пару раз в год
def load_growth():
    sources = [
        ("IMF WEO API", WEO_API, _records_from_imf),
        ("зеркало DBnomics (WEO 2025-04)", WEO_FALLBACK_API, _records_from_dbnomics),
        (f"снапшот {WEO_SNAPSHOT}", WEO_SNAPSHOT, _records_from_snapshot),
    ]
    errors = []
    for label, source, to_records in sources:
        try:
            payload = _fetch_json(source) if str(source).startswith("http") else source
            return pd.DataFrame(to_records(payload))
        except Exception as e:
            errors.append(f"{label}: {type(e).__name__}: {e}")
    raise RuntimeError("Не удалось получить данные WEO ни по одному источнику. "
                       + " | ".join(errors))


df_medison = load_maddison()
growth_by_iso = load_growth().pivot(index='ISO', columns='year', values='growth')
all_codes = sorted(df_medison['countrycode'].unique())

# Фиксированный набор: территории, по которым есть данные за 1925 год.
# Республики, входившие в 1925-м в состав агрегатов, наследуют их место в наборе.
base_1925 = set(df_medison[df_medison['year'] == 1925]['countrycode'].unique())
base_territories = set(base_1925)
for agg in list(base_territories):
    if agg in FORMER_AGGREGATES:
        base_territories |= set(FORMER_AGGREGATES[agg]['parts'])


def build_growth(codes):
    """Темп роста NGDP_RPCH из WEO по каждой территории."""
    growth = {}
    for code in codes:
        iso3 = CODE_MAP.get(code, code)
        if iso3 not in growth_by_iso.index:
            continue
        series = growth_by_iso.loc[iso3]
        growth[code] = {}
        for yr in YEARS_FORECAST:
            if yr not in series.index or pd.isna(series[yr]): # type: ignore
                continue
            try:
                growth[code][int(yr)] = float(series[yr]) # type: ignore
            except (ValueError, TypeError):
                growth[code][int(yr)] = None
    return growth


def extend_gdp(codes):
    """Продление 2023–2026: ВВП 2022 года каждой территории нарастает по темпам WEO."""
    growth = build_growth(codes)
    rows = []
    no_forecast = []
    for code in codes:
        base_row = df_medison[(df_medison['countrycode'] == code) & (df_medison['year'] == 2022)]
        if base_row.empty or pd.isna(base_row['gdp'].iloc[0]):
            continue  # у агрегата нет данных за 2022 — территорию продолжают республики
        if code not in growth:
            no_forecast.append(code)
            continue
        prev_gdp = float(base_row['gdp'].iloc[0])
        for yr in YEARS_FORECAST:
            g = growth[code].get(yr)
            if g is None or pd.isna(g):
                continue
            prev_gdp = prev_gdp * (1 + g / 100)
            rows.append({'year': yr, 'gdp': prev_gdp})
    ext = pd.DataFrame(rows) if rows else pd.DataFrame(columns=['year', 'gdp'])
    return ext, no_forecast


# --- История: каждая территория учитывается в каждом году ровно один раз ---
world_fixed = (df_medison[df_medison['countrycode'].isin(base_territories)]
               .groupby('year')['gdp'].sum().reset_index().sort_values('year'))
world_all = df_medison.groupby('year')['gdp'].sum().reset_index().sort_values('year')

# --- Продление 2023–2026 ---
ext_fixed, missing_fixed = extend_gdp(sorted(base_territories))
ext_all, missing_all = extend_gdp(all_codes)

if not ext_fixed.empty:
    world_fixed = pd.concat([world_fixed[['year', 'gdp']], ext_fixed], ignore_index=True)
if not ext_all.empty:
    world_all = pd.concat([world_all[['year', 'gdp']], ext_all], ignore_index=True)

world_fixed = world_fixed.groupby('year')['gdp'].sum().reset_index().sort_values('year').reset_index(drop=True)
world_all = world_all.groupby('year')['gdp'].sum().reset_index().sort_values('year').reset_index(drop=True)
world_fixed['growth_pct'] = world_fixed['gdp'].pct_change() * 100
world_all['growth_pct'] = world_all['gdp'].pct_change() * 100

# --- График ---
fig = make_subplots(
    rows=2, cols=1,
    subplot_titles=(
        "Мировой ВВП: фиксированный набор (сплошная) vs все страны (пунктир)",
        "Годовой рост ВВП (%) — провалы кризисов",
    ),
    vertical_spacing=0.12,
)

# Верхний: фиксированный набор — Maddison (сплошная)
mask_mad = world_fixed['year'] <= 2022
mask_weo = world_fixed['year'] >= 2022

fig.add_trace(go.Scatter(
    x=world_fixed.loc[mask_mad, 'year'], y=world_fixed.loc[mask_mad, 'gdp'],
    mode='lines', name='Фикс. набор — Maddison (1925–2022)',
    line={"color": '#2E86AB', "width": 2}
), row=1, col=1)

# Верхний: фиксированный набор — WEO (пунктир)
fig.add_trace(go.Scatter(
    x=world_fixed.loc[mask_weo, 'year'], y=world_fixed.loc[mask_weo, 'gdp'],
    mode='lines', name='Фикс. набор — IMF WEO (2022–2026)',
    line={"color": '#2E86AB', "width": 2, "dash": 'dash'}
), row=1, col=1)

# Верхний: все страны — Maddison (сплошная до 2022)
mask_mad_all = world_all['year'] <= 2022
fig.add_trace(go.Scatter(
    x=world_all.loc[mask_mad_all, 'year'], y=world_all.loc[mask_mad_all, 'gdp'],
    mode='lines', name='Все страны — Maddison (1925–2022)',
    line={"color": '#F18F01', "width": 2}
), row=1, col=1)

# Верхний: все страны — WEO (пунктир с 2022)
mask_weo_all = world_all['year'] >= 2022
fig.add_trace(go.Scatter(
    x=world_all.loc[mask_weo_all, 'year'], y=world_all.loc[mask_weo_all, 'gdp'],
    mode='lines', name='Все страны — IMF WEO (2022–2026)',
    line={"color": '#F18F01', "width": 2, "dash": 'dash'},
    opacity=0.7
), row=1, col=1)

fig.update_yaxes(title_text="ВВП, $", row=1, col=1)

# Нижний: темпы роста (фиксированный набор)
fig.add_trace(go.Bar(
    x=world_fixed['year'], y=world_fixed['growth_pct'],
    name='Рост (фикс. набор)',
    marker_color=world_fixed['growth_pct'].apply(lambda x: '#A23B72' if x < 0 else '#2E86AB'),
    width=0.8
), row=2, col=1)

# Нижний: темпы роста (все страны)
fig.add_trace(go.Scatter(
    x=world_all['year'], y=world_all['growth_pct'],
    mode='lines', name='Рост (все страны)',
    line={"color": '#F18F01', "width": 1.5, "dash": 'dash'},
    opacity=0.7
), row=2, col=1)

fig.update_yaxes(title_text="Рост, %", row=2, col=1)

# Аннотации кризисов
for year, label in [(1929, "Великая депрессия"), (1939, "WWII"),
                    (1973, "Нефтяной кризис"), (2009, "Кризис 2009"),
                    (2020, "COVID")]:
    if year in world_fixed['year'].values:
        val = world_fixed.loc[world_fixed['year'] == year, 'growth_pct'].values[0]
        fig.add_annotation(x=year, y=val, text=label, showarrow=True,
                           arrowhead=2, ax=0, ay=-80, font={"size": 12},
                           row=2, col=1)

fig.update_layout(
    height=700,
    title_text="Источники: Eurostat, OECD, IMF, and World Bank (2026) Bolt and van Zanden – Maddison Project Database 2023",
    hovermode="x unified",
    template="plotly_white"
)

st.plotly_chart(fig,  width='stretch')

# Подпись-оговорка
country_names = df_medison.drop_duplicates('countrycode').set_index('countrycode')['country']
missing_names = ', '.join(country_names.get(c, c) for c in sorted(set(missing_fixed) | set(missing_all)))
missing_note = f" Без прогноза остались: {missing_names} — их нет в WEO." if missing_names else ""
st.caption(
    f"Фиксированный набор: {len(base_1925)} территорий с данными за 1925 год, "
    f"вместе с республиками бывших федераций — {len(base_territories)} серий. "
    f"Бывшие СССР, Чехословакия и Югославия учитываются агрегатом до распада, далее — по республикам. "
    f"Пунктир — все имеющиеся серии (линия скачет там, где появляются новые данные, — это появление "
    f"данных, а не реальный рост). Прогноз 2023–2026: ВВП 2022 года каждой территории нарастает по темпам "
    f"роста NGDP_RPCH из WEO: сначала официальный API IMF, затем зеркало DBnomics, "
)
