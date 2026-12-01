#!/bin/sh
# The scoped sudo shim asks for this even when Omarchy's logger supplies a PTY.
# stdout is a private pipe back to sudo; never log or save the response.
# The update waits on this dialog with no other way out, so an unanswered one
# (hidden behind a fullscreen game, say) must end the job instead of blocking
# it forever. On timeout Zenity prints nothing, and sudo then stops with
# "no password was provided" without counting a failed attempt.
exec /usr/bin/zenity --password --timeout=120 --title='Omarchy App Updates' --text='Authenticate to update Omarchy system packages (closes in 2 minutes)'
