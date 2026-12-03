"""WEB-T01: the one error shape every response uses (WEB-I01)."""


class ApiError(Exception):
    """An error the API answers on purpose, with a status and a stable code."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message


def error_body(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}
