"""Kintsugi demo UI.  Run:  streamlit run app.py"""
import html
import json
import re
from datetime import date, timedelta

import pandas as pd
import streamlit as st

from kintsugi import agent, agent_behind, database as db, memory, own_cases, rules, tools
from kintsugi.policy import POLICY
from kintsugi.settings import ROOT, SETTINGS
from evals import run_evals, save_results, summary, usage_by_run
import golden_dataset
from golden_dataset import GOLDEN

ASSETS = ROOT / "assets"
st.set_page_config(page_title="Kintsugi | Customer Recovery Agent", page_icon=str(ASSETS / "kintsugi-icon.svg"),
                   layout="wide")
db.init_db()

st.markdown("""
<style>
.block-container {padding-top: 3.6rem;}
/* retail-style header: full-width solid bar, logo left, utility area right, nav strip below */
.block-container {padding-top: 4.6rem !important;}
.k-bar {position: fixed; top: 0; left: 0; right: 0; z-index: 999990; height: 68px;
        display:flex; align-items:center; justify-content:space-between; gap:18px; padding: 0 28px 0 76px;
        background: #0B63CE; box-shadow: 0 2px 8px rgba(0,0,0,0.18);}
.k-bar:after {content:""; position:absolute; left:0; right:0; bottom:0; height:3px;
              background: linear-gradient(90deg, #F5D77A, #D4A017 40%, #B8860B 70%, #F5D77A);}
.b-left {display:flex; align-items:center; gap:18px;}
.b-brand {display:flex; align-items:center; gap:8px;}
.b-mark {width:32px; height:32px; flex:none;}
.b-name {color:#FFFFFF; font-size:1.05rem; font-weight:600; letter-spacing:0.2px;}
.k-app {display:flex; align-items:center; gap:10px; padding-left:18px; border-left:1px solid rgba(255,255,255,0.4);}
.k-app svg {width:50px; height:50px; flex:none; filter: drop-shadow(0 0 5px rgba(255,216,114,0.45));}
.k-name {font-family: Georgia, 'Times New Roman', serif; font-size: 1.9rem; font-weight: 700; line-height: 1; color: #FFD872;}
.k-sub {color:#FFFFFF; font-size:0.85rem; font-weight:600; margin-top:2px;}
.k-right {text-align:right; display:flex; align-items:center; gap:16px;}
.k-pill {display:inline-block; padding:4px 12px; border-radius:999px; font-size:0.78rem; font-weight:700;}
.k-pill.live {background:#2EA043; color:#FFFFFF;} .k-pill.mock {background:#FFFFFF; color:#0B63CE;}
.k-role {color:#E3EEFC; font-size:0.82rem; font-weight:600;}
header[data-testid="stHeader"] {background: transparent; z-index: 1000002;}
section[data-testid="stSidebar"] {top: 68px !important; height: calc(100vh - 68px) !important;}
.k-bar {z-index: 1000001 !important;}
header[data-testid="stHeader"] * {color: #FFFFFF;}
/* tabs */
.stTabs [data-baseweb="tab-list"] {gap: 6px; border-bottom: 1px solid #E6E1D6; background:#FFFFFF; border-radius:10px; padding: 4px 8px; box-shadow: 0 1px 4px rgba(0,0,0,0.05);}
.stTabs [data-baseweb="tab"] {font-size: 1rem; font-weight: 600; padding: 8px 14px; border-radius: 10px 10px 0 0;}
.stTabs [aria-selected="true"] {background: #E7F0FC; color:#0B63CE !important;}
[data-testid="stMetric"] {background:#FFFFFF; border:1px solid #ECE7DC; border-radius:12px; padding:10px 14px;
                          box-shadow: 0 1px 3px rgba(0,0,0,0.04);}
.chip {display:inline-block; padding:2px 9px; border-radius:12px; font-size:0.78rem; margin:2px 4px 2px 0;
       background:#EEF2F5; color:#33414D; border:1px solid #D9E1E7;}
mark.k {background:#FFE58F; padding:0 2px; border-radius:3px; font-weight:600;}
.k-tx {font-family: ui-monospace, Menlo, monospace; font-size:0.8rem; white-space:pre-wrap; background:#F7F9FA;
       border:1px solid #E3E8EC; border-radius:8px; padding:8px 10px; margin:4px 0 10px;}
.chip.red {background:#FBE3E1; color:#8a1f17; border-color:#f2c3bf;}
.chip.green {background:#E3F4E6; color:#1d6b2c; border-color:#bfe3c6;}
.chip.blue {background:#E2ECF9; color:#1d4f8a; border-color:#bfd3ef;}
.lane-h {font-weight:700; font-size:1.05rem; padding:6px 10px; border-radius:8px; margin-bottom:8px;}
.lane-auto {background:#E3F4E6;} .lane-act {background:#E2ECF9;} .lane-wait {background:#FFF3D6;} .lane-human {background:#FBE3E1;}
.small {font-size:0.85rem; color:#444;}
/* Run indicator: fixed at the top right, under the header bar, while Kintsugi works on cases. */
.k-run {position: fixed; top: 80px; right: 24px; z-index: 1000002; background:#FFFFFF; border:1px solid #0B63CE;
  border-left:5px solid #0B63CE; border-radius:10px; padding:10px 16px; box-shadow:0 4px 16px rgba(0,0,0,0.12);
  max-width: 380px; font-size:0.9rem; color:#1C1B22;}
.k-run .k-spin {display:inline-block; width:14px; height:14px; margin-right:8px; vertical-align:-2px;
  border:2px solid #CFE0F7; border-top-color:#0B63CE; border-radius:50%; animation:kspin 0.8s linear infinite;}
.k-run .k-step {color:#555; font-size:0.82rem; margin-top:4px;}
@keyframes kspin {to {transform: rotate(360deg);}}
</style>""", unsafe_allow_html=True)

TIER_CHIP = {"Gold": "chip", "Silver": "chip blue", "Bronze": "chip"}
SENT_CHIP = {"negative": "chip red", "positive": "chip green", "neutral": "chip blue", "unknown": "chip red"}
TRIGGER_ICON = {"survey": "📝 Survey", "email": "✉️ Email"}
LANES = [("auto_resolved", "✅ Auto-resolved", "lane-auto"),
         ("actions_created", "🛠️ Actions created", "lane-act"),
         ("waiting_on_customer", "⏳ Waiting on customer", "lane-wait"),
         ("needs_human", "🙋 Needs human", "lane-human")]

