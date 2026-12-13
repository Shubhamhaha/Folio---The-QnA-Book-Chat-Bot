import unittest

from app.models.account import Preferences
from app.services.personal_recommendations import _rank, _taste


def book(book_id, title, genre, author="Unknown", rating=4):
    return {"id": book_id, "title": title, "author": author, "genre": genre, "rating": rating}


class PersonalRecommendationsTests(unittest.TestCase):
    def test_favorite_genre_ranks_a_lower_rated_match_first(self):
        mystery = book("mystery", "Signal at Midnight", "Mystery", rating=3)
        fantasy = book("fantasy", "Moon Map", "Fantasy", rating=5)
        taste = _taste(Preferences(favorite_genres=["mystery"]), [], [], {})
        choices = _rank([fantasy, mystery], taste, {}, set(), 2)
        self.assertEqual(choices[0].book.id, "mystery")
        self.assertIn("preference", choices[0].reason)

    def test_like_adds_positive_author_signal_and_exclusion_has_priority(self):
        liked = book("liked", "Old Signals", "Mystery", "Mira Sen")
        sister = book("sister", "Coastal Secrets", "Thriller", "Mira Sen")
        other = book("other", "Distant Signal", "Mystery")
        taste = _taste(Preferences(), [], [{"book_id": "liked"}], {"liked": liked})
        picked = _rank([other, sister, liked], taste, {}, {"liked"}, 3)
        self.assertEqual([row.book.id for row in picked], ["sister", "other"])
        self.assertIn("Old Signals", picked[0].reason)

    def test_unknown_author_does_not_create_a_shared_author_signal(self):
        signal = book("seed", "Shelf title", "Poetry")
        target = book("target", "Unrelated title", "Science Fiction")
        taste = _taste(Preferences(), [{"book_id": "seed", "status": "finished"}], [], {"seed": signal})
        pick = _rank([target], taste, {}, set(), 1)[0]
        self.assertTrue(pick.reason.startswith("Rated"))

    def test_semantic_match_supplies_an_explanation_and_respects_skip(self):
        signal = book("seed", "Propulsive shelf title", "Poetry")
        signal["description"] = "A detailed catalog description about restoration and community gatherings. " * 2
        similar = book("match", "Sisters in the Garden", None)
        other = book("other", "Planetary Survey", "Science Fiction", rating=5)
        taste = _taste(Preferences(), [{"book_id": "seed", "status": "reading"}], [], {"seed": signal})
        self.assertTrue(taste.descriptions)
        self.assertIn("catalog description", _rank([other, similar], taste, {"match": 0.7}, set(), 2)[0].reason)
        self.assertEqual([row.book.id for row in _rank([other, similar], taste, {"match": 0.7}, {"match"}, 2)], ["other"])

    def test_multiple_editions_of_a_work_do_not_repeat_a_pick(self):
        anthology = {
            "id": "OL123W", "title": "Example", "source_url": "https://openlibrary.org/works/OL123W",
        }
        first = {**book("first", "Example", "Mystery", rating=5), "open_library_work": anthology}
        second = {**book("second", "Example in Translation", "Mystery"), "open_library_work": anthology}
        self.assertEqual([row.book.id for row in _rank([second, first], _taste(Preferences(), [], [], {}), {}, set(), 5)], ["first"])
        self.assertEqual(_rank([second], _taste(Preferences(), [], [], {}), {}, {"first"}, 5, {"OL123W"}), [])
