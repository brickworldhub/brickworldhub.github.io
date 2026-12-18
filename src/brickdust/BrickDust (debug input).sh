#!/bin/bash
# Same as BrickDust.sh, but shows and logs the number of every button you press.
# Use it once if a button does nothing, then edit brickdust/controls.json.
exec "$(dirname "$(readlink -f "$0")")/BrickDust.sh" --debug-input
