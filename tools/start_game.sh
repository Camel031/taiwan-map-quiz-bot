#!/usr/bin/env bash
# Starts the Discord bot and opens the game page in the default Windows browser.
# The Windows desktop shortcut runs this; closing its window stops the bot.
cd "$(dirname "$0")/.." || exit 1

URL="http://127.0.0.1:8766/"
CMD_EXE="/mnt/c/Windows/System32/cmd.exe"

is_up() {
    curl -s -o /dev/null --max-time 1 "$URL"
}

open_page() {
    # cmd.exe warns about UNC paths when started from a Linux directory.
    (cd /mnt/c && "$CMD_EXE" /c start "$URL" >/dev/null 2>&1)
}

if is_up; then
    echo "The game server is already running; opening the page."
    open_page
    sleep 2
    exit 0
fi

(
    for _ in $(seq 1 120); do
        if is_up; then
            open_page
            exit 0
        fi
        sleep 0.5
    done
    echo "The game page did not come up within 60 seconds." >&2
) &
waiter=$!

.venv/bin/python bot.py
status=$?
kill "$waiter" 2>/dev/null

echo
echo "The bot stopped (exit code $status)."
read -r -p "Press Enter to close this window." _
exit "$status"
