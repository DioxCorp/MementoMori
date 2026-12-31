"""Texts MementoMori writes itself (notifications, errors, CSV headers), in English and Spanish.

Entity names, the config flow and services use Home Assistant's translations
(``translations/*.json``); these are the texts built at run time.
"""

from __future__ import annotations

_TEXTS = {
    "busy": ("Another MementoMori job is running; try again when it finishes.",
             "Ya hay una tarea de MementoMori en marcha; inténtalo cuando termine."),
    "no_space": ("Not enough free space: about {need} MB needed, {free} MB free. No copy was written and "
                 "no copy was deleted.",
                 "No hay espacio libre suficiente: hacen falta unos {need} MB y quedan {free} MB. No se ha "
                 "escrito la copia ni se ha borrado ninguna."),
    "bad_copy": ("{copy} is not a MementoMori copy.", "{copy} no es una copia de MementoMori."),
    "copy_not_found": ("Copy {copy} was not found in any destination.",
                       "No se encuentra la copia {copy} en ningún destino."),
    "nothing_to_download": ("There is no full copy to download yet.", "Todavía no hay ninguna copia completa que descargar."),
    "location_missing": ("The backup location {location} is not available (is its integration set up and working?).",
                         "El destino {location} no está disponible (¿está su integración instalada y funcionando?)."),
    "bad_file": ("The file is not a MementoMori copy or is damaged: {error}",
                 "El fichero no es una copia de MementoMori o está dañado: {error}"),
    "no_safety_copy": ("The safety copy before restoring failed, so nothing was restored.",
                       "Ha fallado la copia de seguridad previa, así que no se ha restaurado nada."),
}

_NOTIFICATIONS = {
    "backup_failed": (
        ("MementoMori: copy failed", "The energy history copy failed:\n\n`{error}`\n\nThe previous copies are untouched."),
        ("MementoMori: la copia ha fallado", "La copia del histórico de energía ha fallado:\n\n`{error}`\n\n"
         "Las copias anteriores siguen intactas."),
    ),
    "destination_failed": (
        ("MementoMori: copy not saved everywhere",
         "The copy was made, but it could not be saved in {count} destination(s):\n\n{errors}"),
        ("MementoMori: copia no guardada en todos los sitios",
         "La copia se ha hecho, pero no se ha podido guardar en {count} destino(s):\n\n{errors}"),
    ),
    "verify_failed": (
        ("MementoMori: damaged or missing copies",
         "The weekly check found {count} problem(s):\n\n{details}\n\nThe damaged copies will not be used as a base."),
        ("MementoMori: copias dañadas o que faltan",
         "La comprobación semanal ha encontrado {count} problema(s):\n\n{details}\n\n"
         "Las copias dañadas no se usarán como base."),
    ),
    "shrank": (
        ("MementoMori: the history got smaller",
         "The new full copy has {now} rows; the most complete one had {before}. If Home Assistant was "
         "reinstalled or its database was damaged, restore the history from a MementoMori copy. The most "
         "complete copy is never deleted. Copies go on as usual."),
        ("MementoMori: el histórico ha encogido",
         "La copia completa nueva tiene {now} filas; la más completa tenía {before}. Si Home Assistant se ha "
         "reinstalado o su base de datos se ha dañado, restaura el histórico desde una copia de MementoMori. "
         "La copia más completa no se borra nunca. Las copias siguen con normalidad."),
    ),
    "download": (
        ("MementoMori: copy ready to download",
         "[Download the copy]({link}) ({names}). The link works for one hour, only for users of this Home "
         "Assistant. Keep the file somewhere other than this machine."),
        ("MementoMori: copia lista para descargar",
         "[Descarga la copia]({link}) ({names}). El enlace sirve durante una hora y solo para usuarios de este "
         "Home Assistant. Guarda el fichero en otro sitio que no sea esta máquina."),
    ),
    "restore_done": (
        ("MementoMori: history restored",
         "Copy {copy} restored in {minutes} min.\n\n- Series added complete: {added}\n- Series completed with older "
         "hours: {completed}\n- Series already complete: {present}\n- Series with problems: {errors}\n\n{details}\n\n"
         "A full copy of the history as it was before was taken first."),
        ("MementoMori: histórico restaurado",
         "Copia {copy} restaurada en {minutes} min.\n\n- Series añadidas enteras: {added}\n- Series completadas con "
         "horas antiguas: {completed}\n- Series que ya estaban completas: {present}\n- Series con problemas: {errors}"
         "\n\n{details}\n\nAntes de empezar se hizo una copia completa del histórico tal como estaba."),
    ),
    "restore_failed": (
        ("MementoMori: restore failed", "Restoring {copy} failed:\n\n`{error}`"),
        ("MementoMori: la restauración ha fallado", "La restauración de {copy} ha fallado:\n\n`{error}`"),
    ),
    "repair_done": (
        ("MementoMori: spikes fixed",
         "Spikes fixed: **{fixed}**. Problems: {errors}\n\n{details}\n\nCopy taken just before: `{copy}` "
         "(restore it to undo)."),
        ("MementoMori: picos corregidos",
         "Picos corregidos: **{fixed}**. Problemas: {errors}\n\n{details}\n\nCopia hecha justo antes: `{copy}` "
         "(restáurala para deshacer)."),
    ),
    "repair_failed": (
        ("MementoMori: fixing spikes failed", "Fixing the spikes failed:\n\n`{error}`"),
        ("MementoMori: la corrección de picos ha fallado", "La corrección de picos ha fallado:\n\n`{error}`"),
    ),
    "report": (
        ("MementoMori: performance report (beta)",
         "Thank you for helping! This report holds only versions, simplified hardware, sizes and timings: no "
         "energy data, names, paths or location.\n\n[Open the form with the report filled in]({link}) and "
         "press Submit, or copy this text into the form:\n\n```\n{report}\n```"),
        ("MementoMori: informe de rendimiento (beta)",
         "¡Gracias por ayudar! Este informe solo contiene versiones, hardware simplificado, tamaños y tiempos: "
         "ni datos de energía, ni nombres, ni rutas, ni ubicación.\n\n[Abre el formulario con el informe ya "
         "rellenado]({link}) y pulsa Enviar, o copia este texto en el formulario:\n\n```\n{report}\n```"),
    ),
}


