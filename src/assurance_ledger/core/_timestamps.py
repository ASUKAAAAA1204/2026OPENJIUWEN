from datetime import datetime, timezone


def utc_now_without_offset() -> datetime:
    """Legacy core records serialize UTC timestamps without a timezone suffix."""
    return datetime.now(timezone.utc).replace(tzinfo=None)
