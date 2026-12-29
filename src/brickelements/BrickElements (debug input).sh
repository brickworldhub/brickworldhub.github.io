#!/bin/bash
# Same as BrickElements.sh, but shows and logs the number of every button you press.
# Use it once if a button does nothing, then edit brickelements/controls.json.
exec "$(dirname "$(readlink -f "$0")")/BrickElements.sh" --debug-input
