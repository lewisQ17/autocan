# Security policy

## Reporting a vulnerability

Please do **not** open a public issue for a security problem. Use GitHub's private reporting instead: repository **Security** tab >
**Report a vulnerability**. Include what you found, how to reproduce it and which version you used. You will get an answer as soon
as the maintainer can; this is a hobby project without a fixed response time.

## Scope

AutoCAN runs on your own computer and serves its web UI on `127.0.0.1` by default. In scope: the local web server (API, UI token,
host/origin checks), the policy that blocks write services to the car, file import (DBC, scripts, packs, recordings), and the
build and release workflows. Out of scope: anything that needs an attacker who already controls your computer or the OBD adapter.

## Supported versions

Only the latest release gets fixes.

## Safety, not only security

AutoCAN has **not yet been tested on a real car**. Writing to a car (UDS write services, raw CAN transmit, tuning) is switched off by
default and can damage a vehicle or make it unsafe. Never use those features while driving. Use everything at your own risk.
