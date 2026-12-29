#!/bin/zsh
# Double-click to update and open the app. It stops by itself when its page in the browser is closed.
cd "${0:A:h}"  # the folder of this file, also when opened through the icon on the Desktop

git pull --ff-only || echo "Could not update, so the version already on this Mac opens."
[ -d .venv ] || python3 -m venv .venv
.venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements.txt || echo "Could not check the Python packages."

.venv/bin/python -W ignore -m src.app
