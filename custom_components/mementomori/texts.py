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


def text(key: str, spanish: bool, **values) -> str:
    return _TEXTS[key][1 if spanish else 0].format(**values)


def notification(key: str, spanish: bool, **values) -> tuple[str, str]:
    title, message = _NOTIFICATIONS[key][1 if spanish else 0]
    return title, message.format(**values)


def csv_labels(spanish: bool) -> dict:
    return {"start": "inicio_hora_local", "unit": "unidad"} if spanish else {"start": "start_local", "unit": "unit"}