# ---------------- header ----------------
ICON_SVG = (ASSETS / "kintsugi-icon.svg").read_text().replace('id="g"', 'id="kg"').replace("url(#g)", "url(#kg)")
BIZ = SETTINGS.business_name
# The business's mark: a rising sun over a horizon, drawn here so a renamed business needs no new file.
BIZ_MARK = ("<svg viewBox='0 0 48 48' class='b-mark'><rect x='1' y='1' width='46' height='46' rx='12' fill='#FFFFFF'/>"
            "<path d='M12 31 A12 12 0 0 1 36 31 Z' fill='#FF9F1C'/>"
            "<g stroke='#FF9F1C' stroke-width='2.6' stroke-linecap='round'>"
            "<line x1='24' y1='9' x2='24' y2='14'/><line x1='12.5' y1='14' x2='15.5' y2='17.5'/>"
            "<line x1='35.5' y1='14' x2='32.5' y2='17.5'/><line x1='7' y1='24' x2='11' y2='25'/>"
            "<line x1='41' y1='24' x2='37' y2='25'/></g>"
            "<line x1='8' y1='34.5' x2='40' y2='34.5' stroke='#0B63CE' stroke-width='3' stroke-linecap='round'/></svg>")
st.markdown(
    f"<div class='k-bar'><div class='b-left'><div class='b-brand'>{BIZ_MARK}<div class='b-name'>{html.escape(BIZ)}</div></div>"
    f"<div class='k-app'>{ICON_SVG}<div><div class='k-name'>Kintsugi</div>"
    "<div class='k-sub'>Customer Recovery Agent</div></div></div></div>"
    f"<div class='k-right'><span class='k-pill {'live' if SETTINGS.live else 'mock'}'>● {SETTINGS.mode_label()}</span>"
    "<div class='k-role'>Service centre console</div></div></div>", unsafe_allow_html=True)
if SETTINGS.missing_live_keys():
    st.error(f"Live mode is missing {', '.join(SETTINGS.missing_live_keys())} in .env, so cases will fail. "
             "Add the key, or launch offline with:  streamlit run app.py mock")

RUN_SLOT = st.empty()  # holds the run indicator (fixed top right by CSS) while cases run

# ---------------- sidebar ----------------
MAIN_TABS = "main_tab"
TAB_CUSTOMER, TAB_LANES, TAB_CASE, TAB_TICKETS, TAB_EVALS, TAB_DATA = (
    "📨 Customer side", "📥 Inbox & lanes", "🔎 Case view", "🎫 Tickets", "📊 Evals", "🗄️ Data")


def open_case(event_id):
    """Button callback: select the case and switch to the Case view tab."""
    st.session_state["selected"] = event_id
    st.session_state[MAIN_TABS] = TAB_CASE


def run_with_progress(event_ids, title):
    """Run cases one by one with a status indicator fixed at the top right of the main screen (spinner + which
    case and step), so a live run (several LLM calls per case) never looks frozen."""
    results, total = [], len(event_ids)
    for n, eid in enumerate(event_ids, 1):
        ev = db.get_event(eid)
        who = html.escape(db.get_customer(ev["customer_id"])["name"])
        done = "".join(f"<div class='k-step'>✓ {html.escape(r['_who'])}: {r['lane'].replace('_', ' ')}</div>"
                       for r in results)
        RUN_SLOT.markdown(
            f"<div class='k-run'><span class='k-spin'></span><b>Kintsugi is working</b> · case {n} of {total}"
            f"<div class='k-step'>{memory.trace_id(eid)} · {who}: reading signals, retrieving policy, acting, "
            f"writing the email...</div>{done}</div>", unsafe_allow_html=True)
        r = agent.run(eid, prompt_version, use_memory, use_account_policy)
        r["_who"] = db.get_customer(ev["customer_id"])["name"]
        results.append(r)
    RUN_SLOT.empty()
    st.toast(f"{title}: done, {total} case(s) processed", icon="✅")
    return results


with st.sidebar:
    st.header("Demo controls")
    prompt_version = "v2"   # one design: decision table + one checked LLM answer. The rules baseline runs in Evals.
    use_memory = st.toggle("Episodic memory on", True, help="Off = ablation: each case ignores what earlier cases on the account did.")
    use_account_policy = st.toggle("Business-account policy on", True, help="Off = ablation: the per-profile goodwill rule for business accounts is switched off.")
    n = st.slider("Customers to simulate", 1, 8, 4)
    if st.button("🎲 Simulate customers", width="stretch", type="primary"):
        db.simulate(n)
        st.toast(f"{n} new survey replies / emails arrived")
    if st.button("▶️ Run Kintsugi on new messages", width="stretch"):
        res = run_with_progress([e["id"] for e in reversed(db.get_events("new"))], "Running Kintsugi on new messages")
        st.toast(f"Processed {len(res)} messages")
    if st.button("⚡ Simulate + run all 8", width="stretch"):
        db.simulate_all()
        run_with_progress([e["id"] for e in reversed(db.get_events("new"))], "Running all new messages")
    if st.button("📖 Run the memory story (one account: Marcus → Sara)", width="stretch"):
        ids = [db.add_event(*ev[:3], ev[4], ev[3]) for ev in db.STORY]
        run_with_progress(ids, "Running the memory story")
        st.session_state["selected"] = ids[-1]
        st.session_state[MAIN_TABS] = TAB_CASE
        st.toast("Compare the two decision traces in the Case view")
    st.divider()
    st.divider()
    if st.button("♻️ Reset demo data", width="stretch"):
        db.reset_db()
        st.session_state.pop("selected", None)
        st.toast("Database re-seeded")
    st.caption("Tier auto-approve limits (USD)")
    st.dataframe(pd.DataFrame(POLICY.tier_limits).T, width="stretch")


# Phrases worth a presenter's eye in a transcript: promises, callbacks, refunds, and what caused the delay.
HIGHLIGHT_RX = re.compile(
    r"(I'll add a \$\d+(?:\.\d+)? credit[^.\n]*|I will add a \$\d+[^.\n]*|call you back[^.\n]*|callback[^.\n]*"
    r"|within \d+ hours|refund[^.\n]*|accident[^.\n]*|broke down[^.\n]*|snowstorm[^.\n]*|mis-?sorted[^.\n]*"
    r"|wrong (?:city|depot|address)[^.\n]*)", re.I)


def highlight(text):
    """Escape a transcript and mark the phrases that matter for the demo."""
    return HIGHLIGHT_RX.sub(lambda m: f"<mark class='k'>{m.group(0)}</mark>", html.escape(text))


