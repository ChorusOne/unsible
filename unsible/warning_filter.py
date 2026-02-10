from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from unsible.errors import Diagnostic


class WarningFilter(Protocol):
    def should_show(self, diagnostic: "Diagnostic") -> bool:
        """Return True if diagnostic should be shown to user."""
        ...
