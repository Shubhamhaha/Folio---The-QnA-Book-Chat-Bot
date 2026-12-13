"""Rank shared catalog books using one reader's explicit preferences and shelf."""

from asyncio import gather
from collections import defaultdict
from dataclasses import dataclass, field
import math

from starlette.concurrency import run_in_threadpool

from app.models.account import PersonalRecommendation, PersonalRecommendations, Preferences, RecommendationTitle
from app.services.rag_service import search_similar_chunks
from app.utils.database import get_books_by_ids, get_db, recommendation_candidates

SHELF_WEIGHTS = {"want_to_read": 1, "reading": 3, "finished": 4}


@dataclass
class Taste:
    genres: dict[str, list[tuple[int, str]]] = field(default_factory=lambda: defaultdict(list))
    authors: dict[str, list[tuple[int, str]]] = field(default_factory=lambda: defaultdict(list))
    descriptions: list[str] = field(default_factory=list)


def _key(value: str | None) -> str:
    return (value or "").strip().casefold()


def _taste(preferences: Preferences, shelf: list[dict], liked: list[dict], books: dict[str, dict]) -> Taste:
    taste = Taste()
    for genre in dict.fromkeys(preferences.favorite_genres):
        if not taste.genres[_key(genre)]:
            taste.genres[_key(genre)].append((8, f"Matches your preference for {genre}."))

    signals = {row["book_id"]: (SHELF_WEIGHTS.get(row["status"], 1), "on your shelf") for row in shelf[:8]}
    signals.update({row["book_id"]: (6, "you liked") for row in liked[:6]})

    for book_id, (weight, reason) in sorted(signals.items(), key=lambda item: -item[1][0]):
        book = books.get(book_id)
        if not book:
            continue
        title = book["title"]
        if _key(book.get("genre")):
            taste.genres[_key(book["genre"])].append((weight, f"Shares a genre with “{title}” {reason}."))
        author = _key(book.get("author"))
        if author and author != "unknown":
            taste.authors[author].append((weight + 3, f"Shares an author with “{title}” {reason}."))
        description = (book.get("description") or "").strip()
        if len(description) >= 80 and len(taste.descriptions) < 3:
            taste.descriptions.append(f"{title}. {description[:300]}")
    return taste


def _work_id(book: dict) -> str | None:
    return (book.get("open_library_work") or {}).get("id")


def _rank(candidates, taste, semantic_scores, excluded, limit, excluded_works=None):
    seen_works = set(excluded_works or ())
    ranked = []
    for book in candidates:
        book_id = book["id"]
        work_id = _work_id(book)
        if book_id in excluded or work_id in seen_works:
            continue
        genre = taste.genres.get(_key(book.get("genre")), [])
        author = taste.authors.get(_key(book.get("author")), [])
        score = min(sum(weight for weight, _ in genre), 15) + min(sum(weight for weight, _ in author), 15)
        reasons = [max(group, key=lambda item: item[0])[1] for group in (genre, author) if group]
        similarity = semantic_scores.get(book_id, 0)
        if similarity >= 0.35:
            score += min(similarity, 1) * 5
            if not reasons:
                reasons.append("Its catalog description is similar to books you liked or shelved.")
        rating = book.get("rating")
        stars = rating if isinstance(rating, (int, float)) and math.isfinite(rating) and 0 < rating <= 5 else 0
        score += stars * 0.15
        reason = " ".join(reasons) or (f"Rated {stars:g}/5 in the Folio catalog." if stars else "A book from the Folio catalog.")
        ranked.append((score, book["title"].casefold(), book_id, work_id, book, reason))
    ranked.sort(key=lambda row: (-row[0], row[1], row[2]))
    recommendations = []
    for _, _, _, work_id, book, reason in ranked:
        if work_id and work_id in seen_works:
            continue
        if work_id:
            seen_works.add(work_id)
        recommendations.append(PersonalRecommendation(book=book, reason=reason))
        if len(recommendations) == limit:
            break
    return recommendations


async def recommend_for(user: dict, limit: int = 12) -> PersonalRecommendations:
    db = get_db()
    owner = {"user_id": user["_id"]}
    shelf, feedback = await gather(
        db.shelf_items.find(owner).sort("updated_at", -1).to_list(length=None),
        db.recommendation_feedback.find(owner).sort("updated_at", -1).to_list(length=None),
    )
    liked = [row for row in feedback if row["action"] == "like"]
    liked_ids = [row["book_id"] for row in liked]
    skipped_ids = [row["book_id"] for row in feedback if row["action"] == "skip"]
    excluded = {row["book_id"] for row in shelf} | set(skipped_ids) | set(liked_ids)
    records = await get_books_by_ids(list(excluded))
    excluded_works = {work_id for book in records.values() if (work_id := _work_id(book))}
    taste = _taste(Preferences.model_validate(user.get("preferences") or {}), shelf, liked, records)

    fallback = await recommendation_candidates(excluded)
    targeted = []
    if taste.genres or taste.authors:
        targeted = await recommendation_candidates(excluded, set(taste.genres), set(taste.authors), limit=72)

    scores = {}
    if taste.descriptions:
        chunks = await run_in_threadpool(search_similar_chunks, "\n".join(taste.descriptions), 24)
        for chunk in chunks:
            book_id = chunk["book_id"]
            if book_id not in excluded:
                scores[book_id] = max(scores.get(book_id, 0), chunk["score"])
    semantic = await get_books_by_ids(list(scores)) if scores else {}
    catalog = {book["id"]: book for book in fallback + targeted + list(semantic.values())}
    return PersonalRecommendations(
        recommendations=_rank(catalog.values(), taste, scores, excluded, limit, excluded_works),
        skipped=[RecommendationTitle(book_id=book_id, title=records[book_id]["title"])
                 for book_id in skipped_ids if book_id in records],
        liked=[RecommendationTitle(book_id=book_id, title=records[book_id]["title"])
               for book_id in liked_ids if book_id in records],
    )
