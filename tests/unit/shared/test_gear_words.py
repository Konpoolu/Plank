import pytest

from plank.shared.gears import Role, role_of

PARTS = "FRC Parts Library"


@pytest.mark.parametrize(
    ("path", "role"),
    [
        (f"{PARTS}/Electronics/Motors/Example Motor.ipt", Role.MOTOR),
        (f"{PARTS}/Electronics/Motors/Example Motor Mount.ipt", None),
        (f"{PARTS}/Electronics/Motors/10T Pinion.ipt", Role.GEAR),
        (f"{PARTS}/Gears/10T Steel Spur Gear (20DP, 12T CD).ipt", Role.GEAR),
        (f"{PARTS}/Gears/24T 0.8 MOD Mitre Gear.ipt", Role.CROSSED_GEAR),
        (f"{PARTS}/Gears/15T Bevel Gear.ipt", Role.CROSSED_GEAR),
        (f"{PARTS}/Gears/Gear Spacer.ipt", None),
        (f"{PARTS}/Motion/18t x 9mm HTD 5mm Pulley.ipt", Role.PULLEY),
        ("27ABC Robot/27ABC-200-004 60T Belt.ipt", Role.BELT),
        ("27ABC Robot/27ABC-200-005 Hex Shaft.ipt", Role.SHAFT),
        (f"{PARTS}/Bearings/Hex Bearing.ipt", Role.BEARING),
        ("27ABC Robot/27ABC-200-001 Main Plate.ipt", None),
    ],
)
def test_a_part_is_recognised_by_its_folder_and_name(path, role, convention, gear_words):
    assert role_of(path, None, convention, gear_words) is role


def test_a_model_state_can_name_the_gear(convention, gear_words):
    assert role_of(f"{PARTS}/Gears/Set.ipt", "50T Gear", convention, gear_words) is Role.GEAR
