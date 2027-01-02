# What stays the same in 1.x

From 1.0 on, the number tells what you can count on. 1.2 to 1.3 adds things, 1.2.1 to 1.2.2 repairs things, 2.0 may break something and says what.

| What | Promise within 1.x |
|---|---|
| **Your data** (`~/.autocan`) | A newer version reads what an older one wrote, and you can go back to an older 1.x: it ignores what it does not know. Nothing is converted without a copy of the old file. |
| **Scripts** | A script that runs now keeps running and keeps meaning the same. New words can be added to the language. |
| **Plug-ins** ([PLUGINS.md](PLUGINS.md)) | The documented functions stay. A plug-in says which version it was made for; AutoCAN tells you when it does not fit. |
| **Web addresses** ([API-ROUTES.md](API-ROUTES.md)) | Everything under `/api/v9/program`, `/api/state`, `/api/live`, `/api/recordings` and `/api/scripts` keeps its address and its fields; new fields can appear. The other addresses serve AutoCAN's own screens and can change. |
| **Command line** ([CLI.md](CLI.md)) | The commands, their options, the exit codes and the `--json` output stay. |
| **Backups** | A backup made with any 1.x can be put back in the same or a newer 1.x. |

**Not promised**: the looks, the wording, the files inside the program, and the data about cars. A value that turns out to be wrong is corrected at once.

**When something has to go**, it first keeps working for at least one 1.x release with a warning in the log and a line under *Deprecated* in the
[changelog](../CHANGELOG.md).

**What outranks all of this is safety.** If a command turns out to be able to damage a car, it is blocked in the next release, without a waiting period.
