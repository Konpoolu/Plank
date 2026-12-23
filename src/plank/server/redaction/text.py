"""The deterministic pass: secret values become placeholders, and placeholders in a reply become the values
again.

A placeholder stands for exactly the text that it replaced, so that code comes back as it was: 60.0 must not
become 60, and 5.9028 not 5.903. It is worked out from that text and a key that only the server knows. So a
conversation that is sent again, with values restored in it, gets the same placeholders, and Anthropic's
prompt cache keeps working. Without the key nobody can tell which number a placeholder stands for.

Zeros at the end of a number are said openly: PLANK_N_ABCDEFGHIJ_Z1 is the number PLANK_N_ABCDEFGHIJ written
with one zero more. Otherwise an AI could not see that 60.0 in the code is the 60 of the CAD.

Never log a Table, a text before redaction or after restoring: they hold CAD values.
"""

import base64
import hmac
import json
import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import lru_cache

from plank.server.cache.text import NAME_LIMIT, TEXT_LIMIT, escape, visible
from plank.server.redaction.secrets import Secrets, fine_text, number_text

KINDS = {"S": "name", "N": "number"}
LETTERS = 10  # with 6, two of 50,000 numbers were almost sure to share one, which stops the gateway for good
USED_BYTES = 10  # of the hash. Base32 makes 8 letters of every 5 bytes, so these give 16
PLACEHOLDER = re.compile(rf"PLANK_([SN])_([A-Z2-7]{{{LETTERS}}})(?:_Z(\d))?")
LENGTH = len("PLANK_S_") + LETTERS + len("_Z1")

UNITS = r"mm|cm|m|in|inch|inches|ft|kg|g|lb|lbs|oz|deg|degrees|°|rad|rpm|T|DP|N|Nm|s|ms|%"
# Every way in which people and programs write a number. A decimal number counts inside a word too, as in
# Ø12.5 or 5.9028f. A whole number does not, or 27ABC and x254y would break; its unit may follow, as in 60T.
# A placeholder is matched first, so that nothing inside it is ever taken for a number
NUMBER = re.compile(
    r"(?=[P\d.])"  # what any of these begins with. Checked first, because most letters are none of it
    r"(?:" + PLACEHOLDER.pattern + r"|(?P<number>"
    r"(?<![\w.,])\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\w]|[.,]\d)"  # 1,234.5
    r"|(?<![\w.])(?:\d+(?:\.\d+)?|\.\d+)[eE][+-]?\d+(?!\w|\.\d)"  # 1.2e-3
    r"|(?<![\d.])\d+\.\d+(?!\d|\.\d)"
    r"|(?<![\w.])\.\d+(?!\d|\.\d)"  # .5
    rf"|(?<![\w.])\d+(?:(?=(?P<unit>\s?(?:{UNITS})(?![A-Za-z_])))|(?=(?P<ratio>:\d))"
    r"|(?=[fFdDlLuU](?!\w))|(?![\w]|\.\d))"  # 60f is a number in Java and C++
    r"))"
)
_DIGIT = re.compile(r"\d")  # every number has one
_PARTS_OF_GROUPED = re.compile(r"\d+(?:\.\d+)?")
_PLAIN = re.compile(r"(0|[1-9]\d*)(?:\.(\d+))?")
SMALL = re.compile(
    r"\d{1,2}"
)  # 1 to 99 without decimals: hidden only with a unit, a ratio or a parameter name beside it
# The CAD holds no times, speeds or shares. 0.02 s and 50 % are ordinary where 0.02 kg is not
NO_CAD_UNITS = frozenset(("s", "ms", "%", "rpm"))
# NUMBER looks for a unit or a ratio only behind a whole number: other decimal numbers are hidden without
_CAD_UNIT = re.compile(
    r"\s?(?:mm|cm|m|in|inch|inches|ft|kg|g|lb|lbs|oz|deg|degrees|°|rad|T|DP)(?![A-Za-z_])|:\d"
)
REMEMBER_FROM = 200  # characters. Shorter texts are quicker to redact than to look up
MOST_REMEMBERED = 50_000_000  # characters kept in memory, then it starts again
EDGE_BEFORE, EDGE_AFTER = r"(?<![A-Za-z0-9_])", r"(?![A-Za-z0-9_])"
# A name with a digit in it is no ordinary word, so it is also found in 27ABC_arm
CODE_BEFORE, CODE_AFTER = r"(?<![A-Za-z0-9])", r"(?![A-Za-z0-9])"
_WORD_JOINTS = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|_")  # kArmRatio and ARM_RATIO both speak of an arm


class RedactionError(Exception):
    """The pass cannot be trusted for this request, so the request must be refused (never sent as it was)."""


