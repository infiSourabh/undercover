"""The app's only way to call the Copilot, laptop or Runtime."""


def start_turn(conversation_id: str, turn_id: str, message: str, token: str) -> None:
    """Ask the Copilot to work a turn. Wired to the Copilot app in a later phase."""
    del conversation_id, turn_id, message, token


def resume_turn(conversation_id: str, turn_id: str, accepted: bool, token: str) -> None:
    """Ask the Copilot to resume a confirmation. Wired in a later phase."""
    del conversation_id, turn_id, accepted, token
