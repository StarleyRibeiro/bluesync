#!/usr/bin/env python3
"""Validation logic for imported Bluetooth devices."""
from dataclasses import dataclass, field
from typing import Dict, List


@dataclass
class ValidationResult:
    device_mac: str
    name: str
    valid: bool
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    synced: bool = False

    @property
    def status_icon(self) -> str:
        """Return a symbolic icon for the validation status."""
        if self.valid:
            return 'object-select-symbolic'
        return 'dialog-warning-symbolic'


class Validator:
    """Validate imported device entries and their keys."""

    def validate_device(self, device: Dict) -> ValidationResult:
        """Validate a single parsed device entry."""
        device_mac = device.get('device_mac', '')
        name = device.get('name') or device_mac
        keys = device.get('keys', {})
        errors: List[str] = []
        warnings: List[str] = []

        has_ble = all(k in keys for k in ('LTK', 'EDIV', 'ERand'))
        has_classic = 'LinkKey' in keys

        if not has_ble and not has_classic:
            errors.append(
                "No security key (LinkKey/LTK) in the registry export; "
                "cannot inject pairing key into BlueZ")

        if has_classic and len(keys['LinkKey']) != 32:
            errors.append(
                f"LinkKey is {len(keys['LinkKey'])} hex chars, expected 32")

        if has_ble:
            if len(keys['LTK']) != 32:
                errors.append(
                    f"LTK is {len(keys['LTK'])} hex chars, expected 32")
            if not device.get('adapter_mac'):
                errors.append("Missing adapter MAC for BLE device")

        if not device.get('adapter_mac'):
            warnings.append("No adapter MAC; device identified by metadata only")

        valid = len(errors) == 0
        return ValidationResult(
            device_mac=device_mac,
            name=name,
            valid=valid,
            errors=errors,
            warnings=warnings,
        )

    def summarize(self, results: List[ValidationResult]) -> Dict:
        """Produce a summary of validation results."""
        valid = [r for r in results if r.valid]
        invalid = [r for r in results if not r.valid]
        return {
            'total': len(results),
            'valid': len(valid),
            'invalid': len(invalid),
            'errors': [
                f"{r.name}: {e}" for r in invalid for e in r.errors
            ],
        }
