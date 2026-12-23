"""Safe text, numbers and tables for the Markdown files.

Names and texts in CAD files can be written by anyone, so every one passes through `escape` or `quoted`. After
that it cannot end a line, start a heading, table cell, link, HTML or code, or contain characters nobody sees.
Numbers always get a fixed form, so that the same CAD gives the same bytes on every computer.
"""

import re
import unicodedata
from collections.abc import Callable
from functools import lru_cache

from plank.shared.extraction import Document, DocumentKind, Parameter
from plank.shared.schema import NotExtracted
from plank.shared.units import UnitKind

NAME_LIMIT = 120
TEXT_LIMIT = 500  # for part files, where long text belongs
# Plank writes its reasons and messages itself, and the end often holds the point. They can name several files
# and parts, so this only stops a name that somebody made absurdly long
MESSAGE_LIMIT = 2000

# Characters with no visible shape: control, direction and other format characters, and private ones
_HIDDEN_KINDS = {"Cc", "Cf", "Cs", "Co"}
# These look empty too, but Unicode counts them as letters, marks or symbols
_ALSO_HIDDEN = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]"
)
# Characters that mean something in Markdown. An underscore inside a word, as in MOTOR_ARM_PORT, does not, nor
# does a star between spaces, as in "teeth * pitch".
# The last two stop web addresses from becoming links by themselves.
_SPECIAL = re.compile(
    r"[\\`\[\]|~$@]|\*(?! )|(?<! )\*|(?<![^\W_])_|_(?![^\W_])|(?<=:)/(?=/)|(?<=www)\.", re.IGNORECASE
)


@lru_cache(20_000)  # a robot repeats the same few hundred names thousands of times
def escape(text: str, limit: int = NAME_LIMIT) -> str:
    """Text from a CAD file, safe in the middle of a line. Never put it at the start of one."""
    text = _SPECIAL.sub(r"\\\g<0>", shortened(visible(text), limit))
    text = re.sub(r"&(?=#|\w+;)", "&amp;", text)
    return text.replace("<", "&lt;").replace(">", "&gt;")


def quoted(text: str, limit: int = NAME_LIMIT) -> str:
    """Like `escape`, in quotation marks, so that it is clear where a designer's text begins and ends."""
    return '"' + escape(text, limit).replace('"', '\\"') + '"'


def front_matter_text(text: str) -> str:
    """Text as a value between the two --- lines. Quoted, so that it is always one piece of text."""
    return '"' + shortened(visible(text)).replace("\\", "\\\\").replace('"', '\\"') + '"'


def visible(text: str) -> str:
    """Line ends become a space. Hidden characters become their number, such as {U+200B}."""
    if text.isascii() and text.isprintable():
        return text
    return "".join(_visible_character(character) for character in text)


def _visible_character(character: str) -> str:
    if character.isspace():
        return " "
    if unicodedata.category(character) in _HIDDEN_KINDS or _ALSO_HIDDEN.match(character):
        return f"{{U+{ord(character):04X}}}"
    return character


def shortened(text: str, limit: int = NAME_LIMIT) -> str:
    return text if len(text) <= limit else f"{text[:limit]}... (cut here)"


# --- Numbers ------------------------------------------------------------------------------------------


def number(value: float, decimals: int = 3) -> str:
    """A position, angle or other number that may be negative. `z` writes -0.000 as 0.000."""
    return f"{value:z.{decimals}f}"


def amount(value: float, decimals: int = 3) -> str:
    """A mass or other amount. A small one never looks like nothing: it says "under 0.001"."""
    smallest = 10**-decimals
    return f"under {smallest:.{decimals}f}" if 0 < value < smallest else number(value, decimals)


def plain_number(value: float) -> str:
    """A number without a unit, such as a port: 5, not 5.000."""
    return f"{value + 0.0:.9g}"  # adding 0.0 turns -0 into 0


def ratio(value: float) -> str:
    """Motor turns per output turn: 60:1, or 5.9028:1."""
    text = amount(value, 4)
    return f"{text.rstrip('0').rstrip('.') if value >= 0.0001 else text}:1"


def vector(values: tuple[float, float, float], decimals: int = 3) -> str:
    return f"({', '.join(number(value, decimals) for value in values)})"


# --- Values -------------------------------------------------------------------------------------------


def not_extracted(value: NotExtracted) -> str:
    return f"not extracted: {escape(value.not_extracted, MESSAGE_LIMIT)}"


def shown[T](value: T | NotExtracted, how: Callable[[T], str]) -> str:
    """The value, or the reason why there is none."""
    return not_extracted(value) if isinstance(value, NotExtracted) else how(value)


def material(document: Document) -> str:
    if document.kind is DocumentKind.ASSEMBLY:
        return "(assembly)"
    if document.material is None:
        return not_extracted(NotExtracted(not_extracted="extraction.json holds no material and no reason"))
    return shown(document.material, escape)


def kilograms(value: float) -> str:
    return f"{amount(value)} kg"


def parameter_value(parameter: Parameter, limit: int = NAME_LIMIT) -> str:
    """A user parameter with its unit, in Plank's units."""
    value = parameter.value
    if isinstance(value, NotExtracted):
        return not_extracted(value)
    if isinstance(value, bool):  # before the numbers, because Python counts True as 1
        return "yes (true)" if value else "no (false)"
    if isinstance(value, str):
        return quoted(value, limit) if value.strip() else f"{quoted(value, limit)} (empty)"
    units = {UnitKind.LENGTH: " mm", UnitKind.ANGLE: " degrees", UnitKind.MASS: " kg"}
    unit = units.get(parameter.kind, "")
    if not unit or 0 < abs(value) < 0.001:  # 0.0001 mm must not look like 0
        return f"{plain_number(value)}{unit}"
    return f"{number(value)}{unit}"


# --- Tables -------------------------------------------------------------------------------------------


def table(headings: list[str], rows: list[list[str]]) -> list[str]:
    """Lines of a Markdown table. The cells must already be safe."""
    lines = [headings, ["---"] * len(headings), *rows]
    return [*(f"| {' | '.join(cells)} |" for cells in lines), ""]
