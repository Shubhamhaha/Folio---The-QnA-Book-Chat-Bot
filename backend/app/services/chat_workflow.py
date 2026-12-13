"""Resolve saved-chat references and run a bounded set of book tools."""

from dataclasses import dataclass
from datetime import datetime
import re
from typing import Literal, TypedDict

from bson import ObjectId
from fastapi import BackgroundTasks
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context
from pymongo.errors import DuplicateKeyError

from app.models.account import ChatMemory, ChatQuestion, Preferences, RememberedBook
from app.models.schemas import BookOption, DiscoveryField, QuestionRequest, QuestionResponse
from app.services.open_library import DiscoveryNotFound, DiscoveryUnavailable, OpenLibrary, edition_page_count
from app.services.qa_service import PAGE_LIMIT, _explicit_books, _words, answer_question
from app.services.reader_qa import ReaderQA
from app.services.source_routing import use_wikipedia_for
from app.services.wikipedia_qa import WikipediaQA
from app.services.rag_service import index_book
from app.utils.database import get_books_by_ids, get_db, import_open_library_edition, search_qa_books
from app.utils.qa_tracing import capture_model_usage, qa_span

ORDINALS = {"first": 0, "second": 1, "third": 2, "fourth": 3, "fifth": 4}
POSITION = re.compile(r"\b(?:the\s+)?(first|second|third|fourth|fifth)(?:\s+(one|book|title|option|result)|(?=\s*(?:and|$|[.!?])))\b", re.I)
FIRST_MANY = re.compile(r"\b(?:first|top)\s+(two|three|2|3)\b", re.I)
POINTER = re.compile(r"\b(?:the shorter one|the longest one|the longer one|the shortest one|compare them|both|those|that one|it)\b", re.I)
SAVE = re.compile(r"^(?:(?:can|could|would) you\s+)?(?:please\s+)?(?:save|add)\b", re.I)
COMPARE = re.compile(r"^(?:(?:can|could|would) you\s+)?(?:please\s+)?(?:compare\b|which\b.{0,70}\b(?:shorter|longer|shortest|longest)\b)", re.I)
SHORTEST = re.compile(r"\bshorter\b|\bshortest\b", re.I)
LONGEST = re.compile(r"\blonger\b|\blongest\b", re.I)
DISCOVERY = re.compile(r"\b(?:open library|openlibrary)\b", re.I)
FOLLOW_LIMIT = re.compile(r"^(?:please\s+)?(?:keep\b|only\b|under\b|at most\b|up to\b|less than\b|no more than\b)", re.I)
PREFERENCES = re.compile(r"\b(?:my (?:taste|preferences|favorite genres|favourite genres)|would i like)\b", re.I)
BOOK_FACT = re.compile(r"\b(?:rating|pages|published|publication|isbn|who wrote|author)\b", re.I)
CLEAR_LIMIT = re.compile(r"\b(?:any length|no page limit|remove the page limit)\b", re.I)
ORIGIN = "Open Library"

Route = Literal["catalog", "discover", "compare", "refer", "filter_shortlist", "save", "clarify", "clear_limit"]
Outcome = Literal["answered", "insufficient_evidence", "clarification_needed", "provider_error"]


class ChatState(TypedDict, total=False):
    request: ChatQuestion
    memory: ChatMemory
    selected: list[RememberedBook]
    route: Route
    response: QuestionResponse


@dataclass
class Context:
    library: OpenLibrary
    user_id: ObjectId
    preferences: Preferences
    background_tasks: BackgroundTasks
    timestamp: datetime
    reader_qa: ReaderQA | None = None
    wikipedia_qa: WikipediaQA | None = None


def _reply(state, message, *, outcome: Outcome = "answered", model="Catalog facts", options=None, comparison=False):
    return QuestionResponse(
        question=state["request"].question, answer=message, model_used=model, outcome=outcome,
        sources=[], book_options=options or [],
        options_format=("comparison" if comparison else "shortlist") if options else None,
    )


