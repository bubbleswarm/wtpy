#!/usr/bin/env sh
# Run the offline integration suite with the repository interpreter.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
repo=$(CDPATH= cd -- "$here/../.." && pwd)
cd "$repo"

if [ -n "${PYTHON:-}" ]; then
    py=$PYTHON
elif [ -x "$repo/.venv/Scripts/python.exe" ]; then
    py="$repo/.venv/Scripts/python.exe"
elif [ -x "$repo/.venv/bin/python" ]; then
    py="$repo/.venv/bin/python"
else
    py=python3
fi

echo "interpreter: $py"
exec "$py" -m pytest tests/integration -q -m "${MARKERS:-abi or libs or provenance or offline}" "$@"
