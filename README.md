# Potassium Fix

**By xwejn**

> **This is not a crack.** It does not bypass licensing, accounts, HWID checks, tokens or authentication.
> You need a **valid, purchased Potassium** installation and a **working account**. This script only works
> around two infrastructure regressions that broke legitimate users.

---

## What it fixes

The Potassium 1.8.1 injected DLL (`bin\Potassium.dll`, built with ixwebsocket 11.4.6 + mbedTLS 3.6.2) pins a
single TLS CA in memory: the Google Trust Services intermediate **WE1**. Cloudflare now serves the auth host
(`auth-<hwid>.potassium.pro`) with a different chain (`leaf -> WE6 -> GTS Root R4`, cross-signed by
GlobalSign Root CA), so mbedTLS fails with `unknown_ca`. The DLL then aborts the handshake and Roblox shows
an "Authentication Error" message box and closes.

Additionally, the DLL connects to `ws://localhost:8224`, which on Windows resolves to `[::1]:8224` first,
while the Potassium UI listens only on `127.0.0.1:8224`.

The script does the following:

1. **IPv6 check** - probes IPv6 loopback (`::1`) and `localhost` resolution with a 3 second timeout.
   If missing it prints `ipv6 not detected` and enables IPv6 (`DisabledComponents` registry value,
   `::1` prefix precedence, `ms_tcpip6` adapter bindings). If not admin it opens an elevated helper
   window (UAC) that enables it and closes itself, then the normal window continues.
