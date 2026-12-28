# Wiring reference

All GPIO numbers in the application and this document use Broadcom (BCM)
numbering. Header pin numbers are physical positions on the 40-pin connector;
they are not interchangeable. Raspberry Pi documents BCM numbering, SPI0, and
the 40-pin header in its
[GPIO reference](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#gpio-and-the-40-pin-header).

Disconnect the power bank before adding or moving a wire. The Pi's GPIO inputs
are 3.3 V only. Never connect a 5 V signal to a GPIO pin.

## Complete pin allocation

| Function | Module signal | BCM GPIO | Physical pin | Electrical note |
| --- | --- | ---: | ---: | --- |
| PN532 power | J3 `VDD5V` | — | 2 (5V) | The delivered ITEAD-style board's regulated 5 V input. |
| PN532 ground | J3 `GND` | — | 9 (GND) | Common ground. |
| PN532 SPI data out | MOSI | 10 | 19 | Pi SPI0 MOSI to PN532 MOSI. |
| PN532 SPI data in | MISO | 9 | 21 | Pi SPI0 MISO to PN532 MISO. |
| PN532 SPI clock | SCK / SCLK | 11 | 23 | Pi SPI0 SCLK. |
| PN532 chip select | NSS | 22 | 15 | Software-controlled active-low chip select. |
| SPI0 kernel chip enables | Leave disconnected | 8, 7 | 24, 26 | Linux reserves CE0 and CE1. Blinka transfers use CE0. |
| Amplifier power | VIN | — | 4 (5V) | Pi 5 V rail for the current bench build; use the controller's switched 5 V rail only in a future SHIM build. Budget for amplifier peaks. |
| Amplifier ground | GND | — | 14 (GND) | Common ground; keep the run short. |
| Amplifier bit clock | BCLK | 18 | 12 | I2S PCM clock. |
| Amplifier word clock | LRC / LRCLK / WS | 19 | 35 | I2S frame clock. |
| Amplifier data | DIN | 21 | 40 | I2S data from Pi to amplifier. |
| Previous button | contact | 5 | 29 | Other contact to ground; internal pull-up. |
| Play/pause button | contact | 6 | 31 | Other contact to ground; internal pull-up. |
| Next button | contact | 13 | 33 | Other contact to ground; internal pull-up. |
| Encoder channel A | A / CLK | 23 | 16 | Encoder common to ground; internal pull-up. |
| Encoder channel B | B / DT | 24 | 18 | Encoder common to ground; internal pull-up. |
| Encoder push | SW | 25 | 22 | Other switch contact to ground; internal pull-up. |
| OnOff SHIM logic power | 3.3V | — | 1 (3V3) | Native SHIM footprint; supplies its low-voltage logic. |
| OnOff SHIM power | 5V | — | 2 (5V) | Delivered by the SHIM from its USB input. Do not back-power the Pi. |
| OnOff SHIM ground | GND | — | 6 and 9 (GND) | Native SHIM footprint. |
| OnOff SHIM power-off | power-off | 4 | 7 | Reserved; driven low only at completed shutdown. |
| OnOff SHIM trigger | button / LED | 17 | 11 | Reserved shutdown input. |

Use a small distribution rail or properly spliced harness for additional 5 V
and ground connections instead of trying to force multiple loose wires under a
header contact. The listed power and ground pins are a suggested unambiguous
layout; all Pi ground pins share the same ground, and both 5 V header pins share
the switched 5 V rail when powered through the SHIM.

GPIO4 and GPIO17 are not general-purpose spare pins. They are reserved for the
OnOff SHIM. In particular, the MAX98357A overlay must include `no-sdmode`, or
its default configuration also claims GPIO4. The official overlay documents
that conflict in the
[Raspberry Pi firmware reference](https://github.com/raspberrypi/firmware/blob/master/boot/overlays/README#L3126-L3132).

GPIO8 and GPIO7 are also not spare pins while SPI0 is enabled. Blinka transfers
through `/dev/spidev0.0`, so Linux reserves and toggles CE0 even though the
CircuitPython bus-device layer separately drives GPIO22 as the PN532's chip
select. Leave both CE0 and CE1 physically disconnected, as required by
Adafruit's [Linux SPI wiring guidance](https://learn.adafruit.com/circuitpython-on-raspberrypi-linux/spi-sensors-devices).

## PN532 connections

The bench reader is an ITEAD-style board. Use the single row of eight pins
(J3). Starting at the `5V` end, the signals are `VDD5V`, `GND`, `RST`, `IRQ`,
`NSS`, `MOSI` (marked `MO`), `MISO` (marked `MI`), and `SCK`. With power
disconnected, set `SET0=L` and `SET1=H` for SPI, as shown in the
[ITEAD module data sheet](https://www.openimpulse.com/blog/wp-content/uploads/wpsc/downloadables/PN532-NFC-Module-Datasheet.pdf).
Other PN532 boards can use different voltages, pin orders and switch settings.

```text
Raspberry Pi 3 Model A+               PN532 (SPI mode)
physical 2  / 5V    ----------------  J3 VDD5V
physical 9  / GND   ----------------  J3 GND
physical 19 / GPIO10 ---------------  MOSI
physical 21 / GPIO9  ----------------  MISO
physical 23 / GPIO11 ---------------  SCK / SCLK
physical 15 / GPIO22 ---------------  NSS (software chip select)

physical 24 / GPIO8  ----------------  no connection (Linux CE0)
physical 26 / GPIO7  ----------------  no connection (Linux CE1)
```

For the current bench, the T-board pins occupy `d1:d20` and `h1:h20`, with
`3V3` at `d1` and `5V0` at `h1`. The PN532 J3 adapter tails occupy `a22:a29`,
with `5V` at `a22` and `SCK` at `a29`. Confirm both orientations before
using these breadboard holes:

| T-board jumper hole | PN532 jumper hole | Signal |
| --- | --- | --- |
| `j1` | `b22` | 5 V to J3 `VDD5V` |
| `c5` | `b23` | Ground to J3 `GND` |
| — | `a24` only | J3 `RST`; no jumper |
| — | `a25` only | J3 `IRQ`; no jumper |
| `c8` | `b26` | GPIO22 to J3 `NSS` |
| `c10` | `b27` | GPIO10 to J3 `MOSI` |
| `c11` | `b28` | GPIO9 to J3 `MISO` |
| `c12` | `b29` | GPIO11 to J3 `SCK` |

Within each numbered row, holes `a:e` are internally connected, and holes
`f:j` form a separate connected group. The jumper endpoints above reach the
T-board pins in column `d` or `h` and the J3 tails in column `a`.
Leave J3 `RST` and `IRQ` disconnected for the supported SPI adapter. Do
not add I2C wiring in parallel. SPI and I2C are alternatives, not simultaneous
connections.

Keep the antenna away from the speaker magnet, amplifier, power converter, and
large loops of current-carrying wire. Test read range with the intended plastic
wall and recessed placement area before committing enclosure dimensions.

## MAX98357A and speaker

```text
Raspberry Pi 3 Model A+               MAX98357A
physical 4  / 5V    ----------------  VIN
physical 14 / GND   ----------------  GND
physical 12 / GPIO18 ---------------  BCLK
physical 35 / GPIO19 ---------------  LRC / LRCLK
physical 40 / GPIO21 ---------------  DIN

MAX98357A SPK+       ----------------  speaker +
MAX98357A SPK-       ----------------  speaker -
```

Do not connect either speaker output to Pi ground. The output is bridge-tied,
as documented in the
[Adafruit MAX98357A pinout](https://learn.adafruit.com/adafruit-max98357-i2s-class-d-mono-amp/pinouts).
Twist the two speaker wires together and keep I2S wiring short. Route the NFC
antenna cable away from the speaker output pair and the power bank's converter.

Leave SD/MODE and GAIN at the breakout's documented defaults for the first
bench test. The FamilyBox Device Tree configuration does not connect SD/MODE
to a GPIO. Clone boards can populate different bias resistors, so verify mono
mix and gain behavior against that board's schematic.

## Buttons and encoder

Wire all button inputs active-low:

```text
GPIO input ---- normally-open switch ---- GND
```

The software enables an internal pull-up. GPIO Zero's current documentation
specifies this exact arrangement for `Button`; it also specifies encoder A and
B to GPIO with encoder common to ground. See the
[GPIO Zero input-device API](https://gpiozero.readthedocs.io/en/stable/api_input.html).

For a five-pin encoder, the three-pin side is normally A, common, and B, while
the two-pin side is normally the push switch, but confirm with a continuity
meter. Do not connect the encoder common to 3.3 V in this active-low design.

That wiring applies to a bare mechanical encoder. The purchased Keyestudio
KS0013 is an active module whose
[manufacturer specifies a 5 V supply](https://wiki.keyestudio.com/Ks0013_keyestudio_Rotary_Encoder_Module).
Do not connect its `+` pin to 5 V while its outputs are connected to the Pi.
Hold it for inspection and 3.3 V verification, or replace it with a bare EC11
encoder; Raspberry Pi GPIO inputs are not 5 V-tolerant.

Use a shared ground rail for the four push switches and encoder common. A
disconnected ground makes inputs float or appear unresponsive; a GPIO shorted
to ground appears permanently pressed.

## OnOff SHIM

This section describes the supported final-build option. The current Pi 3A+
V1 build omits the SHIM: do not enable its overlays, and use the manual safe
shutdown procedure in the hardware guide. GPIO4 and GPIO17 remain reserved so
adding a tested power controller later does not require rewiring other parts.

Mount or wire the SHIM exactly as Pimoroni intends so its USB input is the only
5 V source. Its logical connections are:

```text
GPIO17 / physical 11  <--- SHIM button trigger (active low)
GPIO4  / physical 7   ---> SHIM power-off signal (active low)
```

Pimoroni's own clean-shutdown documentation assigns GPIO17 and GPIO4 to these
roles: [clean-shutdown supported products](https://github.com/pimoroni/clean-shutdown#supported-products).
The [OnOff SHIM product documentation](https://shop.pimoroni.com/products/onoff-shim)
describes its switched-power path and required soldered 2x6 connection. Do not
enable 1-Wire on GPIO4 or connect the amplifier SD/MODE signal there.

The small SHIM occupies the early physical-header area even though it uses only
a subset of signals. Plan the stacking header or solder order before attaching
the BCLK wire at physical pin 12. Insulate the SHIM from adjacent connectors.

## Raspberry Pi boot configuration

`scripts/install-pi.sh` enables SPI using non-interactive `raspi-config` and
adds this managed block to `/boot/firmware/config.txt` on current Raspberry Pi
OS:

```ini
# BEGIN FAMILYBOX
[all]
dtparam=audio=off
dtparam=i2s=on
dtoverlay=max98357a,no-sdmode
# END FAMILYBOX
```

When `--with-onoff-shim` is explicitly supplied and the SHIM is physically
installed, the block also contains:

```ini
dtoverlay=gpio-shutdown,gpio_pin=17,active_low=1,gpio_pull=up,debounce=100
dtoverlay=gpio-poweroff,gpiopin=4,active_low=1,input=1
```

Raspberry Pi documents `raspi-config nonint do_spi 0` as enabling SPI and
explains that current OS configuration normally lives in
`/boot/firmware/config.txt`; see the
[Raspberry Pi configuration guide](https://www.raspberrypi.com/documentation/configuration/).
A reboot is required before boot-time overlays take effect.

The installer also makes the overlay's stable `MAX98357A` ALSA card name the
default while preserving unrelated `/etc/asound.conf` content:

```text
# BEGIN FAMILYBOX AUDIO
pcm.!default {
  type plug
  slave.pcm "hw:CARD=MAX98357A,DEV=0"
}
# END FAMILYBOX AUDIO
```

The `plug` layer converts formats that the hardware PCM cannot accept directly;
mpv still owns child-facing software volume.

## First-power checklist

- PN532 is set to SPI, J3 `VDD5V` is powered from 5 V, and no GPIO signal is
  connected to 5 V.
- PN532 J3 `NSS` goes only to GPIO22; Linux CE0/CE1 remain disconnected.
- Amplifier VIN and GND are not reversed.
- Speaker is at least 4 ohms and is connected only across `SPK+`/`SPK-`.
- No continuity exists between 5 V and ground.
- No signal is assigned twice; GPIO4 and GPIO17 go only to the OnOff SHIM.
- Buttons and a verified bare encoder short inputs only to ground, never to
  5 V. Do not install the KS0013 module until its logic voltage is verified.
- Bare joints are insulated and the Pi is on nonconductive spacers.
- The power bank can be disconnected quickly during the first test.

After boot, verify the kernel-visible interfaces before starting the app:

```sh
test -e /dev/spidev0.0 && echo "SPI0 device ready"
aplay -l
sudo dtoverlay -h max98357a
```

For the first sound, use mpv with a known local file and an explicitly low
digital volume, for example
`mpv --no-video --audio-device=alsa/default --volume=10 test-audio.mp3`.
`speaker-test` can emit a full-scale signal and is a poor first test beside a
child-facing 3 W speaker.

The `dtoverlay -h` command documents available overlay parameters; boot-loaded
overlays are already baked into the Device Tree and may not appear in
`dtoverlay -l`.
