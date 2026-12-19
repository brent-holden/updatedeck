#!/bin/sh
# Launcher installed as /app/bin/updatedeck inside the Flatpak.
export PYTHONPATH=/app/share/updatedeck${PYTHONPATH:+:$PYTHONPATH}
exec python3 -m updatedeck "$@"