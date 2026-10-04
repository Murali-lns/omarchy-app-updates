#!/bin/sh
# The scoped sudo shim asks for this even when Omarchy's logger supplies a PTY.
# stdout is a private pipe back to sudo; never log or save the response.
exec /usr/bin/zenity --password --title='Omarchy App Updates' --text='Authenticate to update Omarchy system packages'
