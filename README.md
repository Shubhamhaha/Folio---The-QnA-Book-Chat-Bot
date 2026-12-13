# 🚀 Book Intelligence Platform

[![GitHub stars](https://img.shields.io/github/stars/Shubhamhaha/Folio---The-QnA-Book-Chat-Bot?style=social)](https://github.com/Shubhamhaha/Folio---The-QnA-Book-Chat-Bot)
[![License](https://img.shields.io/github/license/Shubhamhaha/Folio---The-QnA-Book-Chat-Bot)](LICENSE)
[![Backend](https://img.shields.io/badge/FastAPI-1.0.0-green)](https://fastapi.tiangolo.com/)
[![Frontend](https://img.shields.io/badge/React-18.2-blue)](https://reactjs.org/)
[![MongoDB](https://img.shields.io/badge/MongoDB-7.0-brightgreen)](https://mongodb.com/)
[![ChromaDB](https://img.shields.io/badge/ChromaDB-0.5-orange)](https://docs.trychroma.com/)
[![Tailwind](https://img.shields.io/badge/Tailwind-3.4-blueviolet)](https://tailwindcss.com/)

**AI-Powered Book Discovery & Intelligence Platform**

Scrape books from the web, store embeddings, ask intelligent questions with RAG (Retrieval-Augmented Generation), get recommendations, and explore your library with LLM insights!

## 📋 Table of Contents
- [✨ Features](#-features)
- [📸 Screenshots](#-screenshots)
- [🚀 Quick Start](#-quick-start)
- [🛠️ Detailed Setup](#️-detailed-setup)
- [📚 API Documentation](#-api-documentation)
- [💬 Sample Questions](#-sample-questions--answers)
- [🏗️ Project Structure](#️-project-structure)
- [🔍 Troubleshooting](#-troubleshooting)
- [📐 Architecture Overview](ARCHITECTURE.md)
- [🚀 Next Steps](#-next-steps--contributing)
- [📄 License](#-license)

## 🛠️ Tech Stack
- **Backend**: FastAPI, MongoDB, ChromaDB (vector DB), Selenium/BeautifulSoup (scraping)
- **Frontend**: React 18, Vite, Tailwind CSS
- **AI/ML**: Gemini 1.5 / Groq, RAG pipeline
- **Other**: Pydantic, Motor (async Mongo), CORS

## ✨ Features

### Read ebooks

Open **Read** to search the [Project Gutenberg catalog](https://www.gutenberg.org/) by title, author, or both. Library and Discover book pages can prefill the title. When a U.S. public-domain edition includes a source PDF, Folio renders it with PDF.js and offers a download. Plain-text editions open in Folio's paginated reader, which remembers the current page in the same browser. Use the source edition link or check Open Library for reading and borrowing options when Folio has no verified file.

**Read** searches Project Gutenberg and [Internet Archive](https://archive.org/) together by default. Choose a single provider in **Source** to narrow the search. Results identify each edition’s source and show **Read PDF** or **Read text** once Folio verifies an eligible version. The source link opens the original edition page. For Internet Archive, Folio reads and downloads PDFs up to 64 MiB when the item has a recognized public-domain or open-license designation and the file is publicly accessible.

Use **Ask AI about this edition** in a reader to ask questions about its text or request a whole-book synopsis. Folio selects passages across long books and cites the passages that support the answer. PDF citations link to the corresponding file page. PDFs require a usable text layer. In library chats, Folio identifies answers that draw on catalog information only.

In **Ask AI**, **Auto** sends recognized literary and historical background questions to English Wikipedia and cites the articles it uses. Story and passage questions use the selected book text when attached, or the available catalog information. Choose **Folio only** to keep searches within Folio or **Wikipedia** to explicitly look up a topic.

### Discover books

Open **Discover** to search Open Library by title, author, subject, or ISBN. Open a work to view descriptions and available editions. Known publication dates, ISBNs, and page counts are shown on the edition records they belong to. **Add to Library** imports the selected edition into Folio and indexes its description for Q&A when available.

Open Library requires no API key. Set `OPEN_LIBRARY_CONTACT_EMAIL` in the backend `.env` when deploying the integration so the service can identify your app. Folio caches responses in memory and rate-limits outgoing requests per backend process. Existing scraped records keep their original metadata. New imports store both the work ID and the edition ID.

- **🕷️ Web Scraping**: Automatically scrape book details, ratings, and content from websites
- **🔍 RAG Q&A**: Ask questions about books and get answers with source citations from ChromaDB
- **🎯 Smart Recommendations**: Vector similarity + genre-based book suggestions
- **📚 Rich Book Database**: MongoDB-powered with full-text search and filtering
- **🤖 LLM Insights**: AI-generated summaries, themes, and analysis (Gemini or Groq)
- **⚡ Modern Stack**: FastAPI + React + Tailwind + Vite
- **📊 Stats & Analytics**: Health checks, collection stats, genre browsing

## 📸 Screenshots

<div align="center">

### 🏠 Dashboard - Book Library Overview
![Dashboard](assets/dashboard.png)

### 📖 Book Details - Insights & Recommendations
![Book Details](assets/details.png)

### 💬 Q&A Interface - Ask Your Library
![QnA](assets/qna.png)

</div>

*Pro tip: Screenshots shown in desktop view. Responsive on mobile!*

## 🚀 Quick Start

### Prerequisites
- MongoDB (local or cloud)
- Node.js 18+
- Python 3.10+

### 1. Clone & Setup Backend
```bash
cd backend
pip install -r requirements.txt
cp .env.example .env  # Create .env
```

**Edit `.env`:**
```
MONGODB_URL=mongodb://localhost:27017
DATABASE_NAME=book_intelligence
GEMINI_API_KEY=your_gemini_key  # OR
GROQ_API_KEY=your_groq_key
LLM_PROVIDER=gemini  # or groq
CHROMA_DB_PATH=./chroma_db
```

```bash
uvicorn main:app --reload --port 8002
```

### 2. Setup Frontend
```bash
cd frontend
npm install
echo "VITE_API_URL=http://127.0.0.1:8002" > .env
npm run dev  # http://127.0.0.1:5174
```

### 3. First Run
1. Open http://127.0.0.1:5174
2. Click **Scrape Books** → Select genre → Start!
3. Once books are scraped, try **Ask the Library** Q&A

**Health Check:** `GET http://127.0.0.1:8002/health`

## 🛠️ Detailed Setup

### Google sign-in

Create a Google OAuth **Web application** client and register the exact
callback URI below. For an OAuth app in testing mode, add the accounts that
will sign in as test users. Use the same hostname for frontend and backend
in local development so the session cookie reaches the API.
[Google OpenID Connect setup](https://developers.google.com/identity/openid-connect/openid-connect)

```dotenv
GOOGLE_OIDC_CLIENT_ID=your-web-client-id
GOOGLE_OIDC_CLIENT_SECRET=your-web-client-secret
GOOGLE_OIDC_REDIRECT_URI=http://127.0.0.1:8002/api/auth/google/callback
FOLIO_APP_URL=http://127.0.0.1:5174
```

Restart the backend and open **My Account**. Folio saves the latest 100
question-and-answer pairs per signed-in chat. Search history is off by
default. Turn it on in **Preferences** to record the latest 50 searches, or
clear it from **Search History**. Favorite genres and spoiler preferences
are editable in **Preferences**.

**My Account → For You** ranks books from the Folio catalog using your
favorite genres, your shelf, and books you like. Each pick explains its
strongest match. **Skip** hides a title from your picks. Open **Skipped books**
to restore it, or **Liked books** to remove a like even after saving the title.

In a signed-in chat, Folio remembers up to five results and the active page
limit. Choose **Open Library** or ask it to search there, then try “compare
the first two” or “save the shorter one.” Comparisons show edition-level
facts, and Folio asks for clarification when it cannot identify a single
book or verify its length. “Remove the page limit” clears the constraint.
Each completed turn and its shortlist are saved together in MongoDB so
follow-ups work after reloading the chat. [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api)

For HTTPS deployments use an HTTPS callback, set `FOLIO_APP_URL` to the
public frontend origin, and list any additional trusted frontend origins in
`ALLOWED_ORIGINS`. Serve the frontend and API on the same site, or proxy
`/api` through the frontend origin, so the session cookie works with browser
cookie restrictions.

### Backend Services
| Service | Purpose | Status Check |
|---------|---------|--------------|
| MongoDB | Book metadata | `/health` → `mongodb: ok` |
| ChromaDB | Vector embeddings | `/health` → `chromadb: ok` |
| LLM | Q&A & Insights | `/health` → `llm_model: gemini-1.5-flash` |

### Environment Variables
```
MONGODB_URL=mongodb://localhost:27017
DATABASE_NAME=book_intelligence
GEMINI_API_KEY=...  # https://aistudio.google.com/app/apikey
GROQ_API_KEY=...    # https://console.groq.com/keys
LLM_PROVIDER=gemini # gemini or groq
CHROMA_DB_PATH=./chroma_db
ALLOWED_ORIGINS=http://127.0.0.1:5174,http://localhost:5174
```

## 📚 API Documentation

**Base URL:** `http://127.0.0.1:8002`

Auto-generated docs: http://127.0.0.1:8002/docs

### Books Endpoints
| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/books/` | List books (paginated, search, genre filter) |
| `GET` | `/api/books/:id` | Get book details |
| `GET` | `/api/books/:id/recommendations` | Get similar books |
| `GET` | `/api/books/genres` | List genres |
| `GET` | `/api/books/stats` | Database stats |
| `POST` | `/api/books/scrape` | Scrape new books `{max_pages: 5, genre_filter: 'mystery'}` |
| `POST` | `/api/books/ask` | RAG Q&A `{question: '...', book_id: '...'}?` |

### Sample API Calls

**Scrape Books:**
```bash
curl -X POST http://127.0.0.1:8002/api/books/scrape \
  -H "Content-Type: application/json" \
  -d '{"max_pages": 3, "genre_filter": "sci-fi"}'
```

**Ask Question:**
```bash
curl -X POST http://127.0.0.1:8002/api/books/ask \
  -H "Content-Type: application/json" \
  -d '{"question": "Which books have adventure themes?"}'
```

**Full Response Example:**
```json
{
  "question": "Best mystery books?",
  "answer": "Based on your library, top mystery books include...",
  "sources": [
    {
      "book_id": "123",
      "title": "The Silent Patient",
      "author": "Alex Michaelides",
      "relevance_score": 0.92,
      "excerpt": "A psychological thriller..."
    }
  ],
  "model_used": "gemini-1.5-flash"
}
```

## 💬 Sample Questions & Answers

For the pre-RAG-change benchmark and opt-in metadata-only traces, see
[Phase 0 tracing and evaluation](backend/evals/README.md).

Ask Folio uses MongoDB keyword search and ChromaDB similarity search together for
discovery questions. Exact catalog facts, including ratings for a selected book
and known edition page counts, use stored values. Generated answers link each
accepted claim to quoted evidence. Click a citation to see the passage and open
its catalog record. When the catalog lacks evidence, Folio says so. Follow-up
references such as “the second one” require a book name or a selected book.

Try these in the Q&A interface:

| Question | Expected Answer |
|----------|-----------------|
| `Which books have the most positive reviews?` | Lists highest-rated books with citations |
| `Recommend a mystery book with dark themes` | Vector-similar + genre fallback recs |
| `What are books about adventure and exploration?` | RAG search across all book content |
| `Summarize themes in sci-fi books` | LLM insights with source chunks |
| `Compare two books by same author` | Cross-book analysis |

**Example Response:**
```
Q: Which books are suitable for beginners?

A: For beginners, I'd recommend:
• "The Hobbit" by J.R.R. Tolkien (accessible fantasy adventure)
• "Charlotte's Web" by E.B. White (heartwarming children's classic)

Sources:
1. The Hobbit (95% match) - "perfect entry to fantasy for young readers"
2. Charlotte's Web (88% match) - "simple language, teaches empathy"
```

## 🏗️ Project Structure

```
book-intelligence/
├── backend/           # FastAPI + MongoDB + ChromaDB
│   ├── main.py
│   ├── app/routers/books.py
│   ├── app/services/llm_service.py
│   ├── app/services/scraper.py
│   └── chroma_db/     # Vector store
├── frontend/          # React + Tailwind + Vite
│   ├── src/pages/QnA.jsx
│   ├── src/utils/api.js
│   └── src/components/BookCard.jsx
├── README.md
└── .env.example
```

## 🔍 Troubleshooting

| Issue | Solution |
|-------|----------|
| `MongoDB error` | Start MongoDB: `mongod` or use Docker |
| `No embeddings` | Wait for scrape background tasks |
| `CORS error` | Add origin to `ALLOWED_ORIGINS` |
| `LLM quota exceeded` | Switch `LLM_PROVIDER` or get new API key |
| `Frontend can't find API` | Set `VITE_API_URL=http://127.0.0.1:8002` |

## 🚀 Next Steps / Contributing

1. Add more scrapers (Goodreads, Amazon)
2. Multi-LLM support (OpenAI, Anthropic)
3. User auth & saved conversations
4. Advanced analytics (reading trends)

**Contribute:** Fork → Branch → PR!

## 📄 License
MIT License - see [LICENSE](LICENSE)

---

⭐ **Star on GitHub if you found this useful!** ⭐

## Deployment

See the [Render deployment and observability guide](deploy/README.md) for local staging, hosted service setup, and release checks.

