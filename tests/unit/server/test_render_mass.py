"""The Mass section. A wrong number that looks right is the worst result, so many tests expect "unknown"."""

import pytest
from small_robots import cad_md, document, missing, number, placed, robot, row, section, text

from plank.server.cache.mass import _mass_in_total, _Uncertain, mass_without
from plank.server.cache.robot import Robot
from plank.shared.extraction import MissingFile
from plank.shared.schema import NotExtracted

BUMPERS = document("27ABC-110 Bumpers.iam", kg=5.0)
FOAM = document("27ABC-110-001 Foam.ipt", kg=2.0)
PANEL = document("27ABC-110-002 Panel.ipt", kg=3.0)
TRAY = document("27ABC-900 Tray.iam", kg=7.0)
BATTERY = document("27ABC-900-001 Battery.ipt", kg=6.0)
BRACKET = document("27ABC-900-002 Bracket.ipt", kg=1.0)
WHEEL = document("27ABC-100-001 Wheel.ipt", kg=0.5)
WHEEL_UNKNOWN = document("27ABC-100-001 Wheel.ipt", kg=missing("Inventor refused"))

DOCUMENTS = [BUMPERS, FOAM, PANEL, TRAY, BATTERY, BRACKET, WHEEL]
PLACES = [
    placed("Bumpers:1", BUMPERS),
    placed("Bumpers:1 > Foam:1", FOAM),
    placed("Bumpers:1 > Panel:1", PANEL),
    placed("Tray:1", TRAY),
    placed("Tray:1 > Battery:1", BATTERY),
    placed("Tray:1 > Bracket:1", BRACKET),
    *(placed(f"Wheel:{n}", WHEEL) for n in (1, 2, 3, 4)),
]
TOTAL = 14.0  # 5 + 7 + 4 x 0.5


def top(kg=TOTAL, typed_in=False, parameters=()):
    return document("27ABC-000 Robot.iam", kg=kg, typed_in=typed_in, parameters=list(parameters))


def changed(*replacements):
    """The documents above, with changed copies of some."""
    new = {d.path: d for d in replacements}
    return [new.get(d.path, d) for d in DOCUMENTS]


def without(convention, *names, whole=None, documents=DOCUMENTS, places=PLACES, **more):
    return mass_without(Robot(robot(whole or top(), documents, places, **more), convention), list(names))


def reason(result) -> str:
    return result.not_extracted


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        ([], 14.0),
        (["27ABC-110 Bumpers"], 9.0),
        (["bumpers", "BATTERY"], 3.0),
        (["Wheel"], 12.0),  # all four copies
        (["Battery", "Tray"], 7.0),  # the battery is already in the tray
        (["Tray", "Battery", "Foam", "27ABC-110 Bumpers", "Bumpers"], 2.0),
    ],
)
def test_the_named_parts_are_taken_off_once(convention, names, expected):
    assert without(convention, *names) == pytest.approx(expected)


@pytest.mark.parametrize("name", ["Foam", "Bumpers"])
def test_what_counts_as_0_is_not_taken_off(convention, name):
    nothing = changed(document("27ABC-110 Bumpers.iam", kg=0.0, typed_in=True))
    assert without(convention, name, whole=top(9.0), documents=nothing) == pytest.approx(9.0)


def test_what_counts_as_0_needs_no_other_mass(convention):
    """The foam is inside bumpers that count as 0, so an unknown mass beside them changes nothing."""
    nothing = changed(document("27ABC-110 Bumpers.iam", kg=0.0, typed_in=True), WHEEL_UNKNOWN)
    assert without(convention, "Foam", whole=top(9.0), documents=nothing) == pytest.approx(9.0)


def test_a_part_in_an_assembly_with_a_typed_mass_is_unknown(convention):
    typed = changed(document("27ABC-900 Tray.iam", kg=2.0, typed_in=True))
    result = without(convention, "Battery", whole=top(9.0), documents=typed)
    assert reason(result) == "'Battery:1' is inside '27ABC-900 Tray.iam', whose mass was typed in by hand"
    assert without(convention, "Tray", whole=top(9.0), documents=typed) == pytest.approx(7.0)


