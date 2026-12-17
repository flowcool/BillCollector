#!/usr/bin/env bash
# Run only against the published example with fresh synthetic state.
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
scratch=$(mktemp -d -t bc-compose.XXXXXXXX)
project="bc-compose-${scratch##*.}"
project=${project,,}
export BC_NETWORK="$project" APP_UID=1003 APP_GID=1000 TZ=UTC
export BW_API_URL=http://bitwarden-cli:8087 BW_API_HOST=127.0.0.1:8087
export BC_UI_PASSWORD=synthetic-compose-password

cd "$scratch"
chmod 755 .
mkdir -p config docker state/{db,data,profiles,downloads,recipes,home}
cp "$repo/doc/examples/daemon.compose.yml" compose.yml
cp "$repo/docker/chromium-seccomp.json" docker/
printf '[Playwright]\n' > config/bc_default.ini
cp config/bc_default.ini config/bc_test.ini
sudo chown 1003:1000 state/{db,data,profiles,downloads,recipes,home}
chmod 644 config/*.ini

cat > compose.test.yml <<'YAML'
services:
  proxy:
    image: caddy@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
    networks:
      private:
        aliases: [bitwarden-cli]
    tmpfs: [/data, /config]
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
YAML

# The bcrypt hash is for the public fixture password "compose-smoke".
cat > Caddyfile <<'CADDY'
{
    auto_https disable_redirects
}
https://proxy {
    tls internal
    basic_auth {
        smoke $2b$12$HwblTB6qHOn3iMxx6Jik.Oh6/muShckAWB8/na0Bhd/6D/9cBhv4u
    }
    handle_path /browser/* {
        reverse_proxy billcollector:6080
    }
    handle {
        reverse_proxy billcollector:8000
    }
}
http://:8087 {
    @status {
        path /status
        header Host 127.0.0.1:8087
    }
    respond @status "synthetic vault status" 200
    respond 403
}
CADDY

compose=(docker compose --project-name "$project" -f compose.yml -f compose.test.yml)
cleanup() {
    local status=$?
    if (( status != 0 )); then
        "${compose[@]}" logs --tail 60 >&2
    fi
    "${compose[@]}" down && docker network rm "$BC_NETWORK" || status=1
    printf 'Synthetic state retained at %s\n' "$scratch"
    exit "$status"
}

docker network create --internal "$BC_NETWORK"
trap cleanup EXIT
"${compose[@]}" up -d --wait --wait-timeout 90
docker image inspect "$("${compose[@]}" config --images billcollector)" \
    --format 'Image {{.Os}}/{{.Architecture}} revision {{index .Config.Labels "org.opencontainers.image.revision"}}'
first=$("${compose[@]}" ps -q billcollector)
"${compose[@]}" exec -T billcollector python3 - < "$repo/tests/check_daemon_compose.py"

export BC_UI_PASSWORD=
"${compose[@]}" up -d --no-deps --force-recreate --wait --wait-timeout 90 billcollector
test "$first" != "$("${compose[@]}" ps -q billcollector)"
"${compose[@]}" exec -T billcollector python3 - recreated \
    < "$repo/tests/check_daemon_compose.py"
