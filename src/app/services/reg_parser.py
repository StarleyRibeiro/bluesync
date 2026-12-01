#!/usr/bin/env python3
"""Windows .reg parser for Bluetooth devices and keys."""
import re
from pathlib import Path
from typing import Dict, List

# Windows stores paired devices under:
#   ...\BTHPORT\Parameters\Devices\<device_mac>
# and link keys under:
#   ...\BTHPORT\Parameters\Keys\<adapter_mac>\<device_mac>
# Classic LinkKey may be stored as a value named by device MAC under Keys\<adapter>
DEVICE_SECTION_RE = re.compile(
    r'\\Devices\\([0-9a-fA-F]{12})\]', re.IGNORECASE)
KEYS_SUBSECTION_RE = re.compile(
    r'\\Keys\\([0-9a-fA-F]{12})\\([0-9a-fA-F]{12})\]', re.IGNORECASE)
KEYS_ADAPTER_RE = re.compile(
    r'\\Keys\\([0-9a-fA-F]{12})\]', re.IGNORECASE)


def _format_mac(hex12: str) -> str:
    """Format a 12-hex string as AA:BB:CC:DD:EE:FF."""
    hex12 = hex12.upper()
    return ':'.join(hex12[i:i + 2] for i in range(0, 12, 2))


def _decode_name(hexstr: str) -> str:
    """Decode a Windows registry 'Name' hex value into a string."""
    try:
        raw = bytes(int(x, 16) for x in hexstr.split(',') if x)
    except ValueError:
        return ''
    if not raw:
        return ''

    # UTF-16LE if every odd byte is a NUL (typical for wide strings).
    if len(raw) % 2 == 0 and all(raw[i] == 0 for i in range(1, len(raw), 2)):
        text = raw.decode('utf-16-le', errors='replace')
    else:
        text = raw.decode('ascii', errors='replace')
    return text.rstrip('\x00').strip()


