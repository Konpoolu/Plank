"""`find_parameter`: the rows of the cache's tables that a question is about. Plain words, no AI."""

import re
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterable, Sequence, Set
from functools import cached_property, lru_cache

from plank.server.cache import INDEX
from plank.server.cache.parts_list import PARTS_LIST, TOTALS
from plank.server.context.markdown import Row

# Words of a question that say nothing about where the answer is
_FILLERS = set(
    "a an and are at by does for from has have how in is it its many much of on or the to what which".split()
)
_WORD = re.compile(r"[^\W_]+")
# Between the words of WheelDiameter and of CANPort
_NEW_WORD = re.compile(r"(?<=[^\W\d_A-Z])(?=[A-Z])|(?<=\d)(?=[A-Z][a-z])|(?<=[A-Z])(?=[A-Z][a-z])")
# Other words for the whole machine's mass. Otherwise "total mass" finds only a part whose note says "total"
_ALSO_CALLED = {"Mass": " total whole machine robot weight"}
# So short a word begins too many others: "arm" found "armor". See `has_word`
_SHORT = 3
_SHORT_FOR = {"cam": "camera", "dia": "diameter", "max": "maximum", "min": "minimum", "rev": "revision"}
_LONG_FOR = {long: short for short, long in _SHORT_FOR.items()}
# The cache writes British English and designers write either
_SPELLED = {"center": "centre", "aluminum": "aluminium", "color": "colour", "gray": "grey", "meter": "metre"}
_OTHER_SPELLING = _SPELLED | {british: american for american, british in _SPELLED.items()}
# Hashes, up to 200 rows of positions for each part, and parts lists: they repeat the names of CAD.md for
# every level, and would hide other rows. `inventory.py` reads those
NOT_SEARCHED = ("Source", "Placements", PARTS_LIST, TOTALS)


def words_of(query: str) -> list[str]:
    """Without fillers and the s of a plural, each once."""
    words = [word for word in _WORD.findall(query.casefold()) if word not in _FILLERS]
    return list(dict.fromkeys(_singular(word) for word in words))


def _singular(word: str) -> str:
    if word.endswith("sses"):  # masses
        return word[:-2]
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


class Index:
    """The rows of one version, and for every word in them the rows that hold it."""

    def __init__(self, rows: Sequence[Row]):
        self.rows = rows

    @cached_property
    def _places(self) -> tuple["_Words", "_Words"]:
        """The words in the cells of the rows, and those in what stands around them."""
        cells, around, same_table = {}, {}, defaultdict(list)
        for number, row in enumerate(self.rows):
            if row.section not in NOT_SEARCHED:
                cells[number] = tokens_of(" ".join(row.cells))
                same_table[row.file, row.section, row.headings].append(number)
        for numbers in same_table.values():
            around |= dict.fromkeys(numbers, tokens_of(surroundings(self.rows[numbers[0]])))
        return _Words(cells), _Words(around)

    def holding(self, word: str) -> tuple[set[int], set[int]]:
        """The numbers of the rows with this word in their cells, and of those with it around them."""
        cells, around = self._places
        return cells.holding(word), around.holding(word)


class _Words:
    def __init__(self, tokens: dict[int, Iterable[str]]):
        rows = defaultdict(list)
        for number, found in tokens.items():
            for token in found:
                rows[token].append(number)
        self._rows, self._sorted = dict(rows), sorted(rows)

    def holding(self, word: str) -> set[int]:
        """Every row for which `has_word` is true. A token that fits begins with the word or is another
        spelling of it, so only those are looked at."""
        others = (table.get(word) for table in (_OTHER_SPELLING, _LONG_FOR, _SHORT_FOR))
        fitting = {token for token in others if token in self._rows}
        for token in self._sorted[bisect_left(self._sorted, word) :]:
            if not token.startswith(word):
                break
            fitting.add(token)
        return {n for token in fitting if has_word({token}, word) for n in self._rows[token]}


def search(index: Index, words: list[str]) -> tuple[list[Row], set[str]]:
    """Rows that hold every word, the best first, and the words that were found in any row at all.

    A word may also be in the row's headings or file name: "arm port" finds ARM in the column Port. A word
    counts when one in the table starts with it (`has_word`). CAD.md comes before the part files, because it
    describes the whole machine, and then rows with more of the words in their own cells.
    """
    holding = {word: index.holding(word) for word in words}
    known = {word for word, (cells, around) in holding.items() if cells or around}
    if len(known) < len(holding):
        return [], known
    with_all = set.intersection(*(cells | around for cells, around in holding.values()))

    def rank(number: int) -> tuple[bool, int]:
        in_cells = sum(number in cells for cells, _ in holding.values())
        return index.rows[number].file != INDEX, -in_cells

    return [index.rows[number] for number in sorted(sorted(with_all), key=rank)], known


def surroundings(row: Row) -> str:
    """What says where a row stands, and other words for it."""
    return f"{row.file} {row.section} {' '.join(row.headings)}{_ALSO_CALLED.get(row.section, '')}"


@lru_cache(20_000)
def tokens_of(text: str) -> frozenset[str]:
    """Each word, and also the parts of one that designers write as WheelDiameter."""
    return frozenset(_WORD.findall(f"{text} {_NEW_WORD.sub(' ', text)}".casefold()))


def has_word(tokens: Set[str], word: str) -> bool:
    """Whether a word of the text starts with this one: "steer" finds "steering".

    A number must be whole: somebody who asks for motor 5 does not mean 50. A short word may only have a
    plural s or a number after it: "arm" finds "arms" and "arm2", not "armor".
    """
    if word in tokens or _OTHER_SPELLING.get(word) in tokens:
        return True
    if word.isdigit():
        return False
    if len(word) > _SHORT:
        return _LONG_FOR.get(word) in tokens or any(token.startswith(word) for token in tokens)
    if _SHORT_FOR.get(word) in tokens:
        return True
    return any(
        token.startswith(word) and (token[len(word) :] == "s" or token[len(word) :].isdigit())
        for token in tokens
    )
