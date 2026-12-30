"""Home Assistant backup locations (backup agents) used as MementoMori destinations.

Only the public API of the ``backup`` integration is used: ``async_get_manager``
and the ``BackupAgent`` methods. Every official location (Google Drive, SFTP,
OneDrive, WebDAV...) works the same way through it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .core.remote import is_ours

# Locations never offered: Home Assistant's own disk (MementoMori already keeps
# its copies there) and Home Assistant Cloud, which keeps a single backup and
# would lose the user's real backup to make room.
_EXCLUDED_DOMAINS = {"backup", "cloud"}
_CHUNK = 1024 * 1024


def _manager(hass: HomeAssistant):
    from homeassistant.components.backup import async_get_manager

    try:
        return async_get_manager(hass)
    except (KeyError, HomeAssistantError):  # backup integration not loaded
        return None


def available(hass: HomeAssistant) -> dict[str, Any]:
    """Locations that can hold MementoMori copies, by agent id."""
    manager = _manager(hass)
    if manager is None:
        return {}
    local = set(getattr(manager, "local_backup_agents", {}))
    return {
        agent_id: agent
        for agent_id, agent in manager.backup_agents.items()
        if agent_id not in local and agent.domain not in _EXCLUDED_DOMAINS
        and not agent_id.endswith(".local")
    }


def label(agent, hass: HomeAssistant | None = None) -> str:
    """What the user sees for a location: its name and the integration that provides it."""
    name = getattr(agent, "name", "") or agent.agent_id
    provider = agent.domain
    if hass is not None:
        from homeassistant.loader import async_get_loaded_integration

        try:
            provider = async_get_loaded_integration(hass, agent.domain).name
        except Exception:  # noqa: BLE001 - keep the domain
            pass
    return name if provider.lower() in name.lower() else f"{name} ({provider})"


async def list_ours(agent) -> list:
    """MementoMori uploads in a location (``AgentBackup`` objects), oldest first."""
    backups = await agent.async_list_backups()
    return sorted((b for b in backups if is_ours(b.backup_id, b.extra_metadata)), key=lambda b: b.backup_id)


async def upload(hass: HomeAssistant, agent, tar_path: Path, *, backup_id: str, name: str,
                 date: str, size: int, extra: dict[str, str]) -> None:
    from homeassistant.components.backup import AgentBackup

    backup = AgentBackup(
        addons=[], backup_id=backup_id, date=date, database_included=False,
        extra_metadata=extra, folders=[], homeassistant_included=False,
        homeassistant_version=None, name=name, protected=False, size=size,
    )

    async def open_stream() -> AsyncIterator[bytes]:
        return _read_file(hass, tar_path)

    await agent.async_upload_backup(open_stream=open_stream, backup=backup, on_progress=_ignore)


async def download(hass: HomeAssistant, agent, backup_id: str, tar_path: Path) -> None:
    stream = await agent.async_download_backup(backup_id)
    handle = await hass.async_add_executor_job(open, tar_path, "wb")
    try:
        buffer = bytearray()
        async for chunk in stream:
            buffer.extend(chunk)
            if len(buffer) >= _CHUNK:
                await hass.async_add_executor_job(handle.write, bytes(buffer))
                buffer.clear()
        if buffer:
            await hass.async_add_executor_job(handle.write, bytes(buffer))
    finally:
        await hass.async_add_executor_job(handle.close)


async def delete(agent, backup_id: str) -> None:
    await agent.async_delete_backup(backup_id)


async def _read_file(hass: HomeAssistant, path: Path) -> AsyncIterator[bytes]:
    handle = await hass.async_add_executor_job(open, path, "rb")
    try:
        while chunk := await hass.async_add_executor_job(handle.read, _CHUNK):
            yield chunk
    finally:
        await hass.async_add_executor_job(handle.close)


def _ignore(**_kwargs: Any) -> None:
    """Upload progress is not shown."""
