# Historiek van de Rust-poging

- 2026-11-27 (ronde 1): met rust-anything vijf crates gegenereerd en bewezen tegen opnames: `isotp-rs`, `flows-rs`, `canframe-rs`, `decodebits-rs`, `core-rs` (commits `d2bbbcf`, `139c653`; map `rust/`, nog te vinden in de git-historie). Niets ingeschakeld.
- 2026-11-27 (ronde 2): bench per functie. Alleen de snellere functies zijn overgezet naar één PyO3-crate `native/` en de originelen verwijderd; de rest bleef Python en de crates (incl. generated brug) zijn weggehaald. Zie `DECISIONS.md`.
