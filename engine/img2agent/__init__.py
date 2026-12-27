"""The img2agent engine: single owner of generation, data and the queue."""

__version__ = "1.0.0"


class AppError(Exception):
    """Error that can be shown to the user or an agent as it is.

    hint: a concrete next step that solves it. code: short code the window can tell apart.
    """

    def __init__(self, message: str, hint: str = "", code: str = "error", status: int = 400) -> None:
        super().__init__(message)
        self.hint = hint
        self.code = code
        self.status = status


class NotFound(AppError):
    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message, hint, "not_found", 404)