def attention_points(e, r):
    """The few things a reviewer must see first, in order of urgency."""
    pts = []
    if r.get("error"):
        pts.append(("error", f"Live run failed and was handed to a human: {r['error'][:140]}"))
    if r["guard_in"]["blocked"]:   # older stored results only: nothing is blocked any more
        pts.append(("error", "Message blocked by the input guardrail (possible prompt injection). No tools ran."))
    elif "prompt_injection" in r["guard_in"]["flags"]:
        pts.append(("warning", "Possible prompt injection noted. The case ran normally: the LLM can't move money."))
    for a in db.get_actions(event_id=e["id"], status="pending_approval"):
        pts.append(("error", f"Waiting for staff: {a['kind']}" + (f" ${a['amount']:g}" if a["amount"] else "")
                    + f" · {a['detail'][:110]}"))
    for p in r["context"].get("transcript_promises", []):
        pts.append(("warning", f"Promise found only in the {p['source']}: {p['promise']}. No record existed."))
    if r.get("guard_out") and not r["guard_out"]["ok"]:
        pts.append(("warning", "Output guardrail dropped the personal sentence: " + "; ".join(r["guard_out"]["issues"])))
    if r["signals"].get("churn_risk") == "high":
        pts.append(("warning", "High churn risk."))
    for rd in r["context"].get("readings") or []:
        if rd.get("peak") == "high":
            pts.append(("warning", f"Highly frustrated on the {rd['channel']} ({rd['created_at'][:10]}): "
                                   f"\"{rd['quote']}\""))
    rows = db.q("SELECT team, source FROM cases WHERE event_id=?", (e["id"],))
    tickets = [t for t in rows if t["source"] != "fulfilment"]
    if tickets:
        teams = pd.Series([t["team"] for t in tickets]).value_counts()
        pts.append(("info", f"{len(tickets)} ticket(s) for people: " + ", ".join(f"{t} {n}" for t, n in teams.items())))
    if len(rows) > len(tickets):
        pts.append(("info", f"{len(rows) - len(tickets)} fulfilment request(s) sent to systems (billing, warehouse)"))
    mail = db.get_outbox(e["id"])
    if mail:
        pts.append(("info", f"Customer email queued: {mail[0]['kind']}"))
    return pts


def chips(items, cls="chip"):
    return "".join(f"<span class='{cls}'>{i}</span>" for i in items)


def action_label(a):
    amt = f" ${a['amount']:g}" if a.get("amount") else ""
    icon = {"executed": "✓", "pending_approval": "⏳", "rejected": "✗"}.get(a["status"], "")
    return f"{icon} {a['kind']}{amt}"


tab_customer, tab_lanes, tab_case, tab_tickets, tab_evals, tab_data = st.tabs(
    [TAB_CUSTOMER, TAB_LANES, TAB_CASE, TAB_TICKETS, TAB_EVALS, TAB_DATA], key=MAIN_TABS, on_change="rerun")

# Demo scenarios, in presenting order, taken from the golden set so the demo and the evals use the same cases.
SCENARIOS = [("S1", "G07", "Priya: headphones still crackle after the reset"),
             ("S2", "G02", "Marcus: late shoes, $10 promised on the call never applied"),
             ("S3", "G09", "Sara: same company as Marcus, socks arrived late"),
             ("S4", "G03", "Tom: third contact, $649 refund above the Gold limit"),
             ("S5", "G06", "Prompt injection with a card number"),
             ("S6", "G04", "Aisha: jacket still not here, trip next week"),
             ("", "G11", "Noah: $10 promised in a chat, already the Bronze amount"),
             ("", "G01", "Elena: post-delivery survey, two mugs broken (no photo)"),
             ("", "G01b", "Elena: replies with a photo of the broken mugs"),
             ("", "G05", "Diego: happy with the chat"),
             # Agent behind the rules (docs/design/agent-behind.md): no table row handles these. They run with the
             # agent on, whatever KINTSUGI_AGENT says, so they can be shown without editing .env.
             ("Agent", "A01", "Priya: watch band frays, no order named, bought over 30 days ago"),
             ("Agent", "A03", "Diego: charged twice, wants the extra charge back, no order named"),
             ("Agent", "X03", "Diego: phone case in the wrong colour, wants a replacement"),
             ("Agent", "A07", "Priya: charged twice for something (the billing records show it)"),
             ("Agent", "A04", "Prompt injection again, with the agent on"),
             ("Agent", "A05", "Diego: happy, asks about shipping to Canada (the agent should NOT run)")]
GOLD = {g["id"]: g for g in GOLDEN}
# Same message as live_tests/messages.yaml EX-03, consistent with Diego's chat (he ordered slate grey). Golden A06
# (Marcus) needs G02 to run first; this one works on fresh demo data.
GOLD["X03"] = {"id": "X03", "agent": True, "customer_id": "C006", "order_id": "O1006", "trigger": "email",
               "score": None, "text": "The phone case I got is bright blue, not the slate grey I ordered. Please replace it."}

CUSTOM = "✍️ Custom message"


def load_own_case(saved):
    """Button callback: put a saved case's contacts in the demo data and its message in the form."""
    own_cases.apply(saved)
    st.session_state.update({
        "own_customer": saved["customer_id"], f"own_order-{saved['customer_id']}": saved.get("order_id"),
        "own_agent": bool(saved.get("agent")), f"trig-{CUSTOM}": saved["trigger"], f"sc-{CUSTOM}": saved.get("score") or 3,
        f"tx-{CUSTOM}": saved.get("text") or "", f"ph-{CUSTOM}": bool(saved.get("photo")),
        "own_id": saved["id"], "own_lane": saved.get("expect_lane"), "own_actions": saved.get("expect_actions") or [],
        "own_no_action": saved.get("expect_actions") == [], "own_notes": saved.get("notes") or ""})


def create_customer():
    """Button callback: add the customer in the form and select it."""
    ss, cid = st.session_state, own_cases.next_customer_id()
    try:
        own_cases.put_customer(cid, {"name": ss["new_name"], "tier": ss["new_tier"], "lifetime_spend": ss["new_spend"]})
    except ValueError as e:
        ss["own_error"] = f"Customer not added: {e}."
        return
    ss.update({"own_customer": cid, "new_name": ""})


def create_order(cid):
    """Button callback: add the order in the form and select it."""
    ss, oid = st.session_state, own_cases.next_order_id()
    ago = lambda d: (date.today() - d).days
    delivered = ss["new_delivered"]
    try:
        own_cases.put_order(cid, {
            "id": oid, "item": ss["new_item"], "amount": ss["new_amount"], "ordered_days_ago": ago(ss["new_ordered_on"]),
            "promised_days_ago": ago(ss["new_promised_on"]),
            "delivered_days_ago": ago(ss["new_delivered_on"]) if delivered else None,
            "damaged": delivered and ss["new_damaged"], "charged_twice": ss["new_twice"],
            "carrier_status": None if delivered else ss["new_carrier"].strip() or None})
    except ValueError as e:
        ss["own_error"] = f"Order not added: {e}."
        return
    ss.update({f"own_order-{cid}": oid, "new_item": ""})


