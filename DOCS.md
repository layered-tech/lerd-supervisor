# Supervisor

Open **Supervisor** in the Lerd dashboard sidebar on this Mac. This page connects to the existing Homebrew Supervisor service through its local Unix socket. No site selection is needed.

## Create a tunnel

1. While Supervisor is online, choose **New tunnel** and give the program a unique name. For example, `api-tunnel` creates `api-tunnel.ini` in the displayed configuration folder.
2. Choose ngrok HTTP, TCP or TLS and enter a local address or port. For a local HTTPS site, enter its full upstream URL. Set a public URL if your ngrok account uses a reserved address. Leave the auth token blank to use ngrok's local credentials. A token entered here is stored in the INI file.
3. For a script or another provider, choose **Custom command** and supply a foreground command with arguments. Use an explicit interpreter for shell scripts.
4. Review the settings and choose **Create tunnel**. This writes a private file without launching a process. **Apply** loads it into Supervisor. With the default **Autostart** setting off, choose **Start** when you want the tunnel to connect.

The plugin checks for existing filenames, program names and loaded processes. It cannot verify the remote endpoint or your provider credentials until the program runs.

## Configure a program

- **Tunnel** covers the command or ngrok settings, upstream, public URL, HTTP host header, inspection, traffic policy, token and working directory. Commands with unsupported flags open as custom commands.
- **Start & stop** controls autostart, restart policy, startup time, retries, priority, exit codes, shutdown signal, timeout and group behavior.
- **Logging** covers ngrok logging, redirection, output and error files, rotation, backups, capture buffers, events and syslog.
- **Advanced** includes the ngrok config, region, metadata, process user, permissions mask, environment variables and Supervisor URL.
- **Raw INI** shows the complete draft. Use it for multi-line values and options without a field. Switching tabs keeps the draft. Form edits preserve unrelated lines and comments. Editing ngrok arguments can change their quoting and order.

## View logs

Open **Logs** on a loaded tunnel, including a stopped one. **Output** shows stdout and **Errors** shows stderr. If errors redirect to output, look in **Output** for both. The viewer reads the active log files reported by Supervisor, so pending path changes take effect after applying the config.

**Follow** refreshes every three seconds and scrolls to the newest output. Turn it off to read older entries. Filter the last 100, 300 or 1,000 lines within the latest 64 KiB per stream. The viewer shows the current file only. Logs can contain credentials or request details.

New ngrok profiles send agent logs to stdout. For older profiles with empty logs, set **Logging → ngrok log destination** to `stdout`, save and apply. Supervisor's `AUTO` files can disappear after a service restart. Set absolute log paths if you want persistent files.

## Control a tunnel

- **Live updates** refreshes the page every ten seconds while it is visible. **Refresh** checks immediately. Filtering by state or searching for a program or filename does not change any processes.
- **Start**, **Stop** and **Restart** affect one loaded program after confirmation. Starting a tunnel can expose its configured destination. Stopping or restarting it closes active connections.
- **Running** means the local process is running. Supervisor does not check the remote connection. **Backoff** means Supervisor is retrying. **Fatal** means it gave up. Check the program logs when a tunnel will not stay up.
- **Autostart** controls what happens when Supervisor loads the program. **Auto-restart** controls recovery after a process exits. Both columns show the settings saved on disk. Stopping a process manually leaves those settings intact.

## Edit and apply

1. Choose **Edit**. The complete INI file can include credentials. Keep the editor and the review window private.
2. Edit the program settings, then select **Review changes** for a side-by-side comparison. Close the comparison to continue editing.
3. Select **Save config** and confirm. The plugin checks the program with Supervisor's parser, keeps one private backup, and replaces the file atomically. If another editor changed the file, copy your draft before closing and reopening it.
4. Choose **Apply** on the program row to load the saved settings. If the config changed, Supervisor removes and reloads that program. A running tunnel can disconnect. With autostart on, a stopped tunnel can start. With autostart off, an updated tunnel stays stopped.

Saving alone leaves the loaded process alone. **Restart** on a tunnel uses its currently loaded settings. A service restart reads all saved settings, including pending edits.

**Reread configs** asks Supervisor to check for changes across all files. It refreshes the pending badges without starting or stopping processes. Use it after external changes or a service restart. A change to comments alone may require no update.

To undo a save, choose **Edit → Load previous version**, review the result, then save and apply. Each save replaces the previous backup for that file. Backups stay in Lerd's private plugin data folder and can contain credentials.

## Service controls

**Service controls** appears when the plugin can identify the existing Homebrew user launch job. Starting or restarting the service loads **all** saved configs and may start previously stopped programs. Stopping or restarting it disconnects all running tunnels, including any programs outside this list.

Service start and stop load or unload the existing Homebrew job for the current login session. They leave its login settings intact. Service restart uses Supervisor's own restart request. Refresh after the service settles. If the socket is unavailable you can still edit supported files.

## Requirements and scope

- Lerd 2.0 or newer on macOS with Homebrew Supervisor installed under `/opt/homebrew` or `/usr/local`. The plugin uses Supervisor's bundled Python. It needs no separate Python packages.
- The Homebrew `etc/supervisord.conf` must set a local `unix:///` server URL under `[supervisorctl]` and include `supervisor.d/*.ini` under `[include]`. The standard absolute and relative paths work.
- Editable files are user-owned UTF-8 INI files up to 256 KiB with one ungrouped `[program:name]` and one process of that name. Keep an existing program's name unchanged. Use letters, digits, dots, dashes or underscores in names, starting with a letter or digit.
- Disabled files, scripts, the main daemon config and linked files are outside the editor. Unreadable and unsupported INI files appear below the list. The plugin does not create launch jobs or install a second daemon.
- The API is local only. Use the dashboard on the Mac running Lerd. If a request times out, refresh before retrying to check what Supervisor completed.
