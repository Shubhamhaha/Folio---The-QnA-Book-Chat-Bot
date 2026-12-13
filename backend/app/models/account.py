from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, StringConstraints, UUID4

from app.models.schemas import BookResponse, DiscoveryField, QuestionRequest, QuestionResponse

ReadingStatus = Literal["want_to_read", "reading", "finished"]
SearchScope = Literal["library", "discover"]
GenreName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
UtcTime = Annotated[datetime, AfterValidator(lambda value: value.replace(tzinfo=value.tzinfo or timezone.utc))]


class Preferences(BaseModel):
    favorite_genres: list[GenreName] = Field(default_factory=list, max_length=10)
    spoiler_free: bool = True
    save_search_history: bool = False


class AccountUser(BaseModel):
    id: str
    name: str
    email: str
    preferences: Preferences


class SessionResponse(BaseModel):
    sign_in_enabled: bool
    user: AccountUser | None = None


class ShelfUpdate(BaseModel):
    status: ReadingStatus


class ShelfItem(ShelfUpdate):
    book: BookResponse
    updated_at: UtcTime


class RecommendationFeedback(BaseModel):
    action: Literal["like", "skip"]


class PersonalRecommendation(BaseModel):
    book: BookResponse
    reason: str


class RecommendationTitle(BaseModel):
    book_id: str
    title: str


class PersonalRecommendations(BaseModel):
    recommendations: list[PersonalRecommendation]
    skipped: list[RecommendationTitle]
    liked: list[RecommendationTitle]


class SearchHistoryRequest(BaseModel):
    q: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    scope: Literal["library", "discover"]
    field: Literal["all", "title", "author", "subject", "isbn"] = "all"


class SearchHistoryItem(SearchHistoryRequest):
    searched_at: UtcTime


class ChatCreate(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class ChatQuestion(QuestionRequest):
    turn_id: UUID4
    scope: SearchScope | None = None


class RememberedBook(BaseModel):
    title: str
    book_id: str | None = None
    work_id: str | None = None
    edition_id: str | None = None


class ChatMemory(BaseModel):
    scope: SearchScope = "library"
    books: list[RememberedBook] = Field(default_factory=list, max_length=5)
    page_limit: int | None = None
    discovery_query: str | None = None
    discovery_field: DiscoveryField = "all"


class ChatTurn(BaseModel):
    id: str
    response: QuestionResponse
    created_at: UtcTime
    scope: SearchScope = "library"
    page_limit: int | None = None


class ChatSummary(ChatCreate):
    id: str
    updated_at: UtcTime


class ChatDetails(ChatSummary):
    turns: list[ChatTurn] = Field(default_factory=list)
    scope: SearchScope = "library"
    page_limit: int | None = None