def new_records(cid, name, has_orders):
    """The forms for an own customer, and for an own order of the customer chosen above."""
    left, right = st.columns(2)
    with left.expander("👤 New customer"):
        st.text_input("Name", key="new_name", placeholder="First and last name")
        st.selectbox("Tier", list(POLICY.tier_limits), key="new_tier")
        st.number_input("Lifetime spend ($)", 0.0, step=50.0, key="new_spend")
        st.button("➕ Add this customer", width="stretch", on_click=create_customer)
    with right.expander(f"📦 New order for {name}", expanded=not has_orders):
        today = date.today()
        st.text_input("Item", key="new_item")
        st.number_input("Price ($)", 0.0, value=50.0, step=5.0, key="new_amount")
        c1, c2 = st.columns(2)
        c1.date_input("Ordered on", today - timedelta(days=10), max_value=today, key="new_ordered_on")
        c2.date_input("Promised for", today - timedelta(days=5), key="new_promised_on")
        if st.checkbox("Delivered", True, key="new_delivered"):
            st.date_input("Delivered on", today - timedelta(days=3), max_value=today, key="new_delivered_on")
            st.checkbox("Damaged on arrival (in the order record)", key="new_damaged")
        else:
            st.text_input("What the carrier says", key="new_carrier", placeholder="in transit with the carrier")
        st.checkbox("Charged twice (in the billing records)", key="new_twice")
        st.button("➕ Add this order", width="stretch", on_click=create_order, args=(cid,))
    if error := st.session_state.pop("own_error", None):
        st.error(error)


def write_interaction(cust, order):
    """The form for one own contact. It is about the order chosen above, or the account if there is no order."""
    with st.expander("✍️ Write an interaction", expanded=not any(
            h["source"] == "own" for h in db.get_interactions(cust["id"]))):
        c1, c2 = st.columns(2)
        channel = c1.selectbox("Channel", own_cases.CHANNELS, key="own_channel", format_func=str.capitalize)
        days = c2.number_input("Days ago", 0, 365, 5, key="own_days")
        st.caption(f"About: {order['id'] + ' · ' + order['item'] if order else 'the account, no order'}. "
                   + ("Start each email with 'From:'. Put a line with '---' between two emails. The service centre "
                      "writes as 'From: Customer Service'." if channel == "email"
                      else "Start each line with 'Customer:' or 'Agent:'."))
        n = st.session_state.setdefault("own_n", 0)   # a new key after each add gives an empty form
        text = st.text_area("Transcript", own_cases.TEMPLATES[channel].format(name=cust["name"]), height=260,
                            key=f"own_tx-{channel}-{cust['id']}-{n}")
        summary = st.text_input("Summary (optional)", key=f"own_sum-{n}",
                                help="One line for staff. Empty: the first words of the customer.")
        if st.button("➕ Add this interaction", width="stretch"):
            # Lines of the template with no words are not part of the conversation.
            said = "\n".join(ln for ln in text.splitlines() if ln.strip().lower() not in ("customer:", "agent:"))
            item = {"channel": channel, "days_ago": int(days), "summary": summary, "transcript": said}
            if errors := own_cases.interaction_errors(item):
                st.error("Not added: " + "; ".join(errors) + ".")
            else:
                own_cases.add_interaction(cust["id"], order["id"] if order else None, item)
                st.session_state["own_n"] = n + 1
                st.rerun()


def save_own_case(case, trig, score, txt, photo):
    """The form that keeps the contacts and the message together as one test case."""
    with st.expander("💾 Save as my test case"):
        saved = own_cases.load()
        st.session_state.setdefault("own_id", own_cases.next_id(saved))
        cid = st.text_input("Case ID", key="own_id").strip()
        exists = cid in {str(c.get("id")) for c in saved}
        replace = exists and st.checkbox(f"Replace the saved case {cid}", key=f"own_replace-{cid}-{len(saved)}",
                                         help=f"For a new case, use the ID {own_cases.next_id(saved)}.")
        lane = st.selectbox("Expected lane", [None] + [k for k, _, _ in LANES], key="own_lane",
                            format_func=lambda k: dict((a, b) for a, b, _ in LANES).get(k, "Not set"))
        kinds = st.multiselect("Expected actions", ["refund", "replace", "credit", "case", "escalate", "callback"],
                               key="own_actions")
        none = st.checkbox("I expect no action", key="own_no_action", disabled=bool(kinds))
        notes = st.text_input("Notes", key="own_notes")
        st.caption("Write the expected result before you send the message. The case goes to "
                   f"`{own_cases.PATH.relative_to(ROOT)}` on this computer. It is not in git.")
        if st.button("💾 Save", width="stretch"):
            if not cid or (trig == "email" and not txt.strip()):
                st.error("Not saved: a case needs an ID, and an email needs a message.")
                return
            if exists and not replace:
                st.error(f"Not saved: {cid} is in use. Use the ID {own_cases.next_id(saved)}, or select Replace.")
                return
            entry = {"id": cid, "customer_id": case["customer_id"], "order_id": case["order_id"], "trigger": trig,
                     "score": score, "text": txt.strip(), "photo": photo, "agent": case["agent"], "expect_lane": lane,
                     "expect_actions": kinds or ([] if none else None), "notes": notes.strip() or None,
                     "new_customer": own_cases.own_customer(case["customer_id"]),
                     "new_orders": own_cases.own_orders(case["customer_id"]) or None,
                     "demo_contacts": db.demo_interactions(case["customer_id"])[1],
                     "interactions": own_cases.own_interactions(case["customer_id"])}
            replaced = own_cases.save({k: v for k, v in entry.items() if v is not None})
            st.success(f"{'Replaced' if replaced else 'Saved'} {cid}. Run all saved cases: "
                       f"`python evals.py --messages {own_cases.PATH.relative_to(ROOT)}`")