@dataclass
class Learned:
    """What became known after the secrets were read, for every later table too. In memory only (K69)."""

    numbers: set[str] = field(default_factory=set)  # worked out from secrets (hide_numbers), as number_text
    texts: dict[str, str] = field(default_factory=dict)  # placeholder -> a spelling met in some text


def value_of_number(text: str) -> float:
    return float(text.replace(",", ""))


@lru_cache(20_000)
def _plain_number(text: str) -> str:
    """A number as the list of secrets has it. The same few numbers return on every page."""
    return number_text(value_of_number(text))


def numbers_in(text: str) -> list[str]:
    """Every number as it is written, but not those in placeholders."""
    return [match["number"] for match in NUMBER.finditer(text) if match["number"]]


def without_end_zeros(text: str) -> tuple[str, int]:
    """101.600 is 101.6 with two zeros more. Unusual forms, such as 007 or 1e3, stay whole."""
    plain = _PLAIN.fullmatch(text)
    if plain is None or not plain[2]:
        return text, 0
    decimals = plain[2].rstrip("0")
    zeros = len(plain[2]) - len(decimals)
    if zeros > 9:
        return text, 0
    return (f"{plain[1]}.{decimals}" if decimals else plain[1]), zeros


def _is_fine(number: str) -> bool:
    """Written so exactly that it can be one entry of a rotation, such as 0.707107."""
    return len(number.partition(".")[2]) > 3


class Table:
    """Placeholders for one set of secrets. Built once per set, then used for any number of requests."""

    def __init__(
        self,
        secrets: Secrets,
        key: bytes,
        learned: Learned | None = None,
        readable: Iterable[float] = (),
    ):
        """`readable`: ordinary numbers, hidden only where a small number is (`_is_ordinary`)."""
        if len(key) < 32:
            raise RedactionError("the redaction key is too short")
        self._key = key
        self._done: dict[str, str] = {}  # texts already redacted: a conversation is sent again at every turn
        self._done_size = 0
        self._learned = learned or Learned()
        self.value_of: dict[str, str] = {}  # without _Z
        self._given: dict[tuple[str, str], str] = {}  # (kind, text) -> placeholder
        # A name as Plank's Markdown writes it -> the name itself
        self._spelled = {form: name for name in sorted(secrets.names) for form in _markdown_forms(name)}
        for name in sorted(secrets.names):
            self._spelled[name] = name
            self._add("S", name)
        self._numbers = secrets.numbers | set(tuple(self._learned.numbers))
        self._readable = frozenset(number_text(number) for number in readable)
        self._fine = secrets.fine
        for number in sorted(secrets.numbers | secrets.written):
            self._add("N", number)
        self._names = _any_of({form for name in self._spelled for form in _unicode_forms(name)})
        self._context = _one_of(secrets.context)
        self._context_words = _one_of({n.replace("_", " ") for n in secrets.context if len(n) > 1})

    def _add(self, kind: str, text: str) -> str:
        if found := self._given.get((kind, text)):
            return found
        digest = hmac.digest(self._key, f"{kind}\0{text}".encode(), "sha256")
        letters = base64.b32encode(digest[:USED_BYTES]).decode()[:LETTERS]
        placeholder = f"PLANK_{kind}_{letters}"
        if self.value_of.setdefault(placeholder, text) != text:
            raise RedactionError("two values got the same placeholder; change the redaction key")
        self._given[kind, text] = placeholder
        return placeholder

    def _learn(self, kind: str, text: str) -> str:
        """The placeholder of a spelling met in a text. Later tables must be able to restore it too."""
        placeholder = self._add(kind, text)
        self._learned.texts[placeholder] = text
        return placeholder

    def _of_number(self, written: str) -> str:
        text, zeros = without_end_zeros(written)
        return self._learn("N", text) + (f"_Z{zeros}" if zeros else "")

    def redact(self, text: str) -> str:
        """Names first, longest first, then numbers. Placeholders already in the text stay as they are."""
        if len(text) < REMEMBER_FROM:
            return self._redact(text)
        done = self._done.get(text)
        if done is None:
            done = self._done[text] = self._redact(text)
            self._done_size += 2 * len(text)
            if self._done_size > MOST_REMEMBERED:
                self._done, self._done_size = {text: done}, 2 * len(text)
        return done

    def _redact(self, text: str) -> str:
        if self._names is not None:
            text = self._names.sub(self._swap_name, text)
        return "\n".join(self._redact_numbers(line) for line in text.split("\n"))

    def _swap_name(self, match: re.Match) -> str:
        if match["name"] is None:
            return match[0]  # a placeholder
        return self._learn("S", self._spelled.get(match[0], match[0]))

    def _is_beside_a_name(self, line: str) -> bool:
        if self._context is not None and self._context.search(line):
            return True
        return self._context_words is not None and bool(
            self._context_words.search(_WORD_JOINTS.sub(" ", line))
        )

    def _is_ordinary(self, number: str) -> bool:
        """Whether people write this number for many reasons, so it is hidden only where it speaks of the CAD.

        The cache writes 500.000 and 0.500: with three decimals or more it is the CAD's own spelling.
        """
        if SMALL.fullmatch(number):
            return True
        decimals = len(number.partition(".")[2])
        return decimals < 3 and _plain_number(number) in self._readable

    def _redact_numbers(self, line: str) -> str:
        if _DIGIT.search(line) is None:
            return line
        beside_a_name = None  # looked up only when a small number makes it matter

        def is_hidden(number: str, marked: bool) -> bool:
            nonlocal beside_a_name
            if _is_fine(number) and fine_text(value_of_number(number)) in self._fine:
                return True
            if _plain_number(number) not in self._numbers:
                return False
            if marked or not self._is_ordinary(number):
                return True
            if beside_a_name is None:
                beside_a_name = self._is_beside_a_name(line)
            return beside_a_name

        def swap(match: re.Match) -> str:
            number = match["number"]
            if number is None:
                return match[0]
            unit = match["unit"]
            if unit and unit.strip() in NO_CAD_UNITS and _plain_number(number) in self._readable:
                unit = None
            if is_hidden(number, bool(unit or match["ratio"] or _CAD_UNIT.match(line, match.end()))):
                return self._of_number(number)
            if "," in number:  # f(1,234) are two numbers
                return _PARTS_OF_GROUPED.sub(
                    lambda part: self._of_number(part[0]) if is_hidden(part[0], False) else part[0], number
                )
            return number

        return NUMBER.sub(swap, line)

    def hide_numbers(self, text: str) -> str:
        """Every number in the text becomes a placeholder, small ones too.

        For a result that Plank worked out from secret values: otherwise it and the question would give the
        secret away.
        """

        def swap(match: re.Match) -> str:
            number = match["number"]
            if number is None or value_of_number(number) == 0:
                return match[0]
            key = _plain_number(number)
            if key != "0":
                self._learned.numbers.add(key)
                self._numbers.add(key)
            return self._of_number(number)

        return NUMBER.sub(swap, text)

    def restore(self, text: str, escape: Callable[[str], str] = str) -> str:
        """Every known placeholder becomes its value again. Unknown ones stay, so nothing is invented."""

        def swap(match: re.Match) -> str:
            placeholder, zeros = f"PLANK_{match[1]}_{match[2]}", int(match[3] or 0)
            value = self.value_of.get(placeholder) or self._learned.texts.get(placeholder)
            if value is None:
                return match[0]
            if zeros and match[1] == "S":
                return escape(value) + f"_Z{zeros}"  # not ours: a name has no such ending
            point = "." if zeros and "." not in value else ""
            return escape(value + point + "0" * zeros)

        return PLACEHOLDER.sub(swap, text)


