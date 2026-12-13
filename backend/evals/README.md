# Folio Q&A baseline

This suite captures behavior before changes to retrieval, prompts, or chat memory. It runs 32 questions through the normal `POST /api/books/ask` endpoint against six fictional catalog records. Keep the fixtures and cases fixed when comparing future versions. The evaluation process writes results locally. LangSmith receives traces only when the API process is configured for tracing.

## Enable tracing

In `backend/.env`, set the following values and restart FastAPI.

```dotenv
FOLIO_LANGSMITH_TRACING=true
LANGSMITH_API_KEY=<your LangSmith key>
LANGSMITH_PROJECT=folio-phase0
```

Install dependencies from `backend/requirements.txt` after updating the project. Set `LANGSMITH_ENDPOINT` if your LangSmith workspace uses a regional API endpoint. The default is `https://api.smith.langchain.com`. Use Folio’s flag to control this instrumentation. It works without enabling global LangChain auto-tracing.

Ask a normal question and open the `folio-phase0` tracing project. The `folio.qa` run contains spans for the path used, such as catalog ratings, vector retrieval, context preparation, generation, and the provider call. Spans capture timings, book IDs and similarity scores for retrieved chunks, model, prompt version, generation outcomes, and token counts when the provider reports them. Prompts, questions, answers, excerpts, and raw exception messages stay out of these spans.

## Capture the baseline

Run this from `backend/` with MongoDB available and your Gemini or Groq credentials configured. Start a separate instance with the isolated database and vector store shown below. The first seed may download the embedding model if it is absent from the local cache.

```powershell
$env:DATABASE_NAME = 'folio_phase0_eval'
$env:CHROMA_DB_PATH = './chroma_phase0_eval'
python -m evals.seed
python -m uvicorn main:app --port 8010
```

From another terminal in `backend/`:

```powershell
python -m evals.baseline --base-url http://127.0.0.1:8010 --report eval-reports/phase0.json
```

The report preserves each answer, its citations, elapsed time, model, expected facts, and per-check results. The automatic checks cover cited book IDs, book scope, expected wording, routing, and signs of abstention. Review `human_review.correct` and `human_review.grounded` using the references and excerpts before treating the report as an accuracy or hallucination score. A book-scoped rating request is included to capture the existing catalog-wide fallback. A context-dependent follow-up is included to capture the current stateless behavior.

Use a fresh server process when comparing runs because Q&A has an in-memory answer cache. Use the same provider and model for comparisons focused on RAG. If any calls fail, distinguish infrastructure failures from answer-quality failures before comparing reports.

Use `python -m evals.baseline --check-only` for offline suite validation. Use `--fail-on-checks` if you want failed checks to produce a nonzero exit status. It is off by default so known failures can be recorded as part of the baseline.

## Compare models and prompts

Use the same isolated fixture for each profile. Start a fresh backend for
each run and change one variable at a time. Set
`FOLIO_LLM_STRICT_PROVIDER=true` to surface missing credentials instead of
using the other provider. The active model and prompt version appear in
`/health`, and the evaluator writes them into each named report.

```powershell
$env:LLM_PROVIDER = 'groq'
$env:GROQ_MODEL = 'openai/gpt-oss-20b'
$env:FOLIO_QA_PROMPT_VARIANT = 'standard'
$env:FOLIO_LLM_STRICT_PROVIDER = 'true'
python -m uvicorn main:app --port 8010
```

With that server running, capture the comparison suite from another terminal:

```powershell
python -m evals.baseline --base-url http://127.0.0.1:8010 --held-out --profile 'Groq 20B standard' --report eval-reports/standard.json
```

Repeat with `FOLIO_QA_PROMPT_VARIANT=concise` or a different `GROQ_MODEL`, giving
each run a distinct profile name and report path. For Gemini, use
`LLM_PROVIDER=gemini` and `GEMINI_MODEL`.

```powershell
python -m evals.compare eval-reports/standard.json eval-reports/concise.json --output eval-reports/comparison.md
```

The comparison checks the dataset fingerprint, then shows the 32 original
questions and eight separate questions, the model-dependent cases, latency,
token usage, and disagreements. Keep the separate questions out of any
fine-tuning dataset. Consider tuning only after reviewing a recurring
generation failure on correctly retrieved evidence and collecting curated
training examples for it.
[Google Cloud training and validation data guidance](https://docs.cloud.google.com/gemini/platform/models/capabilities/tuning/supervised-tuning/prepare-data)
