# streamlit_app.py
import os
import datetime as dt
import pandas as pd
import requests
import streamlit as st
import altair as alt

from azure.identity import DeviceCodeCredential

# =========================
# PAGE SETUP & THEME
# =========================
st.set_page_config(page_title="Cloud Ops Monitor", page_icon="📊", layout="wide")

st.markdown("""
<style>
/* gradient page bg */
html, body { background: radial-gradient(1100px 600px at 0% 0%, #e9d5ff33, transparent),
                        radial-gradient(900px 500px at 100% 100%, #a7f3d033, transparent); }
.header {
  border-radius: 22px; padding: 2px;
  background: linear-gradient(90deg,#a78bfa,#60a5fa,#22d3ee);
  box-shadow: 0 20px 50px rgba(0,0,0,.12);
}
.header-inner {
  border-radius: 20px; padding: 18px 22px;
  background: rgba(255,255,255,.75); backdrop-filter: blur(10px);
}
[data-theme="dark"] .header-inner { background: rgba(2,6,23,.55); }
.card {
  border-radius: 16px; padding: 16px; border: 1px solid rgba(148,163,184,.25);
  background: rgba(255,255,255,.66);
}
[data-theme="dark"] .card { background: rgba(2,6,23,.45); }
.badge { font-size: 12px; padding: 2px 10px; border-radius: 999px; }
.badge-ok { background:#dcfce7; color:#065f46; }
.badge-warn { background:#fef3c7; color:#92400e; }
.badge-info { background:#e0f2fe; color:#075985; }
</style>
""", unsafe_allow_html=True)

st.markdown('<div class="header"><div class="header-inner">', unsafe_allow_html=True)
c1, c2, c3 = st.columns([3, 2, 2])
with c1:
    st.markdown("### 📊 **Cloud Ops Monitor**")
    st.caption("Sign in with Microsoft, paste an Azure Resource ID, and visualize live metrics.")
with c2:
    st.markdown('<div class="badge badge-info">Multi-user · Device Code login</div>', unsafe_allow_html=True)
with c3:
    st.markdown('<div class="badge badge-ok">Secure · No secrets stored</div>', unsafe_allow_html=True)
st.markdown('</div></div>', unsafe_allow_html=True)
st.write("")

# =========================
# CONFIG: APP REGISTRATION
# =========================
# Create an Entra ID App Registration (public client). Paste IDs below or set env vars.
CLIENT_ID = os.getenv("AZURE_CLIENT_ID", "").strip()
TENANT_ID = os.getenv("AZURE_TENANT_ID", "").strip()

# The Azure Resource Manager scope:
ARM_SCOPE = "https://management.azure.com/.default"

# Store auth/state in session
if "credential" not in st.session_state:
    st.session_state.credential = None
if "account" not in st.session_state:
    st.session_state.account = None  # we’ll hold the username once signed in


# =========================
# AUTH: DEVICE CODE FLOW
# =========================
def device_login() -> bool:
    """
    Starts Device Code login. Prompts user to visit microsoft.com/devicelogin and enter a code.
    Returns True if token acquired successfully.
    """
    if not CLIENT_ID or not TENANT_ID:
        st.error("Missing Azure App Registration. Set AZURE_CLIENT_ID and AZURE_TENANT_ID environment variables.")
        with st.expander("How to set"):
            st.code("export AZURE_CLIENT_ID=<your-app-client-id>\nexport AZURE_TENANT_ID=<your-tenant-id>", language="bash")
        return False

    message_box = st.empty()

    def _prompt(dc_info):
        # dc_info contains: user_code, verification_uri, message
        # Show a nice instruction for the user
        msg = dc_info.get("message") or f"Go to {dc_info.get('verification_uri')} and enter code {dc_info.get('user_code')}"
        message_box.info(msg)

    try:
        cred = DeviceCodeCredential(
            client_id=CLIENT_ID,
            tenant_id=TENANT_ID,
            prompt_callback=_prompt,
            enable_persistent_cache=True,
        )
        # Acquire a token to validate the flow
        token = cred.get_token(ARM_SCOPE)
        st.session_state.credential = cred
        # You can’t directly get username here; we’ll mark as signed in
        st.session_state.account = "Signed in"
        message_box.empty()
        st.success("You're signed in. You can now query your resources.")
        return True
    except Exception as e:
        st.error(f"Sign-in failed: {e}")
        return False


def get_access_token() -> str | None:
    """
    Returns a raw Bearer token string using the saved DeviceCodeCredential.
    """
    cred = st.session_state.credential
    if not cred:
        return None
    try:
        return cred.get_token(ARM_SCOPE).token
    except Exception as e:
        st.error(f"Token acquisition failed: {e}")
        return None


# =========================
# SIDEBAR: LOGIN + INPUTS
# =========================
with st.sidebar:
    st.subheader("Sign in")
    if st.session_state.credential is None:
        st.write("Sign in to Microsoft to access your Azure metrics.")
        if st.button("🔐 Sign in with Microsoft"):
            device_login()
    else:
        st.success("Signed in")

    st.subheader("Data Source")
    resource_id = st.text_input(
        "Azure Resource ID",
        placeholder="/subscriptions/<subId>/resourceGroups/<rg>/providers/<provider>/<type>/<name>",
        help="Get it with: az resource list -o table  or  az vm show -g <rg> -n <name> --query id -o tsv",
    )

    timespan_hours = st.slider("Time window (hours)", 1, 48, 12, help="Increase if you see empty results")

    st.divider()
    st.subheader("Help")
    st.caption("This app uses Device Code flow. Each visitor signs in with their own Microsoft account.\nNo secrets are stored on the server.")

