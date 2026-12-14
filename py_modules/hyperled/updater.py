"""GitHub Releases self-updater, notification cadence, and safe in-place staging.

This module defines :class:`UpdaterMixin`, mixed into the main Decky
``Plugin`` class (see ``main.py``). It owns:

- Querying the GitHub Releases API for the latest version and selecting the
  appropriate ``.zip`` asset (``<plugin>-root.zip`` vs. ``<plugin>.zip``).
- SemVer parsing and comparison (including prerelease precedence and
  variable-length numeric segments).
- Startup boot-counter reminder throttling and dual push/pull toast delivery
  (``self.host.emit("hyperled_update_available", ...)`` plus
  ``consume_pending_update_toast`` for late-mounting UI).
- Streaming archive download with size caps, zip-slip and symlink rejection,
  required-file validation, permission normalization, and an atomic
  same-filesystem plugin directory swap with automatic rollback on failure.
- Detached ``systemctl restart --no-block plugin_loader`` triggering after
  the RPC response returns to the frontend.
"""

import asyncio
import json
import os
import re
import shutil
import ssl
import subprocess
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path


from .constants import (
    DEFAULT_GITHUB_REPO,
    UPDATE_BOOT_REMINDER_INTERVAL,
    UPDATE_CHECK_INTERVAL_S,
    UPDATE_DOWNLOAD_TIMEOUT_S,
    UPDATE_HTTP_TIMEOUT_S,
    UPDATE_MAX_ZIP_BYTES,
    UPDATE_STARTUP_DELAY_S,
)


