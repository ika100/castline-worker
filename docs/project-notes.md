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

What a `/platform:update` of the Dockerfile must keep:

- the `claude-cli` stage and its two `COPY --from=claude-cli` lines, the `git ca-certificates` install, the
  `sdlc-foundry.version` copy and the `install-sdlc-foundry.sh` run;
- `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` in `ENV`;
- `USER 10001:10001` as the last `USER` of the final stage, port 8080 and the `HEALTHCHECK`;
- no `ENV` of a token, secret, password or kubeconfig, and no mention of the service-account path (credentials come only
  from the environment at run time).

`tests/unit/test_image.py` and `tests/acceptance/test_ac_001_6_isolation.py` fail when one of these is lost.