def test_the_outermost_typed_mass_decides(convention):
    frame = document("27ABC-100 Frame.iam", kg=0.0, typed_in=True)
    tray = document("27ABC-900 Tray.iam", kg=2.0, typed_in=True)
    places = [placed("Frame:1", frame), placed("Frame:1 > Tray:1", tray)]
    places.append(placed("Frame:1 > Tray:1 > Battery:1", BATTERY))
    documents = [frame, tray, BATTERY]
    assert without(convention, "Battery", whole=top(0.0), documents=documents, places=places) == 0.0


@pytest.mark.parametrize("typed_in", [True, missing("?")])
def test_a_typed_total_says_nothing_about_its_parts(convention, typed_in):
    assert "typed in by hand" in reason(without(convention, "Battery", whole=top(typed_in=typed_in)))


def test_unreadable_values_make_it_unknown(convention):
    refused = missing("Inventor refused")
    assert "Inventor refused" in reason(without(convention, whole=top(refused)))
    no_mass = changed(document("27ABC-900-001 Battery.ipt", kg=refused))
    assert "Inventor refused" in reason(without(convention, "Battery", documents=no_mass))
    unsure = changed(document("27ABC-900 Tray.iam", kg=7.0, typed_in=refused))
    assert "could not be read" in reason(without(convention, "Battery", documents=unsure))


def test_a_name_that_is_not_there_or_not_clear(convention):
    assert reason(without(convention, "Radio")) == "'Radio' is not a part that is placed in the CAD"
    second = document("27ABC-900-003 Battery.ipt", kg=1.0)
    documents, places = [*DOCUMENTS, second], [*PLACES, placed("Battery:1", second)]
    result = without(convention, "Battery", whole=top(15.0), documents=documents, places=places)
    assert "fits 2 different files" in reason(result)


def test_a_copy_that_could_not_be_read_may_be_the_one(convention):
    """Anyone can rename a copy in an assembly, so its name does not say which file it is."""
    for name in ("27ABC-900-001 Battery:2", "Spare:1"):
        places = [*PLACES, placed(name, missing("Inventor did not load its file"))]
        expected = f"'{name}' could not be read, so it may be a copy of 'Battery'"
        assert reason(without(convention, "Battery", places=places)) == expected
        assert without(convention, places=places) == pytest.approx(TOTAL)  # nothing to take off, so no doubt


def test_a_missing_file_is_known_by_its_own_name(convention):
    """The name of the copy is not asked: here it was changed to "Spare"."""

    def with_missing(file):
        places = [*PLACES, placed("Spare:1", missing(f"the file '{file}' is missing"))]
        gone = [MissingFile(name=file, placements=1)]
        return without(convention, "Battery", places=places, missing_files=gone)

    assert "is missing" in reason(with_missing("27ABC-900-001 Battery.ipt"))
    assert with_missing("27ABC-900-009 Radio.ipt") == pytest.approx(8.0)


def test_a_part_that_inventor_left_out_of_the_total_is_noticed(convention):
    """Inventor does not count "Reference" parts, and the reading cannot say which ones those are."""
    light = changed(document("27ABC-900 Tray.iam", kg=1.0))
    assert "do not add up" in reason(without(convention, "Battery", whole=top(8.0), documents=light))


@pytest.mark.parametrize("cause", ["it is a virtual component, so it has no file", "Inventor refused"])
def test_an_unknown_mass_beside_a_part_could_hide_that_it_was_left_out(convention, cause):
    """The battery of 6 kg is not in the 5 kg of the tray: 1 kg is the bracket, 4 kg something else."""
    other = document("27ABC-900-004 Other.ipt", kg=missing(cause))
    documents = [*changed(document("27ABC-900 Tray.iam", kg=5.0)), other]
    for unknown in (missing(cause), other):
        places = [*PLACES, placed("Tray:1 > Other:1", unknown)]
        result = without(convention, "Battery", whole=top(12.0), documents=documents, places=places)
        assert isinstance(result, NotExtracted)


