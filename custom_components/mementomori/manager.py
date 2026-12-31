"""The MementoMori manager: runs copies, checks and restores inside Home Assistant.

All heavy work runs off the event loop: recorder reads in the recorder's
database executor, file work in Home Assistant's executor. Only one job (copy,
check or restore) runs at a time.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import time
from functools import partial
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    async_import_statistics,
    get_metadata,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from . import locations, texts
from .const import (
    CONF_DESTINATIONS,
    CONF_LOCATIONS,
    CONF_TIME,
    DEFAULT_TIME,
    DOMAIN,
    FREE_SPACE_MARGIN_MB,
    LOCAL_FOLDER,
    LOCATION_TIMEOUT,
    MAX_SPIKES,
    READ_BATCH,
    RUNS_KEPT,
    SIGNAL_UPDATED,
    STORAGE_KEY,
    STORAGE_VERSION,
    VERIFY_EVERY_DAYS,
)
from .core.backup import (
    FIELDS,
    CopyWriter,
    Series,
    changed_series,
    merged_series,
    read_header,
)
from .core.integrity import mirror_copy, read_manifest, verify_copy
from .core.remote import copy_ref, extra_metadata, pack_copy, remote_name, unpack_archive, unpack_copy
from .core.report import (
    board_from_device_tree,
    build_report,
    cpu_from_cpuinfo,
    disk_kind,
    form_link,
    memory_gb,
    report_text,
)
from .core.restore import chunks, plan_series
from .core.spikes import HOUR, TWIN_WINDOW_HOURS, Proposal, find_spikes, find_twin, propose, reference
from .download import async_create_download
from .core.schedule import (
    PREFIX,
    CopyRef,
    Policy,
    copy_name,
    history_shrank,
    latest_full,
    list_copies,
    next_kind,
    plan_retention,
)

_LOGGER = logging.getLogger(__name__)
EPOCH = datetime(2000, 1, 1, tzinfo=UTC)
TYPES = set(FIELDS)
RESTORE_CHECK_ATTEMPTS = 60


class MementoMoriManager:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.policy = Policy()
        self.local_root = Path(hass.config.path(LOCAL_FOLDER))
        self._store: Store[dict] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.status: dict[str, Any] = {}
        self.running: str | None = None
        self._lock = asyncio.Lock()
        self._unsub: list[CALLBACK_TYPE] = []
        self._task: asyncio.Task | None = None
        self.version = "0"
        self.space: dict[str, dict] = {}

    # --- configuration --------------------------------------------------------

    @property
    def destinations(self) -> list[Path]:
        return [Path(p) for p in self.entry.options.get(CONF_DESTINATIONS, [])]

    @property
    def locations(self) -> list[str]:
        """Home Assistant backup locations (agent ids) chosen by the user."""
        return list(self.entry.options.get(CONF_LOCATIONS, []))

    @property
    def all_roots(self) -> list[Path]:
        return [self.local_root, *self.destinations]

    @property
    def is_beta(self) -> bool:
        return "b" in self.version or "a" in self.version or "rc" in self.version

    @property
    def language_es(self) -> bool:
        return (self.hass.config.language or "en").lower().startswith("es")

    # --- lifecycle --------------------------------------------------------------

    async def async_load(self) -> None:
        self.status = await self._store.async_load() or {}
        self.status.setdefault("runs", [])
        self.version = str((await async_get_integration(self.hass, DOMAIN)).version or "0")
        await self.hass.async_add_executor_job(self.local_root.mkdir, 0o700, True, True)
        await self._async_refresh_space()

    @callback
    def async_start(self) -> None:
        if self.locations:
            # Backup locations load after us; list what they hold a little later.
            self._unsub.append(async_call_later(self.hass, 120, self._refresh_later))
        hh, mm, *_ = (self.entry.options.get(CONF_TIME) or DEFAULT_TIME).split(":")
        self._unsub.append(
            async_track_time_change(self.hass, self._scheduled, hour=int(hh), minute=int(mm), second=0)
        )

    @callback
    def _refresh_later(self, _now: datetime) -> None:
        self.hass.async_create_background_task(self._async_refresh_space(remote=True), "mementomori_space")

    async def async_stop(self) -> None:
        for unsub in self._unsub:
            unsub()
        self._unsub.clear()
        if self._task and not self._task.done():
            # A copy in progress finishes on its own; never cut a write in half.
            await asyncio.shield(self._task)

    @callback
    def _scheduled(self, now: datetime) -> None:
        if self._lock.locked():
            _LOGGER.warning("Previous MementoMori job still running; skipping this scheduled copy")
            return
        self._task = self.hass.async_create_background_task(self.async_scheduled_job(), "mementomori_daily")

    async def async_scheduled_job(self) -> None:
        await self.async_backup()
        last = self.status.get("verification", {}).get("finished")
        if not last or dt_util.utcnow() - dt_util.parse_datetime(last) >= timedelta(days=VERIFY_EVERY_DAYS):
            await self.async_verify()

    async def _save(self) -> None:
        await self._store.async_save(self.status)
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)

    def _notify(self, key: str, **values: Any) -> None:
        title, message = texts.notification(key, self.language_es, **values)
        persistent_notification.async_create(self.hass, message, title, f"{DOMAIN}_{key}")

    # --- reading the recorder ------------------------------------------------------

    async def _metadata(self) -> dict[str, dict]:
        rows = await get_instance(self.hass).async_add_executor_job(get_metadata, self.hass)
        return {sid: dict(meta) for sid, (_id, meta) in rows.items()}

    async def _read(self, ids: list[str], start: datetime, end: datetime | None = None) -> dict[str, list[dict]]:
        return await get_instance(self.hass).async_add_executor_job(
            statistics_during_period, self.hass, start, end, set(ids), "hour", None, TYPES
        )

    async def _series(self, metadata: dict[str, dict], start: datetime, timings: dict, end: datetime):
        ids = sorted(metadata)
        for index in range(0, len(ids), READ_BATCH):
            batch = ids[index : index + READ_BATCH]
            began = time.monotonic()
            result = await self._read(batch, start, end)
            timings["read"] = timings.get("read", 0.0) + time.monotonic() - began
            for sid in batch:
                rows = [
                    {"start": row["start"], **{f: row[f] for f in FIELDS if row.get(f) is not None}}
                    for row in result.get(sid, [])
                ]
                yield Series(metadata[sid], rows)

    # --- copies -----------------------------------------------------------------------

    async def _usable_copies(self) -> list[CopyRef]:
        broken = set(self.status.get("verification", {}).get("broken", []))
        copies = await self.hass.async_add_executor_job(list_copies, self.local_root)
        return [c for c in copies if c.name not in broken]

    async def async_backup(self, force_full: bool = False) -> dict:
        """Take today's copy (full or daily), mirror it, clean up. Returns the run record."""
        if self._lock.locked():
            raise HomeAssistantError(texts.text("busy", self.language_es))
        async with self._lock:
            self.running = "backup"
            async_dispatcher_send(self.hass, SIGNAL_UPDATED)
            try:
                return await self._backup(force_full)
            finally:
                self.running = None
                await self._save()

    async def _backup(self, force_full: bool) -> dict:
        began = time.monotonic()
        now_local = dt_util.now()
        timings: dict[str, float] = {}
        run: dict[str, Any] = {"started": dt_util.utcnow().isoformat(), "ok": False}
        try:
            await self.hass.async_add_executor_job(_clean_temporary, self.all_roots)
            copies = await self._usable_copies()
            metadata = await self._metadata()
            # Every series is cut at the same hour, fixed now: a slow copy must not see an hour
            # Home Assistant closes while it is reading (that would look like a changed history).
            end = copy_end(dt_util.utcnow())
            kind = "full" if force_full else next_kind(copies, now_local.date(), self.policy)
            reason = "forced" if force_full else ("scheduled" if kind == "full" else None)
            base = latest_full(copies) if kind == "daily" else None
            header = None
            if base is not None:
                header = await self.hass.async_add_executor_job(read_header, self.local_root / base.name)
                if header.get("until") is None:
                    kind, base, reason = "full", None, "empty_base"
            if base is not None and header is not None:
                since = datetime.fromisoformat(header["until"])
                daily_rows: list[Series] = []
                async for series in self._series(metadata, since, timings, end):
                    daily_rows.append(series)
                now_anchors = {
                    s.statistic_id: {"at_cutoff": _row_values(s, header["until"])} for s in daily_rows
                }
                if changed_series(header.get("anchors", {}), now_anchors, keys=("at_cutoff",)):
                    kind, base, reason = "full", None, "history_changed"
                    daily_rows = []
            run["kind"] = kind
            if reason:
                run["reason"] = reason
            await self._check_space(kind)
            name = copy_name(now_local.replace(tzinfo=None), kind)
            if await self.hass.async_add_executor_job((self.local_root / name).exists):
                # A copy was already taken this minute: names have minute precision, so wait.
                await asyncio.sleep(61 - dt_util.now().second)
                now_local = dt_util.now()
                name = copy_name(now_local.replace(tzinfo=None), kind)
            writer = await self.hass.async_add_executor_job(lambda: CopyWriter(
                self.local_root, name, kind=kind, created_at=dt_util.utcnow(),
                ha_version=_ha_version(), time_zone=self.hass.config.time_zone,
                tz=dt_util.get_default_time_zone(), base=base.name if base else None,
                since=header["until"] if base else None, decimal_comma=self.language_es,
                csv_labels=texts.csv_labels(self.language_es)))
            try:
                if kind == "daily":
                    source = _aiter_list(daily_rows)
                else:
                    source = self._series(metadata, EPOCH, timings, end)
                async for series in source:
                    t0 = time.monotonic()
                    await self.hass.async_add_executor_job(writer.add, series)
                    timings["write"] = timings.get("write", 0.0) + time.monotonic() - t0
                t0 = time.monotonic()
                folder = await self.hass.async_add_executor_job(writer.finish)
                timings["finish"] = time.monotonic() - t0
            except BaseException:
                await self.hass.async_add_executor_job(writer.abort)
                raise
            info = await self.hass.async_add_executor_job(read_header, folder)
            run.update(name=name, series=info["series_count"], rows=info["row_count"],
                       size_mb=await self.hass.async_add_executor_job(_size_mb, folder))
            if kind == "full":
                previous = max((c.row_count or 0 for c in copies if c.kind == "full"), default=0)
                if history_shrank(previous, info["row_count"]):
                    run["shrank_from"] = previous
                    self._notify("shrank", before=previous, now=info["row_count"])
            t0 = time.monotonic()
            run["destinations"] = await self._mirror(folder, kind, base.name if base else None)
            timings["mirror"] = time.monotonic() - t0
            if self.locations:
                t0 = time.monotonic()
                run["locations"] = await self._upload_all(folder, base.name if base else None)
                timings["upload"] = time.monotonic() - t0
            t0 = time.monotonic()
            run["deleted"] = await self._retention(now_local.date())
            run["deleted"] += await self._retention_locations(now_local.date())
            timings["retention"] = time.monotonic() - t0
            failed = [d for d in run["destinations"] + run.get("locations", []) if not d["ok"]]
            run["ok"] = not failed
            if failed:
                self._notify("destination_failed", count=len(failed),
                             errors="\n".join(f"- {d['path']}: {d['error']}" for d in failed))
            else:
                persistent_notification.async_dismiss(self.hass, f"{DOMAIN}_destination_failed")
                persistent_notification.async_dismiss(self.hass, f"{DOMAIN}_backup_failed")
        except Exception as err:  # noqa: BLE001 - reported to the user, never raised from a schedule
            _LOGGER.exception("MementoMori copy failed")
            run.update(ok=False, error=str(err), error_type=type(err).__name__)
            self._notify("backup_failed", error=str(err))
        timings["total"] = time.monotonic() - began
        run["durations"] = {k: round(v, 2) for k, v in timings.items()}
        run["finished"] = dt_util.utcnow().isoformat()
        self.status["last_run"] = run
        if run.get("ok"):
            self.status["last_success"] = run
        self.status["runs"] = (self.status.get("runs", []) + [run])[-RUNS_KEPT:]
        await self._async_refresh_space(remote=True)
        return run

    async def _check_space(self, kind: str) -> None:
        last = next((r for r in reversed(self.status.get("runs", []))
                     if r.get("ok") and r.get("kind") == kind and r.get("size_mb")), None)
        need_mb = (last["size_mb"] * 1.2 if last else 0) + FREE_SPACE_MARGIN_MB
        free_mb = (await self.hass.async_add_executor_job(shutil.disk_usage, self.local_root)).free / 1e6
        if free_mb < need_mb:
            raise HomeAssistantError(texts.text("no_space", self.language_es, need=round(need_mb), free=round(free_mb)))

    async def _mirror(self, folder: Path, kind: str, base: str | None) -> list[dict]:
        results = []
        for dest in self.destinations:
            result = {"path": str(dest), "ok": True}
            try:
                need_mb = await self.hass.async_add_executor_job(_size_mb, folder) + FREE_SPACE_MARGIN_MB
                if base and not await self.hass.async_add_executor_job((dest / base).is_dir):
                    need_mb += await self.hass.async_add_executor_job(_size_mb, self.local_root / base)
                free_mb = (await self.hass.async_add_executor_job(shutil.disk_usage, dest)).free / 1e6
                if free_mb < need_mb:
                    raise OSError(texts.text("no_space", self.language_es, need=round(need_mb), free=round(free_mb)))
                if base:  # the daily is useless there without its full
                    await self.hass.async_add_executor_job(mirror_copy, self.local_root / base, dest)
                await self.hass.async_add_executor_job(mirror_copy, folder, dest)
            except Exception as err:  # noqa: BLE001 - one destination failing must not stop the others
                result.update(ok=False, error=str(err), error_type=type(err).__name__)
            results.append(result)
        return results

    # --- backup locations (Google Drive, SFTP...) ---------------------------------------

    def _location_agents(self) -> dict[str, Any]:
        return locations.available(self.hass)

    def _location_label(self, agent_id: str, agent=None) -> str:
        return locations.label(agent, self.hass) if agent is not None else agent_id

    async def _upload_all(self, folder: Path, base: str | None) -> list[dict]:
        """Send the new copy (and its full, if missing there) to every chosen location."""
        results = []
        agents = self._location_agents()
        for agent_id in self.locations:
            agent = agents.get(agent_id)
            result = {"path": self._location_label(agent_id, agent), "kind": f"location:{agent_id.split('.')[0]}",
                      "ok": True}
            try:
                if agent is None:
                    raise HomeAssistantError(texts.text("location_missing", self.language_es, location=agent_id))
                present = {b.backup_id for b in await locations.list_ours(agent)}
                for name in ([base] if base else []) + [folder.name]:
                    if name not in present:
                        await self._upload_one(agent, self.local_root / name)
            except Exception as err:  # noqa: BLE001 - one location failing must not stop the others
                _LOGGER.warning("MementoMori upload to %s failed: %s", agent_id, err)
                result.update(ok=False, error=str(err) or type(err).__name__, error_type=type(err).__name__)
            results.append(result)
        return results

    async def _upload_one(self, agent, folder: Path) -> None:
        tar = self.local_root / f".tmp_{folder.name}.tar"
        try:
            manifest = await self.hass.async_add_executor_job(read_manifest, folder)
            sha = await self.hass.async_add_executor_job(pack_copy, folder, tar)
            size = (await self.hass.async_add_executor_job(tar.stat)).st_size
            async with asyncio.timeout(LOCATION_TIMEOUT):
                await locations.upload(
                    self.hass, agent, tar, backup_id=folder.name,
                    name=remote_name(folder.name, manifest.get("kind", ""), self.language_es),
                    date=manifest.get("created_at") or dt_util.utcnow().isoformat(),
                    size=size, extra=extra_metadata(manifest, sha))
        finally:
            await self.hass.async_add_executor_job(partial(tar.unlink, missing_ok=True))

    async def _download_one(self, agent, backup_id: str, dest_root: Path) -> Path:
        """Download a copy from a location and unpack it (verified) into ``dest_root``."""
        tar = self.local_root / f".tmp_{backup_id}.tar"
        try:
            async with asyncio.timeout(LOCATION_TIMEOUT):
                await locations.download(self.hass, agent, backup_id, tar)
            return await self.hass.async_add_executor_job(unpack_copy, tar, dest_root, backup_id)
        finally:
            await self.hass.async_add_executor_job(partial(tar.unlink, missing_ok=True))

    async def _retention_locations(self, today: date) -> int:
        """Apply the same keeping rules to every chosen location."""
        deleted = 0
        agents = self._location_agents()
        for agent_id in self.locations:
            agent = agents.get(agent_id)
            if agent is None:
                continue
            try:
                refs = [ref for b in await locations.list_ours(agent)
                        if (ref := copy_ref(b.backup_id, b.extra_metadata)) is not None]
                _keep, delete = plan_retention(refs, today, self.policy)
                for name in delete:
                    if name.startswith(PREFIX):
                        await locations.delete(agent, name)
                        deleted += 1
            except Exception as err:  # noqa: BLE001 - try again on the next copy
                _LOGGER.warning("MementoMori clean-up in %s failed: %s", agent_id, err)
        return deleted

    async def _verify_locations(self, local_broken: list[str]) -> tuple[int, list[str], list[str]]:
        """Download every copy from every location and check it like a local one.

        A damaged copy is sent again from the local copy when that one is intact.
        Returns (copies checked, problems left, repaired copies).
        """
        checked, problems, repaired = 0, [], []
        agents = self._location_agents()
        scratch = self.local_root / f".tmp_{PREFIX}verify"
        for agent_id in self.locations:
            agent = agents.get(agent_id)
            label = self._location_label(agent_id, agent)
            if agent is None:
                problems.append(f"{label}: " + texts.text("location_missing", self.language_es, location=agent_id))
                continue
            try:
                backups = await locations.list_ours(agent)
            except Exception as err:  # noqa: BLE001
                problems.append(f"{label}: {err or type(err).__name__}")
                continue
            for backup in backups:
                name = backup.backup_id
                checked += 1
                await self.hass.async_add_executor_job(partial(shutil.rmtree, scratch, ignore_errors=True))
                await self.hass.async_add_executor_job(partial(scratch.mkdir, parents=True))
                problem = None
                try:
                    await self._download_one(agent, name, scratch)
                except Exception as err:  # noqa: BLE001 - a damaged or unreadable copy
                    problem = str(err) or type(err).__name__
                finally:
                    await self.hass.async_add_executor_job(partial(shutil.rmtree, scratch, ignore_errors=True))
                if problem is None:
                    continue
                local = self.local_root / name
                if name not in local_broken and await self.hass.async_add_executor_job(local.is_dir):
                    try:
                        await locations.delete(agent, name)
                        await self._upload_one(agent, local)
                        repaired.append(f"{label}: {name}")
                        continue
                    except Exception as err:  # noqa: BLE001
                        problem = f"{problem}; repair failed: {err or type(err).__name__}"
                problems.append(f"{label}: {name}: {problem}")
        return checked, problems, repaired

    async def _find_in_locations(self, name: str) -> Path | None:
        """Bring a copy that is only in a backup location into the local folder."""
        agents = self._location_agents()
        for agent_id in self.locations:
            agent = agents.get(agent_id)
            if agent is None:
                continue
            try:
                present = {b.backup_id for b in await locations.list_ours(agent)}
                if name in present:
                    return await self._download_one(agent, name, self.local_root)
            except Exception as err:  # noqa: BLE001 - try the next location
                _LOGGER.warning("MementoMori could not fetch %s from %s: %s", name, agent_id, err)
        return None

    async def _locate(self, name: str) -> Path:
        try:
            return await self.hass.async_add_executor_job(self._find_copy, name)
        except HomeAssistantError:
            folder = await self._find_in_locations(name)
            if folder is None:
                raise
            return folder

    async def _retention(self, today: date) -> int:
        def work() -> int:
            deleted = 0
            for root in self.all_roots:
                if not root.is_dir():
                    continue
                _keep, delete = plan_retention(list_copies(root), today, self.policy)
                for name in delete:
                    if name.startswith(PREFIX):  # never anything MementoMori did not make
                        shutil.rmtree(root / name, ignore_errors=True)
                        deleted += 1
            return deleted

        return await self.hass.async_add_executor_job(work)

    # --- verification --------------------------------------------------------------------

    async def async_verify(self) -> dict:
        if self._lock.locked():
            raise HomeAssistantError(texts.text("busy", self.language_es))
        async with self._lock:
            self.running = "verify"
            async_dispatcher_send(self.hass, SIGNAL_UPDATED)
            try:
                began = time.monotonic()
                checked, problems, broken, repaired = await self.hass.async_add_executor_job(
                    _verify_all, self.all_roots, self.local_root)
                if self.locations:
                    r_checked, r_problems, r_repaired = await self._verify_locations(broken)
                    checked += r_checked
                    problems += r_problems
                    repaired += r_repaired
                result = {
                    "finished": dt_util.utcnow().isoformat(),
                    "copies": checked,
                    "repaired": repaired,
                    "problems": len(problems),
                    "details": problems[:50],
                    "broken": broken,
                    "duration": round(time.monotonic() - began, 2),
                }
                self.status["verification"] = result
                if problems:
                    self._notify("verify_failed", count=len(problems),
                                 details="\n".join(f"- {p}" for p in problems[:10]))
                else:
                    persistent_notification.async_dismiss(self.hass, f"{DOMAIN}_verify_failed")
                return result
            finally:
                self.running = None
                await self._save()
                await self._async_refresh_space(remote=True)

    # --- space -----------------------------------------------------------------------------

    async def _async_refresh_space(self, remote: bool = False) -> None:
        space = await self.hass.async_add_executor_job(_space, self.all_roots, self.local_root)
        old = self.space
        agents = self._location_agents() if self.locations else {}
        for agent_id in self.locations:
            key = f"location:{agent_id}"
            if not remote:
                if key in old:
                    space[key] = old[key]
                continue
            agent = agents.get(agent_id)
            item: dict[str, Any] = {"path": self._location_label(agent_id, agent),
                                    "kind": f"location:{agent_id.split('.')[0]}", "ok": agent is not None}
            if agent is not None:
                try:
                    async with asyncio.timeout(120):
                        backups = await locations.list_ours(agent)
                    item.update(names=[b.backup_id for b in backups], copies=len(backups),
                                used_mb=round(sum(b.size for b in backups) / 1e6, 1))
                except Exception as err:  # noqa: BLE001 - shown as not available
                    _LOGGER.debug("MementoMori could not list %s: %s", agent_id, err)
                    item["ok"] = False
            space[key] = item
        self.space = space
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)

    # --- restore ---------------------------------------------------------------------------

    async def async_restore(self, copy: str, apply: bool, only: list[str] | None) -> dict:
        """Plan (and with ``apply``) restore a copy. Takes a full copy first when applying."""
        self._check_copy_name(copy)
        folder = await self._locate(copy)
        header = await self.hass.async_add_executor_job(read_header, folder)
        full_folder, daily_folder = folder, None
        if header["kind"] == "daily":
            # The daily's full, preferably next to it.
            full_folder = folder.parent / header["base"]
            if not await self.hass.async_add_executor_job(full_folder.is_dir):
                full_folder = await self._locate(header["base"])
            daily_folder = folder
        if apply:
            backup = await self.async_backup(force_full=True)
            if not backup.get("name"):
                raise HomeAssistantError(texts.text("no_safety_copy", self.language_es))
        if self._lock.locked():
            raise HomeAssistantError(texts.text("busy", self.language_es))
        async with self._lock:
            self.running = "restore"
            async_dispatcher_send(self.hass, SIGNAL_UPDATED)
            try:
                return await self._restore(full_folder, daily_folder, apply, set(only or []))
            finally:
                self.running = None
                await self._save()

    def _check_copy_name(self, copy: str) -> None:
        if "/" in copy or not (copy.startswith(PREFIX) or copy.startswith("ha-stats_")):
            raise HomeAssistantError(texts.text("bad_copy", self.language_es, copy=copy))

    def _find_copy(self, name: str) -> Path:
        """A copy folder by name: the local folder first, then the other destinations."""
        for root in self.all_roots:
            if (root / name).is_dir():
                return root / name
        raise HomeAssistantError(texts.text("copy_not_found", self.language_es, copy=name))

    async def _restore(self, full: Path, daily: Path | None, apply: bool, only: set[str]) -> dict:
        began = time.monotonic()
        instance = get_instance(self.hass)
        summary: dict[str, Any] = {"applied": apply, "series": [], "errors": []}
        iterator = await self.hass.async_add_executor_job(merged_series, full, daily)
        while (series := await self.hass.async_add_executor_job(next, iterator, None)) is not None:
            if only and series.statistic_id not in only:
                continue
            current = (await self._read([series.statistic_id], EPOCH)).get(series.statistic_id, [])
            first = None
            if current:
                row = current[0]
                first = {"start": dt_util.utc_from_timestamp(row["start"]).isoformat(),
                         "sum": row.get("sum"), "state": row.get("state")}
            plan = plan_series(series, first)
            summary["series"].append(plan.describe())
            if not apply or not plan.writes:
                continue
            try:
                importer = async_add_external_statistics if ":" in plan.statistic_id else async_import_statistics
                for part in chunks(plan.rows):
                    stats = [{**{k: v for k, v in r.items() if k != "start"},
                              "start": datetime.fromisoformat(r["start"])} for r in part]
                    importer(self.hass, dict(plan.metadata), stats)
                if plan.action == "prepend" and plan.metadata["has_sum"] and abs(plan.adjust) > 1e-9:
                    instance.async_adjust_statistics(
                        plan.statistic_id, datetime.fromisoformat(plan.adjust_from), plan.adjust,
                        plan.metadata["unit_of_measurement"])
                await instance.async_block_till_done()
                problem = await self._check_restored(plan)
                if problem:
                    summary["errors"].append({"statistic_id": plan.statistic_id, "error": problem})
            except Exception as err:  # noqa: BLE001 - keep going, report per series
                summary["errors"].append({"statistic_id": plan.statistic_id, "error": str(err)})
        if apply:
            await instance.async_block_till_done()
        counts: dict[str, int] = {}
        for item in summary["series"]:
            counts[item["action"]] = counts.get(item["action"], 0) + 1
        summary["counts"] = counts
        summary["duration"] = round(time.monotonic() - began, 1)
        self.status["last_restore"] = {k: v for k, v in summary.items() if k != "series"} | {
            "finished": dt_util.utcnow().isoformat(), "copy": (daily or full).name}
        return summary

    async def _check_restored(self, plan) -> str | None:
        """Read the series back until the recorder has written it (it works in its own thread).

        Gives up after about a minute and reports what is still wrong.
        """
        problem = None
        for _attempt in range(RESTORE_CHECK_ATTEMPTS):
            problem = await self._restored_problem(plan)
            if problem is None:
                return None
            await asyncio.sleep(1)
            await get_instance(self.hass).async_block_till_done()
        return problem

    async def _restored_problem(self, plan) -> str | None:
        """Imported rows present and, for counters, a smooth join."""
        rows = (await self._read([plan.statistic_id], EPOCH)).get(plan.statistic_id, [])
        starts = {dt_util.utc_from_timestamp(r["start"]).isoformat(): r for r in rows}
        missing = sum(1 for r in plan.rows if r["start"] not in starts)
        if missing:
            return f"{missing} imported rows not found after the import"
        if plan.action == "prepend" and plan.metadata["has_sum"]:
            last = starts[plan.rows[-1]["start"]].get("sum") or 0
            joined = starts.get(plan.adjust_from, {}).get("sum")
            if joined is not None and joined < last - 1e-6:
                return f"counter goes down at {plan.adjust_from} ({last} -> {joined})"
        return None

    # --- download ----------------------------------------------------------------------------

    async def async_prepare_download(self, copy: str | None = None, notify: bool = True) -> str:
        """A temporary link to download a copy as one zip (a daily goes with its full).

        Without ``copy``: the newest full plus its newest daily. A copy that is only
        in a backup location is fetched first.
        """
        if copy is None:
            copies = await self._usable_copies()
            full = latest_full(copies)
            if full is None:
                raise HomeAssistantError(texts.text("nothing_to_download", self.language_es))
            dailies = [c for c in copies if c.kind == "daily" and c.taken > full.taken]
            names = [full.name] + ([dailies[-1].name] if dailies else [])
        else:
            self._check_copy_name(copy)
            header = await self.hass.async_add_executor_job(read_header, await self._locate(copy))
            names = [header["base"], copy] if header.get("kind") == "daily" else [copy]
        folders = [await self._locate(name) for name in names]
        path = await async_create_download(self.hass, folders)
        if notify:
            self._notify("download", link=path, names=", ".join(names))
        return path

    # --- choosing, importing and analysing copies (the options menu) ------------------------

    async def async_all_copies(self) -> dict[str, list[str]]:
        """Every copy MementoMori can reach, newest first: name -> where it is."""
        found: dict[str, list[str]] = {}

        def scan() -> None:
            for root in self.all_roots:
                where = "local" if root == self.local_root else str(root)
                for ref in list_copies(root):
                    found.setdefault(ref.name, []).append(where)

        await self.hass.async_add_executor_job(scan)
        agents = self._location_agents()
        for agent_id in self.locations:
            agent = agents.get(agent_id)
            if agent is None:
                continue
            try:
                async with asyncio.timeout(120):
                    for backup in await locations.list_ours(agent):
                        found.setdefault(backup.backup_id, []).append(self._location_label(agent_id, agent))
            except Exception as err:  # noqa: BLE001 - list what can be reached
                _LOGGER.warning("MementoMori could not list %s: %s", agent_id, err)
        return dict(sorted(found.items(), key=lambda item: _taken_key(item[0]), reverse=True))

    async def async_import_file(self, path: Path) -> list[str]:
        """Copies inside an uploaded .zip or .tar, checked and put in the local folder."""
        return await self.hass.async_add_executor_job(unpack_archive, path, self.local_root)

    async def async_analyze(self, copy: str) -> dict:
        """What restoring ``copy`` would do, without writing anything."""
        summary = await self.async_restore(copy, apply=False, only=None)
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(self.hass)
        missing = sorted(
            item["statistic_id"] for item in summary["series"]
            if ":" not in item["statistic_id"]
            and registry.async_get(item["statistic_id"]) is None and self.hass.states.get(item["statistic_id"]) is None
        )
        writes = [i for i in summary["series"] if i["action"] in ("import_all", "prepend") and i["rows"]]
        return {
            "copy": copy,
            "counts": summary["counts"],
            "series": len(summary["series"]),
            "rows_to_write": sum(i["rows"] for i in writes),
            "missing": missing,
            "errors": summary["errors"],
        }

    def async_restore_in_background(self, copy: str) -> None:
        """Restore for real (after the user confirmed) and report the result in a notification."""

        async def job() -> None:
            try:
                result = await self.async_restore(copy, apply=True, only=None)
            except Exception as err:  # noqa: BLE001 - reported to the user
                _LOGGER.exception("MementoMori restore failed")
                self._notify("restore_failed", copy=copy, error=str(err) or type(err).__name__)
                return
            counts = result.get("counts", {})
            errors = result.get("errors", [])
            self._notify("restore_done", copy=copy, added=counts.get("import_all", 0),
                         completed=counts.get("prepend", 0), present=counts.get("complete", 0),
                         errors=len(errors), details="\n".join(
                             f"- {e['statistic_id']}: {e['error']}" for e in errors[:10]) or "-",
                         minutes=round(result.get("duration", 0) / 60, 1))

        self.hass.async_create_background_task(job(), "mementomori_restore")

    # --- phantom spikes -----------------------------------------------------------------------

    async def _changes(self, ids: list[str], start: datetime, end: datetime, period: str = "hour"):
        rows = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period, self.hass, start, end, set(ids), period, None, {"change"})
        return {sid: [(dt_util.utc_from_timestamp(r["start"]), r.get("change")) for r in rows.get(sid, [])]
                for sid in ids}

    async def async_find_spikes(self) -> list[Proposal]:
        """Impossible hours in the counters, newest first, each with its proposed fix (writes nothing)."""
        metadata = {sid: m for sid, m in (await self._metadata()).items() if m.get("has_sum")}
        ids = sorted(metadata)
        end = dt_util.utcnow()
        found, refs = [], {}
        for index in range(0, len(ids), READ_BATCH):  # one batch at a time: memory on a Pi
            batch = ids[index : index + READ_BATCH]
            for sid, hours in (await self._changes(batch, EPOCH, end)).items():
                refs[sid] = reference([c for _, c in hours if c is not None])
                found += find_spikes(sid, hours)
        found.sort(key=lambda spike: spike.start, reverse=True)
        proposals = []
        for spike in found[:MAX_SPIKES]:
            unit = metadata[spike.statistic_id].get("unit_of_measurement")
            peers = [sid for sid, m in metadata.items() if m.get("unit_of_measurement") == unit]
            window = await self._changes(peers, spike.start - HOUR * TWIN_WINDOW_HOURS,
                                         spike.start + HOUR * (TWIN_WINDOW_HOURS + 1))
            hours = {sid: {t: c for t, c in rows if c is not None} for sid, rows in window.items()}
            own = hours.pop(spike.statistic_id, {})
            twin = find_twin(spike, own, hours, refs)
            wanted = [spike.statistic_id] + ([twin] if twin else [])
            slots = await self._changes(wanted, spike.start, spike.start + HOUR, "5minute")
            own_slots = [(t, c or 0.0) for t, c in slots.get(spike.statistic_id, [])]
            twin_slots = {t: c or 0.0 for t, c in slots.get(twin, [])} if twin else None
            if not own_slots or abs(sum(c for _, c in own_slots) - spike.change) > 1e-6 * max(1.0, abs(spike.change)):
                own_slots, twin_slots = None, None  # 5-minute data gone or already different: fix the hour
            proposal = propose(spike, own, twin, hours.get(twin) if twin else None, own_slots, twin_slots)
            proposal.unit = unit
            proposals.append(proposal)
        return proposals

    async def async_fix_spikes(self, fixes: list[tuple[Proposal, str]]) -> dict:
        """Apply the chosen fixes (``precise`` or ``estimated``). Takes a full copy first."""
        backup = await self.async_backup(force_full=True)
        if not backup.get("name"):
            raise HomeAssistantError(texts.text("no_safety_copy", self.language_es))
        if self._lock.locked():
            raise HomeAssistantError(texts.text("busy", self.language_es))
        async with self._lock:
            self.running = "repair"
            async_dispatcher_send(self.hass, SIGNAL_UPDATED)
            try:
                instance = get_instance(self.hass)
                metadata = await self._metadata()
                errors, fixed = [], []
                for proposal, choice in fixes:
                    try:
                        instance.async_adjust_statistics(
                            proposal.statistic_id, proposal.adjust_from, proposal.adjustment(choice),
                            metadata[proposal.statistic_id]["unit_of_measurement"])
                        fixed.append((proposal, choice))
                    except Exception as err:  # noqa: BLE001 - reported per spike
                        errors.append({"statistic_id": proposal.statistic_id, "error": str(err)})
                await instance.async_block_till_done()
                for proposal, choice in fixed:
                    problem = await self._check_fixed(proposal, choice)
                    if problem:
                        errors.append({"statistic_id": proposal.statistic_id, "error": problem})
                result = {"fixed": len(fixed) - len(errors), "errors": errors, "copy": backup["name"]}
                self.status["last_repair"] = result | {"finished": dt_util.utcnow().isoformat()}
                return result
            finally:
                self.running = None
                await self._save()

    async def _check_fixed(self, proposal: Proposal, choice: str) -> str | None:
        """Read the hour back until the recorder has written the fix."""
        target = proposal.precise if choice == "precise" else proposal.estimated
        value = None
        for _attempt in range(RESTORE_CHECK_ATTEMPTS):
            rows = (await self._changes([proposal.statistic_id], proposal.hour, proposal.hour + HOUR))
            value = next((c for t, c in rows[proposal.statistic_id] if t == proposal.hour), None)
            if value is not None and abs(value - target) <= 1e-6 * max(1.0, abs(target)) + 1e-6:
                return None
            await asyncio.sleep(1)
            await get_instance(self.hass).async_block_till_done()
        return f"{proposal.hour.isoformat()}: {value} instead of {target}"

    def async_fix_spikes_in_background(self, fixes: list[tuple[Proposal, str]]) -> None:
        async def job() -> None:
            try:
                result = await self.async_fix_spikes(fixes)
            except Exception as err:  # noqa: BLE001 - reported to the user
                _LOGGER.exception("MementoMori spike fix failed")
                self._notify("repair_failed", error=str(err) or type(err).__name__)
                return
            self._notify("repair_done", fixed=result["fixed"], copy=result["copy"],
                         errors=len(result["errors"]), details="\n".join(
                             f"- {e['statistic_id']}: {e['error']}" for e in result["errors"][:10]) or "-")

        self.hass.async_create_background_task(job(), "mementomori_repair")

    # --- performance report (beta only) ---------------------------------------------------

    async def async_report(self) -> dict:
        hardware = await self.hass.async_add_executor_job(_hardware)
        installation = None
        try:
            from homeassistant.helpers.system_info import async_get_system_info

            info = await async_get_system_info(self.hass)
            installation = info.get("installation_type")
            hardware.setdefault("arch", info.get("arch"))
        except Exception:  # noqa: BLE001 - optional information
            pass
        try:
            from homeassistant.components.hassio import get_os_info

            os_info = get_os_info(self.hass) or {}
            hardware["data_disk"] = disk_kind(os_info.get("data_disk"))
            hardware.setdefault("board", os_info.get("board"))
        except Exception:  # noqa: BLE001 - not on Home Assistant OS
            pass
        report = build_report(
            integration=DOMAIN,
            version=self.version,
            ha_version=_ha_version(),
            installation_type=installation,
            hardware=hardware,
            runs=self.status.get("runs", []),
            destinations=list(self.space.values()),
            verification=self.status.get("verification"),
        )
        text = report_text(report)
        self._notify("report", report=text, link=form_link(report))
        return report


