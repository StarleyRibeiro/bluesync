---
name: bluesync
description: Contexto completo do projeto BlueSync — sincronização de chaves de pareamento Bluetooth entre Windows e Linux (dual-boot) com GTK4/libadwaita.
---

# Skill: BlueSync

Contexto completo do projeto para uso futuro. Aplica-se a qualquer trabalho no repositório `/home/starley/Projects/claude/bluesync`.

## 1. O que é o BlueSync

Aplicativo GTK4/libadwaita (Python/PyGObject) que sincroniza chaves de pareamento Bluetooth exportadas do registro do Windows e as injeta no BlueZ no Linux. Resolve o problema de dispositivos (teclado AK820 canal 1, mouse X11mouse2) que rotacionam o endereço MAC a cada pareamento, impedindo a conexão automática ao alternar entre Windows e Linux em dual-boot.

## 2. Estrutura do projeto

```
/home/starley/Projects/claude/bluesync/
├── README.md              # Documentação completa: fluxo, troubleshooting, ultimo recurso
├── keys6.reg              # Export de referencia do registro do Windows (chaves LTK/EDIV/ERand/IRK/Address/AddressType)
├── requirements.txt       # Dependencias Python
├── .gitignore             # Ignora __pycache__, .pyc, backups .reg.bak/.info.bak, logs
├── src/main.py            # Entry point: Adw.Application
├── src/app/__init__.py
├── src/app/window.py      # Janela principal (GTK4/Adw): lista dispositivos, import .reg, conectar, emparelhar, limpeza
├── src/app/services/
│   ├── reg_parser.py      # Parseia .reg do Windows: devices, keys, Address, AddressType (LEAddressType)
│   ├── sync_engine.py     # Injeta chaves no BlueZ (/var/lib/bluetooth), resolve AddressType, conecta via bluetoothctl
│   └── bluez_dbus.py      # Integracao D-Bus com BlueZ: get_devices, connect_device, remove_device
├── src/app/models/
│   └── device.py          # Device dataclass (path, address, connected, paired, trusted, rssi, battery, keys)
├── src/app/widgets/
│   └── cleanup_dialog.py  # Dialog para remover pastas orfas de dispositivos
└── tests/                 # Testes do projeto
```

## 3. Arquivos-chave e responsabilidades

### `src/app/services/reg_parser.py`
Classe `RegParser`. Parseia export `.reg` do Windows (`HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters`).
- Extrai `device_mac`, `adapter_mac`, `name`, `cod`, `address` (inverte bytes little-endian), `address_type` (LEAddressType/AddressType).
- Cada device dict tem: `device_mac`, `adapter_mac`, `name`, `cod`, `address`, `address_type`, `keys` (LTK, EDIV, ERand, IRK, LinkKey).

### `src/app/services/sync_engine.py`
Classe `SyncEngine`. Orquestra sincronização e limpeza.
- `sync_device(adapter_mac, device_mac, keys, address_type=None)` — grava arquivo `info` no BlueZ com LTK/EDIV/ERand/IRK, `SupportedTechnologies=LE;`, `AddressType` dinâmico (public/static/random), Paired=1, Trusted=1.
- `_resolve_address_type` / `_detect_random_type` — mapeia Windows AddressType (0=public, 1=random/static) para BlueZ, detectando por top bits do MAC.
- `pair_and_connect` — confia e conecta via `bluetoothctl` (usa `timeout` para scan, não stdin).
- `pair_device` — cria novo bond no Linux (fresh pairing).
- `cleanup_cache`, `restart_bluetooth`, `list_device_folders`, `find_orphaned_devices`, `delete_device_folder`.

### `src/app/services/bluez_dbus.py`
Classe `BlueZService`. Integração D-Bus (Gio.DBusObjectManagerClient): `get_devices`, `connect_device`, `remove_device`.

