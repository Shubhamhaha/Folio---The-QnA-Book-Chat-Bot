"""
Pydantic models for request/response validation.
"""

from pydantic import BaseModel, Field, HttpUrl, field_validator
from typing import Optional, List, Literal
from datetime import datetime


class OpenLibraryWork(BaseModel):
    id: str
    title: str
    authors: list[str] = Field(default_factory=list)
    first_publish_year: int | None = None
    cover_image: str | None = None
    source_url: str
    edition_count: int | None = None
    matched_edition_id: str | None = None


class OpenLibraryEdition(BaseModel):
    id: str
    title: str
    publish_date: str | None = None
    page_count: int | None = None
    physical_format: str | None = None
    languages: list[str] = Field(default_factory=list)
    isbn_10: list[str] = Field(default_factory=list)
    isbn_13: list[str] = Field(default_factory=list)
    source_url: str


class DiscoveryResults(BaseModel):
    works: list[OpenLibraryWork]
    page: int
    has_next: bool


class DiscoveryWorkDetails(BaseModel):
    work: OpenLibraryWork
    description: str | None = None
    editions: list[OpenLibraryEdition]


class DiscoveryImport(BaseModel):
    work_id: str = Field(pattern=r"^OL[0-9]+W$")
    edition_id: str = Field(pattern=r"^OL[0-9]+M$")


DiscoveryField = Literal["all", "title", "author", "subject", "isbn"]


class BookBase(BaseModel):
    title: str
    author: str
    rating: Optional[float] = None
    reviews_count: Optional[int] = None
    description: Optional[str] = None
    genre: Optional[str] = None
    book_url: Optional[str] = None
    cover_image: Optional[str] = None
    price: Optional[str] = None
    open_library_work: OpenLibraryWork | None = None
    open_library_edition: OpenLibraryEdition | None = None


class BookCreate(BookBase):
    pass


class AIInsights(BaseModel):
    summary: Optional[str] = None
    genre_classification: Optional[str] = None
    sentiment: Optional[str] = None
    sentiment_score: Optional[float] = None
    key_themes: Optional[List[str]] = []

    @field_validator("sentiment", mode="before")
    @classmethod
    def normalize_sentiment(cls, value):
        # Older imports stored sentiment as a structured object.
        if isinstance(value, dict):
            value = value.get("label", "Neutral")
        return value


class BookResponse(BookBase):
    id: str
    ai_insights: Optional[AIInsights] = None
    created_at: Optional[datetime] = None
    embedding_stored: bool = False

    class Config:
        from_attributes = True


class BookListResponse(BaseModel):
    books: List[BookResponse]
    total: int
    page: int
    page_size: int


class ScrapeRequest(BaseModel):
    url: str = "https://books.toscrape.com"
    max_pages: int = Field(default=3, ge=1, le=10)
    genre_filter: Optional[str] = None


class ReaderEdition(BaseModel):
    provider: Literal["gutenberg", "archive"]
    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
    format: Literal["text", "pdf"]


class QuestionRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=500)
    book_id: Optional[str] = None  # If None, search across all books
    spoiler_free: bool = False
    reader_edition: ReaderEdition | None = None
    include_spoilers: bool = False
    use_wikipedia: bool = False
    source_mode: Literal["auto", "folio", "wikipedia"] = "auto"


class SourceCitation(BaseModel):
    book_id: str
    title: str
    author: str
    relevance_score: float | None = None
    excerpt: str
    citation_id: str | None = None
    source_url: str | None = None
    quotes: list[str] = Field(default_factory=list)
    reader_path: str | None = None
    location: str | None = None
    source_kind: Literal["wikipedia"] | None = None


class BookOption(BaseModel):
    title: str
    author: str | None = None
    page_count: int | None = None
    publication: str | None = None
    edition_label: str | None = None
    edition_title: str | None = None
    edition_languages: list[str] = Field(default_factory=list)
    details_path: str
    source_url: str | None = None


class ModelUsage(BaseModel):
    calls: int = 0
    calls_with_usage: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class QuestionResponse(BaseModel):
    question: str
    answer: str
    sources: List[SourceCitation]
    model_used: str
    outcome: Literal["answered", "insufficient_evidence", "clarification_needed", "provider_error"] = "answered"
    book_options: list[BookOption] = Field(default_factory=list)
    options_format: Literal["shortlist", "comparison"] | None = None
    shelf_saved: bool = False
    model_usage: ModelUsage | None = None
    evidence_note: str | None = None
    reader_edition: ReaderEdition | None = None
    reader_title: str | None = None


class RecommendationResponse(BaseModel):
    book_id: str
    title: str
    author: str
    genre: Optional[str]
    rating: Optional[float]
    cover_image: Optional[str]
    reason: str
    similarity_score: float


class ScrapeResponse(BaseModel):
    message: str
    books_scraped: int
    books_added: int


class HealthResponse(BaseModel):
    status: str
    mongodb: str
    chromadb: str
    llm_provider: str
