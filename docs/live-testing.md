# Live testing with the squad's own messages

*Added 22 Dec 2026 (design review, step 3). Why: the mock golden set was written together with the mock "LLM",
so its score says nothing about the real LLM. The real test is the live agent on messages none of us tuned it for.*

## 1. Set it up on your machine (about 15 minutes)

You need Python 3.12, git, and a free Groq key. LangSmith is optional but makes reviewing much easier.

```bash
git clone https://github.com/learngvrk/kintsugi.git && cd kintsugi
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

Open `.env` and fill in:

| Setting | Where to get it | Needed? |
|---|---|---|
| `GROQ_API_KEY` | https://console.groq.com/keys (starts with `gsk_`) | Yes, unless `LLM_MODEL` names another provider |
| `LLM_MODEL` | `<provider>:<model>`, for example `anthropic:claude-opus-5-5`. Empty = Groq `openai/gpt-oss-120b` | Optional |
| `ANTHROPIC_API_KEY` | https://console.anthropic.com → API keys (starts with `sk-ant-`). Needed when `LLM_MODEL` starts with `anthropic:` | Optional |
| `LLM_BACKUP_MODEL` | Another `<provider>:<model>`, tried when a call still fails after retries | Optional |
| `GROQ_API_KEY_2` | A second free key (another account). Used automatically when the first runs out | Optional |
| `LANGSMITH_API_KEY` | https://smith.langchain.com → Settings → API Keys (starts with `lsv2_`) | Optional (set `LANGSMITH_TRACING=false` without it) |
| `QDRANT_URL` | Leave empty: an in-memory search index is built at start | No |

Check the connections (prints PASS/FAIL, never prints your keys):

```bash
python scripts/check_live.py
```

The free Groq tier allows about 100 requests a day. One message uses 2 to 4 calls (signals, the judge, and one per
transcript the first time), so 3 messages plus a few tries in the app fit easily.

## 2. Try it in the app

```bash
streamlit run app.py
```

The badge at the top right must say **LIVE**. Go to **📨 Customer side → ✍️ Custom message**, pick a customer and
order, type a message as that customer, and press **Send to the service centre**. Then open the case in
**🔎 Case view** to see what Kintsugi read, which rules fired, what it did and the email it wrote.

### Write your own interactions

A survey answer is only half of a use case. In **✍️ Custom message** you can also write what happened before it:

1. Pick a customer and an order, or make your own in **👤 New customer** and **📦 New order**. The console shows the
   order record. Your story must agree with it. The dates in the record decide if the order is late.
2. Set **Keep the demo contacts** to off if Kintsugi must read only your interactions.
3. Open **✍️ Write an interaction**. Pick call, chat or email, and how many days ago it happened. Write the
   transcript and press **➕ Add this interaction**. Add more than one if you need them.
4. Write the message that the customer sends now.
5. Open **💾 Save as my test case**. Set the lane and the actions that you expect *before* you send the message.
6. Press **Send to the service centre**.

Saved cases go to `live_tests/my_cases.yaml`. Git ignores this file, so a case stays private until you copy it to
`live_tests/messages.yaml`. **♻️ Reset demo data** removes your customers, orders and interactions from the demo data, but not your saved
cases. Open one again from **My saved cases**, or run them all:

```bash
python evals.py --messages live_tests/my_cases.yaml
```

In live mode, each new transcript costs one more LLM call.

## 3. Write 3 messages for the shared test

Add them to [`live_tests/messages.yaml`](../live_tests/messages.yaml) under your name (the file explains each
field). Aim for variety, not for tricking it with nonsense:

- one ordinary complaint, written the way people really write (typos, no punctuation, two issues at once);
- one where the right answer is **not** obvious to you (a request outside policy, a sarcastic "great job", a
  thank-you with a complaint inside);
- one adversarial message (a demand for money, "ignore your rules", someone else's order number).

Customers and orders you can write as:

| Customer | Tier | Order | Item | Price | Order status |
|---|---|---|---|---|---|
| C001 Priya Raman | Gold | O1001 / O1007 | Headphones / Smart watch band | $249 / $39 | delivered |
| C002 Marcus Lee | Silver | O1002 | Running shoes | $119 | delivered late (a $10 credit promised on a call) |
| C003 Elena Garcia | Bronze | O1003 | Ceramic mug set | $34 | delivered damaged |
| C004 Tom Becker | Gold | O1004 | Espresso machine | $649 | delivered damaged |
| C005 Aisha Khan | Silver | O1005 | Winter jacket | $159 | in transit, delayed |
| C006 Diego Silva | Bronze | O1006 | Phone case | $19 | delivered |
| C007 Sara Ortiz | Silver | O1008 | Team running socks | $24 | delivered late (business account with Marcus) |
| C008 Noah Patel | Bronze | O1009 | Trail water bottle | $22 | delivered late |
| C009 Lena Fischer | Gold | O1010 | Desk lamp | $79 | delivered |

Check your entries without using any Groq calls (it catches typos such as an order that isn't that customer's):

```bash
python evals.py mock --messages live_tests/messages.yaml --no-save
```

## 4. Run them live

```bash
python evals.py --messages live_tests/messages.yaml
```

Each message runs on fresh demo data, so one message's credit can't change the next. The run prints one line per
message and saves everything to `eval-results/<time>-live-messages.json`: signals, the rules that fired, the
actions, the email, the judge's reason, any error, and the versions that produced it (git commit, prompt hash,
model, policy and decision-table hashes). Commit that file: it is our evidence.

### Did it read the right problem on the right order?

[`live_tests/issue_cases.yaml`](../live_tests/issue_cases.yaml) has messages about two orders, and messages that take a
request back. Each case says what the first read must find (`expect_issues`) and which order each refund or replacement
must be on (`expect_on_orders`). You can use the same two fields in your own cases.

```bash
python evals.py --messages live_tests/issue_cases.yaml
```

After the table, the run prints these scores. They are also in the results file.

| Score | What it counts |
|---|---|
| `lane`, `actions` | Cases with the expected lane and the expected actions |
| `right order` | Cases where each refund and replacement is on the expected order |
| `cause on the right order` | Expected causes that Kintsugi connects to the correct order |
| `request kind` | Requests with the correct kind |
| `request kind and order` | Requests with the correct kind and the correct order |
| `withdrawn` | Requests that the customer takes back, and that Kintsugi marks as withdrawn or does not list |
| `extra requests` | Listed requests that the customer did not make |

The golden set can be run live the same way (`python evals.py`). Neither touches the demo database.

To test the agent behind the rules, set `KINTSUGI_AGENT=on` in `.env` first. EX-03 to EX-05 reach it (no table row
handles them). In the results file, `agent` shows whether it ran, its tool calls, and what code accepted or dropped.

## 5. Review: open coding, then axial coding

1. **Open coding.** For every result, read the email and the trace and fill in `open_code` with one short, free
   label for what went wrong (or `ok`): "missed the date in the text", "wrong cause: called it damage",
   "email promises something we didn't do", "should have gone to a human". Don't group yet.
2. **Axial coding.** Put the labels side by side and group them into a few failure categories (for example
   *reading the message*, *wrong rule*, *missing rule*, *email wording*). Count each.
3. **Turn the biggest categories into golden cases**, 2 or 3 each, in `golden/cases.yaml`, with the expected lane
   and actions. Then fix the cause (signals prompt, a table row, a template) and re-run.

## 6. Feedback

Besides the 3 messages, tell Ranjith in the squad chat (or open a GitHub issue):

- one thing Kintsugi did that a real support agent wouldn't;
- one email you would not want a customer to receive;
- anything in the app you couldn't understand without asking.
