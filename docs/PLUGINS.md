# Plug-ins: teach AutoCAN another vehicle

A plug-in is one Python file that turns CAN messages, or values AutoCAN already has, into new values. They show up like every other value:
in *All values*, on a dashboard, in graphs and in scripts, as `plug.<file>.<name>`. Use it for a protocol or a make that is not in the program.
For a fixed layout of bits you do not need this: a DBC file is simpler.

## The smallest one

A complete example: [examples/plugin_tacho.py](examples/plugin_tacho.py).

```python
"""One or two sentences: what it decodes and where you know it from. This text is shown before somebody switches it on."""

class Mine:
    ids = (0x123, 0x456)            # optional: only these messages
    every = 1.0                     # optional: how often values() is asked, in seconds

    def frame(self, f):             # f.t (seconds), f.bus, f.id, f.extended, f.data (bytes)
        return [("pressure", f.data[0] / 2, "bar", "Pressure in the front")]      # name, value, unit, label

    def values(self, now):          # now = {"speed": (50.0, "km/h"), ...}, read only
        return {"half_speed": now["speed"][0] / 2} if "speed" in now else None

PLUGIN = Mine()
```

- Only one of `frame` and `values` is needed. Names: lower-case letters, digits and `_`, at most 64 names. A number that is not finite is dropped.
- It works in its own thread with a queue of 500 messages. Too slow: it misses messages, the monitor does not wait. An answer that takes longer
  than 5 seconds, or errors that keep coming, and it is switched off; the reason is shown.

## Switching it on

*Settings, Plug-ins made by others* (Expert), *Add file*. AutoCAN reads the text, shows what it says about itself and which parts of Python it uses,
and does not run it. It runs after you say that you trust this file. That yes belongs to exactly these bytes: a changed file is off again.

## What you should know before you trust one

- A plug-in gets copies of messages and values. It gets no adapter and no way to send, and its values can never replace one of the car.
- It is still a program with the same rights as AutoCAN on your computer: it can read files and use the internet. AutoCAN does not lock that up, and
  says so. Only use a file from somebody you trust, or read it first. They are short.
- Plug-ins that talk to an engine computer are something else, with their own rules: [V4.md](V4.md) and [V7.md](V7.md).

## Sharing one

Attach the file to an issue on GitHub, with the vehicle and the source of the facts in it. Something that many people need belongs in the program
itself: see [CONTRIBUTING.md](../CONTRIBUTING.md).
