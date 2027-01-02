# Intelbras Allo wT7 — Home Assistant integration

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hacs/integration)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-fdaneluzzi-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/fdaneluzzi)

Open the doors of your **Intelbras Allo wT7** video intercom from Home Assistant — and see who's at the door — over the local network, without keeping the official Allo Plus app running.

> **Status: 0.8.0.** Door opening, doorbell ring detection, **live camera**, **ring snapshots** and **talk-back** (play audio through the door speaker) are working and validated against a real device (model `IDS9478AW`).  The live stream carries the door's microphone audio.

## Features

- 🔔 **Doorbell ring detection** as a Home Assistant `event` entity — trigger any automation the moment someone rings the bell (typ. 2–3 s latency, pure LAN polling)
- 📹 **Live camera** as a Home Assistant `camera` entity — still image and live H.264 stream **with the door's audio**, served over the direct LAN video channel
- 🖼️ **Last-ring snapshot** as an `image` entity — automatically captured when the doorbell is pressed, so a notification can show who rang
- 🔘 **Open door(s)** as Home Assistant `button` entities (one press → one open pulse)
- 🚪 **Dual-door support**: a wT7 typically controls a social door + a garage gate
- 🔊 **Talk-back**: a `media_player` entity for the door speaker (works with `tts.speak`, `media_player.play_media` and the media browser) plus the `allo_wt7.send_audio` service
- 🛠️ **Service action** `allo_wt7.open_door` for automations that need to pass `lock_number` dynamically
- 🌐 **Local-first**: the cloud is contacted only on startup and every 12 h to refresh credentials; all doorbell polls and door-opens are direct LAN
- 🔒 **Your password and PIN are stored encrypted by Home Assistant**, never transmitted in plaintext

## Requirements

- Home Assistant 2023.8 or newer (for the `event` entity platform used by doorbell detection)
- Intelbras Allo wT7 (or wT7 Lite) on your LAN, paired and working with the Allo Plus app
- Your Allo Plus account email and password
- The numeric unlock PIN that you set in the app the first time you opened a door
- **FFmpeg on the host** for JPEG rendering and decoding clips/TTS for the door speaker — bundled with Home Assistant OS and the official container, so no extra step on a standard install
- The camera/image entities pull in the [`quii-helper`](https://pypi.org/project/quii-helper/) library automatically (declared in the manifest); no manual install needed

## Unsupported models

The integration was tested against the **`IDS9478AW`**. Some wT7
variants ship firmware that speaks a **different LAN protocol dialect** and are
**not currently supported**:

- **`IDS9478W`** — cloud login works, but the device rejects the door-open
  (`set.device.opendoor`) and doorbell (`get.record.session`) commands with LAN
  error `-1` ("command unknown"). When `set.device.opendoor` returns `-1` the
  integration falls back to the Allo Plus app's P2P RB-UDP unlock sequence (UDP
  38475) for `lock_number` 1 (social door); other lock numbers still raise the
  unsupported error. Doorbell polling is disabled on these devices.
  **Note:** the P2P unlock authenticates with the device token only; the unlock PIN
  is not sent on this path, so the device does not check it (the PIN is stored in
  Home Assistant anyway, so anyone who can press the door button can already open it).

