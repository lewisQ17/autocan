# Roadmap

What is wanted, in order. It is a direction, not a promise; there are no dates. Anybody can pick something up: see
[CONTRIBUTING.md](CONTRIBUTING.md). What is finished is in [CHANGELOG.md](CHANGELOG.md).

## Most wanted

1. **Proof on real cars.** Everything was built against simulated cars. Connecting, scanning and recording on a real car, and telling what did and
   did not work, helps more than any new feature. Read only first.
2. **Proof on real hardware**: J2534 devices, DoIP, a Raspberry Pi in a car, Bluetooth adapters on Windows and Linux.
3. **Languages.** The program finds a new language by itself ([docs/I18N.md](docs/I18N.md)). Partial translations are welcome: what is missing shows
   in English.

## Later

- A signed program, so that Mac and Windows do not warn.
- Sending invoices over Peppol.
- Listening to LIN and FlexRay live, once there is open hardware for it.

## What AutoCAN will not do

No key or immobiliser work, no changing the mileage or the chassis number, no switching off emission control, no getting around a security gateway or
a signature, no account, no subscription, no data to a server of ours.
