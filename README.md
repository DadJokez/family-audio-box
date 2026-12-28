# FamilyBox

FamilyBox is an open-source, local-first audio player for children. Place an
NFC-equipped card, toy, or figure on the box to play a local story. Remove it
to pause and put it back to resume. Switching cards starts chapter one.

The first release targets Raspberry Pi 3 Model A+, PN532 NFC, a MAX98357A I²S
amplifier, physical playback controls, and a small server-rendered FastAPI
administration site. It does not emulate or depend on Toniebox.

## What is implemented

- Local MP3, M4A, and M4B content, including ordered multi-file books
- Provider-neutral content and playback boundaries
- One long-lived mpv process controlled through JSON IPC
- NFC present, removed, and unknown-tag events with debounce
- Pause-on-removal and resume-on-replacement behavior
- Device-specific SQLite playback progress, saved at quiet checkpoints
- Push-to-mute, a parent PIN for the maximum volume, and an optional sleep timer
- Portable ZIP backups for a single story or the whole local library
- Fake NFC, buttons, encoder, power monitor, and audio for development/tests
- Raspberry Pi PN532, GPIO controls, and mpv adapters behind the same interfaces
- Responsive pages for now playing, library import/edit/delete, tag assignment,
  and device health
- systemd, Avahi/mDNS, and Raspberry Pi installation assets

Future internet providers and family synchronization are represented by stable
interfaces and IDs only. They are deliberately not implemented in V1.

## Development quick start

FamilyBox requires Python 3.11 or newer.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
./scripts/dev.sh
```

Open <http://127.0.0.1:8080>. The development server uses fake hardware and a
git-ignored `.familybox/` data directory. On the **Device** page, place and
remove a simulated NFC tag. Import a story in **Library**, place the simulated
tag, then assign the unknown UID in **NFC tags**.

To exercise actual audio on a development machine, install `mpv` and start with:

```sh
FAMILYBOX_AUDIO=mpv ./scripts/dev.sh
```

On a development player, import audio in **Library** and choose **Create
virtual card** on the story page. Open **Now playing** and tap a card to
play it. **Remove card** pauses playback. Put the same card back to resume,
even after restarting the player. Switching cards starts chapter one every
time, including when you return to a card you played earlier. These
cards are only available with fake hardware and development endpoints enabled.

No phone, internet connection, hosted API, or JavaScript build is needed.

## Listening and bedtime

- Press the volume knob or use **Mute** to silence the player. The story keeps
  moving. Press again to restore the last nonzero level. Turning the knob
  while muted adjusts from zero. To save your place, pause or lift the card.
- In **Device → Maximum volume**, choose a limit from 1 to 100 and set a
  4–8 digit parent PIN. Pick a unique PIN for this box. With no limit set,
  the full range is available. Lowering the limit takes effect immediately.
  Raising it leaves the volume where it is. The cap applies to the FamilyBox
  player on this device. The Mac's output volume and amplifier gain still
  affect how loud the speaker sounds.
- In **Now playing → Sleep timer**, choose 1–180 minutes. The timer is off
  by default. With fade enabled, the sound tapers over the last minute.
  At zero the player pauses, saves the position and clears the timer.
  Resume manually to hear the rest at your chosen level. An early ending
  stays finished until you choose to replay it. A timer keeps counting
  through pauses, card changes and closed tabs. Restarting the player
  clears it.

## Back up or transfer stories

1. On the source player open **Library → Back up & transfer → Download library
   ZIP**. For just one book, open its details and choose **Download story ZIP**.
2. On the Mac, open the destination player's address in a browser. Both
   players need a version that includes **Back up & transfer**. They can be
   online at different times. Leave the ZIP intact.
3. In the destination **Library → Back up & transfer**, select that ZIP and
   choose **Import backup**. Leave the card checkbox off when moving from
   virtual cards to physical ones. Present a real card and assign a story
   on the **NFC tags** page. To reuse the same set of cards on another box,
   enable the checkbox and lift and replace the card after importing.

The ZIP includes audio, cover images, titles, chapter order, metadata and card
assignments. Keep it private. The player keeps its own identity, bookmarks,
last card, volume limit and PIN. Reimporting skips stories with matching IDs
and keeps existing assignments. Separately uploaded books have different IDs
even when their titles match. Imports leave playback alone.

Allow space on the source for one temporary ZIP and on the destination for
the upload and the new audio. If space is tight, transfer one book at a time.
For a full device recovery, also keep a separate copy of the stopped player's
media, data and configuration as described in [the architecture notes](docs/architecture.md).

## Tests and checks

```sh
pytest
ruff check .
mypy src/familybox
python -m build
```

Unit and integration tests use temporary SQLite databases and fake hardware.
The mpv IPC tests use a fake Unix socket server, so CI does not need speakers.

For the local browser suite, activate the Python environment, make the
`playwright` package available to Node, and run `node tests/browser/virtual_familybox.cjs`.
It launches Google Chrome in a temporary profile and runs FamilyBox on a
random loopback port with its own database, audio and simulated reader. It
requires an mpv build with AAC and MP3 encoding support. Set
`FAMILYBOX_MPV_BINARY` if mpv is outside your PATH. The test tracks are
silent and the test player runs muted. The suite includes a real one-minute
fade with the browser tab closed and a ZIP transfer to a second temporary player.

## Raspberry Pi

Start with Raspberry Pi OS Lite 64-bit on a Pi 3 Model A+. The Zero 2 W remains
an optional compact variant using the same GPIO assignments. Review
[the staged first-hardware checklist](docs/bring-up.md),
[hardware](docs/hardware.md), and [wiring](docs/wiring.md) before applying power.
The current Adafruit PN532 guidance recommends **SPI on Raspberry Pi** because
the Pi I²C controller has clock-stretching limitations; SPI is therefore the
supported V1 connection despite I²C being the initial preference.

From a checkout on the Pi:

```sh
sudo ./scripts/install-pi.sh --hostname familybox-alice
sudo reboot
```

The installer creates an unprivileged `familybox` service account, installs the
application under `/opt/familybox`, creates media/data/cache/log directories
under `/srv/familybox`, enables required interfaces and Avahi, and installs the
systemd unit. Device-specific settings live in
`/etc/familybox/familybox.env`.

After the service starts, browse to `http://familybox-<device>.local` from a
device on the same network.

