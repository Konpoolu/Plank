"""Small stand-ins for Inventor's objects, so that the reader can be tested without Windows.

They answer only what is put in. What the real Inventor answers was measured (docs/inventor-test-results.md)
and is checked again by the tests in tests/inventor.
"""

from pathlib import Path

PART, ASSEMBLY = 12290, 12291
GONE = 0x800706BA - 2**32  # Windows' code for "the other program is gone"
BUSY = [code - 2**32 for code in (0x80010001, 0x8001010A)]  # rejected, and try again later
UP_TO_DATE = 11778  # kUpToDateHealth


class ComError(Exception):
    """Looks like pywin32's error."""

    def __init__(self, hresult=0x80004005 - 2**32, text=None):
        super().__init__(hresult, "Exception occurred.", text)
        self.hresult = hresult
        self.excepinfo = (0, None, text, None, 0, hresult) if text else None


class Thing:
    """One object of Inventor. A value that is an error is raised when it is asked for."""

    def __init__(self, **members):
        vars(self).update(members)
        self._oleobj_ = self

    def GetIDsOfNames(self, name):  # noqa: N802, the name is Windows'
        return name

    def Invoke(self, name, _language, _how, _wants_answer, *arguments):  # noqa: N802
        value = vars(self)[name]
        if isinstance(value, Exception):
            raise value
        return value(*arguments) if callable(value) else value

    def InvokeTypes(self, name, _language, _how, _gives, _types, *_blank):  # noqa: N802
        return self.Invoke(name, 0, 0, True)


class Several(Thing):
    def __init__(self, *things):
        super().__init__(Count=len(things), Item=lambda number: things[number - 1])
        self.things = things

    def __iter__(self):
        return iter(self.things)


def mass(kg=2.0, **changes):
    values = {
        "Mass": kg,
        "MassOverridden": False,
        "CenterOfMass": Thing(X=1.0, Y=2.0, Z=3.0),
        "XYZMomentsOfInertia": (1.0, 2.0, 3.0, -0.1, -0.2, -0.3),
    }
    return Thing(**values | changes)


def parameter(name, value, unit="mm", health=UP_TO_DATE):
    return Thing(Name=name, Expression=f"{value}", Units=unit, Value=value, HealthStatus=health)


def property_set(kind, names, values):
    return Thing(InternalName=kind, GetPropertyInfo=(tuple(range(len(names))), tuple(names), tuple(values)))


def document(
    file: Path, kind=PART, state=None, parameters=(), properties=(), needs_update=False, **definition
):
    """A file. It is also written to the disk, because the reader works out its SHA-256."""
    file.parent.mkdir(parents=True, exist_ok=True)
    if not file.exists():
        file.write_text(f"invented contents of {file.name}", encoding="utf-8")
    own = {
        "MassProperties": mass(),
        "Parameters": Thing(UserParameters=Several(*parameters)),
        "Material": Thing(Name="Aluminum 6061"),
        "Features": Several(),
        "SurfaceBodies": Several(),
        "Joints": Several(),
        "Occurrences": Several(),
    }
    return Thing(
        FullFileName=str(file),
        FullDocumentName=f"{file}<{state}>" if state else str(file),
        DocumentType=kind,
        RequiresUpdate=needs_update,
        Dirty=False,
        PropertySets=Several(*properties),
        ComponentDefinition=Thing(**own | definition),
        Close=lambda without_saving: None,
    )


def placed(name, used=None, x=0.0, below=(), suppressed=False, **changes):
    """One occurrence of a document, moved along X by so many cm."""
    matrix = (1.0, 0.0, 0.0, x, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
    reference = used and Thing(
        FullDocumentName=used.FullDocumentName, ReferenceMissing=False, ReferencedDocument=used
    )
    values = {
        "Name": name,
        "Suppressed": suppressed,
        "Transformation": Thing(GetMatrixData=matrix),
        "ReferencedDocumentDescriptor": reference,
        "SubOccurrences": Several(*below),
    }
    return Thing(**values | changes)


def placed_but_missing(name, file):
    """As Inventor answers for a lost file: the mass is 0, and everything about its inside raises."""
    return placed(
        name,
        ReferencedDocumentDescriptor=Thing(
            FullDocumentName=file, ReferenceMissing=True, ReferencedDocument=ComError()
        ),
        SubOccurrences=ComError(),
        Definition=ComError(),
        MassProperties=mass(0.0),
    )
