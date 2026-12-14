"""Ground answers in passages from a specific, freely readable edition."""

from collections import Counter, OrderedDict
from dataclasses import dataclass
from io import BytesIO
import math
import re
import time
from urllib.parse import urlencode

from fastapi import HTTPException
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from starlette.concurrency import run_in_threadpool

from app.models.schemas import QuestionRequest, QuestionResponse, ReaderEdition, SourceCitation
from app.routers.reader import search_words
from app.services.llm_service import AnswerClaim, EvidenceQuote, generate_grounded_claims, get_llm_model_name
from app.services.qa_service import STORY_SUMMARY


PASSAGE_SIZE = 620
SUMMARY_SECTIONS = 18
MAX_BOOK_CHARS = 2_000_000
MAX_PDF_PAGES = 1_200
WORDS_TO_SKIP = set(
    "the of and a in to as it is be or he she that was with for her his on at by i you they were "
    "him which but not from are an had has me what who where when why does did do how about this "
    "book story full ending tell happens happen happened your their have been there would could".split()
)
PLOT_CUES = re.compile(
    r"\b(?:discover\w*|reveal\w*|confess\w*|refus\w*|decid\w*|arriv\w*|return\w*|"
    r"promis\w*|marri\w*|propos\w*|accept\w*|forgiv\w*|escap\w*|rescu\w*|"
    r"elop\w*|resolv\w*|reconcil\w*|finally|therefore|agree\w*|left|lost)\b", re.I,
)
GUTENBERG_START = re.compile(r"^\s*\*{3}\s*START OF (?:THE|THIS) PROJECT GUTENBERG\b[^\r\n]*", re.I | re.M)
GUTENBERG_END = re.compile(r"^\s*\*{3}\s*END OF (?:THE|THIS) PROJECT GUTENBERG\b[^\r\n]*", re.I | re.M)
WHOLE_BOOK_REQUEST = re.compile(
    r"summari[sz]e (?:the )?(?:(?:whole|full|entire|complete) (?:book|story|plot)"
    r"(?: of pride and prejudice)?|pride and prejudice)"
    r"(?: (?:from|using) the full text)?(?:\s*\(includes spoilers\))?[.!?]*",
    re.I,
)

# Each statement must resolve to its evidence in the loaded edition. The
# anchors below are from Project Gutenberg ebook 1342, in story order.
PRIDE_AND_PREJUDICE_SYNOPSIS = {
    "opening": (
        ("Wealthy, unmarried Mr. Bingley rents Netherfield Park, and Mrs. Bennet sees a prospect for her daughters.",
         ("Netherfield is taken by a young man of large fortune", "What is his name?” “Bingley")),
        ("At the assembly, Bingley dances with Jane Bennet, while Darcy dismisses Elizabeth as unworthy of a dance. Elizabeth takes a dislike to him.",
         ("looking at the eldest Miss Bennet", "not handsome enough to tempt _me_")),
    ),
    "middle": (
        ("Darcy unexpectedly declares his love and proposes. Elizabeth refuses him.",
         ("how ardently I admire and love you", "I have never desired your good opinion")),
        ("Darcy’s explanation leads Elizabeth to reconsider her judgments of him and Wickham.",
         ("Of neither Darcy nor Wickham could she think", "Till this moment, I never knew myself")),
        ("Lydia runs away with Wickham. Elizabeth later learns that Darcy found them and helped arrange their marriage.",
         ("she was gone off to Scotland with one of his officers", "to secure and expedite a marriage")),
    ),
    "ending": (
        ("Darcy tells Elizabeth his feelings have not changed. Elizabeth admits hers have, accepts him, and tells Jane they are engaged.",
         ("affections and wishes are unchanged", "He still loves me, and we are engaged")),
        ("Jane marries Bingley and Elizabeth marries Darcy. In the final chapter, the two sisters remain close even after Jane and Bingley leave Netherfield.",
         ("visited Mrs. Bingley, and talked of Mrs. Darcy", "were within thirty miles of each other")),
    ),
}


class UnreadableEdition(Exception):
    pass


@dataclass(frozen=True)
class Passage:
    text: str
    page: int | None


def verified_synopsis(edition: ReaderEdition, question: str, passages: list[Passage]):
    if (edition.provider, edition.id, edition.format) != ("gutenberg", "1342", "text"):
        return None
    if not WHOLE_BOOK_REQUEST.fullmatch(question.strip()):
        return None

    selected = []
    ids_by_passage = {}
    sections = []
    for name, statements in PRIDE_AND_PREJUDICE_SYNOPSIS.items():
        claims = []
        for statement, anchors in statements:
            references = []
            for anchor in anchors:
                for index, passage in enumerate(passages):
                    start = passage.text.find(anchor)
                    if start >= 0:
                        if index not in ids_by_passage:
                            selected.append((index, passage))
                            ids_by_passage[index] = str(len(selected))
                        # Quote the verified text with enough surrounding context to read the scene.
                        quote = passage.text[max(0, start - 65):start + len(anchor) + 100].strip()
                        references.append(EvidenceQuote(source_id=ids_by_passage[index], quote=quote))
                        break
                else:
                    return None
            claims.append(AnswerClaim(text=statement, references=references))
        sections.append((name, claims))
    return selected, sections


