"""Custom exceptions for XMI2SDC."""

from __future__ import annotations


class XmiParseError(Exception):
    """Raised when XMI parsing fails due to malformed or unsupported input."""


class DialectDetectionError(XmiParseError):
    """Raised when the XMI dialect cannot be determined."""


class MappingError(Exception):
    """Raised when UML-to-SDC4 type mapping fails."""


class AssemblyError(Exception):
    """Raised when SDCStudio Assembly API interaction fails."""


class AssemblyApiError(AssemblyError):
    """Raised when the Assembly API returns an error response."""


class InsufficientFundsError(AssemblyError):
    """
    Raised when SDCStudio returns HTTP 402.

    Carries the server's credits figures when present. Users are quoted credits
    at 1,000 per USD, so anything shown to a person uses ``*_credits``; the USD
    values are retained for accounting.
    """

    def __init__(
        self,
        message: str = "Insufficient credits.",
        *,
        estimated_cost_credits: int | None = None,
        balance_credits: int | None = None,
    ):
        self.estimated_cost_credits = estimated_cost_credits
        self.balance_credits = balance_credits
        super().__init__(message)


class ApprovalRequiredError(AssemblyError):
    """
    Raised on SDCStudio's 403 ``approval_required`` or ``approval_pending`` (SDCStudio 4.34.0+).

    The charge is above what the API key may spend without the person's approval, and nothing
    was spent. ``approval_url`` is the page where the person approves it, signed in to
    SDCStudio; ``approval_id`` is sent back as ``approval_id`` on the same call, with the same
    arguments, once they have. ``pending`` is true when an approval was sent that the person
    has not acted on yet.
    """

    def __init__(
        self,
        message: str,
        *,
        approval_url: str = "",
        approval_id: str = "",
        estimated_cost_credits: int | None = None,
        pending: bool = False,
    ):
        self.approval_url = approval_url
        self.approval_id = approval_id
        self.estimated_cost_credits = estimated_cost_credits
        self.pending = pending
        super().__init__(message)


class ApprovalEndedError(AssemblyApiError):
    """
    Raised when an approval sent with the request can no longer be used.

    ``error_type`` is SDCStudio's: ``approval_denied``, ``approval_used``,
    ``approval_mismatch`` or ``approval_expired``. Nothing was spent.
    """

    def __init__(self, message: str, *, error_type: str = ""):
        self.error_type = error_type
        super().__init__(message)


class ApiKeyRefusedError(AssemblyApiError):
    """
    Raised on any other 403 from SDCStudio: the API key may not make this call.

    A run key (``sdcstudio_run_...``) on the REST API, an older key made for a hosted AI
    platform, a key past its spending limit (``key_spend_limit``) or a key without the scope.
    ``error_type`` is the server's, when it sent one.
    """

    def __init__(self, message: str, *, error_type: str = ""):
        self.error_type = error_type
        super().__init__(message)
