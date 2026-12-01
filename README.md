# BlueSync

Aplicativo GTK4 para sincronizar chaves de pareamento Bluetooth entre Windows e Linux (dual-boot).

## O problema que resolve

Alguns dispositivos Bluetooth (como o teclado AK820 e o mouse X11mouse2) rotacionam o endereço MAC a cada pareamento. Linux e Windows guardam chaves de pareamento (LTK/EDIV/ERand/IRK) vinculadas a esse endereço. Ao alternar entre os sistemas, o endereço não bate e o dispositivo não conecta sem um pareamento novo.

O BlueSync importa as chaves exportadas do registro do Windows e as injeta no BlueZ, mantendo o mesmo vínculo entre os dois sistemas.

## Requisitos

- Python 3
- GTK4 e libadwaita (PyGObject)
- BlueZ (Linux)
- root (para gravar em `/var/lib/bluetooth`)

## Instalação

```bash
pip install -r requirements.txt
```

## Uso

### 1. Exportar as chaves no Windows

1. Abra o `regedit`.
2. Navegue até `HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters`.
3. Clique com o botão direito em `Parameters` e escolha Exportar.
4. Salve como `.reg` (ex.: `keys.reg`).
5. Copie o arquivo para a partição do Linux.

As chaves ficam protegidas pelo Windows (chave de registro do sistema). Se o export não estiver disponível ou parecer vazio, ajuste as permissões da chave `Parameters` no regedit para permitir leitura, ou execute o regedit como administrador antes de exportar.

O arquivo contém as chaves (`LTK`, `EDIV`, `ERand`, `IRK`, `LinkKey`), o endereço do dispositivo (`Address`) e o tipo (`AddressType`). Sem esses dois últimos, o BlueSync não sabe o MAC correto nem como tratá-lo.

### 2. Importar no Linux

O BlueSync grava em `/var/lib/bluetooth`, que exige root.

```bash
sudo python3 src/main.py
```

Clique em Importar .reg e escolha o arquivo. O BlueSync valida, injeta as chaves e reinicia o Bluetooth.

### 3. Conectar o dispositivo

1. Coloque o dispositivo em modo de pareamento (piscando).
2. Na lista do BlueSync, abra o menu do dispositivo e escolha Emparear no Linux ou Tentar conectar.

## Janela da aplicação

A janela principal e o dialog de seleção do arquivo `.reg` têm tamanho fixo (628×397 pixels) e não podem ser redimensionados. A posição de cada janela é salva automaticamente ao fechar e restaurada na próxima abertura.

## Verificar se a injeção funcionou

Confirme no BlueZ que o arquivo `info` do dispositivo contém as chaves injetadas:

```bash
sudo cat /var/lib/bluetooth/<adapter>/<device>/info
```

Verifique as seções `[LongTermKey]`, `[IdentityResolvingKey]` (se houver IRK), `AddressType` e `SupportedTechnologies=LE;` em `[General]`.

## A rotação de endereço (causa raiz)

Dispositivos como o AK820 e o X11mouse2 mudam o endereço MAC a cada pareamento. Exemplo observado:

| Export | Teclado canal 1 | Mouse |
|---|---|---|
| keys3.reg | DC:07:6C | 78:87:12:A4 |
| keys4.reg | DC:07:6E | ... |
| keys5.reg | DC:07:6F | ... |
| keys6.reg | DC:07:70 | 78:87:12:A5 |

O endereço é determinístico e incremental, não um endereço privado resolvível (RPA). Por isso o IRK não resolve: a importação só funciona quando o `Address` do export bate com o endereço que o dispositivo anuncia agora.

Regra: nunca digite um MAC à mão. Use sempre o `Address` do export mais recente, ou o MAC que o `bluetoothctl scan on` mostrar no momento.

## Troubleshooting

### "Device not available" ao conectar

O BlueZ não vê o dispositivo anunciando. Causas:

- Dispositivo desligado ou em sleep.
- Dispositivo fora do modo de pareamento (piscando).
- MAC de um export antigo (rotacionou).

Solução: ligue o dispositivo, coloque em pareamento, rode `bluetoothctl scan on`, confira o MAC atual e conecte nele.

### "Failed to connect: org.bluez.Error.InProgress"

Já há uma conexão em andamento. Aguarde alguns segundos e tente de novo.

### "Host is down (112)" / erro BR/EDR em dispositivo LE

O BlueZ tentou conectar via Classic (BR/EDR) num dispositivo que só usa LE. O BlueSync injeta `SupportedTechnologies=LE;` no arquivo `info`. Se o erro persistir, confirme que o arquivo `/var/lib/bluetooth/<adapter>/<device>/info` contém `SupportedTechnologies=LE;`.

### Mouse alternando conectado/desconectado após reiniciar o Bluetooth

O `systemctl restart bluetooth` pode deixar o adaptador com soft-block (rfkill). Verifique:

```bash
rfkill list bluetooth
```

Se `Soft blocked: yes`, desbloqueie:

```bash
rfkill unblock bluetooth
bluetoothctl power on
```

## Último recurso (reset completo)

Se a conexão falhar mesmo com o export correto, refaça tudo do zero:

1. No Linux: remova todos os dispositivos Bluetooth e reinicie.

```bash
bluetoothctl devices          # liste os MACs
bluetoothctl remove <MAC>     # para cada um
sudo reboot
```

2. No Windows: remova os dispositivos Bluetooth pareados e re-pareie do zero.

3. No Windows: exporte as chaves de novo (regedit, botão direito em Parameters, Exportar).

4. No Linux: importe o novo `.reg` no BlueSync e sincronize.

5. Conecte no MAC que o `bluetoothctl scan on` mostrar agora, não no endereço antigo.

## Desenvolvimento

Estrutura:

- `src/app/services/reg_parser.py`: parseia o `.reg` (chaves, Address, AddressType).
- `src/app/services/sync_engine.py`: injeta as chaves no BlueZ e conecta.
- `src/app/services/bluez_dbus.py`: integração D-Bus com o BlueZ.
- `src/app/window.py`: UI e orientação de erros.
