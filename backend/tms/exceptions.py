class TMSError(Exception):
    def __init__(self, status: int | None = None):
        self.status = status
        super().__init__(f"{type(self).__name__} (HTTP {status or 'unavailable'})")


class Permanent(TMSError):
    """Rejected request or invalid contract."""


class Transient(TMSError):
    """Temporary failure after bounded attempts."""


class UncertainWrite(TMSError):
    """A submitted operation may already have taken effect."""
