# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Initial chip registry scaffold: `README.md` documenting the chip discipline,
  `registry.jsonl` as the machine-readable source of truth, `registry.md` as
  the regenerated human-readable table, and `chip.py` as the stdlib-only
  helper for adding/updating/listing chips.
- Registered the `chip-registry-setup` chip itself in the registry, giving
  the registry a second real entry.
- MIT license, as the repository was made public.