### `src/app/window.py`
Classe `BluetoothSyncWindow(Adw.ApplicationWindow)`. UI principal:
- Janela principal: 628×397, não redimensionável (`set_resizable(False)`), posição persistente (salva/restaura em `~/.config/bluesync/window_state.json` via `notify::position`, `map` com `GLib.timeout_add(50, ...)`, `unmap`).
- Dialog import `.reg`: 628×397, não redimensionável, posição persistente em `~/.config/bluesync/import_dialog_state.json` (mesma estratégia).
- Header: Importar .reg, Identificar, Limpeza. Barra de busca. Lista de dispositivos com bateria, status conectado, menu de ações.
- `_show_import_summary` — orientação de erros: próximo passo (pareamento + conectar), último recurso (reset completo em 6 passos).

### `src/main.py`
`BlueSyncApp(Adw.Application)` — cria/apresenta `BluetoothSyncWindow`.

## 4. Conceitos técnicos essenciais

### Rotação de endereço MAC
AK820 e X11mouse2 rotacionam o MAC a cada pareamento (determinístico, incremental). Ex: teclado 6C→6E→6F→70; mouse A4→A5→A6. Endereço DC:07:70 tem top bits 11 = static random (não RPA), então IRK não resolve. **Regra: nunca digite MAC à mão; use o `Address` do export mais recente ou o MAC que `bluetoothctl scan on` mostrar.**

### AddressType
Windows: 0=public, 1=random/static. BlueZ info: `public`, `random`, `static`. Detectado por top bits do primeiro byte: `0x00`=public, `0xC0`=static, outro=`random`.

### BlueZ info file
`/var/lib/bluetooth/<adapter>/<device>/info` com seções `[General]`, `[LongTermKey]`, `[IdentityResolvingKey]`, `[ConnectionParameters]`. Requer root para gravar.

## 5. Fluxo de uso

1. **Windows**: regedit → `HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters` → Exportar `.reg` (executar como admin se as chaves estiverem protegidas).
2. **Linux**: `sudo python3 src/main.py` → Importar .reg → validar e injetar chaves.
3. **Conectar**: dispositivo em modo pareamento (piscando) → menu do dispositivo → Emparear no Linux / Tentar conectar.
4. **Se falhar**: último recurso — remover tudo no Linux, remover tudo no Windows, re-parear no Windows, exportar chaves novas, importar no Linux, conectar no MAC atual.

## 6. Comandos úteis

```bash
# Rodar a aplicacao (precisa de root para /var/lib/bluetooth)
sudo python3 src/main.py

# Listar dispositivos Bluetooth
bluetoothctl devices

# Escanear (15s)
timeout 15 bluetoothctl scan on

# Verificar arquivo info injetado
sudo cat /var/lib/bluetooth/<adapter>/<device>/info

# Desbloquear bluetooth via rfkill
rfkill unblock bluetooth
bluetoothctl power on
```

## 7. Problemas conhecidos e soluções

| Erro | Causa | Solução |
|------|-------|---------|
| Device not available | Dispositivo não anuncia / MAC antigo | Pareamento (piscando), `bluetoothctl scan on`, conectar no MAC atual |
| Failed to connect: InProgress | Conexão em andamento | Aguardar e tentar novamente |
| Host is down (112) | BlueZ tentou BR/EDR em dispositivo LE | Confirmar `SupportedTechnologies=LE;` no info |
| Mouse conecta/desconecta | soft-block via rfkill | `rfkill unblock bluetooth` + `bluetoothctl power on` |

## 8. Regras de trabalho

- Nunca commitar/pushar sem autorização explícita do usuário.
- Arquivos `keys*.reg` e `SYSTEM` contêm dados sensíveis do Windows; mantenham-se locais, não subir para git sem consentimento.
- GTK4: `set_position()` não existe (removido no GTK4); usar `notify::position` + `map`/`unmap` para persistência de janela.
- `bluetoothctl remove` é bloqueado pelo auto-mode classifier (Irreversible Deletion) — executar manualmente se necessário.

## 9. Como testar

1. Exportar chaves do Windows (`keys6.reg` é o export mais recente de referência).
2. `sudo python3 src/main.py`.
3. Importar .reg, verificar synced > 0.
4. Colocar dispositivo em pareamento, conectar via menu.
5. Confirmar `AUTH ENCRYPT` em `bluetoothctl info <MAC>`.