# Supervisor for Lerd

A macOS dashboard page for creating ngrok and custom tunnels, configuring Supervisor programs, following stdout and stderr, and managing the existing Homebrew service.

![Supervisor dashboard with example programs](docs/tunnels.png)

## Install from a folder

Run this from the parent of the extracted `supervisor` directory on a Mac with Lerd 2.0+ and Homebrew Supervisor installed.

```sh
lerd plugin install ./supervisor
lerd plugin list
```

Refresh the dashboard and open **Supervisor**. Lerd copies the plugin into its own directory. Editing this source folder will not change an installed copy. See [the dashboard guide](DOCS.md) for configuration, per-program updates and service controls.

## Verify

The integration tests start a temporary Supervisor instance on an isolated Unix socket. Its programs run `/bin/sleep`. The tests simulate macOS launch job changes and never address the live Supervisor socket.

```sh
"$(brew --prefix supervisor)/libexec/bin/python" -IB tests/test_manager.py
node --check ui/app.js
node --check ui/editor.js
node --check ui/logs.js
```

`bin/bridge` selects the Homebrew installation. `bin/manager.py` uses the bundled Supervisor parser and XML-RPC client. `bin/config_form.py` maps editable fields to INI options. `ui/lerd.js` is the dashboard bridge supplied by Lerd. Both API endpoints require loopback access.
