"""Route catalog facts and retrieve evidence for Folio answers."""

from collections import defaultdict
import re
from urllib.parse import urlsplit

from starlette.concurrency import run_in_threadpool

from app.models.schemas import QuestionRequest, QuestionResponse, SourceCitation
from app.services.llm_service import generate_grounded_claims, get_llm_model_name
from app.services.open_library import edition_page_count, normalize_isbn
from app.services.rag_service import build_book_text, search_similar_chunks
from app.utils.database import (
    get_book_by_id,
    get_book_by_isbn,
    get_books_by_ids,
    get_books_up_to_pages,
    get_genres,
    get_top_rated_books,
    search_qa_books,
)
from app.utils.qa_tracing import qa_span

MISSING_EVIDENCE = "The catalog does not contain enough information to answer that."
RATING = re.compile(r"\b(?:ratings?|rated|positive reviews|most positive)\b", re.I)
PAGES = re.compile(r"\b(?:how many pages|page count|number of pages|pages long|length in pages)\b", re.I)
PAGE_LIMIT = re.compile(r"\b(under|less than|up to|at most|no more than)\s+([0-9]{1,5})\s+pages?\b", re.I)
PUBLICATION = re.compile(r"\b(?:publication (?:date|year)|published)\b", re.I)
AUTHOR = re.compile(r"\b(?:who wrote|who (?:is|was) the author|author of)\b", re.I)
ISBN = re.compile(r"\bISBN(?:-1[03])?\s*:?\s*([0-9][0-9Xx -]{8,24}[0-9Xx])\b", re.I)
REFERENCE = re.compile(r"\b(?:the (?:first|second|third|fourth|fifth|last|next|previous|other) (?:one|book|title)|this book|that book)\b", re.I)
STORY_SUMMARY = re.compile(r"\b(?:summari[sz]e|summary|synopsis|(?:whole|full|entire) (?:story|plot|book)|plot overview|resumen|resume)\b", re.I)


