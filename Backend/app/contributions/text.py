"""Text cleaning shared by the contribution services: the prod submit (A4) and the owner's dev review (A5). Pure."""
import unicodedata

from Backend.app.contributions.constants import note_max_chars


class TextRefused(ValueError):
    """`code` is bad_text (not a string, a control character other than newline and tab, a lone surrogate, or empty while
    required) or too_long. Fixed codes only: the text itself is never part of the error."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def clean_text(raw, required: bool, max_chars: int | None = None) -> str | None:
    """Trim; refuse anything that is not text, control characters other than newline and tab, and lone surrogates (jsonb would
    reject NUL and UTF-8 would reject a surrogate, a 500 instead of a 422). Empty -> None when not required. `max_chars` defaults
    to note_max_chars()."""
    if not isinstance(raw, str):
        raise TextRefused("bad_text")
    text = raw.replace("\r\n", "\n").replace("\r", "\n").strip()   # one line ending form, so a pasted CRLF text equals the stored LF one
    for ch in text:
        cat = unicodedata.category(ch)
        if cat == "Cs" or (cat == "Cc" and ch not in "\n\t"):
            raise TextRefused("bad_text")
    if not text:
        if required:
            raise TextRefused("bad_text")
        return None
    if len(text) > (max_chars if max_chars is not None else note_max_chars()):
        raise TextRefused("too_long")
    return text
