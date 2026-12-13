"""Retrieve and cite Wikipedia background when selected by Folio's source routing."""

from collections import OrderedDict
import re
import time

import httpx
from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from app.models.schemas import QuestionRequest, QuestionResponse, SourceCitation
from app.services.llm_service import generate_grounded_claims, get_llm_model_name
from app.utils.database import get_book_by_id
from app.utils.qa_tracing import qa_span


API = "https://en.wikipedia.org/w/api.php"
USER_AGENT = "FolioBookIntelligence/1.0 (https://github.com/Shubhamhaha/Folio---The-QnA-Book-Chat-Bot)"
REFERENCE = re.compile(r"\b(?:this|that|it|its|he|she|his|her|the (?:book|novel|author|writer))\b", re.I)
STOP = set(
    "a an and are about can could did do does for from give had has have he her him his how i in "
    "is it its me of on or please she that the their them this to was were what when where which who "
    "whose why with would you tell explain background context".split()
)
AUTHOR_DETAIL = re.compile(r"\b(?:biography|author|writer|wrote|life|influenced|inspired)\b", re.I)


def search_terms(question: str, title: str = "", author: str = "") -> str:
    if REFERENCE.search(question):
        if author and AUTHOR_DETAIL.search(question):
            primary = author.split(";", 1)[0]
            return re.sub(r",?\s+\d{4}[-–].*$", "", primary).strip()[:160]
        if title:
            return title[:160]
    words = re.findall(r"[^\W_]+(?:['’-][^\W_]+)*", question)
    return " ".join(word for word in words if word.casefold() not in STOP)[:160].strip()


class WikipediaQA:
    def __init__(self, http, gutenberg, archive):
        self.http = http
        self.gutenberg = gutenberg
        self.archive = archive
        self.cache = OrderedDict()

    async def context(self, request: QuestionRequest):
        if not REFERENCE.search(request.question):
            return "", ""
        edition = request.reader_edition
        if edition:
            if edition.provider == "archive":
                book, _ = await self.archive.item(edition.id)
            elif edition.id.isascii() and edition.id.isdigit() and len(edition.id) <= 7:
                book = await self.gutenberg.get_book(int(edition.id))
            else:
                return "", ""
            return book.title, book.author
        if request.book_id:
            book = await get_book_by_id(request.book_id)
            if book:
                return book["title"], book.get("author") or ""
        return "", ""

    async def lookup(self, terms: str) -> list[dict]:
        key = terms.casefold()
        cached = self.cache.get(key)
        if cached and cached[0] > time.monotonic():
            self.cache.move_to_end(key)
            return cached[1]
        response = await self.http.get(API, params={
            "action": "query", "format": "json", "formatversion": 2, "generator": "search",
            "gsrsearch": terms, "gsrnamespace": 0, "gsrlimit": 4, "prop": "extracts|pageprops",
            "ppprop": "disambiguation", "exintro": 1, "explaintext": 1, "exchars": 1500, "exlimit": 4,
        }, headers={"User-Agent": USER_AGENT}, timeout=9, follow_redirects=False)
        response.raise_for_status()
        data = response.json()
        if "error" in data:
            raise ValueError("MediaWiki returned an API error")
        pages = data.get("query", {}).get("pages", [])
        articles = [
            page for page in pages
            if isinstance(page.get("pageid"), int) and page["pageid"] > 0
            and page.get("title") and (page.get("extract") or "").strip()
            and "disambiguation" not in (page.get("pageprops") or {})
        ]
        articles.sort(key=lambda page: page.get("index", 100))
        self.cache[key] = (time.monotonic() + 300, articles[:3])
        self.cache.move_to_end(key)
        if len(self.cache) > 128:
            self.cache.popitem(last=False)
        return articles[:3]

    async def answer(self, request: QuestionRequest) -> QuestionResponse:
        title = ""

        def reply(message, sources=(), outcome="answered", model="Wikipedia"):
            return QuestionResponse(
                question=request.question, answer=message, sources=list(sources), model_used=model,
                outcome=outcome, evidence_note="Based on English Wikipedia article introductions." if outcome == "answered" else None,
                reader_edition=request.reader_edition, reader_title=title or None,
            )

        try:
            title, author = await self.context(request)
        except (httpx.HTTPError, HTTPException):
            author = ""
        terms = search_terms(request.question, title, author)
        if not terms:
            return reply("Which author, book, or topic should I look up on Wikipedia?", outcome="clarification_needed")
        with qa_span("folio.qa.wikipedia", run_type="retriever") as trace:
            try:
                articles = await self.lookup(terms)
            except (httpx.HTTPError, ValueError, TypeError, AttributeError):
                return reply("Wikipedia is temporarily unavailable. You can try again or switch back to Folio sources.",
                             outcome="provider_error")
            trace["article_count"] = len(articles)
        if not articles:
            return reply("I couldn’t find a relevant Wikipedia article. Try a specific title, author, or topic.",
                         outcome="insufficient_evidence")

        sources = {}
        evidence = {}
        for i, article in enumerate(articles, 1):
            citation_id = str(i)
            evidence[citation_id] = f"{article['title']}\n{' '.join(article['extract'].split())}"
            sources[citation_id] = SourceCitation(
                citation_id=citation_id, book_id=f"wikipedia:{article['pageid']}", title=article["title"],
                author="Wikipedia contributors", source_url=f"https://en.wikipedia.org/?curid={article['pageid']}",
                source_kind="wikipedia", excerpt="",
            )
        question = f"{request.question}\nSelected work: {title}" if title else request.question
        outcome, claims = await run_in_threadpool(
            generate_grounded_claims, question, evidence, request.spoiler_free, reading_mode="wikipedia",
        )
        if not claims:
            message = ("I found these articles, but the AI service couldn’t finish the answer."
                       if outcome == "provider_error" else "The article extracts don’t support an answer to that question.")
            return reply(message, sources.values(), outcome=outcome)

        lines = []
        cited = {}
        for claim in claims:
            ids = dict.fromkeys(reference.source_id for reference in claim.references)
            lines.append(f"{claim.text} " + " ".join(f"[{citation_id}]" for citation_id in ids))
            for reference in claim.references:
                source = cited.setdefault(reference.source_id, sources[reference.source_id])
                if reference.quote not in source.quotes:
                    source.quotes.append(reference.quote)
        return reply("\n\n".join(lines), cited.values(), model=get_llm_model_name())
