"""The estimate that orders a review list, on its own; test_review.py covers it on the pages."""

import pytest
from curator import doubt

LOVED = {"imdb_votes": 200_000, "imdb_score": 8.1, "genres": ["Drama"]}
UNSEEN = {"imdb_votes": 900, "imdb_score": 4.2, "genres": ["Horror"]}


def model(kept=10, let_go=40):
    return doubt.learn([LOVED] * kept, [UNSEEN] * let_go)


def test_a_title_like_the_kept_ones_is_the_likelier_keep():
    learnt = model()
    like, unlike = doubt.chance(learnt, LOVED), doubt.chance(learnt, UNSEEN)
    assert 0 < unlike < 0.5 < like < 1
    # Its genre alone still says something; a fact no answer has says nothing.
    assert unlike < doubt.chance(learnt, {"genres": ["Drama"]})
    assert doubt.chance(learnt, {"genres": ["Western"]}) == doubt.chance(learnt, {})


@pytest.mark.parametrize("kept, let_go", [(4, 100), (5, 34), (0, 0)])
def test_too_few_answers_give_no_estimate(kept, let_go):
    learnt = model(kept, let_go)
    assert learnt is None
    assert doubt.chance(learnt, LOVED) is None
    assert doubt.alike(learnt, LOVED) is None
    assert doubt.said(None) == ""


def test_the_fewest_answers_that_will_do():
    assert model(5, 35) is not None


def test_a_card_counts_the_nearest_answers_only():
    learnt = model(10, 40)
    assert doubt.alike(learnt, LOVED) == (10, 30)  # the ten kept, then the nearest let go
    assert doubt.alike(learnt, UNSEEN) == (0, 30)
    assert doubt.said((10, 30)) == "You kept 10 of the 30 answered titles most like this"


@pytest.mark.parametrize(
    "row, names",
    [
        ({}, []),
        ({"imdb_votes": 0, "imdb_score": 0.0}, ["score:0"]),  # no votes is no fact
        ({"imdb_votes": 4_999, "imdb_score": 5.49}, ["votes:0", "score:0"]),
        ({"imdb_votes": 5_000, "imdb_score": 5.5}, ["votes:1", "score:1"]),
        ({"imdb_votes": 100_000, "imdb_score": 7.0}, ["votes:4", "score:4"]),
        ({"imdb_votes": True, "imdb_score": "8"}, []),
        ({"genres": ["War", "Drama", "War", None, 3]}, ["genre:Drama", "genre:War"]),
        ({"genres": None}, []),
    ],
)
def test_what_is_known_about_a_title(row, names):
    assert doubt.features(row) == names
