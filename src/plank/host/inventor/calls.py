"""How every value is asked of Inventor, and what happens when it cannot answer.

pywin32's usual wrapper first asks Inventor to describe each object, and a robot has tens of thousands.
Asking directly takes about a third of the time, so `thing` is always what the wrapper holds as `_oleobj_`.
"""

import logging
import time
from collections import Counter
from collections.abc import Callable, Iterator

from pydantic import ValidationError

from plank.host.inventor.reader import InventorError
from plank.shared.schema import NotExtracted

log = logging.getLogger("plank.host.inventor")

PART, ASSEMBLY = 12290, 12291  # kPartDocumentObject, kAssemblyDocumentObject

# Windows' names for the types of values that a method gives back
NUMBER, NUMBERS, INTEGERS, TEXTS, ANYTHINGS = 5, 0x2005, 0x2003, 0x2008, 0x200C
_ARRAY, _BY_REFERENCE, _NOTHING = 0x2000, 0x4000, 24
_READ = 3  # DISPATCH_METHOD | DISPATCH_PROPERTYGET
_METHOD = 1

# Windows' codes for "the other program is gone"
_GONE = {code - 2**32 for code in (0x800706BA, 0x800706BE, 0x80010108, 0x80010007, 0x800401FD)}

# "Not now": Inventor did not even begin with the call, so asking again is safe
_BUSY = {code - 2**32 for code in (0x80010001, 0x8001010A)}
PATIENCE = 20  # seconds

_ids: dict[str, int] = {}  # "Face.Geometry" -> Inventor's number for it, which never changes


def ask(thing, label: str, *arguments):
    """Read a property or call a method. `label` is "Type.Member", as in Autodesk's reference."""
    return _patiently(lambda: thing.Invoke(_id_of(thing, label), 0, _READ, True, *arguments))


def ask_several(thing, label: str, *types: int) -> tuple:
    """Call a method that gives back several values at once, such as a whole matrix."""
    described = tuple((_BY_REFERENCE | kind, 3 if kind & _ARRAY else 2) for kind in types)
    blank = [() if kind & _ARRAY else 0 for kind in types]
    return _patiently(
        lambda: thing.InvokeTypes(_id_of(thing, label), 0, _METHOD, (_NOTHING, 0), described, *blank)
    )


def each(collection) -> Iterator:
    for number in range(1, ask(collection, "Collection.Count") + 1):
        yield ask(collection, "Collection.Item", number)


def _patiently(call: Callable):
    """Ask again while Inventor is busy. As a missing value it would make the same file read differently."""
    last = None
    while True:
        try:
            return call()
        except Exception as error:
            if getattr(error, "hresult", None) not in _BUSY:
                raise
            last = last or time.monotonic() + PATIENCE
            if time.monotonic() > last:
                raise InventorError(f"Inventor was busy for more than {PATIENCE} seconds.") from error
            time.sleep(0.2)


def _id_of(thing, label: str) -> int:
    if label not in _ids:
        _ids[label] = thing.GetIDsOfNames(label.partition(".")[2])
    return _ids[label]


class Attempts:
    """Lets one bad item fail without losing the reading, but notices when nearly everything fails."""

    def __init__(self):
        self._tried: Counter[str] = Counter()
        self._failed: Counter[str] = Counter()

    def read(self, what: str, where: str, read: Callable):
        """The value, or NotExtracted with the reason. `what` completes "could not give ..."."""
        self._tried[what] += 1
        try:
            return read()
        except InventorError:
            raise  # about the whole reading, such as a file from outside the workspace
        except Exception as error:
            if getattr(error, "hresult", None) in _GONE:
                raise InventorError("Inventor stopped while it was being read.") from error
            self._failed[what] += 1
            reason = f"Inventor could not give {what}: {explain(error)}"
            log.warning("%s: %s", where, reason)
            return NotExtracted(not_extracted=reason)

    def check(self) -> None:
        """Half empty readings look like a robot with little in it, so refuse them."""
        for what, failed in self._failed.items():
            if failed >= 10 and failed * 2 > self._tried[what]:
                raise InventorError(
                    f"Inventor could not give {what} for {failed} of {self._tried[what]} items, so something"
                    " is wrong with Inventor itself and not with the design."
                )


def explain(error: Exception) -> str:
    """Short and always the same for the same problem, because it ends up in the cache."""
    if isinstance(error, ValidationError):
        return error.errors()[0]["msg"]
    if getattr(error, "hresult", None) is not None:
        details = error.excepinfo or ()
        text = details[2] if len(details) > 2 and details[2] else "no explanation"
        code = details[5] if len(details) > 5 and details[5] else error.hresult
        return f"{' '.join(text.split())} (error {code & 0xFFFFFFFF:08X})"
    return " ".join(str(error).split()) or type(error).__name__