# --- helpers run in the executor --------------------------------------------------------------


def _taken_key(name: str) -> tuple[str, int]:
    """Sort key for copy names: date and time, and a daily after a full of the same minute."""
    return name.removeprefix(PREFIX).rsplit("_", 1)[0], name.endswith("_daily")


def copy_end(now: datetime) -> datetime:
    """First hour a copy started at ``now`` leaves out.

    Home Assistant writes an hour's statistics a few minutes after the hour ends;
    with a 15-minute margin the newest hour in a copy is always a finished one.
    """
    return (now - timedelta(minutes=15)).replace(minute=0, second=0, microsecond=0)


def _ha_version() -> str:
    from homeassistant.const import __version__

    return __version__


def _row_values(series: Series, cutoff: str) -> dict | None:
    cut = datetime.fromisoformat(cutoff)
    for row in series.rows:
        start = row["start"]
        moment = dt_util.utc_from_timestamp(start) if isinstance(start, (int, float)) else datetime.fromisoformat(start)
        if moment == cut:
            return {k: v for k, v in row.items() if k != "start"}
    return None


async def _aiter_list(items):
    for item in items:
        yield item


def _size_mb(folder: Path) -> float:
    return sum(p.stat().st_size for p in folder.iterdir() if p.is_file()) / 1e6


