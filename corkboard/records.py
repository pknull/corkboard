"""Check one record's fields against its collection, and clean the text.

`clean` always judges a whole record. An edit is the stored fields with the
submitted ones laid over them, then cleaned again as a whole, so a record can
never be edited into a shape that could not have been created.

Messages raised here are written for the visitor and name the field by its
label. They never echo the submitted value.
"""

import datetime
import re
import unicodedata

# Characters that hide, reorder or silently pad text: C0/C1 controls, the
# characters Unicode says to ignore when displaying (zero-width, bidirectional
# controls, fillers, variation selectors, tags), the blank braille cell, and
# lone surrogates, which cannot be stored. Stripping them from what is kept
# means two names that look the same compare the same, and a name made only of
# them counts as empty.
_INVISIBLE = re.compile(
    "[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5"
    "\u180b-\u180f\u200b-\u200f\u2028-\u202e\u2060-\u206f\u2800\u3164\ud800-\udfff"
    "\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb\U0001bca0-\U0001bca3\U0001d173-\U0001d17a"
    "\U000e0000-\U000e0fff]"
)
_SPACES = re.compile(r"[^\S\n]+")
_BLANK_LINES = re.compile(r"\n{3,}")
_TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]\Z")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")


class Invalid(ValueError):
    """A submitted record is not acceptable. Safe to show to the visitor."""


def clean_text(value, multiline):
    """Normalise text: no hidden characters, tidy spacing. May return ''."""
    value = unicodedata.normalize("NFC", value)
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    if not multiline:
        value = value.replace("\n", " ")
    value = _INVISIBLE.sub("", value.replace("\t", " "))
    value = _SPACES.sub(" ", value)
    value = "\n".join(line.strip() for line in value.split("\n"))
    return _BLANK_LINES.sub("\n\n", value).strip()


def _one(spec, value):
    label = spec["label"]
    kind = spec["type"]
    if kind == "bool":
        if value is None:
            value = False
        if not isinstance(value, bool):
            raise Invalid(f"{label}: must be yes or no")
        if spec["required"] and not value:
            raise Invalid(f"{label}: is required")
        return value
    if kind == "text" and value is not None:
        if not isinstance(value, str):
            raise Invalid(f"{label}: must be text")
        if len(value) > 4 * spec["max"] + 64:
            raise Invalid(f"{label}: is too long (at most {spec['max']} characters)")
        value = clean_text(value, spec["multiline"])
        if len(value) > spec["max"]:
            raise Invalid(f"{label}: is too long (at most {spec['max']} characters)")
    if value is None or value == "":
        if spec["required"]:
            raise Invalid(f"{label}: is required")
        return None
    if kind == "text":
        return value
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise Invalid(f"{label}: must be a whole number")
        if not spec["min"] <= value <= spec["max"]:
            raise Invalid(f"{label}: must be between {spec['min']} and {spec['max']}")
        return value
    if not isinstance(value, str):
        raise Invalid(f"{label}: is not valid")
    if kind == "choice":
        if value not in spec["values"]:
            raise Invalid(f"{label}: is not one of the choices")
        return value
    if kind == "date":
        try:
            if not _DATE.match(value):
                raise ValueError
            datetime.date.fromisoformat(value)
        except ValueError:
            raise Invalid(f"{label}: must be a date") from None
        return value
    if kind == "time":
        if not _TIME.match(value):
            raise Invalid(f"{label}: must be a time such as 18:30")
        return value
    raise Invalid(f"{label}: is not valid")  # an unknown type never validates


def clean(collection, data):
    """Return the record's fields, checked and cleaned, one entry per field."""
    if not isinstance(data, dict):
        raise Invalid("The record must be an object.")
    fields = collection["fields"]
    for key in data:
        if key not in fields:
            raise Invalid("The record has a field this page does not use.")
    return {name: _one(spec, data.get(name)) for name, spec in fields.items()}


def comparable(value):
    """The form in which two values count as the same for a uniqueness rule."""
    if isinstance(value, str):
        return unicodedata.normalize("NFKC", value).casefold()
    return value
