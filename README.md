# Folio

Folio is a book discovery app, ebook reader, and citation-backed Q&A platform. Find books by title or author, open eligible editions in the browser, and ask questions about the text you’re reading.

**[Open the live app](https://folio-books.onrender.com/)** · [System design](#system-design) · [Run locally](#run-locally) · [Deployment](#deployment-and-observability)

The live demo runs on Render Free and may take a moment to wake after inactivity. Sign in with Google to use hosted Ask AI, save chats, or import a book into the library.

## What Folio does

| Area | What you can do |
| --- | --- |
| **Library and Discover** | Search the Folio catalog or look up books in Open Library by title, author, subject, or ISBN. Import an exact edition and index its catalog description when available. |
| **Read** | Search Project Gutenberg and Internet Archive together by title and author. Open eligible text editions or public-domain and openly licensed PDFs directly in Folio. Each result links to its source edition. |
| **Ask AI** | Ask story questions from a selected ebook or text-readable PDF, look up background information with Wikipedia, or ask about catalog facts and descriptions. Folio labels its evidence and shows citations when it has supporting passages. |
| **My Account** | Sign in with Google to keep a reading shelf, reopen saved chats, set spoiler and genre preferences, and opt in to search history. Catalog and discovery chats can refer to shortlisted books in follow-up turns. |

### Try a full-book summary

1. Open [Pride and Prejudice in the Folio reader](https://folio-books.onrender.com/read/1342?format=text).
2. Select **Ask AI about this edition**, then **Summarize the whole book (includes spoilers)**.
3. Open any citation to see the supporting passage. This Gutenberg edition has a curated synopsis with **14 citations** checked against the loaded text across the opening, middle, and ending.

For background questions, try “What was literary Romanticism?” in **Auto** mode. For a story question, start from its reader page so Folio knows which edition to use. Scanned PDFs require a usable text layer for text-based Q&A.

<details>
<summary>Screenshots from the live app</summary>

**Library**

![Folio's live library with its title and author search and book cards](assets/dashboard.jpg)

**Book details**

![Pride and Prejudice edition details with links to Ask AI and readable editions](assets/details.jpg)

**Ask AI** (contains spoilers for *Pride and Prejudice*)

![Folio's whole-book summary with opening, middle, ending, and 14 source citations](assets/qna.jpg)

</details>

## System design

The live service serves the React frontend and FastAPI from one HTTPS origin. The arrows show what happens when a user searches, signs in, reads an edition, or asks a question.

```mermaid
flowchart TD
    USER["Browser"] --> UI["React UI: Library, Discover, Read, Ask AI"]
    UI -->|"HTTPS /api"| API["FastAPI on Render"]

    API -->|"Discover or import an edition"| DISC["Open Library integration"]
    DISC --> OPEN["Open Library API"]
    DISC -->|"Store catalog record"| DB[("MongoDB Atlas: catalog, accounts, shelves, chats")]
    DISC -->|"Embed available description"| EMBED["MiniLM via ONNX Runtime"]
    EMBED --> VEC[("Atlas Vector Search")]

    API -->|"Search or open a readable edition"| READER["Ebook reader services"]
    READER --> BOOKS["Project Gutenberg and Internet Archive"]
    API -->|"Sign in or manage account"| AUTH["Google sign-in and account API"]
    AUTH --> GOOGLE["Google OpenID Connect"]
    AUTH --> DB

    API -->|"Ask or continue a chat"| ROUTE{"Choose evidence and intent"}
    ROUTE -->|"Selected edition"| TEXT["Extract and select book passages"]
    TEXT --> READER
    ROUTE -->|"Background"| WIKI["Wikipedia lookup"]
    ROUTE -->|"Signed-in catalog or discovery chat"| CHAT["LangGraph workflow"]
    ROUTE -->|"Direct catalog Q&A"| RAG["Catalog keyword and semantic retrieval"]
    CHAT -->|"Shortlist and search constraints"| DB
    CHAT -->|"Catalog Q&A"| RAG
    CHAT -->|"Discover, compare, or save"| DISC
    RAG --> DB
    RAG -->|"Embed query"| EMBED

    TEXT --> CHECK["Ground answers in source passages"]
    WIKI --> CHECK
    RAG --> CHECK
    CHECK <-->|"Generate claims when needed"| LLM["Groq on the hosted app"]
    CHECK --> REPLY["Answer, evidence note, and citations"]
    CHAT --> REPLY
    REPLY -->|"Save signed-in turn and updated memory"| DB
    REPLY --> UI
    API -.->|"Q&A outcomes and timing"| LOGS["Structured Render logs"]
    API -.->|"Opt-in metadata spans"| TRACE["LangSmith"]
```

Local development uses ChromaDB for vector search by default. The Render Free image uses Atlas Vector Search and quantized MiniLM embeddings. Folio also supports Gemini through its configurable LLM provider layer. See the [implementation notes](ARCHITECTURE.md) for the routing order, storage boundaries, and source-validation rules.

## Run locally

Use Python 3.12 and Node.js 22 to match the production image. Start a local MongoDB instance or have an Atlas connection string ready.

```bash
git clone https://github.com/Shubhamhaha/Folio---The-QnA-Book-Chat-Bot.git
cd Folio---The-QnA-Book-Chat-Bot/backend
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

On Windows PowerShell, use `.\.venv\Scripts\Activate.ps1` and `Copy-Item .env.example .env`. In [backend/.env.example](backend/.env.example), you’ll find settings for the MongoDB connection, Groq or Gemini, Google sign-in, and LangSmith. Set those values in your local `backend/.env`.

```bash
python -m uvicorn main:app --reload --port 8002
```

From the repository root in a second terminal:

```bash
cd frontend
npm ci
npm run dev
```

Open [Folio locally](http://127.0.0.1:5174). Vite forwards `/api` to port 8002. Use the same hostname for both services if you enable Google sign-in. The callback in the example configuration is `http://127.0.0.1:8002/api/auth/google/callback`.

[FastAPI API reference](http://127.0.0.1:8002/docs) · [Process health](http://127.0.0.1:8002/api/health/live) · [Storage readiness](http://127.0.0.1:8002/api/health/ready)

## Deployment and observability

- **Production** runs from `main` on Render Free with [`Dockerfile.free`](Dockerfile.free) and MongoDB Atlas. Deploys are manual. See the [Render Free setup and verification guide](deploy/FREE.md).
- **Observability** uses structured `qa_result` logs and opt-in, metadata-only LangSmith spans to track Q&A outcomes, timing, source counts, and model usage. The spans omit raw questions, answers, and excerpts.
- **Evaluation** uses a [baseline suite](backend/evals/README.md) with **32 questions over 6 fictional catalog records** for repeatable checks before changing prompts or retrieval.

## Repository map

| Path | Responsibility |
| --- | --- |
| [`frontend/src`](frontend/src) | React pages for discovery, reading, Ask AI, and account settings |
| [`backend/app/routers`](backend/app/routers) | FastAPI endpoints for catalog, external sources, auth, and chats |
| [`backend/app/services`](backend/app/services) | Retrieval, source routing, reader Q&A, LLM integration, and LangGraph |
| [`backend/evals`](backend/evals) and [`backend/tests`](backend/tests) | Baseline Q&A fixtures and backend regression tests |
| [`deploy`](deploy) | Render setup and health-check script |
