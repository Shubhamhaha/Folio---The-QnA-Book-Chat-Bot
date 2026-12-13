"""Decide when a Folio question calls for outside background."""

import re

from app.models.schemas import QuestionRequest


BOOK_CONTENT = re.compile(
    r"\b(?:plot|chapters?|scenes?|protagonist|characters?|quotes?|quotations?|passages?|spoilers?|"
    r"ending|epilogue|climax|narrator|themes? of (?:this|the) (?:book|novel)|"
    r"what happens|how (?:does|did) .{0,45} end|"
    r"(?:summari[sz]e|synopsis|overview of) (?:the whole |this |that |the )?(?:book|novel|text|story))\b",
    re.I,
)
FOLIO_ACTION = re.compile(
    r"^\s*(?:(?:can|could|would) you\s+)?(?:please\s+)?(?:save|add|recommend|suggest)\b|"
    r"\b(?:open ?library|isbn(?:-1[03])?|page count|how many pages|my shelf|catalog (?:ratings?|edition))\b|"
    r"\b(?:find|show|compare)\b.{0,50}\b(?:editions?|books? (?:by|with|under|about))\b",
    re.I,
)
BACKGROUND = re.compile(
    r"\b(?:historical context|historical background|cultural context|political context|social context|"
    r"historical setting outside|real[- ]world background|historical period|background (?:on|about|of)|"
    r"literary (?:movement|history|period|context|genre|style|influence)|author(?:’s|'s|s')? (?:life|biography|background)|"
    r"biography|life of|tell me about (?:the|this) (?:author|writer)|"
    r"what influenced|what inspired|influences? on|inspired by|how did .{1,80}\binfluence|"
    r"(?:antecedents?|origins?|history) of|"
    r"romanticism|modernism|postmodernism|magical realism|magic realism|literary realism|gothic (?:fiction|novels?)|"
    r"regency era|victorian era|enlightenment|industrial revolution|"
    r"(?:nineteenth|eighteenth|twentieth|[0-9]{1,2}(?:th|st|nd|rd))[- ]century (?:literature|society|history))\b",
    re.I,
)
PERSON_BACKGROUND = re.compile(
    r"^\s*(?i:who (?:is|was)|tell me about)\s+[A-Z][\w’'-]+(?:\s+[A-Z][\w’'-]+){1,4}[?.!]?\s*$"
)


def use_wikipedia_for(request: QuestionRequest, *, discovery: bool = False) -> bool:
    if request.source_mode == "folio":
        return False
    if request.source_mode == "wikipedia" or request.use_wikipedia:
        return True
    question = request.question
    if discovery or FOLIO_ACTION.search(question) or BOOK_CONTENT.search(question):
        return False
    if BACKGROUND.search(question):
        return True
    return not (request.book_id or request.reader_edition) and bool(PERSON_BACKGROUND.fullmatch(question))