def _select(question: str, books: list[RememberedBook]) -> tuple[list[RememberedBook], bool]:
    first_many = FIRST_MANY.search(question)
    if first_many:
        count = 3 if first_many[1].lower() in {"three", "3"} else 2
        return (books[:count] if len(books) >= count else []), True
    positions = list(dict.fromkeys(ORDINALS[match[1].lower()] for match in POSITION.finditer(question)))
    if positions:
        return ([books[index] for index in positions] if max(positions) < len(books) else []), True
    terms = f" {_words(question)} "
    named = [book for book in books if len(_words(book.title)) >= 4 and f" {_words(book.title)} " in terms]
    if named:
        return named, False
    if SHORTEST.search(question) or LONGEST.search(question) or re.search(r"\b(compare them|both|those)\b", question, re.I):
        return books, True
    if POINTER.search(question) and re.match(r"^(?:and|what|how|tell|save|add|please|is|does|did)\b", question, re.I):
        return (books if len(books) == 1 else []), True
    return [], False


def _resolve(state: ChatState) -> dict:
    request = state["request"]
    question = request.question.strip()
    prior = state["memory"]
    scope = "discover" if DISCOVERY.search(question) else (request.scope or prior.scope)
    updates = {"scope": scope}
    if CLEAR_LIMIT.search(question):
        updates["page_limit"] = None
    count = PAGE_LIMIT.search(question)
    if count:
        comparison, pages = count.groups()
        updates["page_limit"] = int(pages) - (comparison.lower() in {"under", "less than"})
    memory = prior.model_copy(update=updates)
    selected, referenced = _select(question, prior.books)
    if request.book_id:
        selected = [RememberedBook(book_id=request.book_id, title="Selected book")]
        memory = memory.model_copy(update={"scope": "library"})

    if SAVE.search(question):
        route = "save"
    elif COMPARE.search(question):
        route = "compare"
    elif CLEAR_LIMIT.fullmatch(question.rstrip(".?!")):
        route = "clear_limit"
    elif count and FOLLOW_LIMIT.search(question) and prior.books:
        route = "discover" if scope == "discover" and prior.discovery_query else "filter_shortlist"
    elif referenced:
        route = "refer" if len(selected) == 1 else "clarify"
    elif len(selected) == 1 and selected[0].work_id and BOOK_FACT.search(question):
        route = "refer"
    else:
        route = "discover" if memory.scope == "discover" else "catalog"
    return {"route": route, "selected": selected, "memory": memory}


def _catalog_option(book: dict) -> BookOption:
    edition = book.get("open_library_edition") or {}
    isbn = (edition.get("isbn_13") or edition.get("isbn_10") or [None])[0]
    return BookOption(
        title=book["title"], author=book.get("author"),
        page_count=edition_page_count(edition.get("page_count"), edition.get("physical_format")),
        publication=edition.get("publish_date"), edition_label=f"ISBN {isbn}" if isbn else None,
        edition_title=edition.get("title"), edition_languages=edition.get("languages") or [],
        details_path=f"/books/{book['id']}", source_url=edition.get("source_url"),
    )


def _external_option(work, edition=None) -> BookOption:
    isbn = (edition.isbn_13 or edition.isbn_10 or [None])[0] if edition else None
    return BookOption(
        title=work.title, author=", ".join(work.authors) or None,
        page_count=edition.page_count if edition else None, publication=edition.publish_date if edition else None,
        edition_label=f"ISBN {isbn}" if isbn else (edition.id if edition else None),
        edition_title=edition.title if edition else None, edition_languages=edition.languages if edition else [],
        details_path=f"/discover/{work.id}" + (f"?edition={edition.id}" if edition else ""),
        source_url=edition.source_url if edition else work.source_url,
    )