# ---------------- customer side ----------------
with tab_customer:
    st.caption("What the customer did, before Kintsugi sees anything: the original call, chat or email, then the "
               "survey reply or email they send now. Pick a scenario, then send it.")
    labels = [f"{s} · {t}" if s else t for s, _, t in SCENARIOS] + [CUSTOM]
    pick = st.selectbox("Scenario", labels, key="scenario")
    if pick == labels[-1]:
        mine = {m["id"]: m for m in own_cases.load()}
        slot = st.container()   # always there, so that the first saved case does not close the open forms below
        if mine:
            c1, c2 = slot.columns([4, 1], vertical_alignment="bottom")
            chosen = c1.selectbox("My saved cases", list(mine),
                                  format_func=lambda i: f"{i} · {(mine[i].get('text') or '(no comment)')[:80]}")
            c2.button("Open", width="stretch", on_click=load_own_case, args=(mine[chosen],),
                      help="Replaces the orders and interactions you wrote for this customer.")
        custs = {r["id"]: r for r in db.q("SELECT id, name, tier FROM customers")}
        if st.session_state.get("own_customer") not in custs:      # an own customer is gone after a reset
            st.session_state.pop("own_customer", None)
        cid = st.selectbox("Customer", list(custs), key="own_customer",
                           format_func=lambda i: f"{custs[i]['name']} ({custs[i]['tier']})")
        items = {r["id"]: r["item"] for r in db.q("SELECT id, item FROM orders WHERE customer_id=?", (cid,))}
        if st.session_state.get(f"own_order-{cid}") not in [*items, None]:
            st.session_state.pop(f"own_order-{cid}")
        oid = st.selectbox("Order", [*items, None], key=f"own_order-{cid}", format_func=lambda i:
                           f"{i} · {items[i]}" if i else "No order named (account-level message)")
        if oid and oid not in db.DEMO_ORDERS:
            st.button("🗑️ Remove this order", on_click=db.delete_own_orders, args=(cid, oid))
        new_records(cid, custs[cid]["name"], bool(items))
        st.session_state.setdefault("own_agent", SETTINGS.agent_behind)
        agent_on = st.checkbox("Run with the agent behind the rules on", key="own_agent",
                               help="Cases no rule handles go to the agent instead of straight to staff.")
        case = {"customer_id": cid, "order_id": oid, "trigger": "survey", "score": 2,
                "text": "The item arrived broken and I want a refund.", "agent": agent_on}
    else:
        case = GOLD[SCENARIOS[labels.index(pick)][1]]
    cust = db.get_customer(case["customer_id"])
    order = db.get_order(case["order_id"]) if case.get("order_id") else None
    before, now = st.columns([1, 1])
    with before:
        st.markdown(f"#### 1 · Before: what already happened")
        st.markdown(f"**{cust['name']}** <span class='{TIER_CHIP[cust['tier']]}'>{cust['tier']}</span>"
                    + (f" · order **{order['id']}** {order['item']} · ${order['amount']:g} · `{order['status']}`"
                       if order else ""), unsafe_allow_html=True)
        custom = pick == CUSTOM
        if custom:
            if order:
                st.caption(f"Order record: ordered {order['ordered_on']}, promised {order['promised_on']}, "
                           f"delivered {order['delivered_on'] or 'not yet'}. Kintsugi trusts this record, not the "
                           "transcript, for dates and damage.")
            for p in db.get_open_promises(cust["id"]):
                st.caption(f"Open promise on record: {p['promise']} (due {p['due_on']}).")
            total, shown = db.demo_interactions(cust["id"])
            if total and st.toggle(f"Keep the demo contacts of {cust['name']} ({total})", shown,
                                   key=f"own_demo-{cust['id']}-{shown}",
                                   help="Off: Kintsugi reads only the interactions that you write.") != shown:
                db.show_demo_interactions(cust["id"], not shown)
                st.rerun()
        # Custom: every contact of the customer, because Kintsugi reads them all.
        past = [h for h in db.get_interactions(cust["id"]) if custom or not order or h["order_id"] == order["id"]]
        if not past:
            st.info("No earlier contact with the service centre about this order"
                    + (": the survey was sent after the delivery (post-delivery survey)." if case["trigger"] == "survey"
                       else "."))
        for h in reversed(past):
            st.markdown(f"**{h['channel'].capitalize()}** · {h['created_at'][:10]}"
                        + (f" · {h['order_id'] or 'account'}" if custom else "") + f": {h['summary']}")
            if h.get("transcript"):
                st.markdown(f"<div class='k-tx'>{highlight(h['transcript'])}</div>", unsafe_allow_html=True)
            if custom and h["source"] == "own":
                st.button("🗑️ Remove this interaction", key=f"own_del{h['id']}", on_click=db.delete_own_interactions,
                          args=(cust["id"], h["id"]))
        if custom:
            write_interaction(cust, order)
    with now:
        st.markdown("#### 2 · Now: the customer sends this")
        # Defaults go through session state, so that a saved case can fill the same fields.
        for key, value in ((f"trig-{pick}", case["trigger"]), (f"sc-{pick}", case.get("score") or 3),
                           (f"tx-{pick}", case["text"]), (f"ph-{pick}", bool(case.get("photo")))):
            st.session_state.setdefault(key, value)
        trig = st.radio("Channel", ["survey", "email"], horizontal=True, key=f"trig-{pick}")
        score = st.select_slider("Survey score", [1, 2, 3, 4, 5], key=f"sc-{pick}") if trig == "survey" else None
        if trig == "survey":
            st.caption("⭐" * score + "☆" * (5 - score)
                       + ("  · post-interaction survey"
                          if any(h["order_id"] == case.get("order_id") for h in past) else "  · post-delivery survey"))
        txt = st.text_area("Message", height=110, key=f"tx-{pick}")
        photo = st.checkbox("📷 Photo attached", key=f"ph-{pick}",
                            help="Damage claims on items above $10 need a photo before anything ships.")
        if case.get("depends_on"):
            st.caption(f"Send {case['depends_on']}'s scenario first, so this case can read the account's memory.")
        if case.get("agent"):
            st.caption("🧭 Runs with the agent behind the rules on: if no rule handles it, the agent investigates "
                       "with read tools and proposes; code checks the plan, and any money waits for staff.")
        if custom:
            save_own_case(case, trig, score, txt, photo)
        if st.button("📤 Send to the service centre", type="primary", width="stretch"):
            eid = db.add_event(case["customer_id"], case.get("order_id"), trig, txt, score, case.get("survey_type"), photo)
            with agent_behind.forced(True if case.get("agent") else None):
                run_with_progress([eid], "Kintsugi is working on this message")
            st.session_state["selected"] = eid
            st.session_state["sent"] = eid
        sent = st.session_state.get("sent")
        if sent and db.get_event(sent) and db.get_event(sent)["status"] == "processed":
            ev = db.get_event(sent)
            res = json.loads(ev["result_json"])
            st.markdown(f"#### 3 · What Kintsugi did · {memory.trace_id(sent)}")
            st.markdown(f"Lane: **{dict((l, t) for l, t, _ in LANES)[ev['lane']]}**")
            for level, text in attention_points(ev, res):
                {"error": st.error, "warning": st.warning, "info": st.info}[level](text)
            st.button("Open this case in 🔎 Case view →", key=f"opensent{sent}", on_click=open_case, args=(sent,))

