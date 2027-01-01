# OBDb data pack — attribution notice

This folder contains data from the **OBDb** project (https://github.com/OBDb), the open OBD database.

- **Credit:** OBDb editors and contributors. Each file in `makes/` merges the `signalsets/v3/*.json` files of the OBDb
  repositories of one make (for example `OBDb/Alfa-Romeo`, `OBDb/Fiat`, `OBDb/Jeep-Grand-Cherokee`); the repository list with
  links and the blob id of every file is in `index.json` and is served by `GET /api/attribution?full=1`.
- **Licence:** Creative Commons Attribution-ShareAlike 4.0 International (CC-BY-SA-4.0). Full text: `LICENSE` in this folder,
  https://creativecommons.org/licenses/by-sa/4.0/. The licence was checked in the
  GitHub metadata of every repository on 2026-11-08; the refreshed files of 2026-12-31 name it themselves (field `notice`).
- **Changes made by AutoCAN:** the JSON files are unchanged in content but minified, grouped per make and gzip-compressed
  (`tools/build_data.py`); repositories without signals (empty `{"commands": []}`) are only listed by name in `index.json`.
  At run time AutoCAN converts imperial units to metric and adds Dutch labels for some names. The original text is not altered.
- **Share-alike:** this data pack stays under CC-BY-SA-4.0. AutoCAN's own code is not part of it and keeps its own licence.
  Anything you derive from this data and share must be shared under the same licence with the same credit.
- Time of the download: 2026-12-31 (GitHub API + raw.githubusercontent.com); the repository tools that
  describe the format are in https://github.com/OBDb/.schemas (CC-BY-SA-4.0).

This notice is not legal advice.
