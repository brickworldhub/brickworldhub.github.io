#!/bin/bash
# Same as BrickDAW.sh, but shows and logs the number of every button you press.
# Use it once if a button does nothing, then edit brickdaw/controls.json.
exec "$(dirname "$(readlink -f "$0")")/BrickDAW.sh" --debug-input
