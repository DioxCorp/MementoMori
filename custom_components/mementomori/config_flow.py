"""Config flow (time, folders, backup locations) and the options menu (settings, download, restore, spikes)."""

from __future__ import annotations

import asyncio
import os
import shutil
from functools import partial
from pathlib import Path
from datetime import timedelta
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.util import dt as dt_util

from . import locations, texts
from .const import CONF_DESTINATIONS, CONF_LOCATIONS, CONF_TIME, DEFAULT_TIME, DOMAIN, LOCAL_FOLDER, NAME


def _schema(hass: HomeAssistant, current: dict[str, Any]) -> vol.Schema:
    fields: dict[Any, Any] = {
        vol.Required(CONF_TIME, default=current.get(CONF_TIME, DEFAULT_TIME)): selector.TimeSelector(),
        vol.Optional(CONF_DESTINATIONS, default=current.get(CONF_DESTINATIONS, [])): selector.TextSelector(
            selector.TextSelectorConfig(multiple=True)
        ),
    }
    options = [
        selector.SelectOptionDict(value=agent_id, label=locations.label(agent, hass))
        for agent_id, agent in sorted(locations.available(hass).items())
    ]
    chosen = list(current.get(CONF_LOCATIONS, []))
    # A chosen location whose integration is not loaded right now stays in the list.
    options += [selector.SelectOptionDict(value=a, label=a) for a in chosen if a not in {o["value"] for o in options}]
    if options:
        fields[vol.Optional(CONF_LOCATIONS, default=chosen)] = selector.SelectSelector(
            selector.SelectSelectorConfig(options=options, multiple=True, mode=selector.SelectSelectorMode.LIST)
        )
    return vol.Schema(fields)


def _check(hass: HomeAssistant, user_input: dict[str, Any]) -> tuple[dict, dict[str, str]]:
    """Clean the folder list; folders must exist and be writable, and not be the local one."""
    local = os.path.realpath(hass.config.path(LOCAL_FOLDER))
    folders: list[str] = []
    for raw in user_input.get(CONF_DESTINATIONS) or []:
        folder = (raw or "").strip().rstrip("/")
        if not folder or folder in folders:
            continue
        if not os.path.isabs(folder):
            return user_input, {CONF_DESTINATIONS: "not_absolute"}
        real = os.path.realpath(folder)
        if real == local or real.startswith(local + os.sep):
            return user_input, {CONF_DESTINATIONS: "is_local"}
        if not os.path.isdir(folder) or not os.access(folder, os.W_OK):
            return user_input, {CONF_DESTINATIONS: "not_writable"}
        folders.append(folder)
    return {
        CONF_TIME: user_input[CONF_TIME],
        CONF_DESTINATIONS: folders,
        CONF_LOCATIONS: list(dict.fromkeys(user_input.get(CONF_LOCATIONS) or [])),
    }, {}


class MementoMoriConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data, errors = await self.hass.async_add_executor_job(_check, self.hass, user_input)
            if not errors:
                return self.async_create_entry(title=NAME, data={}, options=data)
        current = user_input or {}
        return self.async_show_form(
            step_id="user",
            data_schema=_schema(self.hass, current),
            errors=errors,
            description_placeholders={"local": self.hass.config.path(LOCAL_FOLDER)},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return MementoMoriOptionsFlow()


class MementoMoriOptionsFlow(OptionsFlow):
    """Menu: settings, download a copy, restore the history (analysed and confirmed first)."""

    def __init__(self) -> None:
        self._copy: str | None = None
        self._upload: str | None = None
        self._analysis: dict | None = None
        self._task: asyncio.Task | None = None
        self._error: str | None = None
        self._spikes: list = []
        self._fixes: list = []

    @property
    def _manager(self):
        return self.config_entry.runtime_data

    @property
    def _es(self) -> bool:
        return (self.hass.config.language or "en").lower().startswith("es")

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["settings", "download", "restore", "spikes"])

    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data, errors = await self.hass.async_add_executor_job(_check, self.hass, user_input)
            if not errors:
                return self.async_create_entry(data=data)
        current = user_input or self.config_entry.options
        return self.async_show_form(
            step_id="settings",
            data_schema=_schema(self.hass, current),
            errors=errors,
            description_placeholders={"local": self.hass.config.path(LOCAL_FOLDER)},
        )

    async def _copy_options(self) -> list[selector.SelectOptionDict]:
        copies = await self._manager.async_all_copies()
        return [selector.SelectOptionDict(value=name, label=texts.copy_label(name, where, self._es))
                for name, where in copies.items()]

    async def async_step_download(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                link = await self._manager.async_prepare_download(user_input["copy"], notify=False)
            except Exception as err:  # noqa: BLE001 - shown in the form
                errors["base"] = "failed"
                self._error = str(err)
            else:
                return self.async_abort(reason="download_ready",
                                        description_placeholders={"link": link, "copy": user_input["copy"]})
        options = await self._copy_options()
        if not options:
            return self.async_abort(reason="no_copies")
        return self.async_show_form(
            step_id="download",
            data_schema=vol.Schema({vol.Required("copy", default=options[0]["value"]): selector.SelectSelector(
                selector.SelectSelectorConfig(options=options, mode=selector.SelectSelectorMode.DROPDOWN))}),
            errors=errors,
            description_placeholders={"error": f"\n\n❌ {self._error}" if self._error else ""},
        )

    async def async_step_restore(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if self._manager.running:
                errors["base"] = "busy"
            elif user_input.get("file"):
                self._upload, self._copy = user_input["file"], None
                return await self.async_step_analyze()
            elif user_input.get("copy"):
                self._upload, self._copy = None, user_input["copy"]
                return await self.async_step_analyze()
            else:
                errors["base"] = "choose_copy"
        options = await self._copy_options()
        fields: dict[Any, Any] = {}
        if options:
            fields[vol.Optional("copy")] = selector.SelectSelector(
                selector.SelectSelectorConfig(options=options, mode=selector.SelectSelectorMode.DROPDOWN))
        fields[vol.Optional("file")] = selector.FileSelector(selector.FileSelectorConfig(accept=".zip,.tar"))
        return self.async_show_form(step_id="restore", data_schema=vol.Schema(fields), errors=errors)

    async def async_step_analyze(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Read the copy and work out what a restore would do (can take a minute)."""
        if self._task is None:
            self._task = self.hass.async_create_task(self._analyze())
        if not self._task.done():
            return self.async_show_progress(step_id="analyze", progress_action="analyzing",
                                            progress_task=self._task)
        task, self._task = self._task, None
        try:
            self._analysis = task.result()
        except Exception as err:  # noqa: BLE001 - shown to the user
            self._error = str(err) or type(err).__name__
            return self.async_show_progress_done(next_step_id="analyze_failed")
        return self.async_show_progress_done(next_step_id="confirm")

    async def _analyze(self) -> dict:
        if self._upload:
            from homeassistant.components.file_upload import process_uploaded_file

            def take() -> Path:
                # The uploaded file lives only for this call: keep a private copy to unpack.
                with process_uploaded_file(self.hass, self._upload) as path:
                    target = self._manager.local_root / f".tmp_mementomori_upload{path.suffix or '.bin'}"
                    shutil.copyfile(path, target)
                    return target

            target = await self.hass.async_add_executor_job(take)
            try:
                names = await self._manager.async_import_file(target)
            except ValueError as err:
                raise ValueError(texts.text("bad_file", self._es, error=err)) from err
            finally:
                await self.hass.async_add_executor_job(partial(target.unlink, missing_ok=True))
            self._copy = names[-1]  # a daily (newest) restores with its full
        return await self._manager.async_analyze(self._copy)

    async def async_step_analyze_failed(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_abort(reason="analyze_failed", description_placeholders={"error": self._error or ""})

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None and "confirm" in user_input:
            if not user_input.get("confirm"):
                return self.async_abort(reason="restore_cancelled")
            if self._manager.running:
                return self.async_abort(reason="busy")
            self._manager.async_restore_in_background(self._copy)
            return self.async_abort(reason="restore_started", description_placeholders={"copy": self._copy})
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({vol.Required("confirm", default=False): selector.BooleanSelector()}),
            description_placeholders={"analysis": texts.analysis_text(self._analysis, self._es)},
        )

    # --- phantom spikes ---------------------------------------------------------------

    async def async_step_spikes(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Look for impossible hours in the counters (reads only)."""
        if self._task is None:
            if self._manager.running:
                return self.async_abort(reason="busy")
            self._task = self.hass.async_create_task(self._manager.async_find_spikes())
        if not self._task.done():
            return self.async_show_progress(step_id="spikes", progress_action="scanning", progress_task=self._task)
        task, self._task = self._task, None
        try:
            self._spikes = task.result()
        except Exception as err:  # noqa: BLE001 - shown to the user
            self._error = str(err) or type(err).__name__
            return self.async_show_progress_done(next_step_id="spikes_failed")
        return self.async_show_progress_done(next_step_id="spikes_choose" if self._spikes else "no_spikes")

    async def async_step_spikes_failed(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_abort(reason="scan_failed", description_placeholders={"error": self._error or ""})

    async def async_step_no_spikes(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_abort(reason="no_spikes")

    def _name(self, statistic_id: str | None) -> str:
        state = self.hass.states.get(statistic_id) if statistic_id else None
        return (state and state.attributes.get("friendly_name")) or statistic_id or ""

    def _spike_texts(self, index: int, proposal) -> tuple[str, dict[str, str]]:
        """Heading and choice labels of one spike."""
        start = dt_util.as_local(proposal.hour)
        when = f"{start:%d-%m-%Y %H:%M}–{start + timedelta(hours=1):%H:%M}"
        fmt = partial(texts.amount, unit=proposal.unit, spanish=self._es)
        heading = texts.spike_heading(index, self._name(proposal.statistic_id), when, fmt(proposal.recorded), self._es)
        choices = texts.spike_choices(None if proposal.precise is None else fmt(proposal.precise),
                                      self._name(proposal.twin), fmt(proposal.estimated), self._es)
        return heading, choices

    async def async_step_spikes_choose(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None and any(k.startswith("spike_") for k in user_input):
            self._fixes = [(p, user_input.get(f"spike_{i}", "skip")) for i, p in enumerate(self._spikes, 1)]
            self._fixes = [(p, choice) for p, choice in self._fixes if choice in ("precise", "estimated")]
            if not self._fixes:
                return self.async_abort(reason="repair_cancelled")
            return await self.async_step_spikes_confirm()
        fields: dict[Any, Any] = {}
        headings = []
        for index, proposal in enumerate(self._spikes, 1):
            heading, choices = self._spike_texts(index, proposal)
            headings.append(heading)
            options = [selector.SelectOptionDict(value=k, label=v) for k, v in choices.items()]
            fields[vol.Required(f"spike_{index}", default=options[0]["value"])] = selector.SelectSelector(
                selector.SelectSelectorConfig(options=options, mode=selector.SelectSelectorMode.LIST))
        return self.async_show_form(step_id="spikes_choose", data_schema=vol.Schema(fields),
                                    description_placeholders={"spikes": "\n\n".join(headings)})

    async def async_step_spikes_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None and "confirm" in user_input:
            if not user_input.get("confirm"):
                return self.async_abort(reason="repair_cancelled")
            if self._manager.running:
                return self.async_abort(reason="busy")
            self._manager.async_fix_spikes_in_background(self._fixes)
            return self.async_abort(reason="repair_started")
        lines = []
        for index, (proposal, choice) in enumerate(self._fixes, 1):
            heading, choices = self._spike_texts(index, proposal)
            lines.append(f"- {heading} → {choices[choice]}")
        return self.async_show_form(
            step_id="spikes_confirm",
            data_schema=vol.Schema({vol.Required("confirm", default=False): selector.BooleanSelector()}),
            description_placeholders={"fixes": "\n".join(lines)},
        )