## Repository map

```text
src/familybox/
├── content/       provider contract and local media provider
├── domain/        hardware-free entities and events
├── hardware/      protocols, fake devices, and Raspberry Pi adapters
├── persistence/   SQLite repository and ordered migrations
├── playback/      persistent mpv IPC and playback orchestration
├── services/      NFC and player event loops
└── web/           FastAPI routes, Jinja templates, and static assets
```

The full component and event flow is described in
[architecture.md](docs/architecture.md). Product requirements and acceptance
criteria are in [SPEC.md](SPEC.md).

## Data and media

On a player, mutable files are separate from application code:

```text
/srv/familybox/
├── media/<content-id>/
├── data/familybox.db
├── cache/
└── logs/
```

SQLite uses foreign keys, WAL mode, and ordered migrations. Playback state is
keyed by `(device_id, content_id)`. Content and device IDs are UUID strings so a
future family catalog can synchronize records without changing V1 identities.

FamilyBox writes progress roughly once per minute while playing and also at
pause, content change, and graceful shutdown. It does not write every position
update to the microSD card.

## Security boundary

V1 is intended for a trusted home network and intentionally has no account
system. The PIN protects changes to the volume limit after first setup.
Anyone who can reach the admin page can control playback, download or import
the library, change assignments, and delete local content. Put untrusted clients on a
separate network or firewall the device until authentication is added.

Physical playback does not depend on the administration site. If Wi-Fi, mDNS,
or the browser UI fails, the NFC and button event loops continue in the same
local process.

## Hardware and power safety

The current Pi 3A+ bench build uses an enclosed USB power bank without a power
controller: run `sudo poweroff`, wait for microSD activity to cease, and then
disconnect it. The final portable design requires a tested clean-shutdown and
power-cutoff solution; the Pimoroni OnOff SHIM remains the documented option.
The project does not use loose lithium cells. Disconnect power while wiring.
Confirm amplifier and speaker connections before enabling I²S, and never attach
a speaker output to a GPIO pin.

## License

MIT. See [LICENSE](LICENSE).
