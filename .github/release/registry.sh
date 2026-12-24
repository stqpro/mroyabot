#!/usr/bin/env bash
set -euo pipefail

image=ghcr.io/stqpro/mroyabot-private
package=users/stqpro/packages/container/mroyabot-private
repo=repos/stqpro/mroyabot

[[ "$GITHUB_REPOSITORY" == stqpro/mroyabot && "$GITHUB_EVENT_NAME" == push ]]
case "$GITHUB_REF:$1" in
  refs/heads/master:version|refs/heads/master:latest)
    [[ "$APP_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] ;;
  refs/heads/feature/modernize-bot:version)
    [[ "$APP_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+-dev\.[0-9]+$ ]] ;;
  *) exit 1 ;;
esac

head_sha=$(gh api "$repo/git/ref/heads/$GITHUB_REF_NAME" --jq .object.sha)
if [[ "$head_sha" != "$GITHUB_SHA" ]]; then
  echo "Skipping superseded build."
  exit 0
fi

# Do not grant the public repository (and potentially its forks) package access.
if [[ -z "${GHCR_PUBLISH_TOKEN:-}" ]]; then
  message="GHCR publication skipped. Add GHCR_PUBLISH_TOKEN and re-run this workflow."
  echo "$message" >> "$GITHUB_STEP_SUMMARY"
  if [[ "$GITHUB_REF" == refs/heads/master ]]; then
    echo "::error::$message"
    exit 1
  fi
  echo "::warning::$message"
  exit 0
fi
registry_user=$(GH_TOKEN="$GHCR_PUBLISH_TOKEN" gh api user --jq .login)
[[ "$registry_user" == stqpro ]] || { echo "::error::Expected a token from stqpro."; exit 1; }

DOCKER_CONFIG=$(mktemp -d)
export DOCKER_CONFIG
trap 'rm -rf "$DOCKER_CONFIG"' EXIT
printf '%s' "$GHCR_PUBLISH_TOKEN" |
  docker login ghcr.io -u "$registry_user" --password-stdin

# A 404 can also mean that an existing package is inaccessible.
# Only an empty image may be sent before we confirm private visibility.
for attempt in {1..10}; do
  if metadata=$(GH_TOKEN="$GHCR_PUBLISH_TOKEN" gh api "$package"); then
    break
  fi
  if [[ "$1" != version || $(jq -r '.status' <<< "$metadata") != 404 ]]; then
    echo "::error::Cannot verify GHCR access."
    exit 1
  fi
  if [[ "$attempt" == 1 ]]; then
    printf 'FROM scratch\nLABEL org.opencontainers.image.description="Empty registry initialization image"\n' |
      docker build -t "$image:bootstrap" -
    docker push "$image:bootstrap"
  fi
  sleep 3
done
visibility=$(jq -r 'select(.name == "mroyabot-private") | .visibility' <<< "$metadata")
if [[ "$visibility" != private ]]; then
  echo "::error::GHCR package must be private. Got ${visibility:-unknown}."
  exit 1
fi
# Independently check the registry without the runner's credentials.
status=$(curl -q -sS -o /dev/null -w '%{http_code}' --max-time 15 \
  "https://ghcr.io/token?service=ghcr.io&scope=repository:${image#ghcr.io/}:pull")
if [[ "$status" != 403 && "$status" != 401 ]]; then
  echo "::error::Cannot confirm anonymous pull is denied (HTTP $status)."
  exit 1
fi
echo "Verified private visibility for $image. Anonymous pull denied (HTTP $status)."

push_tag() {
  docker tag "$source_image" "$image:$1"
  docker push "$image:$1"
  echo "Published \`$image:$1\` (private)" >> "$GITHUB_STEP_SUMMARY"
}

if [[ "$1" == latest ]]; then
  release_sha=$(gh api "$repo/commits/v$APP_VERSION" --jq .sha)
  [[ "$release_sha" == "$GITHUB_SHA" ]]
  gh api "$repo/releases/tags/v$APP_VERSION" --jq .tag_name | grep -Fx "v$APP_VERSION"
  source_image="$image:$APP_VERSION"
  docker pull "$source_image"
  docker image inspect "$source_image" | jq -e '
    .[0].Config.Labels | .["org.opencontainers.image.revision"] == env.GITHUB_SHA
    and .["org.opencontainers.image.version"] == env.APP_VERSION'
  push_tag latest
else
  source_image="mroyabot:$APP_VERSION"
  push_tag "$APP_VERSION"
  if [[ "$GITHUB_REF" == refs/heads/feature/modernize-bot ]]; then
    push_tag dev
  fi
fi
