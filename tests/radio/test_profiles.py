from swler.radio.client import RigCapabilities
from swler.radio.profiles import get_profile


def _capabilities(**overrides):
    values = {
        "modes": frozenset({"AM", "USB"}),
        "get_levels": frozenset({"RF", "PREAMP", "STRENGTH"}),
        "set_levels": frozenset({"RF", "PREAMP"}),
        "get_functions": frozenset({"NR", "OVF_STATUS"}),
        "set_functions": frozenset({"NR"}),
        "vfo_mode": False,
    }
    values.update(overrides)
    return RigCapabilities(**values)


def test_ic7300_profile_retains_verified_controls():
    profile = get_profile("ic7300")
    support = profile.support(_capabilities())
    assert support.compatibility == "verified"
    assert support.controls["passband_hz"].write is True
    assert support.controls["rf_gain"].as_dict() == {"read": True, "write": True}
    assert support.controls["preamp"].as_dict() == {"read": True, "write": True}
    assert support.signal_meter is True
    assert support.overflow is True
    assert profile.select_passband("AM", None) == 6000


def test_generic_profile_avoids_backend_specific_numeric_controls():
    profile = get_profile("generic")
    support = profile.support(_capabilities())
    assert support.compatibility == "compatible"
    assert support.controls["passband_hz"].write is False
    assert support.controls["preamp"].as_dict() == {"read": False, "write": False}
    assert support.controls["attenuator_db"].as_dict() == {
        "read": False,
        "write": False,
    }
    assert support.controls["rf_gain"].write is True
    assert support.overflow is False
    assert profile.select_passband("AM", 3000) == 0
    assert profile.passband_verified(0, 9000) is True


def test_generic_core_only_backend_is_tune_only():
    support = get_profile("generic").support(
        _capabilities(
            get_levels=frozenset(),
            set_levels=frozenset(),
            get_functions=frozenset(),
            set_functions=frozenset(),
        )
    )
    assert support.compatibility == "tune_only"


def test_vfo_mode_or_no_supported_mode_is_incompatible():
    profile = get_profile("generic")
    assert profile.support(_capabilities(vfo_mode=True)).compatibility == "incompatible"
    assert (
        profile.support(_capabilities(modes=frozenset())).compatibility
        == "incompatible"
    )
