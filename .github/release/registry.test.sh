#!/usr/bin/env bash
# Exercise the real publication script with no registry or GitHub credentials.
set -euo pipefail
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export GITHUB_EVENT_NAME=push GITHUB_REPOSITORY=stqpro/mroyabot GITHUB_SHA=test
export GHCR_PUBLISH_TOKEN=owner GITHUB_ACTOR=test GH_TOKEN=test GITHUB_STEP_SUMMARY="$tmp/summary"
export GITHUB_REF_NAME=feature/modernize-bot APP_VERSION=4.1.0-dev.7
export GITHUB_REF=refs/heads/$GITHUB_REF_NAME
export pushes="$tmp/pushes" visibility=private

gh() {
  case "$2" in
    user) [[ "$GH_TOKEN" == owner ]] && echo stqpro ;;
    */git/ref/*|*/commits/*) echo "$GITHUB_SHA" ;;
    */releases/tags/*) echo "v$APP_VERSION" ;;
    */packages/container/*)
      if [[ "$visibility" == missing && ! -s "$pushes" ]]; then
        echo '{"status":"404"}'
        return 1
      fi
      echo "{\"name\":\"mroyabot-private\",\"visibility\":\"${visibility/missing/private}\"}" ;;
    *) return 1 ;;
  esac
}
docker() {
  case "$1" in
    login|build) cat >/dev/null ;;
    push) echo "${2##*:}" >> "$pushes" ;;
    image) jq -n '[{Config:{Labels:{"org.opencontainers.image.revision":env.GITHUB_SHA,
      "org.opencontainers.image.version":env.APP_VERSION}}}]' ;;
    tag|pull) ;;
    *) return 1 ;;
  esac
}
curl() { echo "${anonymous_status:-403}"; }
export -f gh docker curl

registry=.github/release/registry.sh
for visibility in public internal unknown; do
  if bash "$registry" version >/dev/null; then exit 1; fi
  [[ ! -s "$pushes" ]]
done
if visibility=private anonymous_status=200 bash "$registry" version >/dev/null; then exit 1; fi
[[ ! -s "$pushes" ]]
GHCR_PUBLISH_TOKEN="" visibility=missing bash "$registry" version >/dev/null
[[ ! -s "$pushes" ]]
if GHCR_PUBLISH_TOKEN=wrong bash "$registry" version >/dev/null; then exit 1; fi
[[ ! -s "$pushes" ]]
visibility=missing bash "$registry" version >/dev/null
[[ $(paste -sd, "$pushes") == bootstrap,4.1.0-dev.7,dev ]]
: > "$pushes"
export GITHUB_REF_NAME=master GITHUB_REF=refs/heads/master APP_VERSION=4.1.0 visibility=private
if GITHUB_EVENT_NAME=pull_request bash "$registry" version; then exit 1; fi
if GHCR_PUBLISH_TOKEN="" visibility=missing bash "$registry" version >/dev/null; then exit 1; fi
bash "$registry" version >/dev/null
[[ $(cat "$pushes") == 4.1.0 ]]
bash "$registry" latest >/dev/null
[[ $(paste -sd, "$pushes") == 4.1.0,latest ]]
