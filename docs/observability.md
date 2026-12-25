# Observability (LangSmith tracing)

Every run of the support graph can be traced in [LangSmith](https://eu.smith.langchain.com):
which nodes ran, what each LLM call received and returned, how long each step took and how
many tokens it used. Tracing is **off by default** and always off in tests.

![A LangSmith trace of one support-graph run](images/langsmith-tracing.png)

## Turn it on

In `backend/.env` (never committed):

```
LANGSMITH_TRACING=true
LANGSMITH_ENDPOINT=https://eu.api.smith.langchain.com
LANGSMITH_API_KEY=<key>
LANGSMITH_PROJECT=ecommerce-dev
```

- The account is in the **EU region** (the shop is in Finland). A key only works with the API
  URL of the region it was created in, and the URL must have no trailing slash.
- The key is a **tracing-only (write-only) key** with an expiry date: if it leaks, nobody can
  read the traces with it, only send new ones.

Pydantic-settings loads `.env` into `Settings`, but the LangSmith SDK reads `os.environ`.
`app/tracing.py` copies the values over at startup (API and scripts), and only when tracing is
enabled **and** a key is set. A missing key leaves tracing off instead of failing every request.
`tests/conftest.py` forces `LANGSMITH_TRACING=false`, so tests never send data.

## What a run looks like

Each run is named `support-graph`, tagged with the command (`start`, `resume`, `confirm`) and
the environment, and carries `thread_id` in its metadata. LangSmith groups the turns of one
conversation by `thread_id`, so a cancellation (question, then confirmation) reads as one thread.

In a typical turn the two LLM calls (`extract_intent` and `respond`) take almost all of the
time (about 0.2 s and 0.4 s with `openai/gpt-oss-20b` on Groq) and about 800 tokens in total;
every other node is plain Python and takes milliseconds.

## Debugging with traces

Work backwards from the wrong answer:

1. Open `respond` -> ChatGroq -> Input and read the **FACTS**. Wrong or vague facts mean a bug
   in the code; correct facts with a wrong answer mean a prompt or model problem.
2. Open `extract_intent` -> Output to see the `Intent` (kind and order id). A wrong branch
   usually starts here.
3. Try a prompt change in the LangSmith playground before changing `llm.py`.
4. Save the run to a dataset: it becomes a regression case for the evaluation suite.

## Privacy

Traces contain the customer's messages and the prompts sent to the LLM. The graph keeps names
and emails out of the state and the prompts, and run metadata holds ids only, but a customer
can still type personal data into the chat. For real customers this would need masking of
inputs and outputs before sending, a data processing agreement with the tracing provider, and
a short retention period. The demo uses seeded test data only.
