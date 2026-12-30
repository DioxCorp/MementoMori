"""Download a copy from the browser: a zip served through a signed, temporary link.

The link is signed by Home Assistant (``async_sign_path``): it works for one
hour and only for this installation's authenticated users. The zip is built in
a private temporary folder and removed when the link expires.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import zipfile
from datetime import timedelta
from pathlib import Path

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.components.http.auth import async_sign_path
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.http import KEY_HASS

from .const import DOMAIN

URL = f"/api/{DOMAIN}/download/{{token}}"
LINK_LIFETIME = timedelta(hours=1)
_KEY = f"{DOMAIN}_downloads"


def _build_zip(folders: list[Path]) -> Path:
    folder = Path(tempfile.mkdtemp(prefix=f"{DOMAIN}_"))
    target = folder / f"{folders[-1].name}.zip"
    # The files inside are already compressed: store them as they are.
    with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as archive:
        for copy in folders:
            for path in sorted(copy.iterdir()):
                if path.is_file():
                    archive.write(path, f"{copy.name}/{path.name}")
    os.chmod(target, 0o600)
    return target


async def async_create_download(hass: HomeAssistant, folders: list[Path]) -> str:
    """Build the zip of these copy folders and return a signed link to it."""
    downloads: dict[str, Path] = hass.data.setdefault(_KEY, {})
    if not hass.data.get(f"{_KEY}_view"):
        hass.http.register_view(DownloadView())
        hass.data[f"{_KEY}_view"] = True
    target = await hass.async_add_executor_job(_build_zip, folders)
    token = os.urandom(16).hex()
    downloads[token] = target

    @callback
    def _expire(_now) -> None:
        path = downloads.pop(token, None)
        if path is not None:
            hass.async_add_executor_job(shutil.rmtree, path.parent, True)

    timers: list = hass.data.setdefault(f"{_KEY}_timers", [])
    timers.append(async_call_later(hass, LINK_LIFETIME.total_seconds(), _expire))
    return async_sign_path(hass, URL.format(token=token), LINK_LIFETIME)


@callback
def async_cancel_downloads(hass: HomeAssistant) -> None:
    """Forget every pending link and remove its zip (when MementoMori is unloaded)."""
    for cancel in hass.data.pop(f"{_KEY}_timers", []):
        cancel()
    for path in hass.data.pop(_KEY, {}).values():
        hass.async_add_executor_job(shutil.rmtree, path.parent, True)


class DownloadView(HomeAssistantView):
    url = URL
    name = f"api:{DOMAIN}:download"
    requires_auth = True

    async def get(self, request: web.Request, token: str) -> web.StreamResponse:
        path = request.app[KEY_HASS].data.get(_KEY, {}).get(token)
        if path is None or not path.is_file():
            raise web.HTTPNotFound
        return web.FileResponse(path, headers={"Content-Disposition": f'attachment; filename="{path.name}"'})
