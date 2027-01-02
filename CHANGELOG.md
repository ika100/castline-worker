# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/).

## [0.2.0] - 2027-01-02

### Added

- The worker reports the check `claude_auth_mode`: it fails when `CASTLINE_CLAUDE_AUTH` is not `subscription` or
  `api-key`. There is no default.

### Changed

- On a Claude subscription a build never gets an API key, even when the worker's own environment has one.
- sdlc-foundry v6.3.0, the same release as castline-control 0.2.0. Update both together.

## [0.1.4] - 2027-01-02

### Fixed

- Build repos that use more tools than the image brings: devbox was compiled from source in the worker and failed behind
  the egress proxy, so the unit stopped and asked the owner.

## [0.1.3] - 2027-01-01

### Fixed

- Trust the folder a unit is built in: Claude ignored the repo's allowlist, and its warning about that hid the question
  a stopped unit asks the owner.

### Security

- Accept CVE-2026-58389 (`thrift`, only in lock files of the nixpkgs source tree) until 2027-01-28.

## [0.1.2] - 2026-12-30

### Fixed

- The worker no longer copies the whole Nix store (216,000 files, 3.4 GB) after every unit, which kept a slow disk busy
  for minutes. Programs in `/nix` are links to the image's read-only store, and the large nixpkgs sources are kept only
  while their digest is the one recorded in the image; everything else is still removed and copied anew (#20).

## [0.1.1] - 2026-12-29

The first release with an image. The tag v0.1.0 has none: its release scan found private keys in the image (below).

### Added

- The worker is one remote slot of the sdlc-foundry dispatcher: it asks control for a claim, builds it and reports the
  outcome (#4, #5).
- The image carries devbox and a filled Nix store with the platform's build tools, so a unit downloads none of them; the
  store is filled again at every container start (#12, #13).
- A fake model for tests only, off unless two settings name the claim's repo (#7).

### Fixed

- Send a checks report that control did not take again after 10 seconds instead of 10 minutes (#6).
- Pass the claim's token to the build as `GH_TOKEN` (#9), and give the build the image's sdlc-foundry plugins and their
  reference files (#10, #16).
- Log why a build failed: the end of the build's and the model session's logs (#11, #14, #15).
- devbox stays at the version the image checked; before, it replaced itself with the newest release (#18).

### Security

- The image no longer carries three published example keys from the nixpkgs sources (#18).
- 39 known vulnerabilities in build tools are accepted until 2027-01-28, each with its reason in `.trivyignore.yaml`
  (#17). 25 are only in lock files of the nixpkgs sources: CVE-2018-20993, CVE-2021-26955, CVE-2021-26956,
  CVE-2021-26957, CVE-2021-26958, CVE-2022-23639, CVE-2022-24713, CVE-2024-27308, CVE-2026-18140, CVE-2026-31812,
  CVE-2026-41676, CVE-2026-41678, CVE-2026-41681, CVE-2026-41898, CVE-2026-42327, CVE-2026-46428, GHSA-36hh-v3qg-5jq4,
  GHSA-394x-vwmw-crm3, GHSA-4w2j-m93h-cj5j, GHSA-5j98-2g5x-46v6, GHSA-82j2-j2ch-gfr8, GHSA-8qv2-5vq6-g2g7,
  GHSA-9f94-5g5w-gf6r, GHSA-9g55-pg62-m8hh, GHSA-wgrg-5h56-jg27. 14 are in ruff, gh, urllib3 and code bundled with pip:
  CVE-2025-47273, CVE-2026-97044, CVE-2026-97048, CVE-2026-97049, CVE-2026-97050, CVE-2026-97053, CVE-2026-97687,
  CVE-2026-97689, CVE-2026-114613, CVE-2026-115905, CVE-2026-115907, CVE-2026-115908, CVE-2026-115909,
  GHSA-6v7p-g79w-8964.
