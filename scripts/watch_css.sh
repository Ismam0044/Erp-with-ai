#!/bin/sh
# Rebuild static/css/app.css whenever a template, Python file or the Tailwind
# source changes. Polls file timestamps once a second instead of relying on
# filesystem events, which don't reach a container from a Windows/macOS
# bind mount (so `tailwindcss --watch` never fires there).
set -u
STAMP=/tmp/tailwind.stamp
build() {
    touch "$STAMP"
    tailwindcss -i assets/tailwind.css -o static/css/app.css 2>&1 | grep -v '^$' | sed "s/^/[css $(date +%T)] /"
}
build
while true; do
    sleep 1
    changed=$(find . \( -path ./venv -o -path ./.git -o -path ./static/css -o -path ./staticfiles -o -path ./media \) -prune \
        -o \( -name '*.html' -o -name '*.css' -o -name '*.py' -o -name '*.js' \) -newer "$STAMP" -print 2>/dev/null | head -n 1)
    [ -n "$changed" ] && build
done