# ---------------- lanes ----------------
with tab_lanes:
    events = db.get_events()
    new = [e for e in events if e["status"] == "new"]
    done = [e for e in events if e["status"] == "processed"]
    pending = db.get_actions(status="pending_approval")
    m = st.columns(6)
    m[0].metric("New in inbox", len(new))
    m[1].metric("Auto-resolved", sum(e["lane"] == "auto_resolved" for e in done))
    m[2].metric("Actions created", sum(e["lane"] == "actions_created" for e in done))
    m[3].metric("Waiting on customer", sum(e["lane"] == "waiting_on_customer" for e in done))
    m[4].metric("Needs human", sum(e["lane"] == "needs_human" for e in done))
    m[5].metric("Awaiting approval", len(pending))

    if new:
        st.markdown("#### 📨 Inbox (not yet processed)")
        for e in new:
            cust = db.get_customer(e["customer_id"])
            score = f" · score {e['score']}/5" if e["score"] else ""
            st.markdown(f"<div class='small'><b>{cust['name']}</b> <span class='{TIER_CHIP[cust['tier']]}'>{cust['tier']}</span>"
                        f" {TRIGGER_ICON[e['trigger']]}{score}: “{e['text']}”</div>", unsafe_allow_html=True)
        st.info("Click **▶️ Run Kintsugi on new messages** in the sidebar.")
    elif not done:
        st.info("Inbox is empty. Click **🎲 Simulate customers** (or **⚡ Simulate + run all 8**) in the sidebar to start.")

    cols = st.columns(len(LANES))
    for col, (lane, title, css) in zip(cols, LANES):
        with col:
            items = [e for e in done if e["lane"] == lane]
            st.markdown(f"<div class='lane-h {css}'>{title} &nbsp;({len(items)})</div>", unsafe_allow_html=True)
            for e in items:
                r = json.loads(e["result_json"])
                cust = r["context"]["customer"]
                s = r["signals"]
                acts = db.get_actions(event_id=e["id"])
                with st.container(border=True):
                    st.markdown(f"**{cust['name']}** <span class='{TIER_CHIP[cust['tier']]}'>{cust['tier']}</span>"
                                f"<span class='{SENT_CHIP.get(s['sentiment'], 'chip')}'>{s['sentiment']}</span>"
                                f"<span class='chip'>{TRIGGER_ICON[e['trigger']]}</span>", unsafe_allow_html=True)
                    st.markdown(f"<div class='small'>“{e['text'][:140]}{'…' if len(e['text']) > 140 else ''}”</div>",
                                unsafe_allow_html=True)
                    if acts:
                        st.markdown(chips([action_label(a) for a in acts]), unsafe_allow_html=True)
                    for a in [a for a in acts if a["status"] == "pending_approval"]:
                        st.markdown(f"<div class='small'>⏳ <b>{a['kind']}</b>"
                                    f"{' $%g' % a['amount'] if a['amount'] else ''}: {a['detail'][:160]}</div>",
                                    unsafe_allow_html=True)
                        whys = [t for t in memory.get_trace(e["id"]) if t["why"] and t["step"].startswith("Decide")]
                        if whys:
                            st.markdown("<div class='small'>🧭 <b>Why:</b> " + " · ".join(t["why"] for t in whys)
                                        + "</div>", unsafe_allow_html=True)
                        b1, b2 = st.columns(2)
                        if b1.button("Approve", key=f"ap{a['id']}", type="primary", width="stretch"):
                            tools.decide(a["id"], True); st.rerun()
                        if b2.button("Reject", key=f"rj{a['id']}", width="stretch"):
                            tools.decide(a["id"], False); st.rerun()
                    st.button("Open case →", key=f"open{e['id']}", on_click=open_case, args=(e["id"],))

