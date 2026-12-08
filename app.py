import os, re, sqlite3
import pandas as pd
import plotly.express as px
import streamlit as st
from groq import Groq
from dotenv import load_dotenv

load_dotenv()
st.set_page_config(page_title="MILES Mobility Berlin — Fleet AI Agent", page_icon="🚗", layout="wide")
st.title("🚗 MILES Mobility Berlin — Fleet Analytics & AI Agent")
st.caption("Real-Time Berlin Fleet Intelligence • Slicers, KPIs, Text-to-SQL AI Agent & Interactive Charts")

DB_PATH = "miles_fleet.db"
BRAND_FILES = {"tesla.csv": "Tesla", "opel.csv": "Opel", "audi.csv": "Audi", "vw.csv": "Volkswagen", "mercedes.csv": "Mercedes"}

@st.cache_resource
def init_fleet_db():
    conn = sqlite3.connect(DB_PATH)
    dfs, loaded = [], []
    for fname, brand in BRAND_FILES.items():
        for p in [fname, os.path.join("daily_files", fname)]:
            if os.path.exists(p):
                df = pd.read_csv(p)
                if "brand" not in [c.lower() for c in df.columns]:
                    df["brand"] = brand
                dfs.append(df)
                loaded.append(brand)
                break
    if dfs:
        pd.concat(dfs, ignore_index=True).to_sql("fleet_cars", conn, if_exists="replace", index=False)
    conn.close()
    return loaded

loaded_brands = init_fleet_db()

def run_sql(q: str) -> pd.DataFrame:
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query(q, conn)
    conn.close()
    return df

@st.cache_data
def get_models(key):
    try:
        c = Groq(api_key=key)
        m = [x.id for x in c.models.list().data if not any(w in x.id for w in ["whisper", "guard", "tts"])]
        return sorted(m) if m else ["openai/gpt-oss-120b"]
    except Exception:
        return ["openai/gpt-oss-120b"]

api_key = os.getenv("GROQ_API_KEY")
models = get_models(api_key)
full_df = run_sql("SELECT * FROM fleet_cars") if loaded_brands else pd.DataFrame()

with st.sidebar:
    st.header("🎛️ Fleet Slicers")
    if not full_df.empty:
        b_sel = st.multiselect("Brand:", sorted(full_df["brand"].unique()), default=sorted(full_df["brand"].unique()))
        s_sel = st.multiselect("Status:", sorted(full_df["status"].unique()), default=sorted(full_df["status"].unique()))
        h_sel = st.multiselect("Berlin Hub:", sorted(full_df["berlin_hub"].unique()), default=sorted(full_df["berlin_hub"].unique()))
        filtered_df = full_df[full_df["brand"].isin(b_sel) & full_df["status"].isin(s_sel) & full_df["berlin_hub"].isin(h_sel)]
        conn = sqlite3.connect(DB_PATH)
        filtered_df.to_sql("sliced_fleet", conn, if_exists="replace", index=False)
        conn.close()
        st.download_button("📥 Download Filtered CSV", filtered_df.to_csv(index=False).encode(), "miles_fleet.csv", "text/csv", use_container_width=True)
    else:
        filtered_df = pd.DataFrame()
        st.error("No CSV files found!")
    st.divider()
    idx = models.index("openai/gpt-oss-120b") if "openai/gpt-oss-120b" in models else 0
    selected_model = st.selectbox("AI Model:", models, index=idx)

if not filtered_df.empty:
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("🚘 Selected Vehicles", len(filtered_df))
    c2.metric("✅ Available Cars", len(filtered_df[filtered_df["status"] == "Available"]))
    c3.metric("💶 Avg Daily Rate", f"€{filtered_df['daily_rate_eur'].mean():.2f}")
    c4.metric("🏦 Fleet Value", f"€{filtered_df['purchase_price_eur'].sum():,.0f}")

tab_ai, tab_dash, tab_flow = st.tabs(["🤖 AI Fleet Assistant", "📊 Live Visual Dashboard", "🔄 Flowchart & Data"])