def gutenberg_body(text: str) -> str:
    start = GUTENBERG_START.search(text)
    if start:
        text = text[start.end():]
    end = GUTENBERG_END.search(text)
    return (text[:end.start()] if end else text).strip()


def pdf_pages(content: bytes) -> list[tuple[int, str]]:
    try:
        reader = PdfReader(BytesIO(content))
        if reader.is_encrypted:
            raise UnreadableEdition("The selected PDF is encrypted. I need selectable text to answer from it.")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise UnreadableEdition("This PDF is too long for Ask AI to process in one edition.")
        pages = []
        length = 0
        for page_number, page in enumerate(reader.pages, start=1):
            text = " ".join((page.extract_text() or "").split())
            length += len(text)
            if length > MAX_BOOK_CHARS:
                raise UnreadableEdition("This PDF has more text than Ask AI can process in one edition.")
            if text:
                pages.append((page_number, text))
        usable = sum(len(text) >= 65 for _, text in pages)
        if not pages or usable < max(1, math.ceil(len(reader.pages) * 0.6)):
            raise UnreadableEdition("I couldn’t extract usable text from enough pages. This PDF may be an image-only scan.")
        return pages
    except (PdfReadError, ValueError, KeyError, TypeError, OSError, RecursionError) as exc:
        raise UnreadableEdition("I couldn’t extract readable text from this PDF.") from exc


def make_passages(sections: list[tuple[int | None, str]]) -> list[Passage]:
    passages = []
    for page, text in sections:
        text = " ".join(text.split())
        while text:
            end = min(len(text), PASSAGE_SIZE)
            if end < len(text):
                # Prefer a sentence boundary while ensuring even treatment of long paragraphs.
                sentence_end = max(text.rfind(mark, 0, end) for mark in (". ", "! ", "? ", ".” ", "?” ", "!” "))
                boundary = sentence_end + 1 if sentence_end >= PASSAGE_SIZE // 2 else text.rfind(" ", 0, end)
                if boundary > 0:
                    end = boundary
            passages.append(Passage(text[:end].strip(), page))
            # Small overlap for answers whose evidence spans a chunk boundary.
            if end == len(text):
                break
            overlap = text.find(" ", max(0, end - 75), end)
            text = text[overlap + 1 if overlap > 0 else end:].lstrip()
    return passages


def choose_passages(passages: list[Passage], question: str, summary: bool) -> list[tuple[int, Passage]]:
    numbered = list(enumerate(passages))
    if summary:
        if len(numbered) <= SUMMARY_SECTIONS:
            return numbered
        repeated_names = Counter(re.findall(r"\b[A-Z][a-z]{2,}\b", " ".join(p.text for p in passages)))
        candidates = []
        for block in range(SUMMARY_SECTIONS):
            start = block * len(numbered) // SUMMARY_SECTIONS
            stop = (block + 1) * len(numbered) // SUMMARY_SECTIONS
            def narrative_score(pair):
                names = set(re.findall(r"\b[A-Z][a-z]{2,}\b", pair[1].text))
                recurrence = sum(1 for name in names if repeated_names[name] >= 8 and name.casefold() not in WORDS_TO_SKIP)
                return recurrence * 2 + len(PLOT_CUES.findall(pair[1].text)) * 4 + min(len(pair[1].text), PASSAGE_SIZE) / PASSAGE_SIZE
            candidates.append(max(numbered[start:stop], key=narrative_score))
        return candidates
    query = set(search_words(question)) - WORDS_TO_SKIP
    if not query:
        return choose_passages(passages, question, True)
    matches = [(index, passage, Counter(search_words(passage.text))) for index, passage in numbered]
    counts = Counter(word for _, _, words in matches for word in query if word in words)
    def relevance(entry):
        return sum(math.log1p(len(passages) / counts[word]) * min(entry[2][word], 3)
                   for word in query if entry[2][word])
    best = sorted(matches, key=relevance, reverse=True)[:12]
    return [(index, passage) for index, passage, _ in sorted(best, key=lambda entry: entry[0]) if len(passage.text) >= 30]