class RegParser:
    """Parse a Windows registry export for Bluetooth devices and keys."""

    def parse(self, reg_file: Path) -> List[Dict]:
        """Parse a .reg file into a list of device dicts.

        Each dict has:
            device_mac  - formatted MAC (AA:BB:CC:DD:EE:FF)
            adapter_mac - formatted MAC or None (only from the Keys section)
            name        - decoded friendly name or ''
            cod         - class-of-device hex string or ''
            keys        - dict of LTK/EDIV/ERand/LinkKey when present
        """
        content = self._read(reg_file)

        devices: Dict[str, Dict] = {}
        current_device = None
        current_adapter = None
        current_section = None

        for line in content.splitlines():
            line = line.strip()
            if not line:
                continue

            # Device metadata section: \Devices\<device_mac>
            m = DEVICE_SECTION_RE.search(line)
            if m:
                mac = _format_mac(m.group(1))
                current_device = mac
                current_adapter = None
                current_section = 'devices'
                devices.setdefault(mac, {
                    'device_mac': mac,
                    'adapter_mac': None,
                    'name': '',
                    'cod': '',
                    'address': '',
                    'address_type': None,
                    'keys': {},
                })
                continue

            # Keys sub-section: \Keys\<adapter_mac>\<device_mac>
            m = KEYS_SUBSECTION_RE.search(line)
            if m:
                adapter_mac = _format_mac(m.group(1))
                device_mac = _format_mac(m.group(2))
                current_adapter = adapter_mac
                current_device = device_mac
                current_section = 'keys_sub'
                entry = devices.setdefault(device_mac, {
                    'device_mac': device_mac,
                    'adapter_mac': adapter_mac,
                    'name': '',
                    'cod': '',
                    'address': '',
                    'address_type': None,
                    'keys': {},
                })
                entry['adapter_mac'] = adapter_mac
                continue

            # Keys adapter section: \Keys\<adapter_mac>
            m = KEYS_ADAPTER_RE.search(line)
            if m:
                adapter_mac = _format_mac(m.group(1))
                current_adapter = adapter_mac
                current_device = None
                current_section = 'keys_adapter'
                # No device selected yet; values with MAC names will be handled below
                continue

            # Classic LinkKey stored as value named by device MAC under Keys\<adapter>
            if current_section == 'keys_adapter' and current_adapter:
                m_val = re.match(r'"([0-9a-fA-F]{12})"\s*=\s*hex:(.+)', line, re.IGNORECASE)
                if m_val:
                    dev_mac_raw = m_val.group(1)
                    hex_val = m_val.group(2)
                    device_mac = _format_mac(dev_mac_raw)
                    entry = devices.setdefault(device_mac, {
                        'device_mac': device_mac,
                        'adapter_mac': current_adapter,
                        'name': '',
                        'cod': '',
                        'address': '',
                        'address_type': None,
                        'keys': {},
                    })
                    entry['adapter_mac'] = current_adapter
                    keys = entry['keys']
                    keys['LinkKey'] = self._clean_hex(hex_val)
                    continue

            if current_device is None:
                continue

            entry = devices[current_device]

            if current_section == 'devices':
                self._parse_device_value(line, entry)
            elif current_section in ('keys_sub', 'keys'):
                self._parse_key_value(line, entry)

        return list(devices.values())

    def _parse_device_value(self, line: str, entry: Dict) -> None:
        """Parse a value line from the Devices metadata section."""
        if line.startswith('"Name"='):
            value = line.split('=', 1)[1]
            entry['name'] = _decode_name(value.replace('hex:', '').strip('"'))
        elif line.startswith('"COD"='):
            value = line.split('=', 1)[1].replace('dword:', '').strip()
            # Class of Device is a 24-bit value; keep the last 6 hex digits.
            entry['cod'] = value[-6:].upper()
        elif line.startswith('"LEAddressType"='):
            value = line.split('=', 1)[1].replace('dword:', '').strip()
            try:
                entry['address_type'] = int(value, 16)
            except ValueError:
                pass

    def _parse_key_value(self, line: str, entry: Dict) -> None:
        """Parse a value line from the Keys section."""
        keys = entry['keys']
        if line.startswith('"LTK"='):
            keys['LTK'] = self._clean_hex(line.split('=', 1)[1])
        elif line.startswith('"EDIV"='):
            keys['EDIV'] = str(int(
                line.split('=', 1)[1].replace('dword:', '').strip(), 16))
        elif line.startswith('"ERand"='):
            parts = line.split('=', 1)[1].replace(
                'hex(b):', '').replace('"', '').split(',')
            parts.reverse()
            keys['ERand'] = str(int(''.join(p.strip() for p in parts), 16))
        elif line.startswith('"LinkKey"='):
            keys['LinkKey'] = self._clean_hex(line.split('=', 1)[1])
        elif line.startswith('"IRK"='):
            keys['IRK'] = self._clean_hex(line.split('=', 1)[1])
        elif line.startswith('"Address"='):
            entry['address'] = self._parse_address(line.split('=', 1)[1])
        elif line.startswith('"AddressType"='):
            value = line.split('=', 1)[1].replace('dword:', '').strip()
            try:
                entry['address_type'] = int(value, 16)
            except ValueError:
                pass

    def _read(self, reg_file: Path) -> str:
        """Read a .reg file, handling UTF-16/UTF-8 encoding."""
        try:
            return reg_file.read_text(encoding='utf-16')
        except UnicodeError:
            return reg_file.read_text(encoding='utf-8')

    def _clean_hex(self, value: str) -> str:
        """Clean a hex value from a registry line."""
        return value.replace('hex:', '').replace(',', '').upper().strip('"')

    def _parse_address(self, value: str) -> str:
        """Parse a LE address stored in reversed byte order.

        Windows keeps the 6 device-address bytes in little-endian order plus
        two NUL padding bytes (e.g. 2e,6a,5a,70,07,dc,00,00). Reversing the
        first 6 bytes yields the real address (DC:07:70:5A:6A:2E).
        """
        parts = [p.strip() for p in value.replace(
            'hex(b):', '').replace('"', '').split(',') if p.strip()]
        try:
            addr_bytes = [int(p, 16) for p in parts[:6]]
        except ValueError:
            return ''
        addr_bytes.reverse()
        return ':'.join(f'{b:02X}' for b in addr_bytes)
