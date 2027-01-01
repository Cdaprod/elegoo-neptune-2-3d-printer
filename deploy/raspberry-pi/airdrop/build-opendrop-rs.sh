#!/bin/sh
# Build and test the pinned upstream in an unprivileged Linux ARM64 container.
set -eu
test "$#" -eq 1 || { echo "usage: $0 OUTPUT_DIRECTORY" >&2; exit 2; }
mkdir -p "$1"
out=$(cd "$1" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT HUP INT TERM
revision=dccc798e244363eb92d35e3c52e9a913188dda91
image=rust@sha256:ee8a3230f0354f37138a93947f3e75893448215e160623e125340aa2da114b1d
git clone --no-checkout https://github.com/ayourtch-llm/opendrop-rs.git "$work/source"
git -C "$work/source" checkout --detach "$revision"
docker run --rm --platform linux/arm64 --cap-drop ALL --security-opt no-new-privileges \
  --mount "type=bind,source=$work/source,target=/src,readonly" \
  --mount "type=bind,source=$out,target=/out" "$image" sh -c '
    set -eu
    cp -R /src /tmp/source
    cd /tmp/source
    rustc --version
    cargo build --locked --release
    cargo test --locked --workspace
    cp target/release/filin target/release/luftlift /out/
    sha256sum /out/filin /out/luftlift
  '