class UpdaterMixin:
    """Plugin mixin for GitHub Releases update checks, staging, and Decky restart."""

    # ---------------------------------------------------
    # Plugin Updates (GitHub Releases)
    # ---------------------------------------------------

    def _get_plugin_metadata(self) -> tuple[str, str]:
        """Return ``(installed_version, github_repo_slug)`` from ``package.json`` or Decky fallbacks."""
        fallback_ver = str(self.host.version or "0.0.0").strip().lstrip("vV")
        version = fallback_ver or "0.0.0"
        repo_slug = DEFAULT_GITHUB_REPO

        pkg_path = self.plugin_dir / "package.json"
        try:
            if pkg_path.is_file():
                pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
                if isinstance(pkg, dict):
                    raw_ver = str(pkg.get("version") or "").strip().lstrip("vV")
                    if raw_ver:
                        version = raw_ver
                    repo_field = pkg.get("repository")
                    repo_url = ""
                    if isinstance(repo_field, dict):
                        repo_url = str(repo_field.get("url") or "").strip()
                    elif isinstance(repo_field, str):
                        repo_url = repo_field.strip()
                    if repo_url:
                        match = re.search(
                            r"github\.com[:/]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$",
                            repo_url,
                        )
                        if match:
                            repo_slug = match.group(1)
        except Exception as e:
            self.host.logger.warning(f"[HyperLED] Failed reading package.json metadata: {e}")

        return version, repo_slug

    @staticmethod
    def _parse_version(
        ver_str: str,
    ) -> tuple[tuple[int, ...], int, tuple[tuple[int, int | str], ...]]:
        """Parse a SemVer-like string into a comparable ``(core_nums, is_stable, pre_parts)`` tuple.

        Strips leading ``v``/``V`` and build metadata (``+...``). ``is_stable`` is
        ``1`` for stable releases and ``0`` for prereleases so ``1.2.0 > 1.2.0-rc.1``.
        Prerelease identifiers are tagged ``(0, int)`` for numeric tokens and
        ``(1, str)`` for alphanumeric tokens to follow SemVer ordering without
        mixed-type comparison errors.
        """
        raw = str(ver_str or "").strip().lstrip("vV")
        raw = raw.split("+", 1)[0]
        if "-" in raw:
            core, pre = raw.split("-", 1)
        else:
            m = re.match(r"^(\d+(?:\.\d+)*)([A-Za-z][A-Za-z0-9.]*)$", raw)
            if m:
                core, pre = m.group(1), m.group(2)
            else:
                core, pre = raw, ""

        nums: list[int] = []
        for part in core.split("."):
            digits = re.match(r"^(\d+)", part.strip())
            if digits:
                nums.append(int(digits.group(1)))
            else:
                nums.append(0)
        if not nums:
            nums = [0]

        is_stable = 0 if pre else 1
        pre_parts: list[tuple[int, int | str]] = []
        if pre:
            for item in pre.split("."):
                clean_item = item.strip()
                if not clean_item:
                    continue
                if clean_item.isdigit():
                    pre_parts.append((0, int(clean_item)))
                else:
                    alpha_num = re.match(r"^([A-Za-z]+)(\d+)$", clean_item)
                    if alpha_num:
                        pre_parts.append((1, alpha_num.group(1).lower()))
                        pre_parts.append((0, int(alpha_num.group(2))))
                    else:
                        pre_parts.append((1, clean_item.lower()))

        return tuple(nums), is_stable, tuple(pre_parts)

    @classmethod
    def _is_newer_version(cls, remote_ver: str, local_ver: str) -> bool:
        """Return True if ``remote_ver`` is strictly newer than ``local_ver`` (zero-padding core lengths)."""
        r_nums, r_stable, r_pre = cls._parse_version(remote_ver)
        l_nums, l_stable, l_pre = cls._parse_version(local_ver)
        max_len = max(len(r_nums), len(l_nums))
        r_padded = r_nums + (0,) * (max_len - len(r_nums))
        l_padded = l_nums + (0,) * (max_len - len(l_nums))
        return (r_padded, r_stable, r_pre) > (l_padded, l_stable, l_pre)

    def _queue_update_toast(self, latest_version: str, current_version: str) -> dict:
        """Store a pending toast payload so late-mounting UI can pull it via ``consume_pending_update_toast``."""
        _, repo_slug = self._get_plugin_metadata()
        payload = {
            "toast_id": uuid.uuid4().hex[:12],
            "latest_version": latest_version,
            "current_version": current_version,
            "repo": repo_slug,
        }
        self._pending_update_toast = payload
        return payload

    async def _emit_update_toast(self, latest_version: str, current_version: str) -> None:
        """Queue and immediately push an ``hyperled_update_available`` event to the Decky frontend."""
        payload = self._queue_update_toast(latest_version, current_version)
        try:
            await self.host.emit("hyperled_update_available", payload)
        except Exception as e:
            self.host.logger.warning(f"[HyperLED] Failed emitting update toast event: {e}")

    def _handle_startup_update_boot(self) -> None:
        """Reconcile stored update state on plugin startup and throttle boot reminders.

        If the user has already upgraded to (or past) ``available_update_version``,
        clears the stale reminder state. Otherwise increments ``update_boot_count``
        and re-queues a toast once every ``UPDATE_BOOT_REMINDER_INTERVAL`` boots
        so pending updates are reminded without spamming every single boot.
        """
        stored_ver = str(self.config.get("available_update_version", "") or "").strip()
        if not stored_ver:
            return

        current_ver, _ = self._get_plugin_metadata()
        if not self._is_newer_version(stored_ver, current_ver):
            self.host.logger.info(
                f"[HyperLED] Installed version v{current_ver} satisfies pending update v{stored_ver}; clearing state"
            )
            self.config["available_update_version"] = ""
            self.config["available_update_url"] = ""
            self.config["update_boot_count"] = 0
            self._pending_update_toast = None
            self._save_config()
            return

        next_count = int(self.config.get("update_boot_count", 0) or 0) + 1
        if next_count >= UPDATE_BOOT_REMINDER_INTERVAL:
            self.config["update_boot_count"] = 0
            self._save_config()
            if self.config.get("notify_updates", True):
                self.host.logger.info(
                    f"[HyperLED] Bootup reminder #{UPDATE_BOOT_REMINDER_INTERVAL}: queuing update toast for v{stored_ver}"
                )
                self._queue_update_toast(stored_ver, current_ver)
        else:
            self.config["update_boot_count"] = next_count
            self._save_config()
            self.host.logger.debug(
                f"[HyperLED] Pending update v{stored_ver} bootup count: {next_count}/{UPDATE_BOOT_REMINDER_INTERVAL}"
            )

    async def _startup_update_check_loop(self) -> None:
        """Delayed startup task that delivers any queued boot toast and runs periodic checks.

        Waits ``UPDATE_STARTUP_DELAY_S`` so Steam/Decky UI finishes mounting before
        emitting a queued boot reminder, then performs an automatic GitHub check
        only if ``auto_check_updates`` is enabled and at least
        ``UPDATE_CHECK_INTERVAL_S`` (30 days) has elapsed since ``last_update_check``.
        """
        if not self.host.is_decky:
            return
        try:
            await asyncio.sleep(UPDATE_STARTUP_DELAY_S)
        except asyncio.CancelledError:
            return

        if self._shutting_down:
            return

        if self._pending_update_toast is not None and self.config.get("notify_updates", True):
            try:
                await self.host.emit("hyperled_update_available", self._pending_update_toast)
            except Exception as e:
                self.host.logger.warning(f"[HyperLED] Failed emitting bootup update toast: {e}")

        if not self.config.get("auto_check_updates", True):
            self.host.logger.debug("[HyperLED] Automatic update check is disabled")
            return

        now = time.time()
        last_check = float(self.config.get("last_update_check", 0.0) or 0.0)
        if last_check > 0.0 and (now - last_check) < UPDATE_CHECK_INTERVAL_S:
            return

        self.host.logger.info("[HyperLED] Running scheduled monthly update check")
        try:
            await self._perform_update_check(notify=True, is_auto=True)
        except Exception as e:
            self.host.logger.warning(f"[HyperLED] Scheduled update check failed: {e}")

    @staticmethod
    def _create_ssl_context() -> ssl.SSLContext:
        """Build an HTTPS SSLContext that works under Decky's PyInstaller-bundled OpenSSL.

        Decky Loader ships a bundled OpenSSL compiled with ``OPENSSLDIR="/usr/lib/ssl"``,
        which does not exist on Arch/SteamOS. Respect any working default/env CA path
        first, then try ``certifi`` (bundled by Decky), then standard Linux CA bundles.
        """
        default_paths = ssl.get_default_verify_paths()
        if default_paths.cafile and os.path.isfile(default_paths.cafile):
            return ssl.create_default_context(cafile=default_paths.cafile)
        if default_paths.capath and os.path.isdir(default_paths.capath):
            return ssl.create_default_context(capath=default_paths.capath)

        try:
            import certifi  # type: ignore[import-not-found]

            certifi_path = certifi.where()
            if certifi_path and os.path.isfile(certifi_path):
                return ssl.create_default_context(cafile=certifi_path)
        except Exception:
            pass

        for ca_path in (
            "/etc/ssl/certs/ca-certificates.crt",
            "/etc/ssl/cert.pem",
            "/etc/pki/tls/certs/ca-bundle.crt",
            "/etc/ca-certificates/extracted/tls-ca-bundle.pem",
        ):
            if os.path.isfile(ca_path):
                return ssl.create_default_context(cafile=ca_path)

        return ssl.create_default_context()

    def _fetch_latest_github_release(self, repo_slug: str, current_version: str) -> dict:
        """Fetch ``/releases/latest`` from GitHub and choose the matching ``.zip`` asset.

        Asset selection prefers an exact variant match (``<plugin>-root.zip`` when
        running as a Decky root plugin, else ``<plugin>.zip``), then any ``.zip``
        containing the plugin name with matching root/non-root suffix, and finally
        falls back to the first non-root ``.zip`` with an HTTPS download URL.
        """
        api_url = f"https://api.github.com/repos/{repo_slug}/releases/latest"
        req = urllib.request.Request(
            api_url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"HyperLED-Updater/{current_version}",
            },
        )
        ctx = self._create_ssl_context()
        try:
            with urllib.request.urlopen(req, timeout=UPDATE_HTTP_TIMEOUT_S, context=ctx) as resp:
                raw_body = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise RuntimeError(f"No published releases found on github.com/{repo_slug}") from e
            if e.code in (403, 429):
                raise RuntimeError("GitHub API rate limit exceeded; please try again later") from e
            raise RuntimeError(f"GitHub API returned HTTP {e.code}") from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"Unable to reach GitHub: {e.reason}") from e

        data = json.loads(raw_body)
        if not isinstance(data, dict):
            raise RuntimeError("Invalid response from GitHub releases API")

        tag_name = str(data.get("tag_name") or "").strip()
        release_name = str(data.get("name") or "").strip()
        version = (tag_name or release_name).lstrip("vV")
        if not version:
            raise RuntimeError("Latest GitHub release is missing a version tag")

        release_url = str(data.get("html_url") or f"https://github.com/{repo_slug}/releases").strip()
        assets = data.get("assets") if isinstance(data.get("assets"), list) else []

        plugin_name = str(self.host.plugin_name or "HyperLED").lower()
        want_root_variant = self._is_root_plugin()
        preferred_name = f"{plugin_name}-root.zip" if want_root_variant else f"{plugin_name}.zip"
        chosen_url = ""
        chosen_name = ""
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "").strip()
            dl_url = str(asset.get("browser_download_url") or "").strip()
            name_lower = name.lower()
            if not name_lower.endswith(".zip") or not dl_url.startswith("https://"):
                continue
            if name_lower == preferred_name:
                chosen_url = dl_url
                chosen_name = name
                break
            is_root_asset = name_lower.endswith("-root.zip")
            if plugin_name in name_lower and is_root_asset == want_root_variant:
                chosen_url = dl_url
                chosen_name = name
                continue
            if not chosen_url and not is_root_asset:
                chosen_url = dl_url
                chosen_name = name

        return {
            "version": version,
            "tag_name": tag_name,
            "download_url": chosen_url,
            "asset_name": chosen_name,
            "release_url": release_url,
        }

    async def _perform_update_check(self, notify: bool = True, is_auto: bool = False) -> dict:
        """Check GitHub for a newer release under ``_update_lock`` and persist check state.

        Automatic checks only emit a toast when ``remote_ver`` is newly detected
        (``is_new_detection``), leaving subsequent reminders to the boot counter;
        manual checks emit whenever ``notify`` and ``notify_updates`` are enabled.
        """
        self._ensure_locks()
        async with self._update_lock:
            current_ver, repo_slug = self._get_plugin_metadata()
            release = await asyncio.to_thread(
                self._fetch_latest_github_release, repo_slug, current_ver
            )

            remote_ver = release["version"]
            download_url = release["download_url"]
            release_url = release["release_url"]
            is_newer = self._is_newer_version(remote_ver, current_ver)

            self.config["last_update_check"] = time.time()

            if is_newer:
                prev_stored = str(self.config.get("available_update_version", "") or "").strip()
                is_new_detection = remote_ver != prev_stored
                self.config["available_update_version"] = remote_ver
                self.config["available_update_url"] = download_url
                if is_new_detection or not is_auto:
                    self.config["update_boot_count"] = 0
                self._save_config()

                if notify and self.config.get("notify_updates", True):
                    if not is_auto or is_new_detection:
                        await self._emit_update_toast(remote_ver, current_ver)

                return {
                    "success": True,
                    "update_available": True,
                    "current_version": current_ver,
                    "latest_version": remote_ver,
                    "download_url": download_url,
                    "release_url": release_url,
                    "repo": repo_slug,
                    "message": (
                        f"Update v{remote_ver} is available (installed: v{current_ver})"
                        if download_url
                        else f"Update v{remote_ver} found on GitHub, but no .zip asset was attached to the release"
                    ),
                }

            self.config["available_update_version"] = ""
            self.config["available_update_url"] = ""
            self.config["update_boot_count"] = 0
            self._pending_update_toast = None
            self._save_config()

            return {
                "success": True,
                "update_available": False,
                "current_version": current_ver,
                "latest_version": remote_ver,
                "download_url": "",
                "release_url": release_url,
                "repo": repo_slug,
                "message": f"HyperLED v{current_ver} is up to date",
            }

    async def get_update_status(self) -> dict:
        current_ver, repo_slug = self._get_plugin_metadata()
        stored_ver = str(self.config.get("available_update_version", "") or "").strip()
        update_available = bool(stored_ver and self._is_newer_version(stored_ver, current_ver))
        if stored_ver and not update_available:
            self.config["available_update_version"] = ""
            self.config["available_update_url"] = ""
            self.config["update_boot_count"] = 0
            self._pending_update_toast = None
            self._save_config()
            stored_ver = ""

        return {
            "current_version": current_ver,
            "repo": repo_slug,
            "auto_check_updates": bool(self.config.get("auto_check_updates", True)),
            "notify_updates": bool(self.config.get("notify_updates", True)),
            "last_update_check": float(self.config.get("last_update_check", 0.0) or 0.0),
            "available_version": stored_ver if update_available else "",
            "update_available": update_available,
            "download_url": str(self.config.get("available_update_url", "") or "")
            if update_available
            else "",
            "update_boot_count": int(self.config.get("update_boot_count", 0) or 0),
        }

    async def consume_pending_update_toast(self) -> dict | None:
        payload = self._pending_update_toast
        self._pending_update_toast = None
        return payload

    async def check_for_updates(self, notify: bool = True) -> dict:
        current_ver, repo_slug = self._get_plugin_metadata()
        try:
            return await self._perform_update_check(notify=bool(notify), is_auto=False)
        except Exception as e:
            self.host.logger.warning(f"[HyperLED] Manual update check failed: {e}")
            stored_ver = str(self.config.get("available_update_version", "") or "").strip()
            update_available = bool(stored_ver and self._is_newer_version(stored_ver, current_ver))
            return {
                "success": False,
                "update_available": update_available,
                "current_version": current_ver,
                "latest_version": stored_ver if update_available else current_ver,
                "download_url": str(self.config.get("available_update_url", "") or "")
                if update_available
                else "",
                "release_url": f"https://github.com/{repo_slug}/releases",
                "repo": repo_slug,
                "error": str(e),
                "message": f"Update check failed: {e}",
            }

    def _download_and_stage_update(
        self, download_url: str, current_version: str
    ) -> tuple[Path, Path]:
        """Download, validate, extract, and normalize permissions for an update ``.zip``.

        Security and integrity checks performed before returning ``(staging_dir, plugin_root)``:
        - Enforces HTTPS URLs and streams in 64 KiB chunks with a hard ceiling of
          ``UPDATE_MAX_ZIP_BYTES`` and a 1 KiB minimum sanity check.
        - Scans every zip member *before* extraction to block zip-slip traversal
          (absolute paths or ``..`` components) and Unix symlinks (mode ``0o120000``).
        - Unwraps a single top-level directory if present, verifies required plugin
          entry points (``plugin.json``, ``main.py``, ``package.json``, ``dist/index.js``),
          and normalizes permissions (``0o755`` for dirs/``bin/``/``.AppImage``/``.sh``,
          ``0o644`` otherwise).
        """
        if not download_url.startswith("https://"):
            raise ValueError("Invalid update download URL")

        staging_dir = self.runtime_dir / "update_staging"
        shutil.rmtree(staging_dir, ignore_errors=True)
        staging_dir.mkdir(parents=True, exist_ok=True)

        zip_path = staging_dir / "update.zip"
        req = urllib.request.Request(
            download_url,
            headers={"User-Agent": f"HyperLED-Updater/{current_version}"},
        )
        ctx = self._create_ssl_context()
        total_bytes = 0
        try:
            with urllib.request.urlopen(req, timeout=UPDATE_DOWNLOAD_TIMEOUT_S, context=ctx) as resp:
                with open(zip_path, "wb") as out_f:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        total_bytes += len(chunk)
                        if total_bytes > UPDATE_MAX_ZIP_BYTES:
                            raise ValueError("Downloaded update archive exceeds maximum allowed size")
                        out_f.write(chunk)
        except Exception:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise

        if total_bytes < 1024:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise ValueError("Downloaded update archive is empty or invalid")

        extract_dir = staging_dir / "extracted"
        extract_dir.mkdir(parents=True, exist_ok=True)
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                for info in zf.infolist():
                    # Reject zip-slip paths and Unix symlinks (S_IFLNK = 0o120000 in upper 16 bits).
                    member_path = Path(info.filename)
                    if member_path.is_absolute() or ".." in member_path.parts:
                        raise ValueError(f"Unsafe path in update archive: {info.filename}")
                    mode = (info.external_attr >> 16) & 0o170000
                    if mode == 0o120000:
                        raise ValueError(f"Symlinks are not allowed in update archive: {info.filename}")
                zf.extractall(extract_dir)
        except Exception:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise

        # Support both flat archives and archives wrapped in a single top-level folder.
        plugin_root = extract_dir
        if not (plugin_root / "plugin.json").is_file():
            subdirs = [p for p in extract_dir.iterdir() if p.is_dir()]
            if len(subdirs) == 1 and (subdirs[0] / "plugin.json").is_file():
                plugin_root = subdirs[0]

        required_files = ("plugin.json", "main.py", "package.json", "dist/index.js")
        missing = [rel for rel in required_files if not (plugin_root / rel).is_file()]
        if missing:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise ValueError(
                f"Update archive is missing required plugin files: {', '.join(missing)}"
            )

        for root, dirs, files in os.walk(plugin_root):
            root_path = Path(root)
            os.chmod(root_path, 0o755)
            for d_name in dirs:
                os.chmod(root_path / d_name, 0o755)
            is_bin_dir = root_path.name == "bin" or "bin" in root_path.relative_to(plugin_root).parts
            for f_name in files:
                f_path = root_path / f_name
                if is_bin_dir or f_name.endswith(".AppImage") or f_name.endswith(".sh"):
                    os.chmod(f_path, 0o755)
                else:
                    os.chmod(f_path, 0o644)

        return staging_dir, plugin_root

    def _swap_plugin_directory(self, staged_root: Path) -> None:
        """Atomically replace ``self.plugin_dir`` with ``staged_root``, rolling back on error.

        Copies the staged tree into a hidden sibling directory under
        ``self.plugin_dir.parent`` so both ``os.replace`` calls stay on the same
        filesystem (guaranteeing atomic directory renames), preserves original
        UID/GID ownership when running as root, moves the current plugin to a
        backup path, promotes the new directory, and restores the backup if
        promotion fails.
        """
        parent_dir = self.plugin_dir.parent
        dir_name = self.plugin_dir.name
        new_dir = parent_dir / f".{dir_name}_update_new"
        backup_dir = parent_dir / f".{dir_name}_update_backup"

        shutil.rmtree(new_dir, ignore_errors=True)
        shutil.rmtree(backup_dir, ignore_errors=True)

        orig_stat = self.plugin_dir.stat()
        shutil.copytree(staged_root, new_dir)

        if os.geteuid() == 0 and (orig_stat.st_uid != 0 or orig_stat.st_gid != 0):
            os.chown(new_dir, orig_stat.st_uid, orig_stat.st_gid)
            for root, dirs, files in os.walk(new_dir):
                for d_name in dirs:
                    os.chown(os.path.join(root, d_name), orig_stat.st_uid, orig_stat.st_gid)
                for f_name in files:
                    os.chown(os.path.join(root, f_name), orig_stat.st_uid, orig_stat.st_gid)

        moved_old = False
        try:
            os.replace(self.plugin_dir, backup_dir)
            moved_old = True
            os.replace(new_dir, self.plugin_dir)
        except Exception:
            if moved_old and backup_dir.exists() and not self.plugin_dir.exists():
                try:
                    os.replace(backup_dir, self.plugin_dir)
                except Exception as rollback_err:
                    self.host.logger.error(f"[HyperLED] Update rollback failed: {rollback_err}")
            shutil.rmtree(new_dir, ignore_errors=True)
            raise

        shutil.rmtree(backup_dir, ignore_errors=True)

    async def _trigger_loader_restart(self) -> None:
        """Wait briefly for the RPC reply to flush, then restart Decky's ``plugin_loader`` service."""
        await asyncio.sleep(0.8)
        try:
            # Detach into a new session so stopping plugin_loader does not kill systemctl mid-call.
            subprocess.Popen(
                ["systemctl", "restart", "--no-block", "plugin_loader"],
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self.host.logger.info("[HyperLED] Requested plugin_loader restart for applied update")
        except Exception as e:
            self.host.logger.error(f"[HyperLED] Failed to restart plugin_loader: {e}")

    async def apply_update(self) -> dict:
        """Download, stage, and install the latest GitHub release in place.

        Refuses to overwrite ``.git`` development checkouts. Serialized under
        ``_update_lock``; stops the capture bridge and HyperHDR before swapping
        ``self.plugin_dir`` so running binaries/AppImages are not replaced under
        active processes, then clears pending update state and leaves the Decky
        restart to :meth:`restart_decky`.
        """
        self._ensure_locks()
        if not self.host.is_decky:
            return {
                "success": False,
                "restarting": False,
                "message": "In-app Decky zip self-updates are only supported in Decky Loader mode.",
            }
        if (self.plugin_dir / ".git").exists():
            return {
                "success": False,
                "restarting": False,
                "message": "Cannot self-update a git development checkout",
            }

        async with self._update_lock:
            current_ver, repo_slug = self._get_plugin_metadata()
            target_ver = str(self.config.get("available_update_version", "") or "").strip()
            download_url = str(self.config.get("available_update_url", "") or "").strip()

            if not target_ver or not download_url or not self._is_newer_version(target_ver, current_ver):
                try:
                    release = await asyncio.to_thread(
                        self._fetch_latest_github_release, repo_slug, current_ver
                    )
                except Exception as e:
                    return {
                        "success": False,
                        "restarting": False,
                        "message": f"Failed to fetch release info: {e}",
                    }
                target_ver = release["version"]
                download_url = release["download_url"]
                if not self._is_newer_version(target_ver, current_ver):
                    self.config["available_update_version"] = ""
                    self.config["available_update_url"] = ""
                    self.config["update_boot_count"] = 0
                    self._save_config()
                    return {
                        "success": False,
                        "restarting": False,
                        "message": f"HyperLED v{current_ver} is already up to date",
                    }

            if not download_url:
                return {
                    "success": False,
                    "restarting": False,
                    "message": f"Release v{target_ver} has no downloadable .zip asset on GitHub",
                }

            staging_dir: Path | None = None
            try:
                self.host.logger.info(f"[HyperLED] Downloading update v{target_ver} from {download_url}")
                staging_dir, staged_root = await asyncio.to_thread(
                    self._download_and_stage_update, download_url, current_ver
                )

                await asyncio.gather(
                    self.quit_pipe(),
                    self.stop_hyperhdr(),
                    return_exceptions=True,
                )

                await asyncio.to_thread(self._swap_plugin_directory, staged_root)
                await asyncio.to_thread(self._ensure_bridge_kms_capability)
            except Exception as e:
                self.host.logger.error(f"[HyperLED] Failed applying update v{target_ver}: {e}")
                return {
                    "success": False,
                    "restarting": False,
                    "message": f"Failed to apply update: {e}",
                }
            finally:
                if staging_dir is not None:
                    shutil.rmtree(staging_dir, ignore_errors=True)

            self.config["available_update_version"] = ""
            self.config["available_update_url"] = ""
            self.config["update_boot_count"] = 0
            self._pending_update_toast = None
            self._save_config()

            return {
                "success": True,
                "version": target_ver,
                "restarting": False,
                "message": f"Updated to v{target_ver}. Restart Decky Loader to finish applying.",
            }

    async def restart_decky(self) -> dict:
        """Schedule a detached ``systemctl restart plugin_loader`` if running as root with systemd."""
        if not self.host.is_decky:
            return {
                "success": False,
                "restarting": False,
                "message": "Decky Loader restart is only available in Decky Loader mode.",
            }
        can_restart = bool(shutil.which("systemctl")) and os.geteuid() == 0
        if not can_restart:
            return {
                "success": False,
                "restarting": False,
                "message": "Please restart Decky Loader manually from Decky Settings.",
            }
        self._update_restart_task = asyncio.create_task(self._trigger_loader_restart())
        return {
            "success": True,
            "restarting": True,
            "message": "Restarting Decky Loader...",
        }