def _markdown_forms(name: str) -> set[str]:
    """How the CAD cache writes a name: with backslashes, and cut when it is very long (cache/text.py)."""
    forms = set()
    for limit in (NAME_LIMIT, TEXT_LIMIT, len(name) + 1):
        form = escape(visible(name)[:limit], limit)
        forms |= {form, form.replace('"', '\\"')}
    return {form for form in forms if form.strip()}


def _unicode_forms(name: str) -> set[str]:
    """Other ways to write the same letters: ß and ss, and é as one character or as two."""
    return {
        unicodedata.normalize(form, text) for form in ("NFC", "NFD") for text in (name, name.casefold())
    } | {name}


def _any_of(names: set[str]) -> re.Pattern | None:
    """Finds the longest of these names, and placeholders, which it must leave alone."""
    if not names:
        return None
    code = {n for n in names if re.search(r"\d", n)}
    other = names - code
    # First those with a digit: a longer name that begins with one of them has that digit too
    either = [
        f"{before}{_longest_of(some)}{after}"
        for some, before, after in ((code, CODE_BEFORE, CODE_AFTER), (other, EDGE_BEFORE, EDGE_AFTER))
        if some
    ]
    return re.compile(f"{PLACEHOLDER.pattern}|(?P<name>{'|'.join(either)})", re.I)


def _one_of(names: set[str]) -> re.Pattern | None:
    """Finds whether a line speaks of one of these."""
    return re.compile(f"{EDGE_BEFORE}{_longest_of(names, ' ')}{EDGE_AFTER}", re.I) if names else None


