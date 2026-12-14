# BriefReady

Turns messy client requests (pasted text, PDFs, Word specs, email threads, call transcripts)
into a verified, living project brief — and then into a Statement of Work (PDF / DOCX).
Every Confirmed requirement is anchored to a verbatim quote; anything else is marked
**To be confirmed**.

## Run it

```bash
git clone <your-repo-url> && cd <repo>
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
export GEMINI_API_KEY="your-key"                        # or put it in .streamlit/secrets.toml
streamlit run app.py
```

The `app.py` entry point starts the UI in `briefready/ui/app.py`. The historical
`main.py` entry point remains available for existing local workflows.

`.streamlit/secrets.toml` (never commit this file):

```toml
GEMINI_API_KEY = "your-key"
# Optional backup account; attempted after eligible failures from the first key.
GEMINI_API_KEY_2 = "your-second-gemini-key"
AI_PRIMARY_PROVIDER = "gemini"
# Defaults to Gemini key failover. OpenAI is only used if explicitly selected.
AI_FALLBACK_PROVIDER = "gemini"  # use "openai" or "none" to override
# Optional, only needed when opting into OpenAI fallback:
# OPENAI_API_KEY = "your-openai-key"
OPENAI_MODEL = "gpt-4o-mini"
# optional
GEMINI_MODELS = "gemini-3.6-flash,gemini-3.5-flash"   # comma-separated, priority order
GEMINI_TEMPERATURE = "0.2"                             # empty string = model default
BRIEFREADY_TZ = "Asia/Kolkata"                         # timezone used for timestamps
```

On Streamlit Community Cloud, `packages.txt` installs a font so PDFs can print `₹`.
Without it the PDF falls back to ASCII (`INR`).

## Using it (no walkthrough needed)

1. **Documents & Request** → paste the client message and/or add files (PDF, DOCX, XLSX, CSV, EML, TXT, VTT/SRT) → *Analyze original request*. Use *Load sample request* to try it.
2. **Requirements** → Confirmed / Pending / Unclear / Missing cards with quotes and evidence locations (page, section, row, timestamp). Select requirement questions and gaps from **Brief Completeness**, then click **Draft client follow-up**; analysis does not draft a message automatically. Each card has **Reopen item** and **Override status** (a reason is required and logged).
3. **Change Requests** → paste a client reply → *Analyze this reply*. Changes are classified (new scope vs clarification), given an indicative effort/timeline delta and a draft change-order clause. Nothing enters scope until you press **Approve**.
4. **Outputs & Export** → follow-up questions (short, numbered, prioritised), project brief, **Statement of Work** (PDF / DOCX / Markdown; edit the text first and the download matches), JSON snapshot.

A refresh keeps your work (autosaved server-side for 6 hours, deleted by *Reset workspace*).
Use the JSON snapshot to keep a workspace permanently.

## How the guardrails work

The model proposes; plain Python verifies (`briefready_core.py`):

- quotes must exist verbatim in the source, otherwise the item cannot be Confirmed;
- a Confirmed item needs a real quote;
- an invitation or a named platform is not verified access;
- "will send later" phrases keep an item Pending (negation-aware);
- a reply can only promote an item with a verified quote from that reply, and cannot revoke a confirmation without one;
- items are de-duplicated; client-declined items are recorded and become SoW exclusions;
- the SoW lists only Confirmed baseline items and explicitly approved changes.

## Architecture

```text
app.py                         Streamlit entry point
main.py                        Compatibility launcher
briefready/
  ai/client.py                 Provider selection, caching, retries, key-safe errors
  ai/providers.py              Shared provider interface; Gemini/OpenAI adapters
  ai/prompts.py                Initial request prompt construction
  domain/requirements.py       Pydantic schemas and deterministic requirement rules
  domain/evidence.py           Quote verification and evidence attribution
  domain/scope.py              Scope matching and approval language rules
  services/analysis.py         Initial request analysis
  services/reply_analysis.py   Reply analysis and scope proposal workflow
  services/completeness.py     Evidence-based brief completeness audit
  services/sow.py              Confirmed baseline and approved-change SOW
  services/scope.py            Approval-gated scope state rebuilding
  services/snapshots.py        Snapshot serialization and restoration
  ingestion/parsers.py         File parsing and source location attribution
  infrastructure/workspace.py Autosave, cleanup, and browser restoration
  ui/app.py                    Streamlit app entry and workflow routing
  ui/requirements.py           Requirement board and completeness components
  ui/exports.py                Export download controls
briefready_core.py             Deterministic guardrails and snapshot primitives
briefready_export.py           Markdown, PDF, and DOCX generation
```

The AI client does not render UI, parsers retain evidence locations, and the
domain and service modules contain no Streamlit rendering. Stateful workflows
receive workspace state and explicit callbacks from the UI boundary. Deterministic
verification continues to use `briefready_core.py` as the shared rules foundation.
The original PDF/DOCX generator remains the single export implementation.

## Environment and configuration

Use Python 3.11 or newer, then install the dependencies from `requirements.txt` in a
virtual environment. Set `GEMINI_API_KEY` as an environment variable or in
`.streamlit/secrets.toml`. Gemini is the default primary. To fail over to a second
Google account, add `GEMINI_API_KEY_2`; the app uses it automatically and does not
need an OpenAI key. `GEMINI_FALLBACK_API_KEY` is also accepted as an alternate name.
OpenAI is opt-in: set `AI_FALLBACK_PROVIDER = "openai"` and `OPENAI_API_KEY` only if
you want to use it. `AI_PRIMARY_PROVIDER`, `AI_FALLBACK_PROVIDER`, and `OPENAI_MODEL`
are configurable as shown above. For Streamlit Community Cloud, configure each needed
key in that app's Secrets settings; local secrets do not transfer to the deployment.
Never commit the secrets file.

## Reliability

Per-request timeout, 60 s total budget across providers, Gemini-first fallback to a
second configured Gemini key, optional OpenAI fallback, Retry-After-aware bounded
retries, fast failure on invalid requests, per-request single-flight deduplication,
successful identical requests cached for an hour, and a brief failure cooldown to
avoid duplicate sends. Separate Gemini keys may fail over on authentication or quota
errors because they belong to separate accounts. Provider errors never include API
key values. Upload limits are 15 MB per file, 80 PDF pages, and 120,000 combined
extracted characters.

## Tests

```bash
python -m pytest -q
```

The suite uses **mocked provider clients** (no network or API key). It covers provider
selection/fallback and failure handling, deterministic rules, parsers, scope approvals,
exports, refresh/restore, and UI actions. It does not test real model quality or live
provider quota.

## Known limitations

- Scanned PDFs need OCR (not included).
- Effort/timeline numbers are AI estimates, always shown as preliminary.
- Model names in `GEMINI_MODELS` must exist for your key; the app skips unavailable ones.
- Not legal advice: review every SoW placeholder before sending.
- Autosave stores the workspace JSON in the server's temp folder; do not use real confidential data on a shared deployment.
