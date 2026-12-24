"""Messages to people. Package J builds the inbox."""


def send(user_ids, league_id, kind, text, url):
    """Send one message to each person.

    It does nothing yet, on purpose: other packages may already call it, and a message that does
    not arrive must not stop a move or a draft.
    """
