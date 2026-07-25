"""Radio profiles layered over discovered receive-only Hamlib capabilities.

The generic profile intentionally avoids backend-specific numeric meanings for
preamp, attenuator, and passband presets. The IC-7300 profile retains SWLer's
verified controls while still honoring what the connected daemon advertises.
"""

from __future__ import annotations

from dataclasses import dataclass

from swler.catalog.models import MODE_PASSBAND_HZ
from swler.radio.client import FILTER_PRESETS_HZ, RigCapabilities

PROFILE_GENERIC = "generic"
PROFILE_IC7300 = "ic7300"
PROFILE_NAMES = frozenset({PROFILE_GENERIC, PROFILE_IC7300})

_LEVEL_CONTROLS = {
    "rf_gain": "RF",
    "squelch": "SQL",
    "agc": "AGC",
    "preamp": "PREAMP",
    "attenuator_db": "ATT",
}
_FUNCTION_CONTROLS = {
    "noise_reduction": "NR",
    "noise_blanker": "NB",
    "auto_notch": "ANF",
}
_GENERIC_CONTROLS = frozenset(
    {
        "rf_gain",
        "squelch",
        "agc",
        "noise_reduction",
        "noise_blanker",
        "auto_notch",
    }
)
_IC7300_CONTROLS = frozenset(_LEVEL_CONTROLS | _FUNCTION_CONTROLS)


@dataclass(frozen=True, slots=True)
class ControlSupport:
    read: bool = False
    write: bool = False

    def as_dict(self) -> dict[str, bool]:
        return {"read": self.read, "write": self.write}


@dataclass(frozen=True, slots=True)
class RadioSupport:
    """Browser/API-facing compatibility report for the current rigctld."""

    profile: str
    profile_label: str
    compatibility: str
    modes: tuple[str, ...]
    controls: dict[str, ControlSupport]
    signal_meter: bool
    overflow: bool
    vfo_mode: bool
    discovered: bool = True

    def as_dict(self) -> dict[str, object]:
        return {
            "profile": self.profile,
            "profile_label": self.profile_label,
            "compatibility": self.compatibility,
            "modes": list(self.modes),
            "controls": {
                name: support.as_dict()
                for name, support in sorted(self.controls.items())
            },
            "signal_meter": self.signal_meter,
            "overflow": self.overflow,
            "vfo_mode": self.vfo_mode,
            "discovered": self.discovered,
        }


@dataclass(frozen=True, slots=True)
class RadioProfile:
    name: str
    label: str
    exact_passbands: bool
    controls: frozenset[str]

    def select_passband(self, mode: str, requested: int | None) -> int:
        if not self.exact_passbands:
            return 0
        selected = MODE_PASSBAND_HZ[mode] if requested is None else requested
        if selected not in FILTER_PRESETS_HZ[mode]:
            choices = ", ".join(str(item) for item in sorted(FILTER_PRESETS_HZ[mode]))
            raise ValueError(f"passband_hz for {mode} must be one of {choices}")
        return selected

    def passband_verified(self, requested: int, actual: int) -> bool:
        return not self.exact_passbands or requested == actual

    def support(self, capabilities: RigCapabilities) -> RadioSupport:
        controls: dict[str, ControlSupport] = {}
        for field_name, token in _LEVEL_CONTROLS.items():
            enabled = field_name in self.controls
            readable = enabled and token in capabilities.get_levels
            controls[field_name] = ControlSupport(
                read=readable,
                write=readable and token in capabilities.set_levels,
            )
        for field_name, token in _FUNCTION_CONTROLS.items():
            enabled = field_name in self.controls
            readable = enabled and token in capabilities.get_functions
            controls[field_name] = ControlSupport(
                read=readable,
                write=readable and token in capabilities.set_functions,
            )
        controls["passband_hz"] = ControlSupport(
            read=True,
            write=self.exact_passbands and bool(capabilities.modes),
        )
        incompatible = capabilities.vfo_mode or not capabilities.modes
        if incompatible:
            compatibility = "incompatible"
        elif self.name == PROFILE_IC7300:
            compatibility = "verified"
        elif any(
            item.read or item.write
            for name, item in controls.items()
            if name != "passband_hz"
        ) or "STRENGTH" in capabilities.get_levels:
            compatibility = "compatible"
        else:
            compatibility = "tune_only"
        return RadioSupport(
            profile=self.name,
            profile_label=self.label,
            compatibility=compatibility,
            modes=tuple(sorted(capabilities.modes)),
            controls=controls,
            signal_meter="STRENGTH" in capabilities.get_levels,
            overflow=(
                self.name == PROFILE_IC7300
                and "OVF_STATUS" in capabilities.get_functions
            ),
            vfo_mode=capabilities.vfo_mode,
        )


def get_profile(name: str) -> RadioProfile:
    if name == PROFILE_GENERIC:
        return RadioProfile(
            name=PROFILE_GENERIC,
            label="Generic Hamlib",
            exact_passbands=False,
            controls=_GENERIC_CONTROLS,
        )
    if name == PROFILE_IC7300:
        return RadioProfile(
            name=PROFILE_IC7300,
            label="Icom IC-7300",
            exact_passbands=True,
            controls=_IC7300_CONTROLS,
        )
    raise ValueError(f"unknown radio profile {name!r}")


def unavailable_support(profile_name: str) -> RadioSupport:
    profile = get_profile(profile_name)
    controls = {
        name: ControlSupport()
        for name in (*_LEVEL_CONTROLS, *_FUNCTION_CONTROLS, "passband_hz")
    }
    return RadioSupport(
        profile=profile.name,
        profile_label=profile.label,
        compatibility="unknown",
        modes=(),
        controls=controls,
        signal_meter=False,
        overflow=False,
        vfo_mode=False,
        discovered=False,
    )


def capability_token(field_name: str) -> tuple[str, str]:
    """Return capability collection name and Hamlib token for a UI field."""
    if field_name in _LEVEL_CONTROLS:
        return "level", _LEVEL_CONTROLS[field_name]
    if field_name in _FUNCTION_CONTROLS:
        return "function", _FUNCTION_CONTROLS[field_name]
    if field_name == "passband_hz":
        return "mode", "MODE"
    raise ValueError(f"unknown receiver field {field_name!r}")
