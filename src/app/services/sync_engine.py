#!/usr/bin/env python3
"""Sync engine for Bluetooth device keys."""
import os
import shutil
import subprocess
import configparser
import time
from pathlib import Path
from typing import Dict, List, Optional, Set

BLUEZ_DIR = Path('/var/lib/bluetooth')
BACKUP_DIR = Path('/var/lib/bluesync-backup')


class SyncEngine:
    """Orchestrate Bluetooth key synchronization and device cleanup."""

    def __init__(self):
        self.backup_dir = BACKUP_DIR

    def sync_device(
        self,
        adapter_mac: str,
        device_mac: str,
        keys: Dict[str, str],
        address_type=None,
    ) -> bool:
        """Sync device keys to BlueZ.

        ``address_type`` is the Windows registry AddressType (0=public,
        1=random/static). It maps to the BlueZ info-file AddressType, which
        must not be hardcoded to public: the AK820 uses a static random
        address that BlueZ otherwise fails to resolve.
        """
        adapter_path = BLUEZ_DIR / adapter_mac
        adapter_path.mkdir(parents=True, exist_ok=True)

        device_path = adapter_path / device_mac
        if not device_path.exists():
            device_path.mkdir(parents=True, exist_ok=True)

        info_file = device_path / 'info'
        if not info_file.exists():
            info_file.write_text("[General]\nName=Unknown\nClass=0x240404\nSupportedTechnologies=LE;\n")

        # Backup
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        backup_path = self.backup_dir / f"{device_mac}.info.bak"
        shutil.copy2(info_file, backup_path)

        config = configparser.ConfigParser()
        config.optionxform = str
        config.read(info_file)

        has_ble = 'LTK' in keys and 'EDIV' in keys and 'ERand' in keys
        has_classic = 'LinkKey' in keys

        if has_classic:
            if not config.has_section('LinkKey'):
                config.add_section('LinkKey')
            config.set('LinkKey', 'Key', keys['LinkKey'])
            config.set('LinkKey', 'Type', '0')

        if has_ble:
            for section in ['LongTermKey', 'PeripheralLongTermKey', 'SlaveLongTermKey']:
                if not config.has_section(section):
                    config.add_section(section)
                config.set(section, 'Key', keys['LTK'])
                config.set(section, 'Authenticated', '0')
                config.set(section, 'EncSize', '16')
                config.set(section, 'EDiv', keys['EDIV'])
                config.set(section, 'Rand', keys['ERand'])

            # IRK permite ao BlueZ resolver o endereco rotativo do teclado de
            # volta para a mesma identidade, mantendo o bond valido mesmo
            # quando o dispositivo troca de MAC a cada pareamento.
            if keys.get('IRK'):
                if not config.has_section('IdentityResolvingKey'):
                    config.add_section('IdentityResolvingKey')
                config.set('IdentityResolvingKey', 'Key', keys['IRK'])

            if not config.has_section('ConnectionParameters'):
                config.add_section('ConnectionParameters')
            config.set('ConnectionParameters', 'MinInterval', '6')
            config.set('ConnectionParameters', 'MaxInterval', '6')
            config.set('ConnectionParameters', 'Latency', '34')
            config.set('ConnectionParameters', 'Timeout', '600')

        # Marca o dispositivo como ja pareado e confiavel para que o BlueZ
        # reconheca as chaves injetadas sem exigir um novo handshake.
        # Para dispositivos LE-only, configuramos corretamente as tecnologias
        # suportadas e garantimos que o BlueZ use LE e nao BR/EDR.
        if not config.has_section('General'):
            config.add_section('General')
        config.set('General', 'Paired', '1')
        config.set('General', 'Trusted', '1')
        config.set('General', 'SupportedTechnologies', 'LE;')
        config.set('General', 'AddressType',
                   self._resolve_address_type(device_mac, address_type))
        # Remove bearer preferido para forcar uso de LE
        if config.has_option('General', 'PreferredBearer'):
            config.set('General', 'PreferredBearer', 'le')
        if config.has_option('General', 'LastUsedBearer'):
            config.set('General', 'LastUsedBearer', 'le')

        with open(info_file, 'w') as f:
            config.write(f, space_around_delimiters=False)

        # Remove o mapa de atributos antigo (evita erro de autenticacao BLE
        # e o 'le-connection-abort-by-local' ao tentar conectar).
        attributes_file = device_path / 'attributes'
        if attributes_file.exists():
            attributes_file.unlink()

        return True

    def _resolve_address_type(self, device_mac: str, registry_type) -> str:
        """Map the Windows AddressType to a BlueZ info-file AddressType."""
        if registry_type == 0:
            return 'public'
        if registry_type == 1:
            return self._detect_random_type(device_mac)
        return self._detect_random_type(device_mac)

    @staticmethod
    def _detect_random_type(device_mac: str) -> str:
        """Distinguish static random from resolvable private by top bits."""
        try:
            first = int(device_mac.split(':')[0], 16)
        except (ValueError, IndexError, AttributeError):
            return 'random'
        top = first & 0xC0
        if top == 0x00:
            return 'public'
        if top == 0xC0:
            return 'static'
        return 'random'

    def cleanup_cache(self):
        """Clear BlueZ cache directories."""
        if not BLUEZ_DIR.exists():
            return
        for adapter in BLUEZ_DIR.iterdir():
            if adapter.is_dir():
                cache_dir = adapter / 'cache'
                if cache_dir.exists():
                    shutil.rmtree(cache_dir)

    def restart_bluetooth(self):
        """Restart bluetooth service."""
        try:
            subprocess.run(
                ['systemctl', 'restart', 'bluetooth'],
                check=True,
                capture_output=True
            )
        except (subprocess.CalledProcessError, FileNotFoundError):
            pass

    def pair_and_connect(
        self,
        adapter_mac: str,
        device_mac: str
    ) -> tuple[bool, str]:
        """Trust and connect a device via bluetoothctl.

        Pairing is intentionally skipped: the link keys were already injected
        from the Windows registry, so a fresh pairing handshake would only
        trigger unnecessary PIN prompts and timeouts.

        The device must be advertising (in pairing/connection mode) for
        ``connect`` to succeed. Uses a 2-phase approach:
        1. Scan until device appears (up to 15s)
        2. Connect immediately after discovery (BlueZ creates D-Bus object)

        For LE-only devices (like keyboards), this avoids the BR/EDR Page Timeout
        that occurs when bluetoothctl defaults to Classic pairing.

        Returns (ok, error_message).
        """
        import subprocess
        import time

        dev = device_mac.upper()

        try:
            subprocess.run(
                ['bluetoothctl', 'remove', dev],
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError):
            pass

        # Descobre o dispositivo via scan por 15s. Usa o comando 'timeout' do
        # coreutils para limitar a duracao sem depender do stdin (o scan on
        # nao mantem o processo vivo quando o stdin e um pipe).
        try:
            subprocess.run(
                ['timeout', '15', 'bluetoothctl', 'scan', 'on'],
                capture_output=True,
                text=True,
                timeout=20,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError):
            pass

        start = time.time()
        seen = False
        while time.time() - start < 15:
            try:
                check = subprocess.run(
                    ['bluetoothctl', 'info', dev],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if dev in check.stdout:
                    seen = True
                    break
            except (subprocess.TimeoutExpired, FileNotFoundError):
                pass
            time.sleep(0.5)
        if not seen:
            return False, (
                f'{dev} nao foi visto no scan. Confirme que o dispositivo '
                'esta ligado e em modo de pareamento (piscando).'
            )

        script = (
            "connect " + dev + "\n"
            "quit\n"
        )
        try:
            result = subprocess.run(
                ['bluetoothctl'],
                input=script,
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
            return False, str(exc)

        output = result.stdout or ""
        ok = ("Connection successful" in output
              or "Connected: yes" in output)
        if not ok:
            lines = [l.strip() for l in output.splitlines()
                     if 'error' in l.lower() or 'failed' in l.lower()
                     or 'timeout' in l.lower() or 'connect' in l.lower()]
            error = lines[-1] if lines else 'bluetoothctl connect failed'
            return False, error
        return True, ''

    def pair_device(
        self,
        adapter_mac: str,
        device_mac: str
    ) -> tuple[bool, str]:
        """Pair a device via bluetoothctl (create a fresh bond on Linux).

        The device must be in pairing/advertising mode for ``pair`` to succeed.
        Pairing is skipped when keys are already injected from Windows; use this
        only to create a fresh bond before re-importing keys from keys4.reg.

        Returns (ok, error_message).
        """
        import subprocess

        dev = device_mac.upper()

        # Remove apenas ESTE dispositivo para que o pair comece do zero.
        # Escopo restrito: nao afeta outros dispositivos pareados.
        try:
            subprocess.run(
                ['bluetoothctl', 'remove', dev],
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError):
            pass

        # Descoberta previa: o 'scan on' dentro do script nao aguarda o
        # dispositivo aparecer, entao pair falha com 'Device not available'.
        try:
            subprocess.run(
                ['bluetoothctl', '--timeout', '10', 'scan', 'on'],
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError):
            pass

        script = (
            "power on\n"
            "agent on\n"
            "default-agent\n"
            f"pair {dev}\n"
            "quit\n"
        )

        try:
            result = subprocess.run(
                ['bluetoothctl'],
                input=script,
                capture_output=True,
                text=True,
                timeout=45,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
            return False, str(exc)

        output = result.stdout or ""
        ok = ("Pairing successful" in output
              or "Paired: yes" in output
              or "AlreadyExists" in output)
        if not ok:
            lines = [l.strip() for l in output.splitlines()
                     if 'failed to pair' in l.lower() or 'error' in l.lower()
                     or 'failed' in l.lower() or 'timeout' in l.lower()]
            error = lines[-1] if lines else 'bluetoothctl pair failed'
            return False, error
        return True, ''

    def list_device_folders(self) -> List[Dict]:
        """List all device folders across adapters with metadata."""
        result: List[Dict] = []
        if not BLUEZ_DIR.exists():
            return result

        for adapter in BLUEZ_DIR.iterdir():
            if not adapter.is_dir():
                continue
            for folder in adapter.iterdir():
                if not folder.is_dir() or folder.name in ('cache',):
                    continue
                info_file = folder / 'info'
                result.append({
                    'adapter_mac': adapter.name,
                    'device_mac': folder.name,
                    'path': str(folder),
                    'name': self._read_device_name(info_file),
                    'mtime': folder.stat().st_mtime,
                })
        return result

    def _read_device_name(self, info_file: Path) -> str:
        """Read the device name from a BlueZ info file."""
        if not info_file.exists():
            return ''
        try:
            config = configparser.ConfigParser()
            config.optionxform = str
            config.read(info_file)
            if config.has_option('General', 'Name'):
                return config.get('General', 'Name')
        except Exception:
            pass
        return ''

    def find_orphaned_devices(
        self,
        reg_device_macs: Set[str],
        active_device_macs: Set[str],
    ) -> List[Dict]:
        """Find device folders neither in the registry nor active in BlueZ."""
        orphaned: List[Dict] = []
        reg = {m.upper() for m in reg_device_macs}
        active = {m.upper() for m in active_device_macs}

        for folder_info in self.list_device_folders():
            mac = folder_info['device_mac'].upper()
            if mac in reg or mac in active:
                continue
            orphaned.append(folder_info)
        return orphaned

    def delete_device_folder(
        self,
        adapter_mac: str,
        device_mac: str,
        backup: bool = True,
    ) -> bool:
        """Delete a device folder, optionally moving it to a backup first."""
        folder = BLUEZ_DIR / adapter_mac / device_mac
        if not folder.exists():
            return False

        if backup:
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            dest = self.backup_dir / device_mac
            if dest.exists():
                dest = self.backup_dir / f"{device_mac}.{int(time.time())}"
            shutil.move(str(folder), str(dest))
        else:
            shutil.rmtree(folder)
        return True