def _longest_of(names: set[str], space: str = r"\s") -> str:
    """A pattern that finds the longest of these names. Names that begin alike share that beginning, so that
    a text is not compared with thousands of names at each of its letters.

    A line may be broken inside a name, so by default any space in the text fits a space in a name.
    """
    if any(_is_unusual(name) for name in names):  # rare. Letters that fit each other must stay one by one
        longest_first = sorted(names, key=lambda n: (-len(n), n))
        return f"(?:{'|'.join(_letter_by_letter(name, space) for name in longest_first)})"
    tree: dict = {}
    for name in names:
        place = tree
        for letter in name.lower():
            place = place.setdefault(letter, {})
        place[""] = {}  # a name ends here
    if "" in tree:  # an empty name
        return _branches(tree, space)
    # Most letters begin no name, and one look at them all is quicker than one at each
    first = "".join(_letter_by_letter(letter, space) for letter in sorted(tree))
    return f"(?=[{first}]){_branches(tree, space)}"


def _is_unusual(name: str) -> bool:
    """Whether a letter in it can fit others than its own capital, such as the long s, or K for kelvin."""
    if name.isascii():  # nearly every name, so this is asked first
        return _OTHER_SPACE.search(name) is not None
    return any(
        letter != " " and (letter.isspace() or not letter.isascii() and not _PLAIN_LETTER.fullmatch(letter))
        for letter in name
    )


# What str.isspace() finds in ASCII, but for the space itself
_OTHER_SPACE = re.compile("[\t-\r\x1c-\x1f]")
# Letters of Western Europe with one small and one capital form each, and signs that have no such forms
_PLAIN_LETTER = re.compile("[\u00a1-\u00b4\u00b6-\u00de\u00e0-\u00fe\u2010-\u2027\u2030-\u205e]")


def _letter_by_letter(text: str, space: str) -> str:
    return re.escape(text).replace("\\ ", space)


def _branches(place: dict, space: str) -> str:
    """What may follow at one place in the tree. The longer names are tried before the one that ends here."""
    longer = []
    for letter, after in sorted(place.items()):
        if not letter:
            continue
        run = letter
        while len(after) == 1 and "" not in after:  # no choice, so no new branch
            ((letter, after),) = after.items()
            run += letter
        longer.append(
            _letter_by_letter(run, space) + (_branches(after, space) if after.keys() != {""} else "")
        )
    if not longer:
        return ""
    return f"(?:{'|'.join(longer)})" + ("?" if "" in place else "")


def json_string(value: str) -> str:
    """A value as it must be written inside a JSON string, for tool input that streams as raw JSON."""
    return json.dumps(value, ensure_ascii=False)[1:-1]


_PREFIX = "PLANK_"


class Restorer:
    """Restores placeholders in text that arrives in pieces. A placeholder may be cut anywhere between two
    pieces.

    It holds back only the end of the text that could still become a placeholder, and gives the rest out at
    once.
    """

    def __init__(self, table: Table, escape: Callable[[str], str] = str):
        self._table = table
        self._escape = escape
        self._held = ""

    def feed(self, piece: str) -> str:
        text = self._held + piece
        keep = _unfinished_end(text)
        self._held = text[len(text) - keep :] if keep else ""
        return self._table.restore(text[: len(text) - keep], self._escape)

    def finish(self) -> str:
        text, self._held = self._held, ""
        return self._table.restore(text, self._escape)


_TAIL = re.compile(
    rf"P(?:L(?:A(?:N(?:K(?:_(?:[SN](?:_[A-Z2-7]{{0,{LETTERS - 1}}})?)?)?)?)?)?)?\Z"
    rf"|PLANK_[SN]_[A-Z2-7]{{{LETTERS}}}(?:_Z?)?\Z"
)


def _unfinished_end(text: str) -> int:
    """How many characters at the end could be the start of a placeholder that is not complete yet.

    The earliest such start counts, after any complete placeholder: a placeholder's own letters may hold a
    P, as in PLANK_N_JKSP or PLANK_N_ZTZIYP (K65). One that ends the text waits too: _Z1 may follow it.
    """
    lowest = max(0, len(text) - LENGTH + 1)
    for whole in PLACEHOLDER.finditer(text, max(0, len(text) - 2 * LENGTH)):
        if _TAIL.fullmatch(text, whole.start()):
            return len(text) - whole.start()
        lowest = max(lowest, whole.end())
    start = text.find("P", lowest)
    while start != -1:
        if _TAIL.match(text, start):
            return len(text) - start
        start = text.find("P", start + 1)
    return 0