def test_the_check_of_an_assembly_needs_the_mass_of_everything_in_it(convention):
    tray = Robot(
        robot(top(), DOCUMENTS, [*PLACES, placed("Tray:1 > Glue:1", missing("virtual"))]), convention
    )
    battery = next(o for o in tray.copies[BATTERY.key])
    with pytest.raises(_Uncertain, match="the mass of 'Glue:1' in '27ABC-900 Tray.iam' is unknown"):
        _mass_in_total(tray, battery)


# --- The table ----------------------------------------------------------------------------------------


def mass_section(convention, *parameters, documents=DOCUMENTS) -> str:
    return section(cad_md(robot(top(parameters=parameters), documents, PLACES), convention), "Mass")


def test_measured_and_calculated_are_compared_without_the_same_parts(convention):
    shown = mass_section(
        convention,
        number("MEASURED_MASS", 4.2, "lbmass", "mass"),
        text("MEASURED_MASS_EXCLUDES", "27ABC-110 Bumpers; Battery"),
    )
    assert row(shown, "Calculated by Inventor")[1] == "14.000 kg"
    assert "not a measured weight" in row(shown, "Calculated by Inventor")[2]
    assert row(shown, "Measured")[1:] == ["4.200 kg", "On a scale, without: 27ABC-110 Bumpers; Battery"]
    assert row(shown, "Calculated, without")[1] == "3.000 kg"


def test_no_measured_mass(convention):
    shown = mass_section(convention)
    assert row(shown, "Measured by the team")[1] == "not given"
    assert row(shown, "Calculated, without")[1] == "not worked out"


@pytest.mark.parametrize("excluded", [[], [text("MEASURED_MASS_EXCLUDES", "  ")]])
def test_a_measured_mass_without_a_list_is_not_compared(convention, excluded):
    """An empty list is not "none": someone may have forgotten it."""
    shown = mass_section(convention, number("MEASURED_MASS", 4.2, "kg", "mass"), *excluded)
    assert row(shown, "Measured by the team")[1] == "4.200 kg"
    assert row(shown, "Calculated, without")[1].startswith("not extracted: ")


def test_everything_on_the_scale(convention):
    shown = mass_section(
        convention, number("MEASURED_MASS", 4.2, "kg", "mass"), text("MEASURED_MASS_EXCLUDES", "none")
    )
    assert row(shown, "Measured by the team")[2] == "On a scale, with everything on it"
    assert row(shown, "Calculated, without")[1] == "14.000 kg"


def test_a_measured_mass_that_is_not_a_mass(convention):
    shown = mass_section(convention, number("MEASURED_MASS", 4.2), text("MEASURED_MASS_EXCLUDES", "none"))
    assert row(shown, "Measured by the team")[1].startswith("not extracted: MEASURED_MASS is not a mass")


def test_doubts_about_the_total_are_counted_beside_it(convention):
    generic = document("27ABC-100-001 Wheel.ipt", kg=0.5, material="generic")
    typed = document("27ABC-900-002 Bracket.ipt", kg=0.0, typed_in=True, material="Generic")
    shown = mass_section(convention, documents=changed(generic, typed))
    notes = row(shown, "Calculated by Inventor")[2]
    assert "4 of 8 placed parts have no real material" in notes
    assert "(1 of 5 different files)" in notes
    assert row(shown, "[27ABC-900-002 Bracket.ipt]")[2] == "0 kg: counted as 0"


def test_an_old_total_says_so_beside_the_number(convention):
    fresh = row(mass_section(convention), "Calculated by Inventor")[2]
    assert "last update" not in fresh
    old_top = top().model_copy(update={"needs_update": True})
    shown = section(cad_md(robot(old_top, DOCUMENTS, PLACES), convention), "Mass")
    assert "top assembly was saved without its last update" in row(shown, "Calculated by Inventor")[2]
    inside = changed(WHEEL.model_copy(update={"needs_update": True}))
    notes = row(mass_section(convention, documents=inside), "Calculated by Inventor")[2]
    assert "Files saved without their last update, so this may be out of date: 1." in notes


def test_a_typed_total_is_never_called_calculated(convention):
    shown = section(cad_md(robot(top(typed_in=True), DOCUMENTS, PLACES), convention), "Mass")
    assert "Typed in by hand in the top assembly" in row(shown, "Calculated by Inventor")[2]
    assert "**Calculated by Inventor" not in shown