# =========================
# METRICS FETCH
# =========================
def fetch_metrics(resource_id: str, metric_names: str, hours: int) -> pd.DataFrame:
    if not st.session_state.credential:
        raise RuntimeError("Not signed in. Click 'Sign in with Microsoft' in the sidebar.")

    token = get_access_token()
    if not token:
        raise RuntimeError("No token available. Try signing in again.")

    end = dt.datetime.utcnow()
    start = end - dt.timedelta(hours=max(1, hours))
    timespan = f"{start.isoformat()}Z/{end.isoformat()}Z"

    url = f"https://management.azure.com{resource_id}/providers/microsoft.insights/metrics"
    params = {
        "api-version": "2018-01-01",
        "metricnames": metric_names,
        "aggregation": "Average",
        "timespan": timespan,
        "interval": "PT5M",
    }
    headers = {"Authorization": f"Bearer {token}"}

    resp = requests.get(url, headers=headers, params=params, timeout=30)
    if resp.status_code != 200:
        try:
            body = resp.json()
        except Exception:
            body = resp.text
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.reason}\nURL: {resp.url}\nBody: {body}")

    payload = resp.json()
    rows = []
    for metric in payload.get("value", []):
        mname = metric.get("name", {}).get("value") or metric.get("name", {}).get("localizedValue") or "metric"
        for ts in metric.get("timeseries", []):
            for point in ts.get("data", []):
                ts_iso = point.get("timeStamp") or point.get("timestamp")
                avg = point.get("average")
                if ts_iso is None:
                    continue
                rows.append({"timestamp": ts_iso, "metric": mname, "Average": avg})

    if not rows:
        raise RuntimeError("Metrics API returned no datapoints. Try a longer time window, or verify the Resource ID and your permissions.")

    df = pd.DataFrame(rows)
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = df.sort_values("timestamp")
    # pivot: one column per metric
    df = df.pivot_table(index="timestamp", columns="metric", values="Average", aggfunc="first").reset_index()
    return df


# =========================
# MAIN CONTENT
# =========================
left, right = st.columns([2, 1])

with left:
    st.subheader("Live Metrics")
    if not resource_id:
        st.info("Paste a full Azure Resource ID in the sidebar to begin.")
    elif st.session_state.credential is None:
        st.warning("Please sign in first (sidebar).")
    else:
        try:
            df = fetch_metrics(
                resource_id=resource_id,
                metric_names="Percentage CPU,Available Memory Bytes",
                hours=timespan_hours
            )
            st.success("Metrics loaded.")

            st.dataframe(df.tail(30), use_container_width=True)

            # Chart CPU if available
            if "Percentage CPU" in df.columns:
                chart = (
                    alt.Chart(df)
                      .mark_line(point=False)
                      .encode(
                          x=alt.X("timestamp:T", title="Time"),
                          y=alt.Y("Percentage CPU:Q", title="CPU %", scale=alt.Scale(domain=[0, 100])),
                          tooltip=["timestamp:T", "Percentage CPU:Q"]
                      )
                      .properties(height=280)
                )
                st.altair_chart(chart, use_container_width=True)

            # Chart Memory if available
            if "Available Memory Bytes" in df.columns:
                mem = df[["timestamp", "Available Memory Bytes"]].copy()
                mem["Available Memory GB"] = mem["Available Memory Bytes"] / (1024**3)
                chart2 = (
                    alt.Chart(mem)
                      .mark_area(opacity=0.5)
                      .encode(
                          x=alt.X("timestamp:T", title="Time"),
                          y=alt.Y("Available Memory GB:Q", title="Available Memory (GB)"),
                          tooltip=["timestamp:T", "Available Memory GB:Q"]
                      )
                      .properties(height=220)
                )
                st.altair_chart(chart2, use_container_width=True)

        except Exception as e:
            import traceback
            st.error("Failed to load metrics.")
            st.code("".join(traceback.format_exception_only(type(e), e)))

with right:
    st.subheader("Quick Start")
    st.markdown("""
    1. Click **Sign in with Microsoft** (sidebar) and complete the Device Code flow.  
    2. Paste your resource’s **full ID**, e.g.:  
       ```
       /subscriptions/<subId>/resourceGroups/<rg>/providers/Microsoft.Compute/virtualMachines/<vmName>
       ```
    3. Adjust the **Time window** if needed.  
    4. Enjoy the charts ✨
    """)

    st.subheader("Tips")
    st.markdown("""
    - Verify your access with CLI:  
      ```
      az monitor metrics list --resource "<resourceId>" --metric "Percentage CPU" -o table
      ```
    - New resources may need a bigger window (12–24h) for datapoints.  
    - Works for **any Azure resource** that emits platform metrics (VMs, App Service, Storage, AKS, etc.).  
    """)

st.caption("Multi-user · Device Code login · No secrets stored · Azure Monitor Metrics via ARM")
