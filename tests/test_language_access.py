from language_access import available_learning_languages


def test_parth_sharma_can_access_both_available_courses():
    assert available_learning_languages("Parth Sharma") == (
        "Canadian French",
        "Angolan Portuguese",
    )


def test_other_learners_only_see_canadian_french():
    for username in ("User 2", "Learner", "Admin", "parth sharma", ""):
        assert available_learning_languages(username) == ("Canadian French",)
