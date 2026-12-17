# Arlo device interfaces

This table lists observed Arlo device models and their top-level
`interfaceVersion` values, which pyaarlo uses for capability lookups. A model
can report more than one interface ID. `—` means no interface ID was reported.
This is an inventory, not a list of supported devices.

Run `pyaarlo list cameras` to see the interface reported by each camera.
The [Arlo PTZ+ fixtures](https://github.com/refireDev/ha-arlo-ptz/blob/main/tests/test_capabilities.py)
include two VMC3083A capability documents: `i002` advertises pan and tilt,
while `i000` does not. Check the device's reported interface before choosing a document.

| Type | Model | Interface ID |
| --- | --- | --- |
| Base station | `VMB3010` | `i021` |
| Base station | `VMB4000` | `i044` |
| Base station | `VMB5000` | `i017` |
| Base station | `VMB5000` | `i021` |
| Bridge | `ABB1000` | `i006` |
| Camera | `FB1001B` | `i006` |
| Camera | `FLW2001A` | `i006` |
| Camera | `VMC2040A` | `i006` |
| Camera | `VMC2050A` | `i011` |
| Camera | `VMC2083A` | [`i007`](https://github.com/scryptedapp/arlo/pull/112) |
| Camera | `VMC3030` | `i005` |
| Camera | `VMC3060A` | `i014` |
| Camera | `VMC4030` | `i011` |
| Camera | `VMC4030P` | `i010` |
| Camera | `VMC4030P` | `i012` |
| Camera | `VMC4041PA` | `i003` |
| Camera | `VMC4041PA` | `i007` |
| Camera | `VMC4041PB` | `i003` |
| Camera | `VMC4060A` | `i010` |
| Camera | `VMC5040` | `i010` |
| Chime | `AC1001` | `i003` |
| Chime | `AC2001A` | `i000` |
| Doorbell | `AAD1001` | `i004` |
| Doorbell | `AVD1001B` | `i007` |
| Doorbell | `AVD2001A` | `i001` |
| Doorbell | `AVD2001A` | `i007` |
| Doorbell | `AVD4001A` | `i016` |
| Keypad sensor hub | `SH1001` | `i001` |
| Keypad sensor hub | `SH1001` | `i003` |
| Light | `AL1101` | `i006` |
| Sensor | `MS1001` | `i001` |
| Siren | `VMB4000-siren` | — |
