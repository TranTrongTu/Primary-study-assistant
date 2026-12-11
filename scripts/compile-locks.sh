#!/usr/bin/env sh
# Regenerates requirements.lock and requirements-dev.lock from the *.txt inputs.
#
#   pip install uv==0.13.7   # same version as CI
#   sh scripts/compile-locks.sh
#
# --universal makes the result independent of the machine it runs on (markers
# instead of platform-specific pins), so Windows, macOS and Linux give the same
# files. Existing pins are kept unless an input changed; pass --upgrade to move
# everything to the newest versions.
#
# CI runs this script and fails if it changes either lock file, which catches a
# dependency added to requirements.txt without regenerating the lock.
set -eu

cd "$(dirname "$0")/.."

HINT="sh scripts/compile-locks.sh"

# orjson is left out on purpose. Four memory-safety advisories (PYSEC-2026-4403 to 4406,
# published 2026-12-08/10, no fixed release) apply to it. The app never imports it: it
# is only pulled in by langsmith, which langchain-core installs, and langsmith works
# without it (the whole test suite passes with orjson removed). Because it is not in the
# locks, they must be installed with `pip install --no-deps` (see the Dockerfile and CI);
# otherwise pip would add it back as langsmith's dependency.
# When orjson has a fixed release, delete this variable and its two uses, and install
# without --no-deps again.
SKIP="--no-emit-package orjson"

uv pip compile requirements.txt \
    --universal --python-version 3.14 \
    --custom-compile-command "$HINT" \
    $SKIP \
    --output-file requirements.lock "$@"

# Dev tools are resolved against the runtime pins, so installing them can never
# move a runtime dependency to a different version.
uv pip compile requirements-dev.txt \
    --universal --python-version 3.14 \
    --constraints requirements.lock \
    --custom-compile-command "$HINT" \
    $SKIP \
    --output-file requirements-dev.lock "$@"
