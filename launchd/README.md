# Always-on (macOS launchd)

Run the door camera as a LaunchAgent so it starts at login and restarts on crash.

## Install

```bash
cp launchd/com.agc.doorcamera.plist ~/Library/LaunchAgents/
launchctl unload ~/Library/LaunchAgents/com.agc.doorcamera.plist 2>/dev/null
launchctl load   ~/Library/LaunchAgents/com.agc.doorcamera.plist
```

## Status / logs

```bash
launchctl list | grep com.agc.doorcamera
tail -f launchd.out.log
tail -f launchd.err.log
```

## Stop

```bash
launchctl unload ~/Library/LaunchAgents/com.agc.doorcamera.plist
```

## Notes

- This is a *LaunchAgent* (per-user). It only runs while you're logged in. For
  always-on use without an interactive login session, switch to a
  `LaunchDaemon` under `/Library/LaunchDaemons/` (requires `sudo`) and adjust
  paths to point outside `~`.
- macOS will ask for camera permission the first time the agent runs. If the
  prompt dismisses without grant, the recognizer will fail; open
  *System Settings → Privacy & Security → Camera* and enable Python.
- For a Linux Pi or mini-PC, use the systemd unit instead — see the main
  README for the template.