def _clean_temporary(roots: list[Path]) -> None:
    """Remove our own half-written folders left by a crash or power cut."""
    for root in roots:
        if root.is_dir():
            for path in root.glob(f".tmp_{PREFIX}*"):
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink(missing_ok=True)


def _verify_all(roots: list[Path], local: Path) -> tuple[int, list[str], list[str], list[str]]:
    """Check every copy everywhere.

    A damaged copy in another folder is copied again from the local folder when
    the local one is intact (only MementoMori's own copies are ever replaced).
    Returns (copies checked, problems left, damaged local copies, repaired copies).
    """
    checked, problems, broken, repaired = 0, [], [], []
    local_ok: dict[str, bool] = {}

    def intact_locally(name: str) -> bool:
        if name not in local_ok:
            local_ok[name] = (local / name).is_dir() and not verify_copy(local / name)
        return local_ok[name]

    for root in roots:
        if not root.is_dir():
            problems.append(f"{root}: folder not available")
            continue
        for copy in list_copies(root):
            checked += 1
            found = verify_copy(root / copy.name)
            if root == local:
                local_ok[copy.name] = not found
                if found:
                    broken.append(copy.name)
            elif found and intact_locally(copy.name):
                try:
                    mirror_copy(local / copy.name, root)
                    if not verify_copy(root / copy.name):
                        repaired.append(str(root / copy.name))
                        continue
                except (OSError, ValueError) as err:
                    found = [*found, f"repair failed: {err}"]
            problems.extend(f"{root / copy.name}: {problem}" for problem in found)
    return checked, problems, broken, repaired