def copy_label(name: str, where: list[str], spanish: bool) -> str:
    """'2026-12-30 20.54 · full · here, Google Drive' for the copy lists."""
    from .core.schedule import parse_name

    ref = parse_name(name)
    if ref is None:
        head = name
    else:
        kind = {"full": ("full", "completa"), "daily": ("daily", "diaria")}[ref.kind][1 if spanish else 0]
        head = f"{ref.taken:%Y-%m-%d %H.%M} · {kind}"
    here = "esta máquina" if spanish else "this machine"
    places = ", ".join(here if w == "local" else w for w in where)
    return f"{head} · {places}"


def analysis_text(analysis: dict, spanish: bool) -> str:
    """The analysis of a copy before restoring, as Markdown."""
    counts = analysis["counts"]
    missing = analysis["missing"]
    errors = analysis["errors"]
    if spanish:
        lines = [
            f"**Copia {analysis['copy']}**: {analysis['series']} series.",
            "",
            f"- Se añadirán enteras (Home Assistant no tiene nada): **{counts.get('import_all', 0)}**",
            f"- Se completarán con horas más antiguas: **{counts.get('prepend', 0)}**",
            f"- Ya están completas, no se tocan: **{counts.get('complete', 0)}**",
            f"- Sin datos en la copia: **{counts.get('empty', 0)}**",
            f"- Filas que se escribirán: **{analysis['rows_to_write']:,}**".replace(",", "."),
        ]
        if missing:
            lines += ["", f"⚠️ **{len(missing)} series son de entidades que ya no existen** en este Home Assistant "
                      "(¿renombradas o quitadas?). Se restaurarán con su nombre antiguo:"]
            lines += [f"  - `{sid}`" for sid in missing[:15]]
            if len(missing) > 15:
                lines.append(f"  - … y {len(missing) - 15} más")
        if errors:
            lines += ["", f"❌ **{len(errors)} problemas** al leer la copia:"]
            lines += [f"  - `{e['statistic_id']}`: {e['error']}" for e in errors[:10]]
        lines += ["", "Nunca se sobrescriben las horas que Home Assistant grabó él mismo. Antes de escribir se hace "
                  "una copia completa del histórico actual."]
    else:
        lines = [
            f"**Copy {analysis['copy']}**: {analysis['series']} series.",
            "",
            f"- Added complete (Home Assistant has nothing): **{counts.get('import_all', 0)}**",
            f"- Completed with older hours: **{counts.get('prepend', 0)}**",
            f"- Already complete, left alone: **{counts.get('complete', 0)}**",
            f"- No data in the copy: **{counts.get('empty', 0)}**",
            f"- Rows to write: **{analysis['rows_to_write']:,}**",
        ]
        if missing:
            lines += ["", f"⚠️ **{len(missing)} series belong to entities that no longer exist** in this Home "
                      "Assistant (renamed or removed?). They will be restored under their old name:"]
            lines += [f"  - `{sid}`" for sid in missing[:15]]
            if len(missing) > 15:
                lines.append(f"  - … and {len(missing) - 15} more")
        if errors:
            lines += ["", f"❌ **{len(errors)} problems** reading the copy:"]
            lines += [f"  - `{e['statistic_id']}`: {e['error']}" for e in errors[:10]]
        lines += ["", "Hours Home Assistant recorded itself are never overwritten. A full copy of the current "
                  "history is taken before writing."]
    return "\n".join(lines)


def amount(value: float, unit: str | None, spanish: bool) -> str:
    """A counter amount for people: no decimals for big numbers, Spanish separators in Spanish."""
    digits = 0 if abs(value) >= 100 else 2
    shown = f"{value:,.{digits}f}"
    if spanish:
        shown = shown.replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    return f"{shown} {unit or ''}".strip()


def spike_heading(index: int, name: str, when: str, recorded: str, spanish: bool) -> str:
    if spanish:
        return f"**{index}. {name}** · {when} · grabado: **{recorded}**"
    return f"**{index}. {name}** · {when} · recorded: **{recorded}**"


def spike_choices(precise: str | None, twin_name: str | None, estimated: str, spanish: bool) -> dict[str, str]:
    """The options for one spike: precise (only when there is a twin), estimated, leave it."""
    options = {}
    if precise is not None:
        options["precise"] = (f"Medida precisa (de {twin_name}): {precise}" if spanish
                              else f"Precise (from {twin_name}): {precise}")
    options["estimated"] = (f"Estimada (media de justo antes y justo después): {estimated}" if spanish
                            else f"Estimated (mean of just before and just after): {estimated}")
    options["skip"] = "No tocar" if spanish else "Leave it"
    return options


def text(key: str, spanish: bool, **values) -> str:
    return _TEXTS[key][1 if spanish else 0].format(**values)


def notification(key: str, spanish: bool, **values) -> tuple[str, str]:
    title, message = _NOTIFICATIONS[key][1 if spanish else 0]
    return title, message.format(**values)


def csv_labels(spanish: bool) -> dict:
    return {"start": "inicio_hora_local", "unit": "unidad"} if spanish else {"start": "start_local", "unit": "unit"}