async def _materialize(refs: list[RememberedBook], library: OpenLibrary) -> list[tuple[RememberedBook, BookOption]]:
    ids = [ref.book_id for ref in refs if ref.book_id]
    records = await get_books_by_ids(ids) if ids else {}
    options = []
    for ref in refs:
        if ref.book_id in records:
            book = records[ref.book_id]
            options.append((ref.model_copy(update={"title": book["title"]}), _catalog_option(book)))
        elif ref.work_id:
            details = await library.details(ref.work_id, ref.edition_id)
            edition = next((row for row in details.editions if row.id == ref.edition_id), None)
            if not ref.edition_id and details.editions:
                edition = next((row for row in details.editions if row.page_count), details.editions[0])
            updated = ref.model_copy(update={"title": details.work.title, "edition_id": edition.id if edition else None})
            options.append((updated, _external_option(details.work, edition)))
    return options


def _discover_query(state: ChatState, preferences: Preferences) -> tuple[str, DiscoveryField]:
    memory = state["memory"]
    question = state["request"].question.strip().rstrip(".?!")
    if FOLLOW_LIMIT.search(question) and memory.discovery_query:
        return memory.discovery_query, memory.discovery_field
    query = DISCOVERY.sub("", PAGE_LIMIT.sub("", question))
    query = re.sub(r"^(?:please\s+)?(?:search|find|look up|look for|show me|recommend)\s*", "", query, flags=re.I)
    query = re.sub(r"^(?:on|in|for)\s+", "", query.strip(), flags=re.I).strip()
    subject = re.match(r"^(?:find\s+)?(?:a\s+)?(.+?)\s+(?:novels?|books?)$", query, re.I)
    if PREFERENCES.search(question) and preferences.favorite_genres:
        return preferences.favorite_genres[0], "subject"
    isbn = re.fullmatch(r"(?:isbn(?:-1[03])?\s*:?\s*)?([0-9][0-9Xx -]{8,23}[0-9Xx])", query, re.I)
    if isbn:
        return isbn[1], "isbn"
    author = re.match(r"^(?:books?|novels?|works?)\s+by\s+(.+)$", query, re.I)
    if author:
        return author[1][:160].strip(), "author"
    if subject:
        return subject[1].strip(), "subject"
    query = re.sub(r"^(?:a|an|some)\s+|\s+(?:with|that (?:are|is))$", "", query, flags=re.I).strip()
    return query[:160], "all"


async def _discover(state: ChatState, runtime: Runtime[Context]):
    context = runtime.context
    memory = state["memory"]
    query, field = _discover_query(state, context.preferences)
    if len(query) < 2:
        return {"response": _reply(state, "What title, author, subject, or ISBN should I look up?", outcome="clarification_needed")}
    matches = []
    with qa_span("folio.chat.open_library", run_type="tool", field=field) as trace:
        try:
            results = await context.library.search(query, field, 1)
        except ValueError as exc:
            return {"response": _reply(state, str(exc), outcome="clarification_needed", model=ORIGIN)}
        for work in results.works[:6]:
            edition = None
            if work.matched_edition_id:
                edition = await context.library.get_edition(work.id, work.matched_edition_id)
            if memory.page_limit is not None:
                pool = [edition] if edition else await context.library.list_editions(work.id)
                edition = next((row for row in pool if row.page_count and row.page_count <= memory.page_limit), None)
                if not edition:
                    continue
            ref = RememberedBook(title=work.title, work_id=work.id, edition_id=edition.id if edition else None)
            matches.append((ref, _external_option(work, edition)))
            if len(matches) == 3:
                break
        trace["matches"] = len(matches)
    updated = memory.model_copy(update={
        "discovery_query": query, "discovery_field": field,
        "books": [ref for ref, _ in matches],
    })
    limit = f" with verified editions of up to {memory.page_limit} pages" if memory.page_limit is not None else ""
    answer = f"Here are the Open Library matches{limit}." if matches else f"No matches appeared in the Open Library results I checked{limit}."
    return {"memory": updated, "response": _reply(
        state, answer, model=ORIGIN, options=[option for _, option in matches],
        outcome="answered" if matches else "insufficient_evidence",
    )}


