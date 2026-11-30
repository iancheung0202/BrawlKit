#!/usr/bin/env bash
# Runs on the VPS (called by the GitHub deploy job, or by hand):
# rebuild and restart the containers, check they stay up, go back to the last good commit if not.
set -euo pipefail
cd "$(dirname "$0")/.."

up() { docker compose up -d --build --force-recreate; }

ok() {
  sleep 20
  for _ in $(seq 24); do
    bad=0 waiting=0
    for id in $(docker compose ps -aq); do
      state=$(docker inspect --format '{{.State.Running}} {{.RestartCount}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$id")
      case "$state" in
        "true 0 none" | "true 0 healthy") ;;
        "true 0 starting") waiting=1 ;;
        *) bad=1 ;;
      esac
    done
    [ "$bad" = 1 ] && return 1
    [ "$waiting" = 0 ] && return 0
    sleep 5
  done
  return 1
}

good=.git/last-good-deploy
up
if ok; then
  git rev-parse HEAD >"$good"
  echo "deployed $(git rev-parse --short HEAD)"
  docker image prune -f >/dev/null
  exit 0
fi

echo "containers did not stay up"
docker compose logs --tail=50 || true
if [ -f "$good" ] && [ "$(cat "$good")" != "$(git rev-parse HEAD)" ]; then
  echo "going back to $(cat "$good")"
  git reset --keep "$(cat "$good")"
  up
fi
exit 1