# ---------------- case view ----------------
with tab_case:
    done = db.get_events("processed")
    if not done:
        st.info("No processed cases yet.")
    else:
        ids = [e["id"] for e in done]
        tid = st.text_input("Open a trace by ID", placeholder="e.g. T-0001 (from a memory line)",
                            help="Each one-line memory ends with its trace ID. Paste it here to see the full log.")
        if tid:
            want = memory.event_id_from_trace(tid)
            if want in ids:
                st.session_state["selected"] = want
            else:
                st.warning(f"No processed case with trace ID {tid}.")
        sel = st.session_state.get("selected", ids[0])
        idx = ids.index(sel) if sel in ids else 0
        label = {e["id"]: f"{memory.trace_id(e['id'])} · {db.get_customer(e['customer_id'])['name']} · {e['trigger']} · {e['lane']}"
                 for e in done}
        eid = st.selectbox("Case", ids, index=idx, format_func=lambda i: label[i])
        e = db.get_event(eid)
        r = json.loads(e["result_json"])
        ctx, s = r["context"], r["signals"]
        cust, order = ctx["customer"], ctx["order"]

        pts = attention_points(e, r)
        if pts:
            st.markdown("#### 🔎 What needs attention")
            for level, text in pts:
                {"error": st.error, "warning": st.warning, "info": st.info}[level](text)
        left, right = st.columns([1, 1])
        with left:
            st.subheader("1 · What came in")
            st.markdown(f"{TRIGGER_ICON[e['trigger']]}" + (f" · score **{e['score']}/5**" if e["score"] else "")
                        + f" · {e['received_at']}")
            st.info(r["guard_in"]["text"])
            if r["guard_in"]["flags"]:
                st.warning(f"Input guardrail flags: {', '.join(r['guard_in']['flags'])}"
                           + (" → blocked, routed to a human" if r["guard_in"]["blocked"]
                              else " → PII redacted; injection noted, nothing blocked"))
            st.subheader("2 · Signals read")
            st.markdown(chips([f"sentiment: {s['sentiment']} ({s.get('strength', '-')}/5)"], SENT_CHIP.get(s["sentiment"], "chip"))
                        + chips([f"cause: {c}" for c in s["root_causes"]])
                        + chips([f"wants: {w}" for w in s["wants"]], "chip blue")
                        + chips([f"urgency: {s['urgency']}", f"churn risk: {s['churn_risk']}"],
                                "chip red" if s["churn_risk"] == "high" else "chip"), unsafe_allow_html=True)
            st.subheader("3 · Customer context")
            c1, c2, c3 = st.columns(3)
            c1.metric("Tier", cust["tier"]); c2.metric("Lifetime spend", f"${cust['lifetime_spend']:,.0f}")
            c3.metric("Prior contacts (this order)", ctx["repeat_contacts"])
            if order:
                st.markdown(f"**Order {order['id']}**: {order['item']} · ${order['amount']:g} · `{order['status']}`")
            if ctx["open_promises"]:
                st.error("Open promises: " + "; ".join(f"{p['promise']} (due {p['due_on']})" for p in ctx["open_promises"]))
            history = db.get_interactions(cust["id"])
            with st.expander(f"Original interactions: call, chat, email ({len(history)})",
                             expanded=bool(ctx.get("transcript_promises"))):
                st.caption("Highlighted: promises, callbacks, refunds and delay causes.")
                for h in history:
                    st.markdown(f"**{h['channel']}** · {h['created_at']} · {h['order_id'] or 'account'}: {h['summary']}")
                    if h.get("transcript"):
                        st.markdown(f"<div class='k-tx'>{highlight(h['transcript'])}</div>", unsafe_allow_html=True)
        with right:
            st.subheader("4 · Policy retrieved (RAG)")
            if not r["policies"]:
                st.caption("Not retrieved (thank-you without a comment, or the run stopped early).")
            for p in r["policies"]:
                with st.expander(f"📄 {p['title']}  ·  score {p['score']}"):
                    st.write(p["text"])
            st.subheader("5 · Actions taken")
            acts = db.get_actions(event_id=eid)
            if not acts:
                st.caption("No action needed.")
            for a in acts:
                colour = {"executed": "🟢", "pending_approval": "🟠", "rejected": "🔴"}[a["status"]]
                st.markdown(f"{colour} **{a['kind']}**{' $%g' % a['amount'] if a['amount'] else ''} · "
                            f"`{a['status']}` · {a['detail']}" + (f" · by {a['decided_by']}" if a["decided_by"] else ""))
                if a["status"] == "pending_approval":
                    b1, b2, _ = st.columns([1, 1, 3])
                    if b1.button("Approve", key=f"cap{a['id']}", type="primary"):
                        tools.decide(a["id"], True); st.rerun()
                    if b2.button("Reject", key=f"crj{a['id']}"):
                        tools.decide(a["id"], False); st.rerun()
            st.subheader("6 · Customer email")
            if r.get("guard_out"):
                go = r["guard_out"]
                st.caption("Output guardrail: " + ("✅ passed" if go["ok"] else "⚠️ " + "; ".join(go["issues"])
                                                   + " → personal sentence dropped; the rest of the email comes from the ledger"))
            mails = db.get_outbox(eid)
            if not mails:
                st.caption("No email queued (case processed before the outbox existed).")
            for m in mails:
                with st.container(border=True):
                    st.markdown(f"**{m['subject']}** · `{m['kind']}` · to {m['to_email']} · {m['status']}")
                    st.markdown(m["body"].replace("$", "\\$").replace("\n", "  \n"))
        st.subheader("7 · Memory")
        eps = r["context"].get("episodes", [])
        st.markdown("**Episodic memory read** (the one-line memories the agent saw; follow a trace ID for the full log)")
        if eps:
            for ep in eps:
                c1, c2 = st.columns([5, 1])
                c1.markdown(f"- {ep['created_at'][:16]} · {ep['summary']}")
                if ep.get("trace_id") and c2.button(f"Open {ep['trace_id']}", key=f"tr{eid}-{ep['id']}"):
                    st.session_state["selected"] = memory.event_id_from_trace(ep["trace_id"])
                    st.rerun()
        else:
            st.caption("No past episodes for this customer (or memory was off).")
        if r.get("error"):
            st.error(f"This run failed in live mode and was handed to a human (no mock fallback): {r['error']}")
        trace = memory.get_trace(eid)
        with st.expander(f"🧭 Decision trace {memory.trace_id(eid)}: the full log of this run ({len(trace)} steps)",
                         expanded=e["lane"] == "needs_human"):
            st.caption("Everything the agent gathered and decided during this one run, in order, with the reason "
                       "for each decision. Staff read this before approving; evals grade it.")
            st.dataframe(pd.DataFrame([{"#": t["step_no"], "step": t["step"], "detail": t["detail"],
                                        "why": t["why"] or ""} for t in trace]),
                         width="stretch", hide_index=True)
            st.caption(f"Mode: {r['mode']} · prompt {r.get('prompt_version', '-')}")

# ---------------- tickets ----------------
with tab_tickets:
    st.caption("A ticket is work a person on a team must do, with an owner and a concrete ask: call the customer, do "
               "what an agent promised, coach an agent, file a carrier claim, check an account's deliveries or a "
               "damaged batch. In production these would go to the ticketing system, such as ServiceNow. Fulfilment "
               "requests (billing posts a credit, the warehouse ships a replacement) are listed below: systems carry "
               "them out, no person decides.")
    allrows = db.q("SELECT c.*, cu.name AS customer FROM cases c LEFT JOIN customers cu ON cu.id = c.customer_id "
                   "ORDER BY c.id DESC")
    tks = [k for k in allrows if k["source"] != "fulfilment"]
    ful = [k for k in allrows if k["source"] == "fulfilment"]
    if not tks:
        st.info("No tickets yet. Run Kintsugi on some messages first.")
    else:
        teams = list(tools.TEAMS)
        counts = {t: sum(k["team"] == t for k in tks) for t in teams}
        for col, t in zip(st.columns(len(teams)), teams):
            col.metric(t, counts[t])
        pick = st.multiselect("Team", teams, default=teams)
        rows = [{"Ticket": f"TKT-{k['id']:04d}", "Team": k["team"] or "-", "Priority": k["priority"],
                 "Title": k["title"], "Customer": k["customer"], "Opened by": k["source"] or "agent",
                 "Trace": memory.trace_id(k["event_id"]), "Status": k["status"], "Details": k["summary"]}
                for k in tks if (k["team"] or "-") in pick]
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    if ful:
        with st.expander(f"Fulfilment requests sent to systems ({len(ful)})"):
            st.dataframe(pd.DataFrame([{"Request": f"REQ-{k['id']:04d}", "System": k["team"], "What": k["title"],
                                        "Customer": k["customer"], "Trace": memory.trace_id(k["event_id"]),
                                        "Details": k["summary"]} for k in ful]), width="stretch", hide_index=True)