def _kind_of(path: Path, local: Path) -> str:
    if path == local:
        return "local"
    text = str(path)
    if text.startswith("/media"):
        return "media"
    if text.startswith("/share"):
        return "share"
    if text.startswith("/backup"):
        return "backup"
    return "other"


def _space(roots: list[Path], local: Path) -> dict[str, dict]:
    result = {}
    for root in roots:
        item: dict[str, Any] = {"path": str(root), "kind": _kind_of(root, local), "ok": root.is_dir()}
        if item["ok"]:
            try:
                usage = shutil.disk_usage(root)
                copies = list_copies(root)
                item.update(
                    names=[c.name for c in copies],
                    total_gb=round(usage.total / 1e9, 2),
                    free_gb=round(usage.free / 1e9, 2),
                    copies=len(copies),
                    used_mb=round(sum(_size_mb(root / c.name) for c in copies), 1),
                )
            except OSError:
                item["ok"] = False
        result[str(root)] = item
    return result


def _read_text(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return None


def _hardware() -> dict:
    cpu, cores = cpu_from_cpuinfo(_read_text("/proc/cpuinfo"))
    return {
        "board": board_from_device_tree(_read_text("/proc/device-tree/model")),
        "cpu": cpu,
        "cores": cores or os.cpu_count(),
        "memory_gb": memory_gb(_read_text("/proc/meminfo")),
        "arch": os.uname().machine,
    }