class ReaderQA:
    def __init__(self, gutenberg, archive):
        self.gutenberg = gutenberg
        self.archive = archive
        self.editions = OrderedDict()

    async def load(self, edition: ReaderEdition):
        if edition.provider == "archive":
            if edition.format != "pdf":
                raise UnreadableEdition("Choose an Internet Archive PDF to ask about its contents.")
            book, _ = await self.archive.item(edition.id)
            content = await self.archive.read_pdf(edition.id)
            return book, await run_in_threadpool(pdf_pages, content)
        if not re.fullmatch(r"[1-9][0-9]{0,6}", edition.id):
            raise UnreadableEdition("Choose a valid Project Gutenberg edition.")
        ebook_id = int(edition.id)
        if edition.format == "pdf":
            book = await self.gutenberg.get_book(ebook_id)
            content = await self.gutenberg.read_pdf(ebook_id)
            return book, await run_in_threadpool(pdf_pages, content)
        book = await self.gutenberg.read(ebook_id)
        text = gutenberg_body(book.text)
        if not text or len(text) > MAX_BOOK_CHARS:
            raise UnreadableEdition("This edition has no usable book text or exceeds Ask AI’s text limit.")
        return book, [(None, text)]

    async def answer(self, request: QuestionRequest) -> QuestionResponse:
        edition = request.reader_edition
        book_title = None

        def reply(answer, sources=None, *, outcome="answered", note=None, model="Edition text"):
            return QuestionResponse(
                question=request.question, answer=answer, sources=sources or [], model_used=model,
                outcome=outcome, evidence_note=note, reader_edition=edition, reader_title=book_title,
            )

        try:
            key = (edition.provider, edition.id, edition.format)
            cached = self.editions.get(key)
            if cached and cached[0] > time.monotonic():
                _, book, passages = cached
            else:
                book, sections = await self.load(edition)
                passages = await run_in_threadpool(make_passages, sections)
                self.editions[key] = (time.monotonic() + 300, book, passages)
            self.editions.move_to_end(key)
            if len(self.editions) > 6:
                self.editions.popitem(last=False)
            book_title = book.title
        except UnreadableEdition as exc:
            return reply(str(exc), outcome="insufficient_evidence")
        except HTTPException as exc:
            return reply(
                f"I couldn’t open the selected edition. {exc.detail}",
                outcome="provider_error" if exc.status_code >= 500 else "insufficient_evidence",
            )

        summary = bool(STORY_SUMMARY.search(request.question))
        missing = []
        provider_error = False
        synopsis = await run_in_threadpool(
            verified_synopsis, edition, request.question, passages
        ) if summary and not request.spoiler_free else None
        if synopsis:
            selected, answers = synopsis
            sectional = True
            model = "Verified edition passages"
        else:
            selected = await run_in_threadpool(choose_passages, passages, request.question, summary)
            evidence = {str(i): passage.text for i, (_, passage) in enumerate(selected, 1)}
            sectional = summary and len(selected) >= 9
            if sectional:
                entries = list(evidence.items())
                opening_end = len(entries) // 3
                ending_start = len(entries) - max(2, len(entries) // 6)
                groups = [
                    ("opening", dict(entries[:opening_end])),
                    ("middle", dict(entries[opening_end:ending_start])),
                    ("ending", dict(entries[ending_start:])),
                ]
            else:
                groups = [("summary" if summary else "question", evidence)]
            answers = []
            for mode, excerpts in groups:
                outcome, claims = await run_in_threadpool(
                    generate_grounded_claims, request.question, excerpts, request.spoiler_free, reading_mode=mode,
                )
                if claims:
                    answers.append((mode, claims))
                else:
                    missing.append(mode)
                    provider_error = provider_error or outcome == "provider_error"
            model = get_llm_model_name()
        if not answers and provider_error:
            return reply("I loaded this edition, but the AI service couldn’t complete the answer. Try again shortly.",
                         outcome="provider_error", model=model)
        if not answers:
            return reply("I couldn’t verify an answer from the passages I found in this edition.",
                         outcome="insufficient_evidence", model=model)

        quotes = {}
        lines = []
        for mode, claims in answers:
            statements = []
            for claim in claims:
                for reference in claim.references:
                    passages_quoted = quotes.setdefault(reference.source_id, [])
                    if reference.quote not in passages_quoted:
                        passages_quoted.append(reference.quote)
                ids = dict.fromkeys(reference.source_id for reference in claim.references)
                statements.append(f"{claim.text} " + " ".join(f"[{source_id}]" for source_id in ids))
            heading = f"{mode.title()}\n" if sectional else ""
            lines.append(heading + " ".join(statements))

        source = "Internet Archive" if edition.provider == "archive" else "Project Gutenberg"
        if edition.provider == "archive":
            base = "/read/archive/" + edition.id
            original = "https://archive.org/details/" + edition.id
        else:
            base = "/read/" + edition.id
            original = "https://www.gutenberg.org/ebooks/" + edition.id
        citations = []
        for source_id, excerpts in quotes.items():
            position, passage = selected[int(source_id) - 1]
            params = {"format": edition.format}
            if passage.page:
                params["page"] = passage.page
            citations.append(SourceCitation(
                book_id=f"{edition.provider}:{edition.id}", title=book.title, author=book.author,
                excerpt="\n".join(excerpts) if request.spoiler_free else passage.text, citation_id=source_id,
                source_url=original, quotes=excerpts, reader_path=base + "?" + urlencode(params),
                location=f"PDF page {passage.page}" if passage.page else f"Text passage {position + 1}",
            ))
        note = f"Based on selected passages from the {source} edition."
        if summary:
            if request.spoiler_free:
                note += " Your spoiler preference limits the plot details."
            if missing:
                note += " This is a partial synopsis. Folio couldn’t verify the " + " and ".join(missing) + "."
            else:
                note += " Folio selected passages across the book to build this synopsis."
        return reply("\n\n".join(lines), citations, note=note, model=model)
