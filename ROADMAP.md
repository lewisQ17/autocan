# Roadmap

What is wanted, in order. It is a direction, not a promise; there are no dates. Anybody can pick something up: see
[CONTRIBUTING.md](CONTRIBUTING.md). What is finished is in [CHANGELOG.md](CHANGELOG.md).

## Most wanted

1. **Proof on real cars.** Everything was built against simulated cars. Connecting, scanning and recording on a real car, and telling what did and
   did not work, helps more than any new feature. Read only first.
2. **Proof on real hardware**: J2534 devices, DoIP, a Raspberry Pi in a car, Bluetooth adapters on Windows and Linux.
3. **Languages.** The program finds a new language by itself ([docs/I18N.md](docs/I18N.md)). Partial translations are welcome: what is missing shows
   in English.

## In progress

Version 9 works on eight areas at once ([docs/V9.md](docs/V9.md)). Their state changes until the release; the changelog says what really made it.

- **Alfa Romeo Giulia and Stelvio**: one guided first round through the car; facts of one own car go in the own folder
- **Networks**: modules over DoIP, CAN FD and other speeds, more ways of addressing, older Volkswagen, General Motors and K-line cars
- **Buses**: trucks, CANopen, boats, LIN, older heavy vehicles, measuring with an A2L file, learning what is normal on a bus
- **Files**: MDF, diagnostic descriptions, track data, binary track logs, calculated signals, finding a checksum
- **Knowledge**: searching by symptom, guided fault finding, recalls, procedures and fluids for more makes
- **Garage**: work orders, estimates and invoices, several cars, costs, tyres
- **Health**: particulate filter, electric and hybrid cars, cylinder comparison, compression from cranking, accessibility
- **The program itself**: backup, log on disk, connecting at start, command line, plug-ins, languages, help, Linux packages

## What AutoCAN will not do

No key or immobiliser work, no changing the mileage or the chassis number, no switching off emission control, no getting around a security gateway or
a signature, no account, no subscription, no data to a server of ours.
