#!/bin/sh
# Fases del sandbox. install: dependencias (salida solo a registros de paquetes).
# agent: senior-cleanup --headless (salida solo a keyproxy) y volcado a /out.
set -u
cd /work

case "${1:-}" in
install)
    exclude="$(git rev-parse --git-path info/exclude)"
    mkdir -p "$(dirname "$exclude")"
    printf '.deps/\nnode_modules/\n' >> "$exclude"  # que el árbol siga limpio para plan.py check
    found=0
    for req in requirements*.txt; do
        [ -f "$req" ] || continue
        found=1
        pip install --no-cache-dir --disable-pip-version-check --target /work/.deps/py -r "$req"
    done
    if [ "$found" = 0 ] && [ -f pyproject.toml ]; then
        pip install --no-cache-dir --disable-pip-version-check --target /work/.deps/py /work
    fi
    if [ -f package-lock.json ]; then
        npm ci --no-audit --no-fund
    elif [ -f package.json ]; then
        npm install --no-audit --no-fund
    fi
    exit 0  # un fallo aquí lo detecta la línea base de tests, no esta fase
    ;;
agent)
    base="$(git rev-parse HEAD)" || exit 2
    mkdir -p /out/patches /out/proposals
    export PYTHONPATH=/work/.deps/py
    export PATH="/work/.deps/py/bin:/work/node_modules/.bin:$PATH"
    # --max-turns no sale en `claude --help` de la 2.1.332, pero lo acepta (un flag desconocido aborta).
    # El tope de gasto real lo pone keyproxy.
    claude -p "/senior-cleanup /input/report.json --headless" \
        --output-format json \
        --model claude-sonnet-5-5 \
        --max-turns 300 \
        --dangerously-skip-permissions \
        > /out/claude.json
    rc=$?
    git format-patch "$base..HEAD" -o /out/patches > /dev/null
    state="$(git rev-parse --absolute-git-dir)/senior-cleanup"
    for f in plan.json progress.json; do
        [ -f "$state/$f" ] && cp "$state/$f" /out/
    done
    exit "$rc"
    ;;
*)
    echo "uso: entrypoint.sh install|agent" >&2
    exit 2
    ;;
esac
