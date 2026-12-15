# Folio architecture

See the [system flow diagram](README.md#system-design) for the API, external providers, storage, and response paths.

## How Ask AI chooses evidence

1. **Background questions.** Auto mode routes recognized background questions to English Wikipedia. The source selector also lets users choose Wikipedia or Folio explicitly.
2. **Selected reading edition.** For story and passage questions, Folio loads the selected ebook or extracts its PDF text layer. The reader service selects relevant passages and records source locations. Whole-book requests can sample multiple regions of the text. The Gutenberg text edition of *Pride and Prejudice* has a curated spoiler summary whose citations are checked against the loaded edition.
3. **Catalog and discovery.** Catalog retrieval combines MongoDB keyword matches and vector results. It can answer exact catalog facts from stored fields. Imported descriptions provide Q&A evidence when available, and the response identifies catalog-only evidence. Discovery looks up work and edition records through Open Library.

Generated claims are checked against supporting quotes. A source badge exposes the cited material, including page links for citations with PDF locations. Folio can report insufficient evidence or a partial answer when it cannot support the full request.

## State and storage

- **LangGraph** routes signed-in catalog and discovery chats through actions such as retrieve, compare, filter, or save. The workflow receives the existing shortlist and page limit. MongoDB stores the turn and updated memory together so the next request can resume the context. Reader and Wikipedia Q&A use dedicated services.
- **MongoDB Atlas** stores catalog records, user accounts, shelves, preferences, optional search history, chat turns, and hosted embeddings. Imports store both the Open Library work ID and the edition ID.
- **Retrieval** uses Atlas Vector Search with quantized MiniLM in the [Render Free image](Dockerfile.free). Local development defaults to embedded ChromaDB. The ebook reader fetches eligible files from their providers.

## Service boundaries

The React build and FastAPI share an origin on Render. Google OpenID Connect establishes the user session. The hosted API uses Groq for generated answers. Gemini is available through the configured provider layer. The API can emit metadata-only LangSmith traces. The [baseline evaluation runner](backend/evals/README.md) writes results locally. See the [Render Free guide](deploy/FREE.md) for readiness checks and smoke tests.
