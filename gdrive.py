"""Google Drive integration via rclone.

Provides a reusable client for uploading, downloading, listing, and sharing
files on Google Drive.  Uses rclone (already installed and OAuth-configured)
so it works with personal Google accounts without service account limitations.

For headless endpoints: deploy a copy of the rclone.conf with the OAuth token.
The token auto-refreshes via the refresh_token grant.
"""

import json
import os
import subprocess
import threading
import time


class GDriveClient:
    """Google Drive client using rclone."""

    def __init__(self, remote='gdrive', folder_path='', rclone_config=None):
        """Init with rclone remote name and optional folder path.

        Args:
            remote: rclone remote name (default 'gdrive').
            folder_path: path within the remote (e.g. 'radio-gateway').
            rclone_config: path to rclone.conf (default: ~/.config/rclone/rclone.conf).
        """
        self._remote = remote
        self._folder_path = folder_path.strip('/')
        self._rclone_config = rclone_config
        self._lock = threading.Lock()

        # Verify rclone is available
        try:
            r = subprocess.run(['rclone', 'version'], capture_output=True,
                               text=True, timeout=5)
            if r.returncode != 0:
                raise RuntimeError("rclone not available")
            self._rclone_ver = r.stdout.split('\n')[0]
        except FileNotFoundError:
            raise RuntimeError("rclone not installed")

        # Probe remote in background — slow Google API responses won't block startup
        self._connected = False
        self._probing = False           # guards against overlapping probes
        self._last_probe = 0.0          # monotonic; throttles the lazy re-probe
        self._start_probe()
        print(f"  [GDrive] Client ready ({self._rclone_ver}) → {remote}:{folder_path} (probing...)")

    # Probe retry schedule, seconds. The first probe fires ~5 s into gateway
    # startup, competing with Kokoro ONNX init, Mumble, mDNS and the soundboard
    # downloading over the same link — rclone measures 0.6 s standalone but has
    # been seen to exceed 20 s there. Retrying costs nothing and removes the
    # failure mode this replaced: a single transient timeout left _connected
    # False for the life of the process, so the UI read "not connected" until
    # the next gateway restart even though uploads worked fine.
    _PROBE_BACKOFF = (5, 15, 30, 60, 120)
    _PROBE_TIMEOUT = 60                 # was 20 — too tight under startup load
    _PROBE_MIN_INTERVAL = 60            # floor between lazy re-probes

    def _start_probe(self):
        """Kick off a background probe unless one is already running."""
        with self._lock:
            if self._probing:
                return False
            self._probing = True
        threading.Thread(target=self._probe, daemon=True,
                         name="gdrive-probe").start()
        return True

    def _probe(self):
        """Background probe — retries with backoff until the remote answers.

        Stops as soon as it connects; loss of connectivity later is picked up
        by the lazy re-probe in get_status(). Never raises: it owns a daemon
        thread and a failure here must not be able to kill it silently.
        """
        try:
            for attempt, delay in enumerate((0,) + self._PROBE_BACKOFF, start=1):
                if delay:
                    time.sleep(delay)
                try:
                    stdout, stderr, rc = self._run('lsd', self._rpath(),
                                                   timeout=self._PROBE_TIMEOUT)
                    ok = (rc == 0)
                    detail = "OK" if ok else f"failed (rc={rc}) {stderr.strip()[:120]}"
                except Exception as e:
                    ok, detail = False, f"error: {e}"
                with self._lock:
                    self._connected = ok
                    self._last_probe = time.monotonic()
                if ok:
                    # Only announce recovery, not the ordinary first success,
                    # so a healthy startup stays quiet in the log.
                    print(f"  [GDrive] Probe OK"
                          + (f" (attempt {attempt})" if attempt > 1 else ""))
                    return
                print(f"  [GDrive] Probe {detail} — attempt {attempt}"
                      f"{f', retrying in {self._PROBE_BACKOFF[attempt-1]}s' if attempt <= len(self._PROBE_BACKOFF) else ''}")
            print("  [GDrive] Probe gave up after "
                  f"{len(self._PROBE_BACKOFF) + 1} attempts; will retry when "
                  "status is next requested. Uploads are unaffected — the flag "
                  "only drives the status display.")
        finally:
            with self._lock:
                self._probing = False

    def _rpath(self, path=''):
        """Build rclone remote path."""
        parts = [self._remote + ':']
        if self._folder_path:
            parts.append(self._folder_path)
        if path:
            parts.append(path.lstrip('/'))
        return '/'.join(parts) if len(parts) > 1 else parts[0]

    def _cmd(self, *args):
        """Build rclone command with optional config flag."""
        cmd = ['rclone']
        if self._rclone_config:
            cmd += ['--config', self._rclone_config]
        cmd.extend(args)
        return cmd

    def _run(self, *args, timeout=30):
        """Run rclone command, return (stdout, stderr, returncode)."""
        cmd = self._cmd(*args)
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout, r.stderr, r.returncode

    # -- File operations ----------------------------------------------------

    def upload_file(self, local_path, drive_name=None, subfolder=None):
        """Upload a local file to Google Drive.  Returns True on success."""
        dest = self._rpath(subfolder or '')
        cmd = self._cmd('copyto', local_path,
                        dest + '/' + (drive_name or os.path.basename(local_path)))
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        return r.returncode == 0

    def write_json(self, data, drive_name, subfolder=None):
        """Write a dict as a JSON file to Drive.  Returns True on success."""
        import tempfile
        tf = tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False)
        try:
            json.dump(data, tf, indent=2)
            tf.close()
            return self.upload_file(tf.name, drive_name, subfolder)
        finally:
            try:
                os.unlink(tf.name)
            except Exception:
                pass

    # -- Folder operations --------------------------------------------------

    def list_files(self, subfolder=None):
        """List files in a folder.  Returns list of file metadata dicts."""
        path = self._rpath(subfolder or '')
        stdout, stderr, rc = self._run('lsjson', path)
        if rc != 0:
            return []
        try:
            items = json.loads(stdout)
            return [{
                'name': f['Name'],
                'size': str(f.get('Size', 0)),
                'mimeType': f.get('MimeType', ''),
                'modifiedTime': f.get('ModTime', ''),
                'isDir': f.get('IsDir', False),
            } for f in items]
        except (json.JSONDecodeError, ValueError):
            return []

    # -- Sharing ------------------------------------------------------------

    # -- Convenience --------------------------------------------------------

    def get_status(self):
        """Return status dict for web UI / MCP.

        If we are not currently connected, this kicks off a background re-probe
        (throttled, never more than one at a time) so simply opening the page
        recovers a stale 'disconnected' without needing a gateway restart. It
        does NOT wait for the result — this is called from the web request path
        and must stay fast, so the caller sees the old value and the next poll
        sees the new one.
        """
        with self._lock:
            connected = self._connected
            probing = self._probing
            stale = (time.monotonic() - self._last_probe) >= self._PROBE_MIN_INTERVAL
        if not connected and not probing and stale:
            self._start_probe()
            probing = True
        result = {
            'configured': True,
            'remote': self._remote,
            'folder_path': self._folder_path,
            'authenticated': connected,
            'folder_accessible': connected,
        }
        if not connected:
            result['folder_error'] = (
                'Re-checking the remote now — reload in a few seconds'
                if probing else
                'Not connected. Uploads may still work; this flag only '
                'reflects the last probe.')
            return result
        try:
            stdout, stderr, rc = self._run('about', f'{self._remote}:', '--json')
            if rc == 0:
                about = json.loads(stdout)
                result['total_bytes'] = about.get('total', 0)
                result['used_bytes'] = about.get('used', 0)
                result['free_bytes'] = about.get('free', 0)
            else:
                result['authenticated'] = False
                result['folder_accessible'] = False
                result['folder_error'] = stderr.strip()
        except Exception as e:
            result['authenticated'] = False
            result['folder_accessible'] = False
            result['folder_error'] = str(e)
        return result