async def _catalog(state: ChatState, runtime: Runtime[Context]):
    request = state["request"]
    memory = state["memory"]
    prefs = runtime.context.preferences
    question = request.question
    if PREFERENCES.search(question) and prefs.favorite_genres:
        question += f" My favorite genres are {', '.join(prefs.favorite_genres)}."
    book_id = request.book_id
    if memory.page_limit is not None and not book_id and not PAGE_LIMIT.search(question) and not BOOK_FACT.search(question):
        if re.match(r"^(find|suggest|recommend|show|search)\b", question.strip(), re.I):
            question += f" Up to {memory.page_limit} pages."
    response = await answer_question(QuestionRequest(question=question[:500], book_id=book_id, spoiler_free=prefs.spoiler_free))
    refs = list({source.book_id: RememberedBook(
        book_id=source.book_id, title=source.title
    ) for source in response.sources}.values())[:5]
    if refs and response.outcome == "answered":
        memory = memory.model_copy(update={"books": refs})
    return {"memory": memory, "response": response.model_copy(update={"question": request.question})}


async def _refer(state: ChatState, runtime: Runtime[Context]):
    ref = state["selected"][0]
    request = state["request"]
    if ref.book_id:
        question = request.question if BOOK_FACT.search(request.question) else "Give a brief overview of this book."
        answer = await answer_question(QuestionRequest(
            question=question, book_id=ref.book_id, spoiler_free=runtime.context.preferences.spoiler_free,
        ))
        return {"response": answer.model_copy(update={"question": request.question})}
    rows = await _materialize([ref], runtime.context.library)
    if not rows:
        return _clarify(state)
    ref, option = rows[0]
    prior = state["memory"]
    refs = [ref if item.work_id == ref.work_id else item for item in prior.books]
    return {"memory": prior.model_copy(update={"books": refs}), "response": _reply(
        state, "Here are the details for that Open Library edition.", options=[option], model=ORIGIN,
    )}


async def _compare(state: ChatState, runtime: Runtime[Context]):
    selected = state["selected"]
    question = state["request"].question
    if len(selected) < 2 and not (POSITION.search(question) or FIRST_MANY.search(question) or POINTER.search(question)):
        matches = _explicit_books(question, await search_qa_books(_words(question)))
        selected = [RememberedBook(book_id=book["id"], title=book["title"]) for book in matches]
    if len(selected) < 2:
        return _clarify(state)
    with qa_span("folio.chat.compare", run_type="tool") as trace:
        rows = await _materialize(selected[:3], runtime.context.library)
        trace["books"] = len(rows)
    if len(rows) < 2:
        return _clarify(state)
    refs, options = zip(*rows)
    message = "Here are the catalog details for the selected editions."
    if all(option.page_count is not None for option in options) and (SHORTEST.search(question) or LONGEST.search(question)):
        shortest = bool(SHORTEST.search(question))
        pages = (min if shortest else max)(option.page_count for option in options)
        titles = [option.title for option in options if option.page_count == pages]
        message = f"{titles[0]} is the {'shortest' if shortest else 'longest'} at {pages} pages." if len(titles) == 1 else f"{', '.join(titles)} tie at {pages} pages."
    return {
        "memory": state["memory"].model_copy(update={"books": list(refs)}),
        "response": _reply(state, message, options=list(options), comparison=True),
    }


async def _filter_shortlist(state: ChatState, runtime: Runtime[Context]):
    memory = state["memory"]
    rows = await _materialize(memory.books, runtime.context.library)
    matches = [(ref, option) for ref, option in rows if option.page_count and option.page_count <= memory.page_limit]
    if not matches:
        return {"response": _reply(state, "None of these editions have a verified page count within that limit.", outcome="insufficient_evidence")}
    return {
        "memory": memory.model_copy(update={"books": [ref for ref, _ in matches]}),
        "response": _reply(state, f"These editions are up to {memory.page_limit} pages.", options=[option for _, option in matches]),
    }


