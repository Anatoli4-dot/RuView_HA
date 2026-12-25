# Draft GitHub Issue / PR for `ruvnet/RuView`

**Suggested title:**
`fix(firmware): ESP32-S3 headless stability — static frame_buf, offload lwIP sendto() from ppTask, and optional non-promiscuous unicast CSI`

---

## Summary

On a headless **ESP32-S3 N16R8** (16 MB MXIC flash, 8 MB PSRAM, chip rev v0.2), all tested official 4 MB firmware binaries (`v0.8.8-esp32` stable, `v0.8.16-esp32`, and `v0.8.18-esp32`) rebooted every **113–229 s** with `rst:0x7 (TG0WDT_SYS_RST)` / `rst:0x10 (RTCWDT_RTC_RST)`.

Because `sensing-server` requires a continuous **600 s** empty-room calibration under `forward_only_with_bounded_udp_reorder_drop_v1`, any reboot mid-capture permanently faults the calibration session (`sequence_fault_node_ids: [1]`, `previous_sequence=18979 sequence=3`).

After isolating each factor over USB serial (with ELF backtrace decoding via `addr2line`), we identified three compounding issues in `firmware/esp32-csi-node/main/csi_collector.c` and achieved a **15-minute (900+ s) soak pass with `0` resets, `38–44 pps`, and `tx_drops=0`**.

---

## Root Causes Found

1. **2,068-byte stack buffer inside `wifi_csi_callback` (`ppTask`)**
   - `uint8_t frame_buf[CSI_MAX_FRAME_SIZE];` (`CSI_MAX_FRAME_SIZE = 20 + 4*256*2 = 2068 B`) is allocated on the stack of `ppTask` (default Wi-Fi driver task stack: `6656 B` — ~31% of the entire stack in a single local array).
   - Combined with `ESP_LOG*` and `lwip sendto()`, this corrupted FreeRTOS kernel/stack memory.

2. **Blocking `lwip sendto()` and `ESP_LOG*` calls inside `wifi_csi_callback` (`ppTask`)**
   - Both `stream_sender_send()` and `stream_sender_send_priority()` (as well as `ESP_LOGI`/`ESP_LOGW`) execute directly in the Wi-Fi driver callback context.

3. **Promiscuous `MGMT+DATA` interrupt storm on headless boards**
   - On display-less boards, `csi_collector_enable_data_capture()` upgrades the promiscuous filter to `WIFI_PROMIS_FILTER_MASK_MGMT | WIFI_PROMIS_FILTER_MASK_DATA`.
   - In a busy apartment Wi-Fi environment, this still caused intermittent `RTCWDT_RTC_RST` resets even after fixing #1 and #2.
   - Using `MGMT-only` eliminated resets (`0` resets in 900 s) but starved `yield` to `0 pps` on our MikroTik AP (WPA2/WPA3 transition mode, `WPA3-SAE`, ch 11).
   - Disabling promiscuous mode (`esp_wifi_set_promiscuous(false)`) while keeping `esp_wifi_set_csi(true)` and `self-ping @ 50Hz` (the official Espressif `esp-csi` router pattern) gave **both `38–44 pps` and `0` resets**.

---

## Decoded Crash Evidence

### 1. IDF v5.4.0 (`v0.8.18`, custom build with `TWDT=30s+PANIC`, `c6_sync_espnow_init()` skipped)
```text
Guru Meditation Error: Core  0 panic'ed (LoadProhibited). Exception was unhandled.
EXCVADDR: 0x00000004
0x4037aa76: wDev_ProcessFiq at ??:?
0x40377551: _xt_lowint1 at /opt/esp/idf/components/xtensa/xtensa_vectors.S:1240
0x4038b11d: wDev_IndicateFrame at ??:?
0x4038b531: wDev_ProcessRxSucData at ??:?
0x40387df2: ppTask at ??:?
```
Followed by recursion in `panic_handler → esp_panic_handler → panic_restart` → `Double exception` / `TG0WDT_SYS_RST`.