2. **Relay** - forwards `[::1]:8224 -> 127.0.0.1:8224` so the DLL reaches the UI.
3. **CA re-pin in memory** - holds the token message just long enough, finds the pinned **WE1** PEM
   (a 968-byte heap buffer inside the Roblox process) and overwrites it with the **GTS Root R4**
   self-signed PEM (765 bytes, from <https://pki.goog/repo/certs/gtsr4.pem>), then releases the token.
   The DLL re-parses the CA on the next auth connect and the TLS handshake succeeds.
4. **Diagnostics** - prints `attached ok` when the DLL confirms, or `auth error: <text>` (the actual
   message box text) / `roblox exited before authed` if it fails.
5. **`--vpnfix` mode (optional)** - only with the `--vpnfix` flag the script also fixes the
   "Couldn't reach the download server: error sending request for url (https://files.potassium.pro/resource)"
   error that happens on ISPs that block `*.potassium.pro` by SNI on port 443:
   - normal HTTPS to `files.potassium.pro` works: nothing is changed;
   - HTTPS fails on port 443 but works through one of Cloudflare's official alternate HTTPS ports
     (8443, 2053, 2083, 2087, 2096): it pins `files.potassium.pro -> 127.0.0.1` in `hosts` (inside a
     marked `# PotassiumFix begin` / `# PotassiumFix end` block) and adds a local
     `portproxy 127.0.0.1:443 -> <Cloudflare IP>:<alt port>`; TLS stays end-to-end (valid certificate,
     SNI untouched) and no VPN is needed for the download server;
   - DNS poisoned: pins `files.potassium.pro` to a working Cloudflare IPv4 in `hosts`.
   Only `files.potassium.pro` is pinned: `api.potassium.pro` and `auth-<hwid>.potassium.pro` do not work
   through Cloudflare's alternate ports (400/403 there), so they are left untouched; if your ISP also
   blocks them, a VPN is still needed for the login/auth part.
   `--vpnfix` tries to fix the blocked connection, but if it still does not work on your network
   (the ISP blocks the whole domain or Cloudflare blocks the alternate ports), **use a VPN**.
   Global IPv6 preference is not touched.

No files of Potassium are modified. The certificate patch is applied to the injected DLL's memory and is
per Roblox process (each new Roblox session is patched again while the script is running).

---

## Requirements

- Windows 10 / 11 (x64)
- **Python 3.12 from Microsoft Store**: <https://apps.microsoft.com/detail/9ncvdn91xzqp>
  (or `winget install 9NCVDN91XZQP`) - the script uses only the standard library
- A **legitimate, purchased Potassium** installation and account
- Administrator rights (memory patch, IPv6 changes)
- Same Potassium/DLL version that pins WE1 (1.8.1)

---

## Usage

```
python potassium_fix.py
```

1. Run the script - it requests administrator rights automatically (UAC). It reuses your saved
   `Potassium.exe` path (from a previous run or from the `--make` shortcut); if that file is missing or it
   is the first run, the file dialog asks you to pick your `Potassium.exe` again.
2. Open **Potassium** and **Roblox**, then click **Attach** in Potassium.
3. Keep the console window **open**. The fix only works while the script is running: if you close the
   console while injected, the relay stops, the client disconnects and the fix no longer works.
4. The console shows the steps:

```
Executing potassium
Keep this window open while injected; if you close it the fix stops working
relay up
client connected
token seen, patching
patched
attached ok
```

### Extra flags

```
python potassium_fix.py --vpnfix
```
Auth fix **plus** the download-server/SNI fix (`files.`/`api.`/`auth-<hwid>.potassium.pro` pinned to
`127.0.0.1` through the local portproxy). Needed only on ISPs that block the domain on port 443 (the
"Couldn't reach the download server" error that otherwise requires a VPN). The normal run above does not
touch `hosts` or the portproxy.

```
python potassium_fix.py --make              # shortcut: auth fix only
python potassium_fix.py --vpnfix --make     # shortcut: auth fix + vpnfix
```
`--make` creates `PotassiumFix.lnk` (Run as administrator) next to your `Potassium.exe`. Add `--vpnfix`
to make the shortcut also run in vpnfix mode.

### Auto-update

On every start (except `--make`) the script asks GitHub for the release of this repository (tag `main`)
and compares the `VERSION` constant of the published `potassium_fix.py` asset with its own version.
If a newer version exists a dialog appears:

```
New version detected (1.0.0 -> 1.0.1). Do you want to install?
```

Choosing **Yes** downloads the new `potassium_fix.py` (SHA-256 verified against the release asset digest
when available), replaces the running script and restarts it automatically. Without network or with no
newer version the check is skipped silently.

### Create a shortcut (runs as administrator)

```
python potassium_fix.py --make
```

- A file dialog asks for your `Potassium.exe`.
- It creates `PotassiumFix.lnk` (with the "Run as administrator" flag) next to your `Potassium.exe`
  and copies `potassium_fix.py` next to it.
- Double-clicking the shortcut asks UAC, opens the console running the fix and starts Potassium.
- No executable is compiled: an unsigned compiled launcher is wrongly flagged as a trojan by
  antivirus heuristics, a plain shortcut is not.
- If Windows blocks writing into the Potassium folder (Defender Controlled Folder Access), the
  shortcut and script are saved next to the script instead; move `PotassiumFix.lnk` and
  `potassium_fix.py` into the Potassium folder.

---

## Console messages

| Message | Meaning |
|---|---|
| `Executing potassium` | Startup banner |
| `ipv6 not detected` | IPv6 loopback / localhost order check failed (auto-enable follows) |
| `ipv6 enabled` | IPv6 is now usable and `localhost` resolves to `::1` first |
| `ipv6 still disabled: reboot windows and run again` | Registry change needs a reboot |
| `relay up` | Relay listening on `[::1]:8224` |
| `client connected` | The DLL connected to the relay |
| `token seen, patching` | Token intercepted, scanning Roblox memory for the pinned CA |
| `patched` | WE1 PEM replaced with GTS Root R4 in memory |
| `attached ok` | DLL confirmed authentication with the UI |
| `no patch target` | Pinned WE1 PEM not found (different DLL version or Roblox not running) |
| `auth error: <text>` | The "Authentication Error" message box was detected (shows its text) |
| `roblox exited before authed` | Roblox closed before the client confirmed auth |
| `ui not reachable on 127.0.0.1:8224` | Potassium UI is not running |
| `warning: not running as admin` | Memory patch may fail |
| `opening admin window to enable ipv6` | UAC helper window launched to enable IPv6 |
| `<host> pinned to <ip>` | Download server unreachable without VPN; host pinned in `hosts` (IPv4 or `127.0.0.1`) |
| `alt port: 127.0.0.1:443 -> <ip>:<port>` | Port 443 blocked for the domain; local portproxy added to a Cloudflare alternate HTTPS port |

---

## Notes

- **Not a crack**: the login, JWT (`user.bin`), HWID and auth against `auth-<hwid>.potassium.pro`
  remain the real ones and are validated by the server. Without a valid account this does nothing.
- IPv6: most Windows PCs have it enabled by default; if it was disabled by a tweak tool the script
  repairs it automatically.
- The patch is in memory only (no files touched); if the developer updates the DLL the script will
  print `no patch target`.
