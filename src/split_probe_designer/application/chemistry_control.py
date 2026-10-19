"""GUI-only fixed chemistry normalization. Never repairs CLI/scientific inputs."""
from __future__ import annotations
from copy import deepcopy
from split_probe_designer.scientific_contracts import PRIMER3_CHEMISTRY

ORIGIN_KEY = "chemistry_origin"
ORIGIN_SCHEMA = "GUI_FIXED_CHEMISTRY_ORIGIN_V1"
CHEMISTRY_FIELDS = (
    ("salt_monovalent_mM", "Monovalent salt", "mM"),
    ("salt_divalent_mM", "Divalent salt", "mM"),
    ("dntp_mM", "dNTP", "mM"),
    ("dna_concentration_nM", "Oligo DNA concentration", "nM"),
    ("tm_formula", "Tm formula", "method 1 (SantaLucia)"),
    ("salt_corrections", "Salt correction", "method 1 (SantaLucia)"),
)


def chemistry_errors(primer: dict) -> list[str]:
    errors = []
    for key, expected in PRIMER3_CHEMISTRY.items():
        value = primer.get(key)
        if (type(value) not in (int, float) or value != expected
                or (type(expected) is int and type(value) is not int)):
            errors.append(f"Primer3 {key} must be the fixed standard {expected!r}; saved {value!r}. "
                          "Saved values are preserved. Explicitly load a qualified standard preset to change them.")
    return errors


def normalize_gui_chemistry(primer: dict) -> dict:
    """Fill absent standard fields only; custom/malformed partial input stays invalid."""
    result = deepcopy(primer)
    supplied = {key: result[key] for key in PRIMER3_CHEMISTRY if key in result}
    # Validate present fields without treating missing fields as supplied defaults.
    supplied_are_standard = not chemistry_errors({**PRIMER3_CHEMISTRY, **supplied})
    missing = [key for key in PRIMER3_CHEMISTRY if key not in result]
    inserted = []
    if supplied_are_standard:
        for key in missing:
            result[key] = PRIMER3_CHEMISTRY[key]
            inserted.append(key)
    effective = {key: result[key] for key in PRIMER3_CHEMISTRY if key in result}
    prior = primer.get(ORIGIN_KEY)
    if (not inserted and type(prior) is dict and prior.get("schema") == ORIGIN_SCHEMA
            and prior.get("effective_values") == effective
            and type(prior.get("defaulted_fields")) is list
            and all(type(k) is str and k in PRIMER3_CHEMISTRY
                    and effective.get(k) == PRIMER3_CHEMISTRY[k] for k in prior["defaulted_fields"])):
        inserted = list(dict.fromkeys(prior["defaulted_fields"]))
    result[ORIGIN_KEY] = {
        "schema": ORIGIN_SCHEMA,
        "source": ("saved_custom_or_invalid" if chemistry_errors(result)
                   else "legacy_defaults_inserted" if inserted else "standard"),
        "defaulted_fields": inserted,
        "effective_values": effective,
    }
    return result


def chemistry_summary(primer: dict) -> str:
    errors = chemistry_errors(primer)
    if errors:
        return "Saved custom / invalid chemistry — unsupported by the fixed contract; values preserved. " + errors[0]
    fields = primer.get(ORIGIN_KEY, {}).get("defaulted_fields", [])
    if fields:
        return "Standard chemistry — missing legacy fields supplied in memory: " + ", ".join(fields) + ". Original profile unchanged until explicit Save/Apply."
    return "Standard chemistry — fixed computational Tm assumptions; not the physical HCR hybridization buffer."
