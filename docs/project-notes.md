# Project notes

## Deliberate deviation: the Dockerfile

The `Dockerfile` is a skeleton file, and this repository changes it on purpose (spec 001, task t3). The worker is one
slot of a pinned sdlc-foundry release, so the runtime image carries more than the Python service:

- `git`, `ca-certificates`, Node (copied from the `node:22-bookworm-slim` stage) and the Claude Code CLI at the version
  of the `CLAUDE_CODE_VERSION` build argument;
- the sdlc-foundry plugins and `cplat`, installed by `docker/install-sdlc-foundry.sh` from the one tag in
  `sdlc-foundry.version` (also copied to `/app/sdlc-foundry.version`, which the checks report reads); the script fails
  the build on any other version;
- `ENV CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`.
- devbox and single-user Nix (stage `nix`, owner's decision 2026-12-28): sdlc-foundry's `cplat quiet` runs `devbox run
  <script>`. The stage installs the pinned, checksummed devbox and Nix and runs devbox in `docker/devbox-seed/` (the
  platform's service-python packages with their lock). The store goes to `/opt/nix-seed` (about 3.4 GB, a third of it
  nixpkgs sources that devbox evaluates on every fresh clone), the Nix fetch cache and nix.conf to `/opt/nix-home-seed`.
  devbox writes to the Nix store on every run and the root file system is read-only, so **the pod needs a writable
  volume at `/nix`** (an emptyDir in castline-gitops, sizeLimit about 6Gi). The worker empties it and copies the
  seed into it at every container start, so that no unit runs what an earlier one left there (`castline_worker.nix_seed`) and gives each build home the fetch cache. Without the volume it logs
  `nix_not_writable` and `devbox run` fails. devbox asks `cache.nixos.org` about every package on every run, so the
  worker allowlist needs it. A line repo whose devbox.lock differs from the seed's downloads the difference from there
  and from GitHub.
  A new devbox version also needs `DEVBOX_COMMIT` and `DEVBOX_TREE` (the release tag's commit and its tree):
  `docker/pin-devbox-ref.sh` puts them into Nix's fetch cache, because the tag lookup goes through GitHub's anonymous
  API and shared CI runners are over its limit. A new Nix version may change that cache's format; to check, build with
  `--add-host api.github.com:127.0.0.1`.

What a `/platform:update` of the Dockerfile must keep:

- the `nix` stage and its `COPY --from=nix` lines, the `/nix` mount point;
- the `claude-cli` stage and its two `COPY --from=claude-cli` lines, the `git ca-certificates` install, the
  `sdlc-foundry.version` copy and the `install-sdlc-foundry.sh` run;
- `DEVBOX_USE_VERSION` in the `nix` stage and the final stage (devbox otherwise updates itself), and the step that takes
  nixpkgs' example keys out of the store (the release scan blocks private keys);
- `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` in `ENV`;
- `USER 10001:10001` as the last `USER` of the final stage, port 8080 and the `HEALTHCHECK`;
- no `ENV` of a token, secret, password or kubeconfig, and no mention of the service-account path (credentials come only
  from the environment at run time).

`tests/unit/test_image.py` and `tests/acceptance/test_ac_001_6_isolation.py` fail when one of these is lost.