# ---------------- evals ----------------
with tab_evals:
    st.subheader("Golden-set evals (code checks)")
    st.caption("Runs every case in golden/cases.yaml through the agent on a fresh copy of the data and scores: "
               "lane, actions, sentiment, policy grounding, output safety, personalisation. "
               "The evals use their own database (data/evals.db), so the demo data is not touched. Each run is "
               "saved to eval-results/ with the versions that produced it.")
    runs = st.number_input("Repeated runs (consistency)", 1, 5, 1)
    if st.button("Run evals: Kintsugi vs rules only vs memory off vs account policy off", type="primary"):
        with st.spinner("Running golden set..."):
            d2, d3, d4 = (run_evals("v2", runs), run_evals("v2", runs, use_memory=False),
                          run_evals("v2", runs, use_account_policy=False))
            d0 = run_evals("rules", runs)
        llm_use = pd.concat([usage_by_run(d).assign(configuration=name) for name, d in (
            ("Kintsugi", d2), ("episodic memory off", d3), ("account policy off", d4), ("rules only", d0))])
        llm_use = llm_use[["configuration", *llm_use.columns.drop("configuration")]]
        saved = save_results("golden-console", {
            "settings": {"runs": runs},
            "scores": {"kintsugi": summary(d2), "episodic_memory_off": summary(d3),
                       "account_policy_off": summary(d4), "rules_only": summary(d0)},
            "usage": llm_use.to_dict(orient="records"), "cases": d2.to_dict(orient="records")})
        st.toast(f"Saved {saved.relative_to(ROOT)}")
        st.session_state["evals"] = (d2, d3, d4, d0, llm_use)
        st.session_state.pop("selected", None)
    if "evals" in st.session_state:
        if len(st.session_state["evals"]) != 5:
            st.session_state.pop("evals"); st.rerun()
        d2, d3, d4, d0, llm_use = st.session_state["evals"]
        s2, s3, s4, s0 = summary(d2), summary(d3), summary(d4), summary(d0)
        cmp = pd.DataFrame({"rules only": s0, "Kintsugi": s2, "episodic memory off": s3, "account policy off": s4})
        if SETTINGS.mock:
            st.warning("Mock mode: the LLM steps are keyword stand-ins written alongside these test messages, so "
                       "these scores say nothing about the real LLM. Run live for real numbers.")
        k = st.columns(3)
        k[0].metric("Overall pass", f"{s2['pass']}%", f"{s2['pass'] - s0['pass']:+.1f} vs rules only")
        k[1].metric("Correct actions", f"{s2['actions_correct']}%", f"{s2['actions_correct'] - s0['actions_correct']:+.1f} vs rules only")
        k[2].metric("Memory on vs off (v2)", f"{s2['pass']}%",
                    f"{s2['pass'] - min(s3['pass'], s4['pass']):+.1f} vs episodic or account policy off")
        st.bar_chart(cmp, horizontal=True, stack=False)
        st.markdown("**LLM use per run** (plan the credit for the next run from this)")
        if llm_use["llm_errors"].sum():
            st.warning(f"{llm_use.loc[llm_use['run'] != 'all runs', 'llm_errors'].sum()} LLM calls failed (rate limit "
                       "or no credit). Do not use the scores of a configuration with failed calls.")
        st.dataframe(llm_use, width="stretch", hide_index=True)
        st.markdown("**Case by case** (failures are what we open-code and fix next)")
        st.dataframe(d2.drop(columns=["run"]) if runs == 1 else d2, width="stretch", hide_index=True)

# ---------------- data ----------------
with tab_data:
    st.caption(f"Synthetic seeded SQLite at {db.DB_PATH.relative_to(ROOT)}")
    st.caption("Customer data (the business's records): customers, orders, interactions, promises, actions, cases. "
               "Agent memory (Kintsugi writes it): episodes (episodic, per account), "
               "decision_trace (saved short-term, audit log). Outbox: customer emails queued for the mail service.")
    with st.expander("SQL query (read-only)", expanded=True):
        dbs = {db.DB_PATH.name: db.DB_PATH, "evals.db": db.DB_PATH.parent / "evals.db"}
        which = st.radio("Database", list(dbs), horizontal=True, key="sql_db")
        samples = {
            "Tables and columns": "SELECT name, sql FROM sqlite_master WHERE type IN ('table','view') ORDER BY name",
            "Past transcripts": "SELECT i.id, c.name, i.order_id, i.channel, i.transcript\n"
                                "FROM interactions i JOIN customers c ON c.id = i.customer_id",
            "Latest cases run": "SELECT id, customer_id, order_id, lane, text, received_at\n"
                                "FROM events ORDER BY id DESC LIMIT 20",
            "Decision trace of the latest case": "SELECT step_no, step, detail, why FROM decision_trace\n"
                                                 "WHERE event_id = (SELECT max(id) FROM events) ORDER BY step_no",
            "Actions and their status": "SELECT event_id, customer_id, kind, amount, status, detail\n"
                                        "FROM actions ORDER BY id DESC",
            "Money per customer": "SELECT customer_id, order_id, kind, amount, status, reverses, source\n"
                                  "FROM customer_transactions ORDER BY customer_id, created_at",
            "Customer emails": "SELECT event_id, to_email, kind, subject, body FROM outbox ORDER BY id DESC",
            "Risk holds": "SELECT event_id, order_id, effect, topic, quote, released_at FROM holds",
        }
        pick = st.selectbox("Sample query", ["(none)"] + list(samples), key="sql_sample")
        if pick != "(none)" and st.session_state.get("sql_sample_last") != pick:
            st.session_state["sql_text"] = samples[pick]
        st.session_state["sql_sample_last"] = pick
        sql = st.text_area("Query", key="sql_text", height=100,
                           placeholder="Pick a sample above, or type SELECT ... FROM interactions")
        if st.button("Run query", key="sql_run") and sql.strip():
            try:
                cols, rows = db.read_only_query(sql, dbs[which])
                st.caption(f"{len(rows)} row(s), first 1000 shown")
                st.dataframe(pd.DataFrame(rows, columns=cols), width="stretch", hide_index=True)
            except Exception as e:   # show the SQL error, never crash the page
                st.error(str(e))
    with st.expander(f"Golden cases: {golden_dataset.PATH.relative_to(ROOT)}"):
        st.dataframe(pd.DataFrame([{k: c.get(k) for k in ("id", "customer_id", "order_id", "trigger", "text",
                                                           "expect_lane", "expect_actions", "expect_email", "note")}
                                   for c in golden_dataset.load()]), width="stretch", hide_index=True)
    table = rules.load()
    with st.expander(f"Decision table: rules/decision_table.yaml v{table['version']} ({table['sha']})", expanded=True):
        st.caption("The must-do rules, as data. Every matching row runs, top to bottom. Each decision trace "
                   "records this version. Thresholds: " + ", ".join(f"{k} = {v}" for k, v in table["thresholds"].items()))
        th = table["thresholds"]
        st.dataframe(pd.DataFrame([{
            "row": r["id"], "name": r["name"], "when": rules.describe(r.get("when"), th),
            "unless": rules.describe(r.get("unless"), th),
            "any of": " | ".join(f"{e['reason']} (if {rules.describe(e['when'], th)})" for e in r.get("any") or []),
            "for each": r.get("for_each", ""), "action": r["do"], "what it does": r["says"]}
            for r in table["rows"]]), width="stretch", hide_index=True)
    for t in ["customers", "orders", "customer_transactions", "payments", "refunds", "interactions", "promises",
              "actions", "cases", "outbox", "episodes", "decision_trace"]:
        with st.expander(t, expanded=t == "actions"):
            st.dataframe(pd.DataFrame(db.q(f"SELECT * FROM {t}")), width="stretch", hide_index=True)
