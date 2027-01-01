# Source from the installer or the standalone checker. Do not modify shell profiles.
for prefix in /opt/homebrew /usr/local; do
    for directory in "$prefix/bin" "$prefix/opt/node@22/bin" "$prefix/opt/python@3.12/libexec/bin"; do
        if [[ -d "$directory" ]]; then
            PATH="$PATH:$directory"
        fi
    done
done
export PATH
if [[ -z "${LGMS_PYTHON:-}" ]]; then
    for candidate in python3.12 python3.11 python3; do
        if command -v "$candidate" >/dev/null && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
            LGMS_PYTHON="$(command -v "$candidate")"
            break
        fi
    done
fi
if [[ -z "${LGMS_PYTHON:-}" ]]; then
    echo 'Python 3.11+ required. With Homebrew run brew install python@3.12' >&2
    exit 1
fi
if ! node -e 'const [a,b] = process.versions.node.split(".").map(Number); process.exit(a>22 || (a===22 && b>=13) ? 0 : 1)' >/dev/null 2>&1; then
    for prefix in /opt/homebrew /usr/local; do
        if [[ -x "$prefix/opt/node@22/bin/node" ]]; then
            export PATH="$prefix/opt/node@22/bin:$PATH"
            break
        fi
    done
fi