### 2. IDF v5.5.7 (before `static frame_buf`)
```text
Core 0 panic'ed (LoadProhibited), EXCVADDR: 0xa5a5a5a9   (tskSTACK_FILL_BYTE + 4)
0x4038081b: xTaskIncrementTick at tasks.c:3271
0x4038b692: wDev_IndicateFrame
0x4038bab1: wDev_ProcessRxSucData
0x4038807e: ppTask

Core 1 panic'ed (LoadProhibited), EXCVADDR: 0x00000048
0x40380aae: prvSelectHighestPriorityTaskSMP at tasks.c:3611
```

---

## Measured USB Serial Soak Results (ESP32-S3 N16R8, ch 11)

| Build | Result |
|---|---|
| `v0.8.16` (official, `edge_tier=2`, IDF `v5.4.0`) | `TG0WDT_SYS_RST` at **113 s** (`0x40041a79`) |
| `v0.8.16` (official, `edge_tier=0`, IDF `v5.4.0`) | `TG0WDT_SYS_RST` at **173 s** (`0x40041a76`) |
| `v0.8.18` (official beta, `edge_tier=0`, IDF `v5.4.0`) | `LoadStoreAlignment` panic + `TG0WDT_SYS_RST` at **173 s** |
| `v0.8.8` (official stable, `edge_tier=0`, IDF `v5.4.0`) | `TG0WDT_SYS_RST` at **213 s** (`0x40041a76`) |
| Custom `v0.8.18` (IDF `v5.4.0`, 240 MHz, IRAM, LWIP 32/64, TX=64, TWDT=30s) | `TG0WDT_SYS_RST` at **229 s** (`0x40041a7c`) |
| Custom `v0.8.18` (IDF `v5.5.7`, without `static frame_buf`) | **5 resets in 360 s** (`EXCVADDR: 0xa5a5a5a9`) |
| Custom `v0.8.18` (IDF `v5.5.7` + `static frame_buf`) | `RTCWDT_RTC_RST` at **64–360 s** |
| Custom `v0.8.18` (+ `CONFIG_DISPLAY_ENABLE=n`, no `ESP_LOG` in `ppTask`) | `RTCWDT_RTC_RST` at **249 s** |
| Custom `v0.8.18` (+ `csi_tx` offload task on Core 1) | `RTCWDT_RTC_RST` at **454 s (7m34s)** |
| Custom `v0.8.18` (+ `MGMT-only` filter) | `0` resets in 900 s, but **`yield=0pps`** |
| **Custom `v0.8.18` (+ `promiscuous=false`, unicast STA CSI)** | **`0` resets in 927+ s (15.5+ min), `38–44 pps`, `tx_drops=0`, `c6_espnow fail=0`** |

*(Also note: `sdkconfig.defaults.4mb` is missing `CONFIG_ESP_WIFI_EXTRA_IRAM_OPT=y`, `CONFIG_LWIP_UDP_RECVMBOX_SIZE=32`, `CONFIG_LWIP_TCPIP_RECVMBOX_SIZE=64`, and `CONFIG_ESP_WIFI_DYNAMIC_TX_BUFFER_NUM=64` that are present in `sdkconfig.defaults`.)*

---

## Proposed Upstream Changes

1. Make `frame_buf` `static` in `wifi_csi_callback` (`csi_collector.c`) — minimal 1-line fix removing 2 KB from `ppTask`'s stack.
2. Offload `stream_sender_send()` / `stream_sender_send_priority()` and `ESP_LOG*` from `wifi_csi_callback` onto a dedicated `csi_tx` FreeRTOS task via a small lock-free SPSC ring buffer.
3. Add a Kconfig / NVS option for **non-promiscuous unicast STA CSI** (`esp_wifi_set_promiscuous(false)`) when `self-ping` is enabled, as a rock-solid mode for single-link / busy-LAN ESP32-S3 deployments.
4. Sync the Wi-Fi IRAM / lwIP / TX buffer settings from `sdkconfig.defaults` into `sdkconfig.defaults.4mb`.

## Notes before filing
- [ ] Re-test on all 6 ESP32-S3 N16R8 boards once the 5 additional units arrive.
- [ ] Confirm empty-room 600 s calibration + presence + breathing/HR stability across nodes.
- [ ] Attach `patches/esp32-csi-node-static-frame-buf.patch`.
