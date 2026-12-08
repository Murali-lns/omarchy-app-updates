#!/bin/sh
# sudo -A runs this once at the start of a background update. stdout is sudo's
# private pipe; the password is never logged or saved. An unanswered dialog
# (hidden behind a fullscreen game, say) must end the job instead of blocking
# it forever: on timeout Zenity prints nothing and sudo stops with
# "no password was provided" without counting a failed attempt. Its graphics
# warnings on stderr would otherwise land in the update log.
exec /usr/bin/zenity --password --timeout=120 --title='Omarchy App Updates' --text='Enter your password to install updates (closes in 2 minutes)' 2>/dev/null
