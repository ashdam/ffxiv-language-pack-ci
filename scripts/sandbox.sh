#!/usr/bin/env bash
set -euo pipefail

image=mcr.microsoft.com/dotnet/runtime:10.0-noble@sha256:521b9fe16b7ddb58d74c6b8c2a9a5cce1c1b75cfa9a76a51086a88362a10f4d8
docker pull "$image" >/dev/null
# Texture packs exceed available RAM. Bound disk use without exposing a host directory.
scratch="$RUNNER_TEMP/scratch"
mkdir "$scratch"
truncate -s 26G "$RUNNER_TEMP/scratch.img"
mkfs.ext4 -q -F "$RUNNER_TEMP/scratch.img"
sudo mount -o loop,nodev,nosuid,noexec "$RUNNER_TEMP/scratch.img" "$scratch"
trap 'sudo umount "$scratch"' EXIT
sudo chown 1654:1654 "$scratch"

isolate() {
  docker run --rm --pull never --network none --read-only --user 1654:1654 \
    --cap-drop ALL --security-opt no-new-privileges --pids-limit 256 \
    --memory 10g --memory-swap 10g --cpus 4 --ulimit nofile=4096:4096 \
    --log-driver none --tmpfs /tmp:rw,noexec,nosuid,nodev,size=256m \
    -v "$scratch:/work:rw" -w /work -e HOME=/tmp -e DOTNET_EnableDiagnostics=0 \
    -e FF14_TOOLS_CONFIG=/tools/tools.ini \
    -v "$PWD/bin:/tools:ro" -v "$PWD/source:/work/source:ro" \
    -v "$PWD/sheets:/work/sheets:ro" -v "$PWD/pack:/work/pack:ro" \
    "$image" "$@"
}

if [[ "$1" == test ]]; then
  isolate bash -ec '
    [[ $UID == 1654 && ! -S /var/run/docker.sock && ! -v CANARY && ! -v GITHUB_TOKEN ]]
    [[ ! -e /work/source/.git && ! -e /github/workspace ]]
    for dir in / /tools /work/source /work/sheets /work/pack; do
      if touch "$dir/test" 2>/dev/null; then exit 1; fi
    done
    [[ $(ls /sys/class/net) == lo ]]
    ! (echo > /dev/tcp/1.1.1.1/443) 2>/dev/null
    touch /work/test
    dotnet --list-runtimes | grep -q Microsoft.NETCore.App
  '
  exit
fi

[[ "$1" =~ ^(it|pl|es-es|pt-br)$ ]]
cat > bin/tools.ini <<EOF
[common]
source = /work/source
game = /work/sheets
sheets = /work/sheets
[target.$1]
dir = /work/pack
out = /work/build/pack
[CorpusExtractor]
excluded = /work/source/config/excluded-rows.json
[PackBuilder]
inventory = /tools/LocalizationKit/LocalizationKit.dll
EOF
chmod 644 bin/tools.ini
rules=$(paste -sd, .ci/config/pack.txt)
if [[ "$GITHUB_EVENT_NAME" == workflow_dispatch && -n "${REQUESTED_RULES//[[:space:]]/}" ]]; then
  rules=$REQUESTED_RULES
fi
[[ ${#rules} -le 4096 && "$rules" =~ ^[a-zA-Z0-9,*\ -]+$ ]]
# Only the fixed JSON stream leaves the container. Discard console output, including exceptions.
set +e
isolate bash -c '
  dotnet /tools/CorpusValidator/CorpusValidator.dll --lp /work/pack --rules "$2" --json /work/report.json >/dev/null 2>&1
  rc=$?
  cat /work/report.json || exit 40
  ((rc == 0)) || exit 40
  [[ "$3" == workflow_dispatch ]] && exit 0
  dotnet /tools/PackBuilder/PackBuilder.dll --language "$1" >/dev/null 2>&1 || exit 41
  dotnet /tools/PackBuilder/PackBuilder.dll --language "$1" --verify-pack-layouts "/work/build/ffxiv-language-pack-$1.zip" >/dev/null 2>&1 || exit 42
' validate "$1" "$rules" "$GITHUB_EVENT_NAME" 2>/dev/null | head -c 67108865 > "$RUNNER_TEMP/raw.json"
rc=$?
set -e
python3 .ci/scripts/report.py "$RUNNER_TEMP/raw.json" "$rc" "$1"
