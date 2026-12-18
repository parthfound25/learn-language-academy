"""Per-account course availability rules."""


def available_learning_languages(username):
    """Return courses visible to the signed-in learner.

    Angolan Portuguese is reserved for the Parth Sharma account. All other
    accounts, including newly added learners, can access Canadian French only.
    """
    if username == "Parth Sharma":
        return ("Canadian French", "Angolan Portuguese")
    return ("Canadian French",)