If your model returns `-1`/`-10` errors, supporting it requires capturing the
official Allo Plus app's LAN traffic (e.g. with mitmproxy) while opening a door,
so the real command names/format can be mapped. Contributions welcome — please
[open an issue](https://github.com/fdaneluzzi/homeassistant-allo-wt7/issues)
with the capture (redact your PIN/OAC/credentials first).

## Install via HACS

1. In HACS → Integrations → ⋮ → Custom repositories
2. Add `https://github.com/fdaneluzzi/homeassistant-allo-wt7` as an Integration
3. Install **Intelbras Allo wT7**
4. Restart Home Assistant
5. Settings → Devices & Services → Add Integration → search "Allo wT7"

## Manual install

```bash
cd /config/custom_components/
git clone https://github.com/fdaneluzzi/homeassistant-allo-wt7.git tmp
mv tmp/custom_components/allo_wt7 .
rm -rf tmp
```

Restart Home Assistant, then add the integration via the UI.

## Configuration

The integration is fully configured through the UI:

| Field | What it is |
|---|---|
| Email | Your Allo Plus account email |
| Password | Your Allo Plus account password |
| Monitor IP | Local IP of the wT7 on your LAN (e.g. `192.168.1.42`) |
| Unlock PIN | The numeric PIN you set in the app the first time |
| Door 1 / Door 2 names | Friendly names; `locknumber=1` and `locknumber=2` map to your device's outputs |
| Door 2 enabled | Uncheck if your installation only has one door |

After save, you get:
- `event.campainha` — fires `ring` every time someone presses the doorbell
- `camera.camera` — live view of the doorbell (still image + stream)
- `image.ultimo_toque` — snapshot of the most recent ring
- `button.<door1_name>`
- `button.<door2_name>` (if enabled)

Each press fires one open-door pulse on the relay:
- **Social door** (`locknumber=1` by default): the relay momentarily unlocks the door; spring closes it back.
- **Garage gate** (`locknumber=2` by default): the relay sends a pulse to the gate motor. Most gate motors **toggle** — pressing once opens, pressing again closes.

### Changing the monitor IP later

If the monitor gets a new address (new DHCP lease, another Wi-Fi network or
VLAN), you don't need to remove the device: open **Settings → Devices &
services → Intelbras Allo wT7 → ⋮ → Reconfigure** and enter the new IP. The
integration checks that the monitor answers there, saves it and reloads;
account, PIN, options and entities are kept. A DHCP reservation for the
monitor is still the best way to stop the address from changing.

### Using the service in automations

```yaml
service: allo_wt7.open_door
data:
  lock_number: 1        # or 2 for the garage gate
```

If you have multiple wT7 monitors configured, also pass `entry_id`.

## Doorbell ring detection

The wT7 saves one JPEG snapshot to its internal flash every time someone presses the bell.  The integration polls the device every **2 seconds** over the LAN and fires a Home Assistant `event` when a new picture appears.

### The `event.campainha` entity

- **Entity type:** `event` (HA 2023.8+)
- **Event type:** `ring`
- **Typical latency:** 2–3 s from physical ring to HA trigger (median ~800 ms poll round-trip on LAN)

### Automation example

```yaml
automation:
  - alias: "Notify on doorbell ring"
    trigger:
      - platform: event
        event_type: allo_wt7_doorbell_ring
    action:
      - service: notify.mobile_app_my_phone
        data:
          title: "Campainha!"
          message: "Alguém tocou a campainha."
```

Or use the entity trigger in the UI: **Automations → + → Trigger → Event entity** → select `event.campainha` → Event type `ring`.

### Adaptive polling

To avoid spamming the device right after a ring (when the Allo Plus app also connects), the integration automatically throttles to **10 s intervals for 30 s** after each detected ring, then returns to 2 s.

### Configuring the poll interval

In Settings → Devices & Services → Allo wT7 → **Configure**, you can:
- Enable / disable doorbell detection entirely
- Adjust the poll interval (1–30 s)

Changes take effect after HA reloads the entry (done automatically when you save).

## Camera & snapshots

The wT7's live video travels over a direct **LAN TCP channel** (port `34567`,
AES-256) using the device's proprietary Quvii protocol. This integration uses
the MIT-licensed [`quii-helper`](https://github.com/xaer981/quii-helper) library
(tested against this device family) to decode it, and fetches the short-lived
video **stream key** from the same Intelbras cloud the integration already uses
for login.

- `camera.camera` — a `camera` entity with a still image and a live H.264
  stream. The stream is served to Home Assistant through a local RTSP endpoint
  and played by HA's built-in `stream` component. Main-camera snapshots reuse
  the active preview without a second device session or local RTSP viewer.
  When idle, a snapshot opens a short LAN session and returns the JPEG in memory.
- `image.ultimo_toque` — an `image` entity showing the JPEG saved by the wT7
  when the bell rang. For a new ring, it falls back to a live snapshot if
  the saved image is unavailable. Restoring an old ring never triggers live view.

**All video is LAN.** The cloud is contacted only to refresh the stream key
(about every 12 h, a small HTTPS call — no video ever goes through the cloud).
Video is on demand: the doorbell only encodes and sends frames while the camera
or stream is actually open, so there's no continuous traffic.

> ⚠️ **Use the camera sparingly.** The doorbell supports only **one video
> session at a time**. While the stream is open in Home Assistant, you
> **cannot watch the camera in the Allo Plus app**, and the **physical video
> intercom (indoor monitor) is disabled**. Do **not** leave the live stream open
> permanently (dashboards with an always-on stream card) and do **not** use it
> for continuous recording or an NVR. The integration releases the session
> shortly after the last viewer disconnects (and caps a session at 10 minutes),
> but anything that keeps re-opening the stream will keep the intercom locked.
> Snapshots are brief and safe to use in automations.

Snapshot example in an automation:

```yaml
automation:
  - alias: "Ring snapshot to phone"
    trigger:
      - platform: event
        event_type: allo_wt7_doorbell_ring
    action:
      - delay: "00:00:02"   # let the image entity capture the frame
      - service: notify.mobile_app_my_phone
        data:
          message: "Alguém tocou a campainha."
          data:
            image: /api/image_proxy/image.ultimo_toque
```

**Snapshot proportions.** For JPEGs captured from video, `quii-helper` uses
the pixel aspect ratio (SAR) reported by the stream. For example, a 960x1080
frame with SAR 2:1 becomes a 1920x1080 still. A 640x480 frame with square
pixels stays 640x480. If SAR is missing, the original dimensions are kept.
This also applies to auxiliary cameras, but not to JPEGs saved by the wT7.

> **Live aspect ratio.** The H.264 stream is passed through unchanged. If
> your player ignores SAR and shows the 960x1080 feed too narrow, set the
> dashboard camera card to 16:9 for that feed.

### Auxiliary cameras (extra cameras wired to the wT7)

Some wT7 units drive **extra cameras on their own channels** — for example a
camera wired to one of the monitor's inputs. These show up in the Allo Plus app
as *"camera 2 / 3 / 4"* and are reachable over the same LAN video protocol by
channel id.

They are **opt-in**. By default none is exposed, so a unit without extra
cameras gets no empty entity. To enable one, open the integration's options
(**Settings → Devices & Services → Intelbras Allo wT7 → Configure**) and tick
the channel(s) you actually have under **Auxiliary cameras**. Each ticked
channel becomes a `camera.camera_<n>` entity, and the change applies
immediately — no restart.

Each auxiliary camera is **snapshot-only and on demand**: it fetches a still
only while its view is open (cached for a few seconds), through the same
single-session lock as the doorbell camera, so the two never contend. There is
no continuous stream — put it behind a button/tap on your dashboard rather than
an always-on camera card. A channel with nothing wired to it simply returns a
black frame, which is why the option is opt-in: enable only the channels you
have.

If the single video session is momentarily busy (e.g. right after a reload, or
while the doorbell camera is handing off), an auxiliary grab is retried a few
times; if it still can't get through, the entity keeps serving its last still
instead of showing a broken image.

## Talk-back (speak through the door)

The door speaker is exposed as a `media_player` entity (e.g.
`media_player.<device>_alto_falante`), so the standard Home Assistant tools work:

```yaml
action: tts.speak
target:
  entity_id: tts.google_translate_en_com
data:
  media_player_entity_id: media_player.garagem_porteiro_alto_falante
  message: "I'm coming!"
```

`media_player.play_media` and `media_player.media_stop` work too, and you can
pick audio from the media browser. The `allo_wt7.send_audio` service does the
same without an entity:

```yaml
action: allo_wt7.send_audio
data:
  media_content_id: "media-source://tts/tts.google_translate_en_com?message=Ja+estou+indo"
```

`media_content_id` accepts an `http(s)` URL, a `media-source://` item
(including `media-source://tts/...` for text-to-speech), a `/local/...` URL, or
a local file path that Home Assistant allows (e.g. `/config/www/hi.mp3`). Any
format FFmpeg can read works. FFmpeg decodes clips to 8 kHz mono PCM and
`quii-helper` negotiates the door's G.711 codec. Clips are capped at 60 seconds.

> ⚠️ **Talk-back uses the camera's single video session.** The door only plays
> audio while a live video session is open. Clips and browser talk reuse the
> active preview or start one if idle. During that time the Allo Plus app and
> the physical indoor monitor cannot use the camera. If Allo Plus is already
> showing the camera, close it before starting talk-back.

Talk-back uses the experimental `session.start_talk_sender()` API over LAN.
It can start even when the preview has no incoming audio. If the connection
drops, start a new request: interrupted speech is never replayed automatically.

Hearing the visitor works through the camera's live stream (the player must not be muted).

### Live talk (microphone)

For a real conversation there is a WebSocket endpoint that relays microphone
audio to the door speaker as it arrives, instead of playing a finished clip:

```
GET /api/allo_wt7/talk/{entity_id}     (WebSocket upgrade)
```

- `entity_id` is any entity of the wT7 (for example its speaker).
- The client sends **binary** messages with raw audio: 16-bit little-endian
  mono PCM at 8 kHz, in chunks of any size.
- Wait for `{"type": "ready"}` before sending audio. It confirms the talk
  connection is ready, not that sound has played. On failure the server sends
  `{"type": "error", "message": "..."}` before closing the socket.
- The talk session stays open for as long as the socket does (up to 10
  minutes), so a push-to-talk button can simply stop sending between phrases.
  Close the socket to stop talking. An existing viewer can keep watching;
  otherwise the preview is released after its normal idle timeout.

Only Home Assistant **administrators** may open a talk session by default; other
users get `403`. To let every logged-in user talk (for example the family's
phones), turn on *Live talk: allow non-admin users* in the integration's
options (**Settings → Devices & services → Intelbras Allo wT7 → Configure**).

The endpoint needs authentication. A browser cannot add an `Authorization`
header to a WebSocket, so a dashboard card signs the path first and connects to
the signed URL:

```js
const { path } = await hass.callWS({
  type: "auth/sign_path",
  path: "/api/allo_wt7/talk/media_player.porteiro_alto_falante",
  expires: 30,
});
const ws = new WebSocket(location.origin.replace(/^http/, "ws") + path);
ws.binaryType = "arraybuffer";
ws.onmessage = (e) => {
  if (JSON.parse(e.data).type === "ready") startSendingPcm(ws);
};
```

Capture the microphone with the Web Audio API, downsample to 8 kHz and send
`Int16Array` buffers. Browsers only allow microphone access on HTTPS (or
`localhost`), so Home Assistant must be opened over HTTPS for this to work.
The same single-video-session rule as talk-back applies.

## Why `button` and not `lock`?

The wT7 has no state sensor — it cannot tell HA whether a door is currently open or closed. Earlier versions exposed each door as a `lock` entity with fake "unlocked → re-locked after 5s" state, which was misleading (especially for the garage gate). A `button` is honest with the hardware: one press = one pulse. If you need state, build a template `binary_sensor` on top of an external sensor you trust.

## Migrating to 0.2.0

If you used 0.1.0, your dashboards/automations referenced `lock.<door_name>` with `unlock` actions. To migrate:

1. **Automations / scripts:** change `service: lock.unlock` + `entity_id: lock.<door>` to `service: button.press` + `entity_id: button.<door>`. The entity names are preserved (only the domain changes from `lock` to `button`).
2. **Lovelace cards:** replace any `entity: lock.<door>` with `entity: button.<door>`. Default `entities` cards render `button` correctly with a "Press" button.
3. **Voice assistants** (Alexa / Google): since `button` is not exposed to voice by default, create a HA script wrapping `allo_wt7.open_door` and expose the script instead.

After updating to 0.2.0 in HACS, **remove and re-add the integration** in Settings → Devices & Services to drop the old `lock.*` entities cleanly.

## How it works

```
┌────────────────────┐  1× every 12h   ┌─────────────────────────────┐
│ Home Assistant     │ ── HTTPS:443 ──▶│ intelbras-4.qvcloud.net     │
│ allo_wt7 component │  login → OAC +  │ /auth/user;jus_duplex=up|dn │
└──────────┬─────────┘  stream key     └─────────────────────────────┘
           │
           │  every 2 s: get.record.session + get.record.message (HTTPS, LAN)
           │  every door-open: set.device.opendoor (HTTPS, LAN)
           │  live view / snapshot: direct TCP :34567 (AES-256 video, LAN)
           ▼
   ┌──────────────┐
   │ wT7 monitor  │ ─── saves JPEG snapshot on each ring ───▶ internal flash
   │ (your LAN)   │ ─── H.264 live video on demand ─────────▶ TCP :34567
   └──────────────┘
```

The cloud is contacted only to fetch two short-lived per-device credentials — the `out-auth-code` (OAC) for door/doorbell and the video stream key — each lasting ~12 h.  Once cached, all doorbell polls, door-opens and video are pure LAN.

**Doorbell detection mechanism:** the wT7 records one JPEG snapshot per ring.  HA polls the picture list every 2 s; when a new filename appears, it fires the `allo_wt7_doorbell_ring` bus event.  No cloud, no push notifications, no network sniffer required.

## Privacy & safety

- Your password and PIN are stored in Home Assistant's encrypted store (`.storage/`).
- The integration **never sends** anything to anyone other than Intelbras' own cloud (the same servers the official app uses).
- A local rate-limit prevents runaway loops (default: max 12 unlocks/hour, 3s between).

## Acknowledgments

- [pablopr/homeassistant-golmar](https://github.com/pablopr/homeassistant-golmar) — companion integration for a sibling device.
- The Intelbras community forum, which has been asking for this integration since 2020.

## Roadmap

- [x] 0.1.0 — Open doors (as `lock` entities — deprecated)
- [x] 0.2.0 — Switch to `button` entities + service action
- [x] 0.3.0 — Doorbell ring detection via `event` entity
- [x] 0.5.0 — Live `camera` entity + last-ring `image` snapshot
- [x] 0.5.1 — Single-session video manager, 16:9 corrected snapshots
- [x] 0.6.0 — Talk-back and door audio
- [x] 0.6.1 — IP and MAC address diagnostic sensors
- [x] 0.7.0 — Saved SD snapshot on ring, configurable session refresh, optional auxiliary cameras
- [x] 0.7.1 — Live view restarts after the idle release instead of staying unavailable
- [x] 0.7.2 — The last-ring picture survives a Home Assistant restart
- [x] 0.7.3 — quii-helper 0.9.0: waits for an H.264 keyframe before live view starts, fixes a race on shutdown
- [x] 0.8.0 — Change the monitor IP from the UI (Reconfigure); live talk from a browser microphone, administrators only by default (current)
- [ ] Square-pixel (16:9) live stream
- [x] Door audio in the live stream and a `media_player` for the door speaker
- [x] Live talk endpoint for a browser microphone (bring your own card)
- [ ] Talk with your computer's microphone while watching the video (built-in card)
- [ ] Push to HACS default repositories

## Reporting issues

Open an issue on [GitHub](https://github.com/fdaneluzzi/homeassistant-allo-wt7/issues) with:
- Your wT7 model (visible in the device QR code, e.g. `IDS9478AW`, `IDS9478SW`, `IDS9478AW Lite`)
- Home Assistant version
- A copy of the entry's debug log (Settings → Logs, filter by `custom_components.allo_wt7`)
- **Never include** your PIN, password, OAC, or full UMID — redact them first.

## Support this project

If this integration saved you time or money, consider supporting its development:

[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-fdaneluzzi-FFDD00?style=for-the-badge&logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/fdaneluzzi)
[![GitHub Sponsors](https://img.shields.io/badge/GitHub%20Sponsors-fdaneluzzi-EA4AAA?style=for-the-badge&logo=githubsponsors&logoColor=white)](https://github.com/sponsors/fdaneluzzi)

<details>
<summary>PIX (Brasil)</summary>

Chave aleatória: `aae9a1b1-11e2-4282-a16d-7df8f48ae903`

</details>

## License

[MIT](LICENSE).
