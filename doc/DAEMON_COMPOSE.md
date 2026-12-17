# Deploy the daemon with Compose

Use the [Compose example](examples/daemon.compose.yml) on Linux amd64.
It runs the fork's Playwright daemon. The legacy cron batch launcher has its
own [installation path](../README.md#legacy-batch-mode-deprecated).

The fork's [assurance workflow](../.github/workflows/assurance.yml) publishes
qualified images to `ghcr.io/flowcool/billcollector-playwright`. A push to
`playwright-next`, a tag push, or a publication dispatch on the default branch
can publish. Only the current default-branch tip can move `:latest`. The
example uses an immutable digest from the public package. Anonymous pulls work.

## Prepare the deployment

From a clean checkout of this fork's `playwright-next` branch, copy the files
to a new deployment directory.

```bash
repo="$PWD"
mkdir -p ~/billcollector-daemon
cd ~/billcollector-daemon
mkdir -p config docker state/{db,data,profiles,downloads,recipes,home}
cp "$repo/doc/examples/daemon.compose.yml" compose.yml
cp "$repo/docker/chromium-seccomp.json" docker/
printf '[Playwright]\n' > config/bc_default.ini
cp config/bc_default.ini config/bc_test.ini
sudo chown 1000:1000 state/{db,data,profiles,downloads,recipes,home}
sudo chmod 700 state/{db,data,profiles,downloads,recipes,home}
```

This starts with zero tasks. To import tasks, populate the `[Playwright]`
sections of the two INIs before starting. The daemon imports each service and
user pair as a disabled task. Enable only the tasks you want to schedule.

The published image defaults to UID/GID `1000:1000`. Set `APP_UID` and
`APP_GID` in the Compose `.env` to use another non-root identity. Give that
identity access to each state directory and read access to both INIs. The smoke
test covers UID/GID `1003:1000`. The image's code and browser binaries must stay
readable and executable. Mount only the profile subdirectory under
`/apps/browser` so the image still supplies Chromium.

| Directory | Contents |
| --- | --- |
| `state/db` | SQLite tasks, settings, password hash and session signing key |
| `state/data` | Logs, display locks and run artifacts |
| `state/profiles` | Browser profiles |
| `state/downloads` | Downloads and their delivery journal |
| `state/recipes` | User recipe edits and overrides |
| `state/home` | Writable home and user caches |

The UI stores its authentication settings in SQLite. The example uses an empty
writable recipe overlay at `/apps/recipes`. The validator reads the packaged
schema from `/apps/recipes_playwright`. The editor saves to the overlay.
If you mount a reviewed recipe catalog over `/apps/recipes_playwright` instead,
follow the [schema promotion procedure](INFRA_RUNTIME_CONTRACT.md#recipe-schema-promotion).

## Connect the proxy and vault

Set `BC_NETWORK` in the Compose `.env` to an existing private Docker network.
The example defaults to `billcollector-private`. Connect your HTTPS reverse proxy
and existing `bw serve` sidecar to that network. Restrict network membership to
trusted services. The example publishes no ports on the host.

Set `BW_API_URL` to the sidecar's private HTTP URL. The example uses
`http://bitwarden-cli:8087`. Set `BW_API_HOST` to the authority the sidecar
accepts. The example sends `127.0.0.1:8087` as the HTTP Host header. Keep the
sidecar unlocked and available before using vault-dependent tasks. Reuse its
vault and see the [transport guide](vault_transport.md).

Configure one authenticated HTTPS origin. Forward the UI to `billcollector:8000`.
Forward `/browser/` to `billcollector:6080` and strip `/browser` from the backend
path. Forward WebSocket upgrades on both routes. Apply the same proxy
authentication to both routes, including `/browser/websockify`. Keep raw VNC
private. See the [noVNC routing guide](novnc-reverse-proxy.md).

## Start and verify

```bash
docker compose pull
docker image inspect "$(docker compose config --images)" \
  --format '{{.Os}}/{{.Architecture}} {{index .Config.Labels "org.opencontainers.image.revision"}}'
docker compose up -d --wait
docker compose ps
```

The example reports `linux/amd64` and revision
`941a16ca68462fc6625c7206a7ebad9c52c045c3`. Compare both values after any pin change.
Open the UI through the proxy and set the BillCollector password. You can seed
it through `BC_UI_PASSWORD` on first start instead. Keep passwords outside
version control. Complete onboarding. In **Settings**, set **Display count**
and **Max concurrency** to `1`. Set a **VNC password**. With an empty VNC
password, websockify listens only on loopback inside the daemon container.
The proxy needs the private network listener that the password enables.
The port opens during a run. Open the live browser and enter the VNC password
in noVNC when prompted.

Use `docker compose up -d --force-recreate --wait` to recreate the daemon.
The bind mounts retain state. Before an upgrade, back up the mounted state and
retain the previous digest. Check [DB rollback compatibility](INFRA_RUNTIME_CONTRACT.md#database-and-task-configuration)
before running an older image on an upgraded DB.

To label a local fork build with its source and revision, pass
`--build-arg SOURCE=https://github.com/flowcool/BillCollector`,
`--build-arg REVISION="$(git rev-parse HEAD)"` and a `VERSION` build argument
to `docker build`.

## Synthetic integration check

From the repository root on Linux amd64 with Docker Compose and sudo, run
`bash tests/check_daemon_compose.sh`. The test starts the pinned image with UID
1003, GID 1000 and zero tasks. It checks recipe validation and saves in the
empty overlay. It verifies the Chromium sandbox and checks that settings, the
password hash and the recipe survive container recreation. It retains the
synthetic state directory and removes its containers and network.

- The vault transport checks the Host header against a mock `/status` endpoint.
  Real `bw serve`, runner preflight, exact item search and TOTP are outside
  this check.
- The display helper starts noVNC directly. The test writes settings through
  the database API. The task runner, scheduler, orchestrator and UI settings
  form need separate checks.
- A test Caddy proxy checks HTTPS authentication, the UI and the noVNC
  WebSocket route through the RFB greeting. Validate your own proxy in your
  deployment.
- Provider tasks, folder delivery, the journal and Paperless need their own
  proof. See the [runtime qualification contract](INFRA_RUNTIME_CONTRACT.md#qualification-and-declared-bypasses).