with tab_ai:
    b1, b2, b3, b4 = st.columns(4)
    qp = None
    if b1.button("🏆 Highest Daily Rate", use_container_width=True): qp = "Which car has the highest daily rate? Show vehicle_id, brand, model, license_plate, and daily_rate_eur."
    if b2.button("🥧 Pie Chart by Status", use_container_width=True): qp = "Show a pie chart of vehicle count by status."
    if b3.button("💶 Avg Price Bar Chart", use_container_width=True): qp = "Create a bar chart of average purchase price by brand."
    if b4.button("🔧 Maintenance Table", use_container_width=True): qp = "Show a table of all vehicles in Maintenance with vehicle_id, brand, model, mileage_km, and berlin_hub."

    cols_str = ", ".join(filtered_df.columns) if not filtered_df.empty else ""
    SQL_PROMPT = f"You query SQLite table `sliced_fleet` with columns: {cols_str}. Output ONLY a valid SELECT query in <sql>...</sql> tags using LOWER(col)='val'. For charts, return 2 columns (Category, Value)."

    if "messages" not in st.session_state:
        st.session_state.messages = [{"role": "assistant", "content": "Hallo from Berlin! Click a **Quick Button** above or ask anything about our fleet."}]

    for m in st.session_state.messages:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
            if m.get("df") is not None: st.dataframe(m["df"], use_container_width=True)
            if m.get("fig") is not None: st.plotly_chart(m["fig"], use_container_width=True)

    user_query = qp or st.chat_input("Ask a question or request a bar/pie/line chart...")
    if user_query:
        st.session_state.messages.append({"role": "user", "content": user_query})
        with st.chat_message("user"): st.markdown(user_query)
        ql = user_query.lower()
        client = Groq(api_key=api_key)
        with st.chat_message("assistant"):
            with st.spinner("Analyzing Berlin fleet..."):
                res1 = client.chat.completions.create(model=selected_model, messages=[{"role": "system", "content": SQL_PROMPT}, {"role": "user", "content": user_query}], temperature=0.0)
                raw = res1.choices[0].message.content
                m_sql = re.search(r"<sql>(.*?)</sql>", raw, re.DOTALL) or re.search(r"(SELECT\s+.*?)(?:```|$)", raw, re.DOTALL | re.IGNORECASE)
                res_df, fig, ctx = None, None, ""
                if m_sql:
                    sq = m_sql.group(1).strip().rstrip(";")
                    if sq.lstrip().upper().startswith(("SELECT", "WITH")):
                        try:
                            res_df = run_sql(sq)
                            ctx = res_df.to_markdown(index=False) if not res_df.empty else "0 rows found."
                        except Exception as e:
                            ctx = f"Error: {e}"
                if not ctx and not filtered_df.empty:
                    ctx = filtered_df.describe(include="all").to_markdown()
                res2 = client.chat.completions.create(model=selected_model, messages=[{"role": "system", "content": "Answer concisely in plain English using ONLY the data below. Never mention SQL."}, {"role": "user", "content": f"Q: {user_query}\nData:\n{ctx}"}], temperature=0.2)
                ans = res2.choices[0].message.content
                st.markdown(ans)
                show_df = res_df if (res_df is not None and (len(res_df) > 1 or "table" in ql)) else None
                if show_df is not None: st.dataframe(show_df, use_container_width=True)
                if any(w in ql for w in ["chart", "graph", "plot", "pie", "bar", "line"]) and res_df is not None and len(res_df.columns) >= 2:
                    cx, cy = res_df.columns[0], res_df.columns[1]
                    fig = px.pie(res_df, names=cx, values=cy, title=user_query, hole=0.4) if "pie" in ql else (px.line(res_df, x=cx, y=cy, title=user_query, markers=True) if "line" in ql else px.bar(res_df, x=cx, y=cy, title=user_query, text_auto=True))
                    st.plotly_chart(fig, use_container_width=True)
                st.session_state.messages.append({"role": "assistant", "content": ans, "df": show_df, "fig": fig})

with tab_dash:
    if not filtered_df.empty:
        c_l, c_r = st.columns(2)
        bp = filtered_df.groupby("brand", as_index=False)["purchase_price_eur"].mean().round(0)
        c_l.plotly_chart(px.bar(bp, x="brand", y="purchase_price_eur", color="brand", title="Avg Purchase Price (€) by Brand", text_auto=True), use_container_width=True)
        sc = filtered_df["status"].value_counts().reset_index()
        sc.columns = ["status", "count"]
        c_r.plotly_chart(px.pie(sc, names="status", values="count", title="Fleet Status Distribution", hole=0.4), use_container_width=True)
        hc = filtered_df.groupby(["berlin_hub", "brand"], as_index=False).size()
        st.plotly_chart(px.bar(hc, x="berlin_hub", y="size", color="brand", title="Vehicles by Berlin Hub & Brand", barmode="group"), use_container_width=True)

with tab_flow:
    st.graphviz_chart('digraph G { rankdir=LR; node [shape=box, style="rounded,filled", fillcolor="#1A1F2C", color="#00D2B8", fontcolor="#FAFAFA"]; CSV [label="5 Brand CSVs"]; DB [label="SQLite DB"]; Slicer [label="Slicers"]; AI [label="Groq AI"]; Out [label="Charts & KPIs"]; CSV -> DB -> Slicer -> AI -> Out; }')
    st.dataframe(filtered_df, use_container_width=True)