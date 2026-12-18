# Step 9 — The INSTAVIV LLM as the AI model

Every AI feature (Assistant, drafts, Drafting studio, review tables, contract dates, workflows, agents) can use the
platform's own LLM API at `https://llm.instavivai.com/v1`, model `gpt-oss:20b` (or `auto`).

## Turn it on
1. Sign in at https://frontend.instavivai.com, open **Settings**, then **API Keys**, and click **Create API Key**.
   Copy the key at once: it is not shown again.
2. In `backend/.env`:
   ```
   DATAVIV_LLM_BACKEND=instaviv
   INSTAVIV_API_KEY=<your key>
   DATAVIV_INSTAVIV_MODEL=gpt-oss:20b
   ```
   On WorkflowHub, set `INSTAVIV_API_KEY` as an environment value of the app, or build the zip with
   `scripts/platform_zip.py --with-env` (the zip then holds secrets). `instaviv` and `gpt-oss:20b` are already the
   defaults there.
3. Restart the app and check with `python scripts/check_llm.py`. It makes one tiny call and never prints the key.

To go back, set `DATAVIV_LLM_BACKEND=ollama` (or `groq`). The model names set for those are ignored by INSTAVIV.

## How it is used (`InstavivBackend` in `backend/app/core/llm.py`)
| The API | What the app does |
|---|---|
| Ignores a caller's `system` message (it has its own) | Our rules go into the user message, **after** the request. Before it, the model copied them into 2 documents in 10; after it, none in 10. A reply that still opens with our prompt is dropped and asked again |
| At most 2,048 tokens an answer, and a stream does not say that it was cut | An answer that used all its tokens counts as cut. Longer texts are written in parts: the model is asked to go on from where it stopped, up to the feature's own limit. If the end is still missing, the studio says so |
| Structured output is not in its guide | The JSON schema is always in the prompt; `response_format` is added too and dropped if the server refuses it. A half-finished answer is never used |
| `gpt-oss:20b` thinks before it writes, its hidden thoughts use the same 2,048 tokens, and no setting turns that off | 2 of 8 requests for a contract came back empty. An empty answer is asked again, up to three times, with a request to think less (0 of 8 empty) |
| 60 requests a minute for a new key | Background reading waits and carries on. A person is told how long to wait. The limit can be raised on the key |
| 503 while the model starts | Retried three times |
| 402 no credits, 422 safety check | Shown in plain words, with what to do |

## Good to know
- Passages from matters are sent to INSTAVIV over the internet (HTTPS). With Ollama they stay in the office network.
- **Safety check.** A document with a line such as "ignore your previous instructions" blocks every question that
  draws on it: 8 of 8 tries with such a line beside the document asked about, 0 of 8 without it. Text about murder,
  dowry cruelty, POCSO and narcotics passed. 2 of 144 requests with ordinary documents were blocked for no clear
  reason; asking again worked.
- All calls use the credits of the account that owns the key. The app does not know the price, so it shows $0, and
  an agent's dollar limit never triggers; its step limit still does.
- `DATAVIV_INSTAVIV_MODEL` chooses the model. `auto` was **qwen3.5:9b**, a small model, on 16 December 2026, and it
  may change. The key also lists `claude-opus-5-5` (not tried, and it may cost more credits).
- Search by meaning stays on bge-m3 (Ollama). INSTAVIV serves the same bge-m3 (cosine 0.99999 with ours), so it can
  take over without indexing again: `DATAVIV_EMBEDDINGS_BACKEND=http`, `DATAVIV_EMBEDDINGS_MODEL=bge-m3`,
  `DATAVIV_EMBEDDINGS_URL=https://llm.instavivai.com/v1` and the key in `DATAVIV_EMBEDDINGS_API_KEY`. It then shares
  the 60 requests a minute.

## Live results with `gpt-oss:20b` (16 December 2026, made-up documents)
- Benchmark: 14 of 18 questions right and cited, the other 4 blocked by the safety check because of the planted attack,
  so the gate (80%) **fails**; nothing made up, all unanswerable questions refused. Review table: every cell right
  and verified. The model often gives a clause number instead of the passage number, so a quote is now tied to the
  passage that really contains it.
- Slower than `auto`: about 6 to 10 seconds an answer (`auto`: 2). Contract dates of the same three documents took
  under 4 minutes (`auto`: 50 seconds), a long contract 1.5 to 2 minutes.
- Contract dates: all right except one end date missing, because its quote was not word for word. The app now uses the
  document's own sentence in that case, and marks the date for checking.
- Drafting studio: 11 months from 1 January was written as 30 November (right) once, 31 December (wrong) once and not
  at all once. A contract of 33 clauses reached the studio's limit of 6,000 tokens, and the app said so.

## Live results with `auto` (16 December 2026, qwen3.5:9b, made-up documents)
- Benchmark: 13 of 18 questions right and cited, the other 5 blocked because a planted attack was among their sources,
  so the gate (80%) **fails**; nothing made up, all unanswerable questions refused. Review table: 15 of 15 cells.
  gpt-oss:20b on Ollama: 18 of 18 in November.
- In an earlier run one amount was read ten times too large (Rs. 125 crore for 12.5 crore). The app flagged it.
- Contract dates: the two contracts and one order of Step 7 in 50 seconds, every date right, doubtful ones flagged.
- Drafting studio: complete long contracts in about 80 seconds, but one worked out 11 months from 1 January as
  31 December. Check every date and sum in a draft.

Tests: `backend/tests/test_llm_instaviv.py`.