def _words(value: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", value.casefold()))


def _explicit_books(question: str, candidates: list[dict]) -> list[dict]:
    query = f" {_words(question)} "
    matches = []
    for book in candidates:
        title = _words(book["title"])
        if len(title) < 4 and not re.search(rf'["“]{re.escape(book["title"])}["”]', question, re.I):
            continue
        if title and f" {title} " in query:
            matches.append((query.index(f" {title} "), -len(title), book))
    selected = []
    covered_until = 0
    for start, negative_length, book in sorted(matches, key=lambda item: (item[0], item[1])):
        if start >= covered_until:
            selected.append(book)
            covered_until = start - negative_length
    return selected[:5]


def _source(book: dict, text: str, number: int, score: float | None = None) -> SourceCitation:
    url = book.get("book_url")
    if url:
        try:
            origin = urlsplit(url)
            if origin.scheme not in {"https", "http"} or not origin.netloc:
                url = None
        except ValueError:
            url = None
    return SourceCitation(
        book_id=book["id"], title=book["title"], author=book.get("author") or "Unknown",
        relevance_score=score, excerpt=text, citation_id=str(number), source_url=url,
    )


def _reply(
    request: QuestionRequest, answer: str, sources: list[SourceCitation] | None = None,
    *, model: str = "Catalog facts", outcome: str = "answered",
) -> QuestionResponse:
    evidence_note = None
    if STORY_SUMMARY.search(request.question):
        evidence_note = "I only have catalog information here. It can support a short overview. A whole-story summary needs the book text."
    elif sources:
        evidence_note = "Based on catalog information."
    return QuestionResponse(
        question=request.question, answer=answer, sources=sources or [], model_used=model, outcome=outcome,
        evidence_note=evidence_note,
    )


def _facts(request, books, field, *, prefix="", model="Catalog facts"):
    lines = []
    sources = []
    for book in books:
        value = field(book)
        if value:
            source = _source(book, value, len(sources) + 1)
            lines.append(f"{book['title']} — {value} [{source.citation_id}]")
            sources.append(source)
    if not sources:
        return _reply(request, MISSING_EVIDENCE, model=model, outcome="insufficient_evidence")
    if len(sources) != len(books):
        lines.append("Some of the requested books have no catalog value for this field.")
    return _reply(request, prefix + "\n".join(lines), sources, model=model)


def _rating(book):
    rating = book.get("rating")
    return f"{float(rating):g}/5" if isinstance(rating, (int, float)) else None


def _pages(book, maximum=None):
    edition = book.get("open_library_edition") or {}
    pages = edition_page_count(edition.get("page_count"), edition.get("physical_format"))
    if pages is not None and (maximum is None or pages <= maximum):
        return f"{pages} pages"
    return None


def _isbns(book):
    edition = book.get("open_library_edition") or {}
    identifiers = (edition.get("isbn_13") or []) + (edition.get("isbn_10") or [])
    return f"ISBN: {', '.join(identifiers)}" if identifiers else None


def _publication(book, first_publication):
    if first_publication:
        year = (book.get("open_library_work") or {}).get("first_publish_year")
        return f"First published in {year}" if year else None
    date = (book.get("open_library_edition") or {}).get("publish_date")
    return f"Edition publication date: {date}" if date else None


def _edition_options(selected, candidates):
    for book in selected:
        work_id = (book.get("open_library_work") or {}).get("id")
        title = _words(book["title"])
        editions = [
            candidate for candidate in candidates
            if candidate.get("open_library_edition")
            and (_words(candidate["title"]) == title
                 or (work_id and (candidate.get("open_library_work") or {}).get("id") == work_id))
        ]
        if len(editions) > 1:
            return editions[:5]
    return []


def _author(book):
    author = book.get("author") or ""
    return f"Author: {author}" if author.lower() != "unknown" and author.strip() else None


def _canonical(book):
    return " ".join(build_book_text({**book, "ai_insights": None}).split())


def _make_evidence(books, by_book):
    sources = []
    for book in books:
        text = _canonical(book)
        chunk = by_book.get(book["id"])
        excerpt = " ".join(chunk["text"].split()) if chunk else ""
        if excerpt and excerpt in text:
            evidence = excerpt[:900]
            score = chunk["score"]
        else:
            evidence = text[:900]
            score = None
        if evidence:
            sources.append(_source(book, evidence, len(sources) + 1, score))
    return sources


def _rank_books(keyword_books, chunks):
    # Fuse ranks because MongoDB text scores and Chroma cosine scores are on
    # different scales. Multiple chunks from one book earn one rank.
    scores = defaultdict(float)
    lexical_ids = [book["id"] for book in keyword_books]
    vector_ids = list(dict.fromkeys(chunk["book_id"] for chunk in chunks))
    for identifiers in (lexical_ids, vector_ids):
        for rank, book_id in enumerate(identifiers, start=1):
            scores[book_id] += 1 / (20 + rank)
    return sorted(scores, key=scores.get, reverse=True)[:5]


async def answer_question(request: QuestionRequest) -> QuestionResponse:
    question = request.question.strip()
    scoped = await get_book_by_id(request.book_id) if request.book_id else None
    if request.book_id and scoped is None:
        return _reply(request, "Could you specify which book you mean?", outcome="clarification_needed")
    isbn_match = ISBN.search(question)
    if not scoped and isbn_match:
        try:
            isbn = normalize_isbn(isbn_match[1])
        except ValueError:
            return _reply(request, "Please enter a valid ISBN-10 or ISBN-13.", outcome="clarification_needed")
        scoped = await get_book_by_isbn(isbn)
        if not scoped:
            return _reply(request, MISSING_EVIDENCE, outcome="insufficient_evidence")

    keyword_books = []
    if not scoped:
        with qa_span("folio.qa.keyword_search", run_type="retriever") as metrics:
            keyword_books = await search_qa_books(_words(question))
            metrics["book_ids"] = [book["id"] for book in keyword_books]
    selected = [scoped] if scoped else _explicit_books(question, keyword_books)
    if not selected and REFERENCE.search(question):
        return _reply(request, "Could you specify which book you mean?", outcome="clarification_needed")

    if RATING.search(question):
        with qa_span("folio.qa.catalog_ratings", run_type="tool") as metrics:
            books = selected or await get_top_rated_books()
            metrics.update(candidate_count=len(books), book_scoped=bool(selected))
            return _facts(
                request, books, _rating,
                model="Catalog ratings",
                prefix="The catalog stores star ratings, not written review sentiment.\n" if not selected else "",
            )

    max_pages = PAGE_LIMIT.search(question)
    first_publication = bool(re.search(r"\bfirst\b", question, re.I))
    wants_isbn = not isbn_match and bool(re.search(r"\bISBN\b", question, re.I))
    if not scoped and selected and (max_pages or PAGES.search(question) or wants_isbn
                                    or (PUBLICATION.search(question) and not first_publication)):
        editions = _edition_options(selected, keyword_books)
        if editions:
            choices = _facts(
                request, editions,
                lambda book: " · ".join(filter(None, (_publication(book, False), _isbns(book), _pages(book)))),
                prefix="Which edition do you mean?\n",
            )
            choices.outcome = "clarification_needed"
            return choices

    if max_pages:
        operator, pages = max_pages.groups()
        limit = int(pages) - (operator.lower() in {"under", "less than"})
        query = f" {_words(question)} "
        genre = next((name for name in await get_genres() if name and f" {_words(name)} " in query), None)
        books = selected or await get_books_up_to_pages(limit, genre)
        return _facts(request, books, lambda book: _pages(book, limit))

    if selected and PAGES.search(question):
        return _facts(request, selected, _pages)
    if selected and PUBLICATION.search(question):
        return _facts(request, selected, lambda book: _publication(book, first_publication))
    if selected and AUTHOR.search(question):
        return _facts(request, selected, _author)
    if selected and wants_isbn:
        return _facts(request, selected, _isbns)

    chunks = await run_in_threadpool(search_similar_chunks, question, 12, scoped["id"] if scoped else None)
    best_chunks = {}
    for chunk in chunks:
        best_chunks.setdefault(chunk["book_id"], chunk)

    with qa_span("folio.qa.prepare_context") as metrics:
        if selected:
            books = selected
        else:
            ranked_ids = _rank_books(keyword_books, chunks)
            records = await get_books_by_ids(ranked_ids)
            books = [records[book_id] for book_id in ranked_ids if book_id in records]
        sources = _make_evidence(books, best_chunks)
        metrics["source_ids"] = [source.book_id for source in sources]

    if not sources or (selected and not any(book.get("description") for book in selected)
                       and re.search(r"\b(?:plot|story|summary|summari[sz]e|about)\b", question, re.I)):
        return _reply(request, MISSING_EVIDENCE, sources if selected else None, outcome="insufficient_evidence")

    evidence = {
        source.citation_id: f"{source.title}\n{source.excerpt}"
        for source in sources
    }
    outcome, claims = await run_in_threadpool(generate_grounded_claims, question, evidence, request.spoiler_free)
    model = get_llm_model_name()
    if outcome == "provider_error":
        return _reply(
            request, "I couldn't generate an answer right now because the AI service encountered an error.",
            model=model, outcome=outcome,
        )
    if not claims:
        return _reply(
            request, MISSING_EVIDENCE, sources if selected and not request.spoiler_free else None,
            model=model, outcome=outcome,
        )
    quotes = defaultdict(list)
    lines = []
    for claim in claims:
        ids = dict.fromkeys(reference.source_id for reference in claim.references)
        for reference in claim.references:
            if reference.quote not in quotes[reference.source_id]:
                quotes[reference.source_id].append(reference.quote)
        lines.append(f"{claim.text} " + " ".join(f"[{source_id}]" for source_id in ids))
    cited = [
        source.model_copy(update={
            "quotes": quotes[source.citation_id],
            "excerpt": "\n".join(quotes[source.citation_id]) if request.spoiler_free else source.excerpt,
        })
        for source in sources if source.citation_id in quotes
    ]
    return _reply(
        request, "\n\n".join(lines), cited, model=model,
    )
