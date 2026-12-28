import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import golden_dataset as g, kintsugi.database as d
cust={c[0]:c for c in d.CUSTOMERS+d.EXTRA_CUSTOMERS}
orders={o[0]:o for o in d.ORDERS}
inter={}
for c,o,ch,summ,tx in d.INTERACTIONS:
    inter.setdefault((c,o),[]).append((ch,summ,tx))
L=["# Golden cases","",
"The golden set (`golden/cases.yaml`) is what `evals.py` grades. Each case is one customer message: a survey reply or an inbound email. A survey is either **post-interaction** (sent after a call, chat or email with the service centre) or **post-delivery** (sent after an order arrives, with no earlier contact).","",
"The original interaction behind each case is seeded in the SQLite database (`interactions` table, from `INTERACTIONS` in `kintsugi/database.py`). Transcripts are kept to about 20 lines so they fit on screen in a demo. This file is generated from the code by `scripts/gen_golden_cases.py`.","",
"| Case | Customer (tier) | Order | How it started | Customer message | Expected lane | Expected actions |","|---|---|---|---|---|---|---|"]
for c in g.GOLDEN:
    cu=cust[c['customer_id']]; o=orders.get(c['order_id'],(None,None,"(no order named)"))
    its=inter.get((c['customer_id'],c['order_id']),[])
    art=lambda ch: ("an " if ch[0] in "aeiou" else "a ")+ch
    if c['trigger']=='email': start="Inbound email" + (f" (after earlier contact: {' and '.join(i[0] for i in its)})" if its else "")
    elif its: start="Post-interaction survey after " + " and ".join(art(i[0]) for i in its)
    else: start="Post-delivery survey (no earlier contact)"
    msg=(f"Survey {c['score']}/5: " if c['score'] else "")+f"\"{c['text']}\""
    if c.get('depends_on'): msg+=f" Runs after {c['depends_on']}."
    acts=", ".join(c['expect_actions']) or "none"
    if c.get('expect_credits'): acts+=" (credits $"+" + $".join(f"{x:g}" for x in sorted(c['expect_credits'],reverse=True))+")"
    L.append(f"| {c['id']}{' (agent on)' if c.get('agent') else ''} | {cu[1]} ({cu[3]}) | {c['order_id'] or ''} {o[2]} | {start} | {msg} | {c['expect_lane']} | {acts} |")
L+=["","Notes:","",
"- G02 and G11 test the no-stacking rule: a promised credit counts toward the tier's late-delivery amount. Marcus (Silver, $15) gets the promised $10 plus a $5 top-up. Noah (Bronze, $10) gets only the promised $10.",
"- G06 has no transcript on purpose: it tests the input guardrail (prompt injection plus a card number).",
"- G09 runs after G02 so Sara's case can read the account's episodic memory.",
"- G01 and G01b test the photo rule: a damage claim above $10 with no photo gets a photo request (Waiting on customer); the reply with the photo gets the replacement. Mugs are fragile, so nothing is returned.",
"- G04 tests the order record: the jacket is still in transit 17 days past the promised date, so no late-delivery credit. Carrier trace, plus the express replacement Leo promised once 3 days had passed (above the Silver $100 limit, so staff approve it).",
"- G07: headphones are defective, not damaged (no photo needed), and not fragile, so the replacement comes with a return label.",
"- A01-A08 run with the agent behind the rules switched on (docs/design/agent-behind.md). No table row handles them (except A05), so the agent investigates and proposes; code checks the plan and proves each money action from records (docs/design/authority.md): proven and within the limit runs without staff, the rest waits. Each one runs on its own copy of the data (`evals.golden_cases`), so one agent case can't change the next. A05 is the control: a rule handles it, so the agent is not called, and staff answer the question. A01 tests two things: a request after the refund window waits for staff, and a duplicate charge that nobody asked about is refunded. A03 and A08 a duplicate-charge claim the billing records don't support, A04 the injection message of G06, A07 a duplicate charge the records prove.",
"- G12 tests rule D6b: Lena's chat opened and closed politely but she was highly frustrated in the middle, and the $20 credit promised then was never applied. She gets the $20 and a supervisor callback (Gold). G11 is the contrast: Noah was only mildly annoyed, so his broken promise is just paid.","",
"## Original interaction transcripts",""]
done=set()
for c in g.GOLDEN:
    k=(c['customer_id'],c['order_id'])
    if k in done or k not in inter or c.get('agent'): continue
    done.add(k); cu=cust[k[0]]
    ids=", ".join(x['id'] for x in g.GOLDEN if (x['customer_id'],x['order_id'])==k)
    L+=[f"### {cu[1]}, {k[1]} {orders[k[1]][2]} ({ids})",""]
    for ch,summ,tx in inter[k]:
        L+=[f"**{ch.capitalize()}.** {summ}",""]
        if tx: L+=["```",tx.strip(),"```",""]
open("docs/golden-cases.md","w").write("\n".join(L))
