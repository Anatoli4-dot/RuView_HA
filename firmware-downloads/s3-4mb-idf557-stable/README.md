# ESP32-S3 CSI Node — стабільна збірка (`v0.8.18` + `ESP-IDF v5.5.7` + фікс `static frame_buf`)

Ця прошивка **перевірена наживо на платі `ESP32-S3 N16R8`** (16 MB flash, 8 MB PSRAM, `rev v0.2`, `MAC 80:b5:4e:c5:f4:0c`).

## Який баг виправлено

В офіційних збірках `ruvnet/RuView` (`v0.8.8`, `v0.8.16`, `v0.8.18`) у файлі `firmware/esp32-csi-node/main/csi_collector.c:407` всередині Wi-Fi callback `wifi_csi_callback` (який виконується на стеку драйвера **`ppTask`**, всього **6.6 КБ**) виділявся локальний буфер **`uint8_t frame_buf[2068]`** (~31% усього стека).

Разом з `ESP_LOGI` та `sendto()` це спричиняло переповнення стека / псування пам'яті FreeRTOS (`EXCVADDR: 0xa5a5a5a9` — `tskSTACK_FILL_BYTE`), що призводило до крашів `LoadProhibited` / `Double exception` і тихих ребутів `rst:0x7 (TG0WDT_SYS_RST)` кожні 1.5–3.5 хв.

### Однорядковий патч
Файл: [`patches/esp32-csi-node-static-frame-buf.patch`](../../patches/esp32-csi-node-static-frame-buf.patch)
```diff
-    uint8_t frame_buf[CSI_MAX_FRAME_SIZE];
+    static uint8_t frame_buf[CSI_MAX_FRAME_SIZE];
```

### Додаткові покращення у `sdkconfig.defaults.s3-ha-fix`
- **ESP-IDF `v5.5.7`** (свіжіший Wi-Fi драйвер `libpp.a` / `phy_version 712`)
- **240 МГц CPU** (`CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ_240=y`)
- Фікси, яких бракувало в `sdkconfig.defaults.4mb`:
  - `CONFIG_ESP_WIFI_EXTRA_IRAM_OPT=y`
  - `CONFIG_LWIP_UDP_RECVMBOX_SIZE=32`
  - `CONFIG_LWIP_TCPIP_RECVMBOX_SIZE=64`
  - `CONFIG_ESP_WIFI_DYNAMIC_TX_BUFFER_NUM=64`
- `CONFIG_ESP_TASK_WDT_TIMEOUT_S=30` + `CONFIG_ESP_TASK_WDT_PANIC=y`

## Результати тестування по USB

| Збірка | Результат |
|---|---|
| `v0.8.16` (офіційна, `tier=2`, IDF `v5.4.0`) | ❌ `TG0WDT_SYS_RST` через **113 с** |
| `v0.8.16` (офіційна, `tier=0`, IDF `v5.4.0`) | ❌ `TG0WDT_SYS_RST` через **173 с** |
| `v0.8.18` (офіційна beta, `tier=0`, IDF `v5.4.0`) | ❌ `LoadStoreAlignment` + `TG0WDT_SYS_RST` через **173 с** |
| `v0.8.8` (офіційна stable, `tier=0`, IDF `v5.4.0`) | ❌ `TG0WDT_SYS_RST` через **213 с** |
| Своя `v0.8.18` (IDF `v5.4.0`, 240 МГц, IRAM, LWIP 32/64, TX=64) | ❌ `TG0WDT_SYS_RST` через **229 с** |
| Своя `v0.8.18` (IDF `v5.5.7`, без фіксу `frame_buf`) | ❌ **5 ребутів за 6 хв** (`EXCVADDR: 0xa5a5a5a9` у FreeRTOS) |
| **Ця збірка (`v0.8.18` + IDF `v5.5.7` + `static frame_buf`)** | ✅ **0 ребутів за 360+ с!** (**17 900 CSI-кадрів, 49–50 pps, 0 помилок!**) |

## Прошивка НОВОЇ плати (повна заливка)

```bash
PORT=/dev/cu.usbmodemXXXXXXXX   # перевірити через ls /dev/cu.usbmodem*
DIR=firmware-downloads/s3-4mb-idf557-stable

tools/venv/bin/python3 -m esptool --chip esp32s3 --port "$PORT" --baud 460800 \
  write-flash --flash-mode dio --flash-size 4MB --flash-freq 80m \
  0x0     "$DIR/bootloader.bin" \
  0x8000  "$DIR/partition-table-4mb.bin" \
  0xf000  "$DIR/ota_data_initial.bin" \
  0x20000 "$DIR/esp32-csi-node-4mb.bin"
```

## Оновлення ВЖЕ налаштованої плати (зі збереженням NVS / Wi-Fi / PSK)

```bash
PORT=/dev/cu.usbmodemXXXXXXXX
DIR=firmware-downloads/s3-4mb-idf557-stable

tools/venv/bin/python3 -m esptool --chip esp32s3 --port "$PORT" --baud 460800 \
  write-flash 0x020000 "$DIR/esp32-csi-node-4mb.bin"
```

## Важливо для 6 плат у квартирі
1. **Кожна плата повинна мати унікальний `node_id`**: `1`, `2`, `3`, `4`, `5`, `6`! (Якщо дві плати матимуть однаковий `node_id`, сервер отримає стрибки `sequence` і калібрування зупиниться.)
2. **Використовуй `edge_tier = 0`** (raw CSI passthrough) — легше для плати, а весь DSP, присутність, пульс і дихання все одно рахуються на `sensing-server` у Home Assistant.
3. Перевірити цілісність файлів:
   ```bash
   cd firmware-downloads/s3-4mb-idf557-stable && shasum -a 256 -c SHA256SUMS.txt
   ```

## Як перезібрати з нуля (Colima / Docker)

```bash
# Застосувати patches/esp32-csi-node-static-frame-buf.patch до копії RuView/firmware/esp32-csi-node
# Скопіювати sdkconfig.defaults.s3-ha-fix туди ж
docker run --rm -v "$PWD:/project" -w /project espressif/idf:v5.5.7 \
  bash -c 'rm -rf build sdkconfig && idf.py -D SDKCONFIG_DEFAULTS="sdkconfig.defaults.s3-ha-fix" set-target esp32s3 && idf.py build'
```