async def _save(state: ChatState, runtime: Runtime[Context]):
    context = runtime.context
    question = state["request"].question
    refs = state["selected"]
    if not refs and not state["memory"].books:
        books = _explicit_books(question, await search_qa_books(_words(question)))
        refs = [RememberedBook(book_id=book["id"], title=book["title"]) for book in books]
    with qa_span("folio.chat.save_to_shelf", run_type="tool") as trace:
        rows = await _materialize(refs, context.library)
        relative = SHORTEST.search(question) or LONGEST.search(question)
        if relative:
            if len(rows) < 2 or any(option.page_count is None for _, option in rows):
                return {"response": _reply(state, "I need verified page counts for both editions to choose the shorter or longer one.", outcome="clarification_needed")}
            select = min if SHORTEST.search(question) else max
            pages = select(option.page_count for _, option in rows)
            rows = [(ref, option) for ref, option in rows if option.page_count == pages]
        if len(rows) != 1:
            return _clarify(state)
        ref, option = rows[0]
        book_id = ref.book_id
        if not book_id and ref.work_id and ref.edition_id:
            book, created = await import_open_library_edition(await context.library.import_record(ref.work_id, ref.edition_id))
            if created:
                context.background_tasks.add_task(index_book, book)
            book_id = book["id"]
            option = _catalog_option(book)
        if not book_id:
            return {"response": _reply(state, "Choose an edition before saving this work.", outcome="clarification_needed")}
        selector = {"_id": f"{context.user_id}:{book_id}", "user_id": context.user_id}
        try:
            await get_db().shelf_items.update_one(
                selector,
                {"$setOnInsert": {"book_id": book_id, "status": "want_to_read", "updated_at": context.timestamp}},
                upsert=True,
            )
        except DuplicateKeyError:
            pass
        trace["saved"] = True
    return {"response": _reply(state, f"{option.title} is on your shelf.", options=[option]).model_copy(
        update={"shelf_saved": True},
    )}


def _clarify(state: ChatState) -> dict:
    return {"response": _reply(
        state, "Which book or edition do you mean? Use the title or a position from this chat.",
        outcome="clarification_needed",
    )}


def _clear_limit(state: ChatState) -> dict:
    return {"response": _reply(state, "The page limit has been cleared.")}


workflow = StateGraph(ChatState, context_schema=Context)
workflow.add_node("resolve", _resolve)
workflow.add_edge(START, "resolve")
for name, node in {
    "catalog": _catalog, "discover": _discover, "compare": _compare, "refer": _refer,
    "filter_shortlist": _filter_shortlist, "save": _save, "clarify": _clarify, "clear_limit": _clear_limit,
}.items():
    workflow.add_node(name, node)
    workflow.add_edge(name, END)
workflow.add_conditional_edges("resolve", lambda state: state["route"])
graph = workflow.compile()


async def run_chat(request: ChatQuestion, memory: ChatMemory, context: Context) -> tuple[QuestionResponse, ChatMemory]:
    with qa_span("folio.chat", root=True, initial_scope=memory.scope) as trace:
        with capture_model_usage() as usage:
            try:
                # LangGraph callbacks can capture the entire state. Only explicit metadata spans are enabled.
                with tracing_context(enabled=False):
                    remembered = memory.books[0].book_id if len(memory.books) == 1 else None
                    scoped = request.model_copy(update={
                        "spoiler_free": context.preferences.spoiler_free,
                        "book_id": request.book_id or (remembered if not request.reader_edition else None),
                    })
                    if context.wikipedia_qa and use_wikipedia_for(scoped, discovery=request.scope == "discover"):
                        state = {"response": await context.wikipedia_qa.answer(scoped), "memory": memory}
                    elif request.reader_edition and context.reader_qa:
                        scoped = request.model_copy(update={
                            "spoiler_free": context.preferences.spoiler_free and not request.include_spoilers,
                        })
                        state = {"response": await context.reader_qa.answer(scoped), "memory": memory}
                    else:
                        state = await graph.ainvoke({"request": request, "memory": memory}, context=context)
            except (DiscoveryUnavailable, DiscoveryNotFound) as exc:
                state = {"response": QuestionResponse(
                    question=request.question, answer=str(exc), model_used=ORIGIN, sources=[], outcome="provider_error",
                ), "memory": memory}
        if usage.calls:
            state["response"].model_usage = usage
        trace.update(outcome=state["response"].outcome, model=state["response"].model_used)
        return state["response"], state["memory"]
