# Run ruff and the full pytest in the test container, or another command given as arguments.
# Needs Docker Desktop and the compose database: docker compose up -d --wait db
# The repo is mounted read-only unless -Writable is given (for runs that write docs/results).
param([switch]$Writable, [Parameter(ValueFromRemainingArguments)][string[]]$Command)
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path "$PSScriptRoot\..\..").Path
$image = "plantmon-test:py3.15.0"
docker build -q -t $image $PSScriptRoot | Out-Null
if ($LASTEXITCODE) { exit $LASTEXITCODE }
$mode = if ($Writable) { "rw" } else { "ro" }
$inner = if ($Command) { $Command -join " " } else {
    "ruff check --no-cache . && python -m pytest -p no:cacheprovider -q -rs"
}
# Sharing the db container's network lets the fixed DSN (127.0.0.1:5433) reach it via forward.py.
docker run --rm --network container:plantmon-db-1 -v "${repo}:/repo:$mode" $image `
    sh -c "python /opt/forward.py & sleep 1; $inner"
exit $LASTEXITCODE
